<script lang="ts">
/**
 * Cinematic 3D viewport that renders a rocket built from its `RocketSpec`.
 *
 * Drop-in replacement for the procedural `RocketScene.vue` — when you pass a
 * `spec`, the visualization reflects the real YAML values (length, diameter,
 * fin geometry, nozzle, motor case…).
 *
 * Features inherit from RocketScene: PMREM env, soft three-point + cyan rim
 * lights, optional UnrealBloom, mouse parallax, scroll dolly, auto-pause.
 *
 * J-R12.1.2 adds an opt-in interactivity layer (OrbitControls, camera
 * presets, soft contact shadow, idle auto-rotate) and exposes the
 * camera/scene/renderer triplet via `defineExpose` so downstream overlays
 * (`Rocket3DHotspots.vue`) can project world positions to screen pixels.
 *
 * @req SR-PRODPAGE-003 SR-PRODPAGE-004
 */

/**
 * Camera preset for the interactive viewer. Each preset is mapped to a
 * fixed world-space position relative to the rocket origin (the rocket
 * is centered at origin with the nose along +Y, see `buildRocket.ts`).
 */
export type CameraPreset = 'front' | 'side' | '3q' | 'top'
</script>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, toRef, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'

import { useGraphicsSettings } from '../composables/useGraphicsSettings'
import {
  applyEnvironment,
  type ApplyEnvironmentResult,
} from '../lib/three/lighting/hdrEnvironments'
import {
  buildComposer,
  type BuiltComposer,
} from '../lib/three/postFx/composer'

import type { RocketSpec } from '@/types/rocket'
import type { GraphicsQuality } from '../composables/useGraphicsSettings'
import {
  buildRocket,
  disposeRocket,
  materialsForSpec,
  partMaterialMap,
  type BuiltRocket,
  type RocketMaterials,
} from '@/composers/buildRocket'
import { enhanceRocketWithParts } from '@/composers/applyParts'
import {
  useRocketHotspots,
  type RocketHotspot,
} from '@/composables/useRocketHotspots'
import { computeFocusCamera } from '@/lib/three/cameraTargets'

const props = withDefaults(
  defineProps<{
    spec: RocketSpec | null
    rotationSpeed?: number
    yawOffset?: number
    pitch?: number
    parallaxX?: number
    parallaxY?: number
    /** [0..1] scroll progress for camera dolly. */
    dolly?: number
    /** Fit the camera so the rocket fills the viewport (see `fitFill`). */
    autoFit?: boolean
    /**
     * Fraction `[0..1]` of the viewport HEIGHT the rocket silhouette
     * should occupy when `autoFit=true`. Larger ⇒ rocket appears bigger
     * (camera moves closer); smaller ⇒ more cinematic padding.
     *
     * Default `0.39` keeps the showcase framing used by product and
     * comparison views bit-exact — those views deliberately leave generous breathing room around the
     * silhouette. The wizard live-preview overrides this to a larger
     * value so the rocket fills its working-engineering panel instead of
     * floating tiny in the centre (operator-reported 2026-06-07).
     */
    fitFill?: number
    /** Add UnrealBloom postprocessing (slightly heavier). */
    bloom?: boolean
    /**
     * Multiplier `[> 0]` on the three-point scene light intensities
     * (ambient + key + fill + rim). Default `1.0` keeps every existing
     * consumer bit-exact.
     *
     * Use > 1 when the rocket renders dim — e.g. the wizard live-preview
     * passes `:bloom="false"` which forces `effectiveQuality() === 'medium'`,
     * and the `medium` preset disables the HDR studio environment
     * (`QUALITY_FEATURES.medium.hdr === false`). Without HDR reflections a
     * matte material (olive-drab tactical paint, roughness 0.82) on the
     * deep-dark canvas reads as a washed-out grey silhouette. Boosting the
     * direct lights restores contrast without touching the shared material
     * library or the cinematic HDR views (operator-reported 2026-06-07).
     */
    lightBoost?: number
    /**
     * Spline-style breathing motion: amplitude (in metres) of a vertical sine
     * bob applied to the rocket. 0 = disabled (rigid). 0.06–0.10 reads as
     * "floating in space" without becoming distracting. Period ≈ 4.5s.
     */
    breath?: number
    /**
     * Enable operator-driven OrbitControls (mouse drag + wheel zoom).
     * Default `false` keeps the non-interactive auto-rotate + parallax +
     * scroll-dolly behaviour bit-exact for passive composer consumers.
     */
    interactive?: boolean
    /**
     * When `interactive=true`, smoothly tween the camera to one of the
     * four preset world poses on every prop change. Ignored when
     * `interactive=false` (legacy autoFit dictates the camera).
     */
    cameraPreset?: CameraPreset | null
    /**
     * SHOWCASE_LAYER_PLAN.md F12 (derived approach) — focus the camera
     * on a canonical hotspot id from `useRocketHotspots` (e.g. `'nose'`,
     * `'motor'`, `'fins'`, `'canards'`, `'avionics'`, `'stage:<name>'`,
     * `'separation:<a>-><b>'`). The composer derives the anchor from
     * the current `spec` and tweens to a per-hotspot focus pose defined
     * in `lib/three/cameraTargets.ts` `DEFAULT_FOCUS_OFFSETS`.
     *
     * Independent of `cameraPreset` — both may be in flight; the latest
     * watcher trigger wins. Ignored when `interactive=false` so the
     * passive auto-fit + parallax path stays bit-exact.
     */
    focusHotspotId?: string | null
    /**
     * Render a soft circular shadow beneath the rocket (matches the
     * Roketsan-studio look). Scales with rocket length.
     */
    contactShadow?: boolean
    /**
     * When `interactive=true` and the user has been idle ≥ 8s,
     * resume a gentle auto-rotate. Any pointer input re-pauses it.
     */
    idleAutoRotate?: boolean
  }>(),
  {
    rotationSpeed: 0.18,
    yawOffset: 0,
    pitch: 0.05,
    parallaxX: 0,
    parallaxY: 0,
    dolly: 0,
    autoFit: true,
    fitFill: 0.39,
    bloom: true,
    lightBoost: 1.0,
    breath: 0,
    interactive: false,
    cameraPreset: null,
    focusHotspotId: null,
    contactShadow: false,
    idleAutoRotate: true,
  },
)

