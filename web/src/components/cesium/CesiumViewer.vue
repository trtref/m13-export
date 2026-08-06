<script setup lang="ts">
/**
 * `CesiumViewer` — reusable Cesium globe wrapper.
 *
 * Phase 3.5.8 — Cesium foundation.
 *
 *  • Lazy-loads the `cesium` ESM bundle (~5 MB) so pages without a
 *    map pay nothing.
 *  • Owns the `Viewer` lifecycle and exposes a `ready` signal +
 *    `getViewer()` accessor for higher-level overlays.
 *  • Adds a default low-noise scene: drops the timeline, animation,
 *    geocoder, and credit chrome; sets a dark space background; sets
 *    initial camera to the launch site if provided.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { addLocalOfflineImagery } from '@/lib/cesium/localImagery'
import { shouldUseOnlineMaps } from '@/lib/cesium/mapConnectivity'
import {
  installOnlineImagery,
  removeOnlineImagery,
} from '@/lib/cesium/onlineImagery'
import {
  cesiumTerrainStatusLabel,
  ensureCesiumTerrain,
  refreshCesiumTerrain,
  type CesiumTerrainStatus,
} from '@/lib/cesium/systemTerrain'

type CesiumNS = typeof import('cesium')

const ANCHOR_PITCH_DEG = 55
const MIN_ANCHOR_RANGE_M = 50
const DEFAULT_ANCHOR_RANGE_M = 80_000
const NATURAL_EARTH_MAX_LEVEL = 2
const MOVING_SCREEN_SPACE_ERROR = 2

const props = withDefaults(
  defineProps<{
    /** Launch site to anchor the camera at (lat°, lon°, alt m). */
    anchor?: { lat: number; lon: number; alt?: number } | null
    /** Initial camera distance from anchor in metres. */
    cameraDistance?: number
    /** CSS height — accepts any valid CSS dimension. */
    height?: string
    /** Occlude entities behind terrain. Cinema opts in; map overlays stay visible. */
    depthTestAgainstTerrain?: boolean
    /** Show the compact terrain provenance badge. */
    showTerrainStatus?: boolean
    /** Show the viewer-owned load error. Wrappers may opt out and localise it. */
    showLoadError?: boolean
    /** Globe tile refinement threshold; higher values reduce tile churn. */
    maximumScreenSpaceError?: number
    /** Upper bound applied to window.devicePixelRatio. */
    maxResolutionScale?: number
    /** Allocate only the 3D scene data structures. */
    scene3DOnly?: boolean
    /** Keep Cesium's expensive order-independent translucency pipeline. */
    orderIndependentTranslucency?: boolean
    /** Render only when scene state, input, or an explicit request changes. */
    requestRenderMode?: boolean
  }>(),
  {
    anchor: null,
    cameraDistance: undefined,
    height: '500px',
    depthTestAgainstTerrain: false,
    showTerrainStatus: true,
    showLoadError: true,
    maximumScreenSpaceError: 0.75,
    maxResolutionScale: 2,
    scene3DOnly: false,
    orderIndependentTranslucency: true,
    requestRenderMode: true,
  },
)

const emit = defineEmits<{
  ready: [viewer: import('cesium').Viewer]
  error: [msg: string]
  'terrain-status': [status: CesiumTerrainStatus]
}>()

const containerEl = ref<HTMLDivElement | null>(null)
const ready = ref(false)
const loadError = ref<string | null>(null)
const terrainStatus = ref<CesiumTerrainStatus>({
  state: 'loading',
  source: null,
})
const terrainStatusText = computed(() =>
  cesiumTerrainStatusLabel(terrainStatus.value),
)

let Cesium: CesiumNS | null = null
let viewer: import('cesium').Viewer | null = null
let lifecycleActive = false
let setupGeneration = 0
let connectivityGeneration = 0
let connectivityHandler: (() => void) | null = null
let terrainStatusHandler: ((status: CesiumTerrainStatus) => void) | null = null
let cameraMoveStartHandler: (() => void) | null = null
let cameraMoveEndHandler: (() => void) | null = null
let cameraIsMoving = false
const disposedViewers = new WeakSet<import('cesium').Viewer>()