const canvasEl = ref<HTMLCanvasElement | null>(null)
let renderer: THREE.WebGLRenderer | null = null
let builtComposer: BuiltComposer | null = null
let envResult: ApplyEnvironmentResult | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let built: BuiltRocket | null = null
/** J-PARTS.S3 — generation guard so a stale async parts enhancement from a
 *  prior spec edit never mutates the current rocket group. */
let enhanceGen = 0

const settings = useGraphicsSettings()
let stopQualityWatch: (() => void) | null = null

/**
 * Effective quality for this scene: respects the user's preset, but
 * downgrades to 'medium' (no bloom) when the legacy `bloom={false}`
 * prop is set so existing consumers keep their opt-out.
 */
function effectiveQuality(): GraphicsQuality {
  if (props.bloom === false) {
    // 'medium' is the highest preset that turns bloom off.
    return settings.quality.value === 'low' ? 'low' : 'medium'
  }
  return settings.quality.value
}
let raf = 0
let lastTime = performance.now()
let visible = true
let baseYaw = 0
let resizeObs: ResizeObserver | null = null
let intersectionObs: IntersectionObserver | null = null
let baseCameraZ = 9.5
let disposed = false

// J-R12.1.2 — interactivity state ----------------------------------------
let controls: OrbitControls | null = null
let shadowMesh: THREE.Mesh | null = null
/** `performance.now()` ms of the last pointer input — drives idle auto-rotate. */
let lastUserInputAt = 0
const IDLE_MS_BEFORE_AUTO_ROTATE = 8000
/** Active preset tween, or `null` when no tween is in flight. */
let presetTween:
  | {
      startTime: number
      durationMs: number
      fromPos: THREE.Vector3
      toPos: THREE.Vector3
      fromTarget: THREE.Vector3
      toTarget: THREE.Vector3
    }
  | null = null
const PRESET_TWEEN_MS = 1200

/** World-space camera position for each preset (rocket centered at origin). */
function computePresetPosition(preset: CameraPreset): THREE.Vector3 {
  switch (preset) {
    case 'front':
      return new THREE.Vector3(0, 0, baseCameraZ)
    case 'side':
      return new THREE.Vector3(baseCameraZ, 0, 0)
    case '3q':
      return new THREE.Vector3(
        baseCameraZ * 0.74,
        baseCameraZ * 0.20,
        baseCameraZ * 0.74,
      )
    case 'top':
      return new THREE.Vector3(0, baseCameraZ * 1.1, 0.01)
  }
}