function isViewerDestroyed(candidate: import('cesium').Viewer): boolean {
  return (
    disposedViewers.has(candidate) ||
    (typeof candidate.isDestroyed === 'function' && candidate.isDestroyed())
  )
}

function disposeViewer(candidate: import('cesium').Viewer): void {
  if (isViewerDestroyed(candidate)) return
  disposedViewers.add(candidate)
  try {
    candidate.destroy()
  } catch {
    /* ignore teardown errors */
  }
}

function isCurrentSetup(
  generation: number,
  candidate?: import('cesium').Viewer,
): boolean {
  if (!lifecycleActive || generation !== setupGeneration) return false
  if (!candidate) return true
  return viewer === candidate && !isViewerDestroyed(candidate)
}

async function ensureCesium(): Promise<CesiumNS> {
  if (Cesium) return Cesium
  Cesium = await import('cesium')
  return Cesium
}

function publishTerrainStatus(
  generation: number,
  candidate: import('cesium').Viewer,
  status: CesiumTerrainStatus,
): void {
  if (!isCurrentSetup(generation, candidate)) return
  terrainStatus.value = status
  emit('terrain-status', status)
}

async function applyConnectivityMode(
  generation: number,
  candidate: import('cesium').Viewer,
  C: CesiumNS,
  onTerrainStatus: (status: CesiumTerrainStatus) => void,
): Promise<void> {
  if (!isCurrentSetup(generation, candidate)) return
  const requestGeneration = ++connectivityGeneration
  const online = shouldUseOnlineMaps()
  if (online) {
    installOnlineImagery(candidate, C)
  } else {
    removeOnlineImagery(candidate)
  }

  try {
    await refreshCesiumTerrain(candidate, C, {
      online,
      preferLocal: !online,
      onStatus: onTerrainStatus,
    })
  } catch (error) {
    if (
      requestGeneration === connectivityGeneration &&
      isCurrentSetup(generation, candidate)
    ) {
      console.warn('[CesiumViewer] connectivity terrain switch failed:', error)
    }
  }
}

function listenForConnectivity(
  generation: number,
  candidate: import('cesium').Viewer,
  C: CesiumNS,
  onTerrainStatus: (status: CesiumTerrainStatus) => void,
): void {
  if (connectivityHandler) return
  connectivityHandler = () => {
    void applyConnectivityMode(generation, candidate, C, onTerrainStatus)
  }
  window.addEventListener('online', connectivityHandler)
  window.addEventListener('offline', connectivityHandler)
}

function stopListeningForConnectivity(): void {
  if (!connectivityHandler) return
  window.removeEventListener('online', connectivityHandler)
  window.removeEventListener('offline', connectivityHandler)
  connectivityHandler = null
}

function applyScreenSpaceError(candidate: import('cesium').Viewer): void {
  candidate.scene.globe.maximumScreenSpaceError = cameraIsMoving
    ? Math.max(props.maximumScreenSpaceError, MOVING_SCREEN_SPACE_ERROR)
    : props.maximumScreenSpaceError
  candidate.scene.requestRender()
}

function installAdaptiveQuality(candidate: import('cesium').Viewer): void {
  cameraMoveStartHandler = () => {
    cameraIsMoving = true
    applyScreenSpaceError(candidate)
  }
  cameraMoveEndHandler = () => {
    cameraIsMoving = false
    applyScreenSpaceError(candidate)
  }
  candidate.camera.moveStart.addEventListener(cameraMoveStartHandler)
  candidate.camera.moveEnd.addEventListener(cameraMoveEndHandler)
}

function removeAdaptiveQuality(candidate: import('cesium').Viewer): void {
  if (cameraMoveStartHandler) {
    candidate.camera.moveStart.removeEventListener(cameraMoveStartHandler)
  }
  if (cameraMoveEndHandler) {
    candidate.camera.moveEnd.removeEventListener(cameraMoveEndHandler)
  }
  cameraMoveStartHandler = null
  cameraMoveEndHandler = null
  cameraIsMoving = false
}