/** Cubic ease-out: `1 - (1 - t)^3`. */
function easeOutCubic(t: number): number {
  const u = 1 - t
  return 1 - u * u * u
}

/** Begin a 1.2s tween of the camera to the requested preset. */
function startPresetTween(preset: CameraPreset) {
  if (!camera || !controls) return
  presetTween = {
    startTime: performance.now(),
    durationMs: PRESET_TWEEN_MS,
    fromPos: camera.position.clone(),
    toPos: computePresetPosition(preset),
    fromTarget: controls.target.clone(),
    toTarget: new THREE.Vector3(0, 0, 0),
  }
  controls.autoRotate = false
  lastUserInputAt = performance.now()
}

// J-R7.21bis (SHOWCASE F12 derived) — focus-hotspot wiring. The composer
// owns the spec, so it can re-derive the canonical hotspot anchors via
// the same `useRocketHotspots` composable the Rocket3DHotspots overlay
// uses. This keeps the hotspot anchor SSOT in one place (the composable)
// and ensures the dot the operator clicks and the camera pose the tween
// targets are always computed from the same `RocketSpec`.
const hotspotSpecRef = toRef(props, 'spec')
const { hotspots: derivedHotspots } = useRocketHotspots(hotspotSpecRef)

/**
 * Begin a 1.2s tween that focuses the camera on the given hotspot.
 *
 * Reuses the same `presetTween` machinery as `startPresetTween` so the
 * `tick` loop already handles the lerp + ease-out + idle-rotate gating
 * unchanged. The toPos / toTarget come from `computeFocusCamera`, which
 * resolves the per-hotspot `FocusOffset` row (see
 * `lib/three/cameraTargets.ts`) and converts spherical → cartesian
 * around the hotspot's `anchorWorld`.
 */
function startFocusTween(hotspot: RocketHotspot) {
  if (!camera || !controls) return
  const pose = computeFocusCamera(hotspot, baseCameraZ)
  presetTween = {
    startTime: performance.now(),
    durationMs: PRESET_TWEEN_MS,
    fromPos: camera.position.clone(),
    toPos: pose.position,
    fromTarget: controls.target.clone(),
    toTarget: pose.target,
  }
  controls.autoRotate = false
  lastUserInputAt = performance.now()
}

/**
 * Build the soft-edge radial gradient texture used by the contact shadow.
 * Centre is `rgba(0,0,0,0.55)`, the edge is `rgba(0,0,0,0)`.
 */
function buildContactShadowTexture(): THREE.CanvasTexture {
  const canvas = document.createElement('canvas')
  canvas.width = 256
  canvas.height = 256
  const ctx = canvas.getContext('2d')!
  const grad = ctx.createRadialGradient(128, 128, 0, 128, 128, 128)
  grad.addColorStop(0, 'rgba(0, 0, 0, 0.55)')
  grad.addColorStop(1, 'rgba(0, 0, 0, 0)')
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, 256, 256)
  const tex = new THREE.CanvasTexture(canvas)
  tex.needsUpdate = true
  return tex
}

function disposeShadowMesh() {
  if (!shadowMesh) return
  if (shadowMesh.parent) shadowMesh.parent.remove(shadowMesh)
  shadowMesh.geometry.dispose()
  const mat = shadowMesh.material as THREE.MeshBasicMaterial
  mat.map?.dispose()
  mat.dispose()
  shadowMesh = null
}

/** (Re)create the contact-shadow plane sized to the current rocket. */
function rebuildContactShadow() {
  disposeShadowMesh()
  if (!props.contactShadow || !scene || !built) return
  const radius = built.metadata.total_length_m * 0.18
  const geom = new THREE.CircleGeometry(radius, 64)
  const mat = new THREE.MeshBasicMaterial({
    color: 0x000000,
    transparent: true,
    opacity: 0.32,
    depthWrite: false,
    map: buildContactShadowTexture(),
  })
  shadowMesh = new THREE.Mesh(geom, mat)
  const bbox = new THREE.Box3().setFromObject(built.group)
  shadowMesh.position.y = bbox.min.y - 0.02
  shadowMesh.rotation.x = -Math.PI / 2
  scene.add(shadowMesh)
}