async function setup(generation: number): Promise<void> {
  if (!containerEl.value || viewer) return
  let createdViewer: import('cesium').Viewer | null = null
  try {
    const C = await ensureCesium()
    if (!isCurrentSetup(generation) || !containerEl.value) return

    // ── Imagery strategy (J-R7.8.1 → J-CESIUM-HIRES 2026-06-05) ──────────
    //
    // Cesium's default `Viewer` constructor pulls Bing Maps tiles from
    // Cesium ion. Without an Ion access token (we don't ship one to
    // avoid a hard runtime dependency on a paid SaaS + telemetry-
    // emitting service), the default provider returns an HTML error
    // page. Cesium then tries to decode the HTML as a JPEG →
    // `InvalidStateError: The source image could not be decoded` →
    // the Vue render boundary kills the page (J-R7.8.1 BUG-01).
    //
    // Layered imagery contract (post-J-CESIUM-HIRES):
    //
    //   1. PRIMARY  — Esri World Imagery (satellite tiles from
    //      `server.arcgisonline.com`). Real WGS84 satellite imagery,
    //      no API key required for occasional use, attribution
    //      rendered by Cesium's built-in credit display. Resolves
    //      to ~0.5-1 m/pixel near towns + ~10-30 m/pixel in
    //      remote areas — enough to see Yemen's coastlines,
    //      mountain ridges, wadis, and cities clearly when picking
    //      a launch pad.
    //
    //   2. FALLBACK — Natural Earth II bundled inside Cesium's own
    //      Assets folder (served same-origin via `/cesium/`). Low
    //      resolution (~5-10 km/pixel at bundled max zoom L2), but never
    //      requires network. Always loaded as a base layer behind
    //      the primary so a transient Esri outage does NOT leave
    //      the operator staring at the blank ellipsoid.
    //
    //   3. LOCAL CACHE — one Sanaa z8..12 imagery pyramid is installed after
    //      Natural Earth. Z12 is the only source resolution; z8..11 are
    //      deterministic downscales, so refinement cannot expose mismatched
    //      acquisition dates or colour treatments.
    //
    //   5. OFFLINE OVERRIDE — when `import.meta.env.VITE_JIHAD_CESIUM_OFFLINE`
    //      is `'1'` / `'true'` (build-time flag set via the deploy's
    //      `.env` file), the Esri layer is skipped entirely. Useful
    //      for air-gapped certification + bench deployments that must
    //      provably never touch the public internet (Rule #42 env
    //      naming convention — `JIHAD_*` prefix, Vite mirrors it
    //      with the `VITE_` prefix for client bundle exposure).
    //
    // Rule #13 (fail-loud): the primary fetch wraps in try/catch so
    // an Esri 5xx / DNS failure / corporate proxy block does NOT
    // crash the wizard — the operator falls back to the NE II base
    // layer + sees an inline console warning. The ellipsoid + entity
    // overlays render either way; the imagery layer is decorative
    // relative to the launch-site picker's math.
    //
    // Production self-hosted upgrade path (tracked in MOCK_DEBT
    // ::cesium-tileserver-self-host-followup): for production
    // deployments serving multiple operators, swap Esri for a
    // self-hosted `tileserver-gl` running on the operations LAN so
    // (a) tile fetches stay on-premise + auditable, (b) no public
    // attribution call-home, (c) usage scales beyond Esri's casual-
    // use ToS. The split-provider architecture below is intentionally
    // structured to make this swap a one-line URL change.
    C.Ion.defaultAccessToken = ''

    createdViewer = new C.Viewer(containerEl.value, {
      animation: false,
      timeline: false,
      geocoder: false,
      homeButton: false,
      sceneModePicker: false,
      baseLayerPicker: false,
      navigationHelpButton: false,
      fullscreenButton: false,
      infoBox: false,
      selectionIndicator: false,
      baseLayer: false, // ← skip Bing/ion default
      // The replay cursor and camera/input handlers explicitly request frames.
      // Do not burn a full Cesium render loop while paused or while the tab is
      // otherwise visually unchanged.
      requestRenderMode: props.requestRenderMode,
      maximumRenderTimeChange: props.requestRenderMode
        ? Number.POSITIVE_INFINITY
        : 0,
      scene3DOnly: props.scene3DOnly,
      orderIndependentTranslucency: props.orderIndependentTranslucency,
      // Terrain is installed below through the shared same-origin policy.
    })
    if (!isCurrentSetup(generation)) return
    viewer = createdViewer

    // (2) FALLBACK FIRST — install the bundled Natural Earth II as
    // the BASE layer so any subsequent imagery sits ON TOP of it.
    // If the primary layer fails to load, we still have a visible
    // globe instead of an ugly grey sphere.
    try {
      const neProvider = await C.TileMapServiceImageryProvider.fromUrl(
        C.buildModuleUrl('Assets/Textures/NaturalEarthII'),
        // Cesium 1.141 bundles only levels 0..2. Advertising level 5 made
        // every system map request non-existent L3..L5 JPEGs (repeat 404s).
        { maximumLevel: NATURAL_EARTH_MAX_LEVEL },
      )
      if (!isCurrentSetup(generation, createdViewer)) return
      createdViewer.scene.imageryLayers.addImageryProvider(neProvider)
    } catch (imgErr) {
      // Imagery is decorative — failure to load it must not crash
      // the page. The ellipsoid + entities still render.
      console.warn('[CesiumViewer] Natural Earth imagery unavailable:', imgErr)
    }
    if (!isCurrentSetup(generation, createdViewer)) return

    // Install the validated local stack first. Connected public layers are
    // added above it, while disconnecting removes only those public layers so
    // the same Viewer immediately exposes the local cache underneath.
    await addLocalOfflineImagery(createdViewer, C)
    if (!isCurrentSetup(generation, createdViewer)) return
    const online = shouldUseOnlineMaps()
    if (online) {
      installOnlineImagery(createdViewer, C)
    } else {
      removeOnlineImagery(createdViewer)
    }

    // ── Imagery quality — refine to the highest level advertised by the
    // compact local profile. Also match the device pixel ratio for HiDPI.
    createdViewer.scene.globe.maximumScreenSpaceError =
      props.maximumScreenSpaceError
    createdViewer.resolutionScale = Math.min(
      window.devicePixelRatio ?? 1,
      props.maxResolutionScale,
    )
    installAdaptiveQuality(createdViewer)

    // One terrain policy for every map surface. Wait for the final state before
    // publishing `ready` so overlays never initialise on the ellipsoid and jump
    // onto terrain a frame later.
    terrainStatusHandler = (status) =>
      publishTerrainStatus(generation, createdViewer!, status)
    await ensureCesiumTerrain(createdViewer, C, {
      online,
      // Connected maps use the higher-detail worldwide surface first. The
      // selector falls back to the installed Yemen terrain if ArcGIS fails;
      // offline maps skip the public request and select the cache directly.
      preferLocal: !online,
      onStatus: terrainStatusHandler,
    })
    if (!isCurrentSetup(generation, createdViewer)) return
    createdViewer.scene.globe.depthTestAgainstTerrain =
      props.depthTestAgainstTerrain

    // Drop credit watermark (we render our own attribution).
    if (createdViewer.creditDisplay && createdViewer.creditDisplay.container) {
      ;(createdViewer.creditDisplay.container as HTMLElement).style.display =
        'none'
    }

    // Camera fly to anchor if provided.
    if (props.anchor) {
      flyToAnchor(
        C,
        createdViewer,
        props.anchor,
        initialCameraRange(),
      )
    }

    if (!isCurrentSetup(generation, createdViewer)) return
    ready.value = true
    emit('ready', createdViewer)
    listenForConnectivity(generation, createdViewer, C, terrainStatusHandler)
  } catch (err: unknown) {
    if (!isCurrentSetup(generation)) return
    const msg = (err as Error)?.message ?? String(err)
    loadError.value = msg
    emit('error', msg)
  } finally {
    if (createdViewer && !isCurrentSetup(generation, createdViewer)) {
      disposeViewer(createdViewer)
    }
  }
}

function initialCameraRange(): number {
  if (props.cameraDistance !== undefined) return props.cameraDistance
  return DEFAULT_ANCHOR_RANGE_M
}

function flyToAnchor(
  C: CesiumNS,
  v: import('cesium').Viewer,
  anchor: { lat: number; lon: number; alt?: number },
  distance: number,
) {
  const center = C.Cartesian3.fromDegrees(
    anchor.lon,
    anchor.lat,
    anchor.alt ?? 0,
  )
  v.camera.flyToBoundingSphere(new C.BoundingSphere(center, 1), {
    offset: new C.HeadingPitchRange(
      0,
      -C.Math.toRadians(ANCHOR_PITCH_DEG),
      distance,
    ),
    duration: 1.2,
  })
}

function currentCameraRange(
  C: CesiumNS,
  v: import('cesium').Viewer,
  fallback: number,
): number {
  const height = v.camera.positionCartographic?.height
  if (Number.isFinite(height) && height > 0) {
    const pitchSin = Math.sin(C.Math.toRadians(ANCHOR_PITCH_DEG))
    return Math.max(MIN_ANCHOR_RANGE_M, height / pitchSin)
  }
  return fallback
}

watch(
  () => props.anchor,
  (next) => {
    if (next && Cesium && viewer) {
      flyToAnchor(
        Cesium,
        viewer,
        next,
        currentCameraRange(
          Cesium,
          viewer,
          props.cameraDistance ?? DEFAULT_ANCHOR_RANGE_M,
        ),
      )
      if (terrainStatusHandler) {
        void applyConnectivityMode(
          setupGeneration,
          viewer,
          Cesium,
          terrainStatusHandler,
        )
      }
    }
  },
)