function applyBuiltRocket(b: BuiltRocket, rocketMats?: RocketMaterials) {
  if (!scene || !camera) return
  built = b
  scene.add(built.group)
  // eslint-disable-next-line no-console
  console.log(
    `[FLASHDBG build] t=${performance.now().toFixed(0)} specId=${props.spec?.id} total_len=${b.metadata.total_length_m?.toFixed(3)} autoFit=${props.autoFit}`,
  )

  if (props.autoFit) {
    const vfovRad = (camera.fov * Math.PI) / 180
    const halfH = built.metadata.total_length_m / 2
    // `distance = halfH / tan(vfov/2)` frames the rocket edge-to-edge
    // vertically; dividing by `fitFill (<1)` pulls the camera back so the
    // silhouette occupies that fraction of the viewport height. Smaller
    // fitFill ⇒ farther camera ⇒ smaller rocket (cinematic padding);
    // larger fitFill ⇒ closer camera ⇒ bigger rocket (wizard panel).
    const fill = Math.min(1, Math.max(0.05, props.fitFill))
    const distance = halfH / Math.tan(vfovRad / 2) / fill
    baseCameraZ = Math.max(2.0, distance)
    camera.position.set(0, 0.05, baseCameraZ)
    camera.lookAt(0, 0, 0)
    if (controls) {
      controls.minDistance = baseCameraZ * 0.4
      controls.maxDistance = baseCameraZ * 3.0
      controls.target.set(0, 0, 0)
      controls.update()
    }
  }

  rebuildContactShadow()

  // J-PARTS.S3 — progressive parts enhancement on the live design preview.
  // Each spec edit rebuilds the rocket; a stale async enhancement from a prior
  // edit must not mutate the current group, so we gate on a generation counter
  // (RocketComposer has no per-build AbortController). No-op today (no parts
  // ship ⇒ render byte-identical); when a part lands the silhouette is
  // preserved because the swap is scaled from the same spec.
  const gen = ++enhanceGen
  const matMap = rocketMats ? partMaterialMap(rocketMats) : undefined
  void enhanceRocketWithParts(b.group, matMap).then(() => {
    if (gen !== enhanceGen || built !== b) return
  })
}

function rebuildRocket() {
  if (!scene) return
  if (built) {
    scene.remove(built.group)
    disposeRocket(built.group)
    built = null
  }
  if (!props.spec) {
    disposeShadowMesh()
    return
  }

  // Single geometry path (PARAMETRIC_PARTS_LIBRARY_PLAN §1, §11 post-S7): the
  // editable vehicle is ALWAYS the reactive procedural assembly — `buildRocket`
  // (which tags replaceable part slots) + the parts engine + S8 detail. A baked
  // whole-rocket GLB is never the live vehicle: it cannot reflect live geometry
  // edits and has no tagged slots, so the parts library could never assemble it
  // (one-geometry-path / Rule #85). Catalog GLBs survive only as static
  // `RocketSnapshot` thumbnails — not here.
  const rocketMats = materialsForSpec(props.spec)
  applyBuiltRocket(buildRocket(props.spec, rocketMats), rocketMats)
}

function resize() {
  if (!renderer || !camera || !canvasEl.value) return
  const parent = canvasEl.value.parentElement
  if (!parent) return
  const w = parent.clientWidth
  const h = parent.clientHeight
  if (w === 0 || h === 0) return
  renderer.setSize(w, h, false)
  builtComposer?.setSize(w, h)
  camera.aspect = w / h
  camera.updateProjectionMatrix()
  // eslint-disable-next-line no-console
  console.log(`[FLASHDBG resize] t=${performance.now().toFixed(0)} w=${w} h=${h} camZ=${camera.position.z.toFixed(2)} baseCamZ=${baseCameraZ.toFixed(2)}`)
}

/** Rebuild the composer for the current effective quality. */
function rebuildComposer() {
  if (!renderer || !scene || !camera || !canvasEl.value) return
  builtComposer?.dispose()
  builtComposer = null
  const q = effectiveQuality()
  if (q === 'low' || q === 'medium') {
    return
  }
  const w = canvasEl.value.clientWidth || canvasEl.value.parentElement?.clientWidth || 1
  const h = canvasEl.value.clientHeight || canvasEl.value.parentElement?.clientHeight || 1
  try {
    builtComposer = buildComposer({
      scene, camera, renderer,
      width: w, height: h,
      quality: q,
      bloomStrength: 0.28,
      bloomThreshold: 0.92,
    })
  } catch {
    builtComposer = null
  }
}