watch(
  () => props.depthTestAgainstTerrain,
  (enabled) => {
    if (viewer && !isViewerDestroyed(viewer)) {
      viewer.scene.globe.depthTestAgainstTerrain = enabled
    }
  },
)

watch(
  () =>
    [props.maximumScreenSpaceError, props.maxResolutionScale] as const,
  ([maximumScreenSpaceError, maxResolutionScale]) => {
    if (!viewer || isViewerDestroyed(viewer)) return
    viewer.scene.globe.maximumScreenSpaceError = cameraIsMoving
      ? Math.max(maximumScreenSpaceError, MOVING_SCREEN_SPACE_ERROR)
      : maximumScreenSpaceError
    viewer.resolutionScale = Math.min(
      window.devicePixelRatio ?? 1,
      maxResolutionScale,
    )
    viewer.scene.requestRender()
  },
)

onMounted(() => {
  lifecycleActive = true
  const generation = ++setupGeneration
  void setup(generation)
})

onBeforeUnmount(() => {
  lifecycleActive = false
  setupGeneration++
  connectivityGeneration++
  stopListeningForConnectivity()
  terrainStatusHandler = null
  if (viewer) {
    removeAdaptiveQuality(viewer)
    disposeViewer(viewer)
  }
  viewer = null
})

defineExpose({
  /** Returns the live viewer if ready, else null. */
  getViewer: (): import('cesium').Viewer | null => viewer,
  /** Returns the lazy-loaded Cesium namespace if ready, else null. */
  getCesium: (): CesiumNS | null => Cesium,
  /** Returns the latest shared terrain state. */
  getTerrainStatus: (): CesiumTerrainStatus => terrainStatus.value,
})
</script>

<template>
  <div
    class="relative overflow-hidden rounded-lg border border-border-subtle bg-black"
    :style="{ height }"
  >
    <div
      ref="containerEl"
      class="absolute inset-0"
    />
    <div
      v-if="!ready && !loadError"
      class="absolute inset-0 flex items-center justify-center text-2xs text-text-muted"
    >
      Loading Cesium…
    </div>
    <div
      v-if="showLoadError && loadError"
      class="absolute inset-0 flex items-center justify-center p-4 text-center text-2xs text-warning"
    >
      Cesium failed to load: {{ loadError }}
    </div>
    <div
      v-if="showTerrainStatus && ready"
      class="pointer-events-none absolute bottom-2 left-2 rounded border border-line/70 bg-graphite/80 px-2 py-1 font-mono text-3xs text-text-muted backdrop-blur"
      data-testid="cesium-terrain-status"
    >
      {{ terrainStatusText }}
    </div>
  </div>
</template>