function renderFrame() {
  if (!renderer || !scene || !camera) return
  if (builtComposer) {
    try {
      builtComposer.composer.render()
      return
    } catch {
      builtComposer.dispose()
      builtComposer = null
    }
  }
  renderer.render(scene, camera)
}

function tick(t: number) {
  raf = requestAnimationFrame(tick)
  if (!renderer || !scene || !camera) return
  const dt = Math.min(0.05, (t - lastTime) / 1000)
  lastTime = t
  if (!visible || !built) {
    renderFrame()
    return
  }

  if (props.interactive && controls) {
    if (presetTween) {
      const elapsed = t - presetTween.startTime
      const raw = Math.min(1, elapsed / presetTween.durationMs)
      const eased = easeOutCubic(raw)
      camera.position.lerpVectors(
        presetTween.fromPos,
        presetTween.toPos,
        eased,
      )
      controls.target.lerpVectors(
        presetTween.fromTarget,
        presetTween.toTarget,
        eased,
      )
      if (raw >= 1) {
        presetTween = null
        lastUserInputAt = t
      }
    }

    if (props.idleAutoRotate) {
      const idleFor = t - lastUserInputAt
      const shouldRotate =
        idleFor >= IDLE_MS_BEFORE_AUTO_ROTATE && presetTween === null
      controls.autoRotate = shouldRotate
    } else {
      controls.autoRotate = false
    }

    if (props.breath > 0) {
      built.group.position.y = Math.sin(t * 0.0014) * props.breath
    } else if (built.group.position.y !== 0) {
      built.group.position.y = 0
    }

    controls.update()
    renderFrame()
    return
  }

  baseYaw += dt * props.rotationSpeed
  built.group.rotation.y = baseYaw + props.yawOffset + props.parallaxX * 0.18
  built.group.rotation.x = props.pitch + props.parallaxY * 0.06 - props.dolly * 0.08

  if (props.breath > 0) {
    built.group.position.y = Math.sin(t * 0.0014) * props.breath
  } else if (built.group.position.y !== 0) {
    built.group.position.y = 0
  }

  camera.position.x = props.parallaxX * 0.25
  camera.position.y = 0.05 - props.parallaxY * 0.18
  camera.position.z = baseCameraZ - props.dolly * (baseCameraZ * 0.18)
  camera.lookAt(0, 0, 0)

  renderFrame()
}

onMounted(() => {
  if (!canvasEl.value) return
  disposed = false
  scene = new THREE.Scene()

  camera = new THREE.PerspectiveCamera(28, 1, 0.05, 100)
  camera.position.set(0, 0.05, baseCameraZ)
  camera.lookAt(0, 0, 0)

  try {
    renderer = new THREE.WebGLRenderer({
      canvas: canvasEl.value,
      antialias: true,
      alpha: true,
      powerPreference: 'default',
    })
  } catch (e) {
    console.error('[RocketComposer] WebGL context creation failed:', e)
    return
  }

  renderer.setClearColor(0x000000, 0)
  renderer.setPixelRatio(
    Math.min(settings.features.value.maxDpr, window.devicePixelRatio || 1),
  )
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05

  // Environment via library: HDR-first with RoomEnvironment fallback
  // (R7.35.1 Phase A). Matches the Page44Cinema wiring so every PBR
  // surface in the showcase sees the same studio reflections.
  applyEnvironment(scene, 'studio', renderer).then((res) => {
    if (disposed || !scene) {
      res.dispose()
      return
    }
    envResult = res
    // eslint-disable-next-line no-console
    console.log(`[FLASHDBG env] applied t=${performance.now().toFixed(0)} hasEnv=${!!scene?.environment}`)
  })

  // `lightBoost` (default 1.0 — bit-exact for existing consumers) scales
  // every direct light so dim previews (no-HDR `medium` quality + matte
  // material) can restore contrast without touching the shared material
  // library or the cinematic HDR views. See the `lightBoost` prop doc.
  const lb = Math.max(0.1, props.lightBoost)
  scene.add(new THREE.AmbientLight(0x6e7a8f, 0.40 * lb))
  const key = new THREE.DirectionalLight(0xffffff, 1.65 * lb)
  key.position.set(3, 4, 5)
  scene.add(key)
  const fill = new THREE.DirectionalLight(0xb0c4de, 0.6 * lb)
  fill.position.set(-3, 2, 3)
  scene.add(fill)
  const rim = new THREE.DirectionalLight(0x4fb8d6, 0.75 * lb)
  rim.position.set(-2, -1, -3)
  scene.add(rim)

  // Live quality switching: any quality change in <GraphicsSettingsPanel>
  // rebuilds the composer here without remounting the scene.
  stopQualityWatch = watch(
    () => settings.quality.value,
    () => rebuildComposer(),
  )

  // J-R12.1.2 — opt-in OrbitControls. Created BEFORE rebuildRocket()
  // so the autoFit pass can apply the matching min/max distance bounds.
  if (props.interactive) {
    controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.enableZoom = true
    controls.enablePan = false
    controls.minDistance = baseCameraZ * 0.3
    controls.maxDistance = baseCameraZ * 4.0
    // Full 3D freedom — no polar restriction, user can orbit over/under.
    controls.minPolarAngle = 0
    controls.maxPolarAngle = Math.PI
    controls.autoRotateSpeed = 0.4
    controls.rotateSpeed = 0.9
    controls.zoomSpeed = 0.8
    controls.target.set(0, 0, 0)
    // Any user input pauses auto-rotate; idle timer is reset on `end`.
    controls.addEventListener('start', () => {
      presetTween = null
      lastUserInputAt = performance.now()
      if (controls) controls.autoRotate = false
    })
    controls.addEventListener('end', () => {
      lastUserInputAt = performance.now()
    })
    lastUserInputAt = performance.now()
  }

  rebuildRocket()
  resize()

  if (props.interactive && props.cameraPreset) {
    startPresetTween(props.cameraPreset)
  }

  resizeObs = new ResizeObserver(resize)
  if (canvasEl.value.parentElement) resizeObs.observe(canvasEl.value.parentElement)

  intersectionObs = new IntersectionObserver(
    (entries) => {
      for (const e of entries) visible = e.isIntersecting
    },
    { threshold: 0.05 },
  )
  intersectionObs.observe(canvasEl.value)

  lastTime = performance.now()
  raf = requestAnimationFrame(tick)
})

onBeforeUnmount(() => {
  disposed = true
  cancelAnimationFrame(raf)
  stopQualityWatch?.()
  stopQualityWatch = null
  resizeObs?.disconnect()
  resizeObs = null
  intersectionObs?.disconnect()
  intersectionObs = null
  controls?.dispose()
  controls = null
  disposeShadowMesh()
  presetTween = null
  if (built) {
    disposeRocket(built.group)
    built = null
  }
  builtComposer?.dispose()
  builtComposer = null
  envResult?.dispose()
  envResult = null
  if (renderer) {
    renderer.dispose()
    renderer.forceContextLoss()
    renderer = null
  }
  scene = null
  camera = null
})

watch(
  () => props.spec,
  () => rebuildRocket(),
  { deep: true },
)

// J-R12.1.2 — trigger a tween whenever the preset prop changes (and we are
// in interactive mode). Ignored otherwise so the passive auto-fit path
// is never disturbed by a stray prop.
watch(
  () => props.cameraPreset,
  (next) => {
    if (!props.interactive || !next) return
    startPresetTween(next)
  },
)

// SHOWCASE F12 (derived) — trigger a focus tween whenever the parent
// surfaces a new hotspot id (typically from a tab click in the
// RocketProductPageView Info pane or a hotspot dot in the 3D overlay).
// Same `interactive` gate as `cameraPreset` so the legacy hero path
// is untouched. Falls through silently when the id does not resolve
// to a known hotspot — the next user click can recover without
// kicking the camera into an invalid state.
watch(
  () => props.focusHotspotId,
  (next) => {
    if (!props.interactive || !next) return
    const hs = derivedHotspots.value.find((h) => h.id === next)
    if (hs) startFocusTween(hs)
  },
)

// J-R12.1.2 — toggle the contact shadow on the fly if the prop flips.
watch(
  () => props.contactShadow,
  () => rebuildContactShadow(),
)

/**
 * Public component handle. The future `Rocket3DHotspots.vue` overlay calls
 * `getCamera()` + `getScene()` to project world positions to screen pixels;
 * `isInteractive()` lets it skip work when OrbitControls is inactive.
 */
defineExpose({
  getCamera: () => camera,
  getScene: () => scene,
  getRenderer: () => renderer,
  /** True when OrbitControls is currently active. */
  isInteractive: () => props.interactive === true && controls !== null,
})
</script>

<template>
  <div class="relative h-full w-full">
    <canvas ref="canvasEl" class="h-full w-full" />
  </div>
</template>
