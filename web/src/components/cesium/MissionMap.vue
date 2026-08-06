<script setup lang="ts">
/**
 * `MissionMap` — high-level Cesium overlay for Phase 3.5 results.
 *
 * Renders, on top of `CesiumViewer`:
 *   • Launch-site marker.
 *   • Target marker (stationary or moving — shape varies by kind).
 *   • Launch-to-target coordinate track (not a fabricated trajectory).
 *   • PIP ellipse overlay (when `showPip = true`).
 *
 * The component is purely reactive — it watches the store fields and
 * re-renders entities only when they change, persisting them across
 * frames to avoid GPU churn.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Loader2, Crosshair, Maximize2 } from 'lucide-vue-next'

import { useI18n } from '@/i18n/useI18n'
import CesiumViewer from './CesiumViewer.vue'
import LaunchSiteScanOverlay from './LaunchSiteScanOverlay.vue'

const { t } = useI18n()
import {
  destinationLla,
  greatCircleRangeM,
  initialBearingRad,
  R2D,
  D2R,
  sampleGreatCircleTrack,
} from '@/lib/cesium-projection'
import {
  getMissionTargetIcon,
  movingIconKindFor,
} from '@/lib/missionTargetIcons'
import type { MissionTargetView } from '@/lib/missionTargetPreview'
import {
  positiveFiniteMetres,
  sampleTargetRingDegrees,
  TARGET_ACCURACY_RING_STYLE,
  targetAccuracyFromMissionView,
  withTargetRingHeights,
} from '@/lib/targetAccuracyRings'
import {
  scanLaunchSites,
  type LaunchSiteScanResponse,
} from '@/api/launchSiteScan'
import {
  projectWindLayers,
  selectAtmosphericLayerSubset,
  type MissionWindLayer,
} from '@/lib/windProfile'
import type { MissionConstraintMapOverlay } from '@/lib/missionConstraintPreview'

type CesiumNS = typeof import('cesium')

const props = withDefaults(
  defineProps<{
    /** Launch site (degrees + metres). */
    launch?: {
      lat: number
      lon: number
      alt?: number
      altHae?: number
      heightMode?: 'ground' | 'absolute'
    } | null
    /**
     * Legacy simple target prop — kept for backward compatibility. When
     * `targetView` is provided (the kind-aware view model that distinguishes
     * stationary / moving / area + sub-kinds), this simple prop is ignored.
     * @deprecated Pass `targetView` instead so the operator's target-TYPE
     * pick on Page 2.4 is visually differentiated on the map (J-MIS.TARGET-
     * PREVIEW.1 — founding request: "if user picks moving target, they
     * understand it visually — likewise aerial / ship / ground / missile").
     */
    target?: { lat: number; lon: number; alt?: number } | null
    /**
     * Kind-aware target view model — drives a distinct icon family per
     * target kind (stationary point / moving chevron + heading arrow /
     * area ring/polygon) and per sub-kind (aircraft / missile / ship /
     * ground for moving; circle / polygon / rectangle for area). The
     * `variant` ('authored' vs 'schematic') controls whether the marker
     * is rendered solid (operator entered real coords) or dashed +
     * lower-opacity + "(preview)" labelled (operator picked the type
     * but coords are still on the default; the schematic is anchored at
     * a default downrange offset from the launch site so the type pick
     * has IMMEDIATE visual feedback — Rule #36 honesty contract).
     */
    targetView?: MissionTargetView | null
    /** Page 2.5 only: enable local controls + rings for an authored stationary target. */
    targetAccuracyMode?: boolean
    /** Toggle the trajectory preview polyline. */
    showTrajectory?: boolean
    /** Toggle the PIP overlay (only used in live/GCS mode). */
    showPip?: boolean
    /** Map height — passed through to the viewer. */
    height?: string
    /** Enable click-to-pick: emits `pick` with {lat, lon, alt} on LEFT_CLICK. */
    pickEnabled?: boolean
    /**
     * Enable the "launch-site area scan" (Stage 2.2). Adds a button that arms a
     * mode where the next map click scans a circular area and ranks candidate
     * launch emplacements against documented siting doctrine (slope / local
     * relief / downrange crest clearance) using the authoritative offline SRTM
     * DEM. Selecting a candidate emits `pick` to set the launch site.
     */
    allowSiteScan?: boolean
    /**
     * Firing azimuth (compass deg) used by the launch-site scan to evaluate
     * downrange crest clearance. When absent the crest criterion is skipped.
     */
    launchAzimuthDeg?: number | null
    /** Page 2.6 only: render authored AGL wind samples above the launch site. */
    atmosphericMode?: boolean
    windLayers?: readonly MissionWindLayer[]
    selectedWindLayerIndex?: number
    /** Page 2.7 only: authored geofence geometry and availability disclosure. */
    constraintOverlay?: MissionConstraintMapOverlay | null
  }>(),
  {
    launch: null,
    target: null,
    targetView: null,
    targetAccuracyMode: false,
    showTrajectory: true,
    showPip: false,
    height: '520px',
    pickEnabled: false,
    allowSiteScan: false,
    launchAzimuthDeg: null,
    atmosphericMode: false,
    windLayers: () => [],
    selectedWindLayerIndex: 0,
    constraintOverlay: null,
  },
)

const emit = defineEmits<{
  pick: [{ lat: number; lon: number; alt: number }]
  'select-wind-layer': [index: number]
}>()

const viewerRef = ref<InstanceType<typeof CesiumViewer> | null>(null)
const ready = ref(false)
const showTargetRadius = ref(true)
const showTargetCep = ref(true)

let Cesium: CesiumNS | null = null
let viewer: import('cesium').Viewer | null = null

// Persisted entities — single instance each so we mutate in-place.
let launchEntity: import('cesium').Entity | null = null
// Target marker is a SET of entities (main marker billboard/point + label +
// optional heading-arrow polyline + optional area ellipse/polygon overlay)
// because the view model now spans 3 kinds × multiple sub-shapes. We
// recreate them whenever the targetView identity changes (cheap; the icons
// themselves are canvas-cached in `missionTargetIcons.ts`).
const targetEntities: import('cesium').Entity[] = []
const trajectoryEntities: import('cesium').Entity[] = []
const atmosphericEntities: import('cesium').Entity[] = []
const atmosphericEntityIndices = new Map<import('cesium').Entity, number>()
const constraintEntities: import('cesium').Entity[] = []
let pickHandler: import('cesium').ScreenSpaceEventHandler | null = null

const TRAJECTORY_TRACK_SAMPLES = 48
const COORDINATE_POINT_COUNT = 5
const GROUND_OVERLAY_ALT_M = 0
const WIND_ARROW_METRES_PER_MPS = 100
const MAX_ATMOSPHERIC_MAP_LAYERS = 12
const MIN_TARGET_RING_FIT_RANGE_M = 750
const CONSTRAINT_RING_SAMPLES = 96

// Radius (m) of the circular area assessed by one launch-site scan.
const DEFAULT_SITE_SCAN_RADIUS_M = 1500

// Surfaced when `redraw()` throws — keeps the page alive while showing
// a small inline notice instead of tearing down the whole route.
const drawError = ref<string | null>(null)
const atmosphericDrawError = ref<string | null>(null)

// ── Launch-site area scan — J-MIS.LAUNCH-SITE-SCAN ─────────────────────────
// `armed`    → button toggled, waiting for the operator to click a scan centre.
// `loading`  → the backend suitability scan is in flight.
// `result`   → the ranked candidate emplacements (authoritative SRTM scoring).
const siteScanArmed = ref(false)
const siteScanLoading = ref(false)
const siteScanResult = ref<LaunchSiteScanResponse | null>(null)
const siteScanSelectedIndex = ref<number | null>(null)
const siteScanError = ref<string | null>(null)
const siteScanEntities: import('cesium').Entity[] = []
// Parallel map from a candidate marker entity to its ranked index (for
// click-to-select directly on the globe).
let siteCandidateEntities: import('cesium').Entity[] = []

const mapCursorActive = computed(
  () => props.pickEnabled || siteScanArmed.value,
)

const projectedWindLayers = computed(() => projectWindLayers(props.windLayers))
const displayedAtmosphericLayers = computed(() =>
  selectAtmosphericLayerSubset(
    projectedWindLayers.value,
    props.selectedWindLayerIndex,
    MAX_ATMOSPHERIC_MAP_LAYERS,
  ),
)
const selectedAtmosphericLayer = computed(
  () =>
    projectedWindLayers.value.find(
      (layer) => layer.originalIndex === props.selectedWindLayerIndex,
    ) ?? projectedWindLayers.value[0] ?? null,
)
const hasConstraintGeometry = computed(() => {
  const overlay = props.constraintOverlay
  return Boolean(
    overlay &&
      (overlay.maxRangeM > 0 ||
        (overlay.lateralBoundM > 0 && overlay.corridorLengthM > 0)),
  )
})

function formatWindValue(value: number): string {
  return Number.isInteger(value) ? value.toFixed(0) : String(value)
}

function formatConstraintKm(valueM: number): string {
  if (!(valueM > 0) || !Number.isFinite(valueM)) {
    return t('constraintsBody.meterDisabled')
  }
  const valueKm = valueM / 1000
  return `${valueKm >= 100 ? valueKm.toFixed(0) : valueKm.toFixed(1)} km`
}

function fitConstraintOverlay() {
  const overlay = props.constraintOverlay
  if (!viewer || !Cesium || !props.launch || !overlay || !hasConstraintGeometry.value) {
    return
  }
  const C = Cesium
  const radiusM = Math.max(
    overlay.maxRangeM,
    overlay.corridorLengthM + overlay.lateralBoundM,
    1000,
  )
  const centre = C.Cartesian3.fromDegrees(
    props.launch.lon,
    props.launch.lat,
    props.launch.altHae ?? props.launch.alt ?? 0,
  )
  viewer.camera.flyToBoundingSphere(new C.BoundingSphere(centre, radiusM), {
    offset: new C.HeadingPitchRange(
      C.Math.toRadians(overlay.headingDeg),
      C.Math.toRadians(-70),
      Math.max(3500, radiusM * 2.35),
    ),
    duration: 0.8,
  })
}

function onReady(v: import('cesium').Viewer) {
  viewer = v
  Cesium = viewerRef.value?.getCesium() ?? null
  ready.value = true
  redraw()
  drawAtmosphericColumn()
  if (props.atmosphericMode) fitAtmosphericColumn()
  if (hasConstraintGeometry.value) fitConstraintOverlay()
  if (props.pickEnabled || props.allowSiteScan || props.atmosphericMode) {
    setupPickHandler()
  }
}

// ---------------------------------------------------------------------------
// Click-to-pick (ScreenSpaceEventHandler)
// ---------------------------------------------------------------------------

function setupPickHandler() {
  if (!viewer || !Cesium || pickHandler) return
  if (!props.pickEnabled && !props.allowSiteScan && !props.atmosphericMode) return
  const C = Cesium
  pickHandler = new C.ScreenSpaceEventHandler(viewer.scene.canvas)

  // Ignore drag-end click so camera pan/zoom interaction does not emit a pick.
  let dragDistancePx = 0
  let downPos: import('cesium').Cartesian2 | null = null

  pickHandler.setInputAction(
    (down: { position: import('cesium').Cartesian2 }) => {
      downPos = down.position
      dragDistancePx = 0
    },
    C.ScreenSpaceEventType.LEFT_DOWN,
  )

  pickHandler.setInputAction(
    (move: { endPosition: import('cesium').Cartesian2 }) => {
      if (!downPos) return
      const dx = move.endPosition.x - downPos.x
      const dy = move.endPosition.y - downPos.y
      dragDistancePx = Math.max(dragDistancePx, Math.hypot(dx, dy))
    },
    C.ScreenSpaceEventType.MOUSE_MOVE,
  )

  pickHandler.setInputAction(
    () => {
      downPos = null
      dragDistancePx = 0
    },
    C.ScreenSpaceEventType.LEFT_UP,
  )

  pickHandler.setInputAction(
    (click: { position: import('cesium').Cartesian2 }) => {
      if (!viewer || !Cesium) return
      // Treat as a map pick only when it's a real click, not a drag.
      if (dragDistancePx > 6) return

      // Atmospheric entities are read-only selectors. Resolve them before any
      // ellipsoid/terrain pick so an arrow click cannot move a coordinate.
      if (props.atmosphericMode) {
        const picked = viewer.scene.pick(click.position) as
          | { id?: import('cesium').Entity }
          | undefined
        const windIndex = picked?.id
          ? atmosphericEntityIndices.get(picked.id)
          : undefined
        if (windIndex !== undefined) {
          emit('select-wind-layer', windIndex)
          return
        }
      }

      // Use Cesium's depth-tested pickPosition first for what the user
      // visually clicked, then fallback to ellipsoid.
      let pickedCartesian: import('cesium').Cartesian3 | null = null
      if (viewer.scene.pickPositionSupported) {
        const pp = viewer.scene.pickPosition(click.position)
        pickedCartesian = pp ?? null
      }
      if (!pickedCartesian) {
        pickedCartesian = viewer.camera.pickEllipsoid(
          click.position,
          viewer.scene.globe.ellipsoid,
        ) ?? null
      }

      if (!pickedCartesian) return
      const carto = C.Cartographic.fromCartesian(pickedCartesian)
      if (!carto) return

      const lat = C.Math.toDegrees(carto.latitude)
      const lon = C.Math.toDegrees(carto.longitude)
      const alt = carto.height

      // Armed launch-site scan: this click scans the area for emplacements —
      // it does NOT move the launch site until the operator selects one.
      if (props.allowSiteScan && siteScanArmed.value) {
        void runSiteScan(lat, lon)
        return
      }
      // A ranked-candidate marker was clicked directly on the globe → select
      // that emplacement (mirrors the overlay list selection).
      if (siteScanResult.value && siteCandidateEntities.length > 0) {
        const picked = viewer.scene.pick(click.position) as
          | { id?: import('cesium').Entity }
          | undefined
        const entity = picked?.id
        if (entity) {
          const idx = siteCandidateEntities.indexOf(entity)
          if (idx >= 0) {
            selectSiteCandidate(idx)
            return
          }
        }
      }
      if (!props.pickEnabled) return
      emit('pick', { lat, lon, alt })
    },
    C.ScreenSpaceEventType.LEFT_CLICK,
  )
}

function destroyPickHandler() {
  if (pickHandler) {
    pickHandler.destroy()
    pickHandler = null
  }
}

// ---------------------------------------------------------------------------
// Launch-site area scan (intelligent emplacement selection)
// ---------------------------------------------------------------------------

function armSiteScan() {
  if (!props.allowSiteScan) return
  siteScanArmed.value = !siteScanArmed.value
}

function clearSiteScanEntities() {
  if (viewer) for (const e of siteScanEntities) viewer.entities.remove(e)
  siteScanEntities.length = 0
  siteCandidateEntities = []
}

/** Colour a candidate marker green→lime→amber→slate by score/compliance. */
function _candidateColor(
  C: CesiumNS,
  c: {
    suitability: number | null
    compliant: boolean
    terrain_available: boolean
    excluded: boolean
  },
): import('cesium').Color {
  if (c.excluded) return C.Color.fromCssColorString('#ef4444')
  if (!c.terrain_available) return C.Color.fromCssColorString('#94a3b8')
  if (!c.compliant) return C.Color.fromCssColorString('#f59e0b')
  if ((c.suitability ?? 0) >= 80) return C.Color.fromCssColorString('#34d399')
  return C.Color.fromCssColorString('#a3e635')
}

function drawSiteScanCandidates(
  center: { lat: number; lon: number },
  radiusM: number,
  result: LaunchSiteScanResponse,
) {
  if (!viewer || !Cesium) return
  const C = Cesium
  clearSiteScanEntities()

  // Scan-area circle so the operator sees exactly what was assessed.
  siteScanEntities.push(
    viewer.entities.add({
      position: C.Cartesian3.fromDegrees(center.lon, center.lat),
      ellipse: {
        semiMajorAxis: radiusM,
        semiMinorAxis: radiusM,
        material: C.Color.fromCssColorString('#34d399').withAlpha(0.06),
        outline: true,
        outlineColor: C.Color.fromCssColorString('#34d399').withAlpha(0.5),
        outlineWidth: 1,
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
      },
    }),
  )

  // One clamped marker per ranked candidate; the top pick gets a label.
  result.candidates.forEach((cand, i) => {
    const entity = viewer!.entities.add({
      position: C.Cartesian3.fromDegrees(cand.lon_deg, cand.lat_deg),
      point: {
        pixelSize: i === siteScanSelectedIndex.value ? 15 : i === 0 ? 13 : 10,
        color: _candidateColor(C, cand),
        outlineColor:
          i === siteScanSelectedIndex.value
            ? C.Color.WHITE
            : C.Color.fromCssColorString('#0F1F18'),
        outlineWidth: i === siteScanSelectedIndex.value ? 3 : 2,
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
      },
      label:
        i === 0 || i === siteScanSelectedIndex.value
          ? {
              text:
                cand.suitability === null
                  ? `#${i + 1} · ${t('launchSiteScan.excluded')}`
                  : `#${i + 1} · ${Math.round(cand.suitability)}%`,
              font: '11px sans-serif',
              pixelOffset: new C.Cartesian2(0, -16),
              fillColor: C.Color.fromCssColorString('#E7EAEC'),
              showBackground: true,
              backgroundColor: C.Color.fromCssColorString('rgba(15,31,24,0.85)'),
              heightReference: C.HeightReference.CLAMP_TO_GROUND,
              disableDepthTestDistance: Number.POSITIVE_INFINITY,
            }
          : undefined,
    })
    siteScanEntities.push(entity)
    siteCandidateEntities.push(entity)
  })
  viewer.scene.requestRender?.()
}

async function runSiteScan(lat: number, lon: number) {
  if (!props.allowSiteScan) return
  siteScanArmed.value = false
  siteScanLoading.value = true
  siteScanError.value = null
  siteScanSelectedIndex.value = null

  const radiusM = DEFAULT_SITE_SCAN_RADIUS_M
  const azimuth = Number.isFinite(props.launchAzimuthDeg ?? NaN)
    ? (props.launchAzimuthDeg as number)
    : undefined
  try {
    const result = await scanLaunchSites({
      center_lat_deg: lat,
      center_lon_deg: lon,
      radius_m: radiusM,
      azimuth_deg: azimuth ?? null,
    })
    siteScanResult.value = result
    drawSiteScanCandidates({ lat, lon }, radiusM, result)
  } catch (err: unknown) {
    siteScanResult.value = null
    clearSiteScanEntities()
    const candidate = err as {
      message?: string
      response?: { data?: { detail?: string | { message?: string; remediation?: string } } }
    }
    const detail = candidate.response?.data?.detail
    if (typeof detail === 'string') siteScanError.value = detail
    else if (detail?.message) {
      siteScanError.value = detail.remediation
        ? `${detail.message} — ${detail.remediation}`
        : detail.message
    } else siteScanError.value = candidate.message ?? String(err)
  } finally {
    siteScanLoading.value = false
  }
}

function selectSiteCandidate(index: number) {
  const result = siteScanResult.value
  if (!result) return
  const cand = result.candidates[index]
  if (
    !cand ||
    !cand.compliant ||
    cand.excluded ||
    !cand.terrain_available ||
    cand.elevation_m === null
  )
    return
  siteScanSelectedIndex.value = index
  // Redraw markers to emphasise the selected one.
  // (Cheap — same clamped points, only styling differs.)
  const first = siteScanEntities[0]
  const centerCarto =
    first && Cesium
      ? Cesium.Cartographic.fromCartesian(
          (first.position as import('cesium').ConstantPositionProperty).getValue(
            Cesium.JulianDate.now(),
          ) as import('cesium').Cartesian3,
        )
      : null
  if (centerCarto && Cesium) {
    drawSiteScanCandidates(
      {
        lat: Cesium.Math.toDegrees(centerCarto.latitude),
        lon: Cesium.Math.toDegrees(centerCarto.longitude),
      },
      DEFAULT_SITE_SCAN_RADIUS_M,
      result,
    )
  }
  // Commit the emplacement as the launch site (Rule #41 — explicit operator
  // action, not an implicit side-effect of the scan itself).
  emit('pick', { lat: cand.lat_deg, lon: cand.lon_deg, alt: cand.elevation_m })
}

function closeSiteScan() {
  siteScanArmed.value = false
  siteScanLoading.value = false
  siteScanResult.value = null
  siteScanSelectedIndex.value = null
  siteScanError.value = null
  clearSiteScanEntities()
  viewer?.scene.requestRender?.()
}

// ---------------------------------------------------------------------------
// Page 2.6 authored wind sampling column
// ---------------------------------------------------------------------------

function clearAtmosphericEntities() {
  if (viewer) {
    for (const entity of atmosphericEntities) viewer.entities.remove(entity)
  }
  atmosphericEntities.length = 0
  atmosphericEntityIndices.clear()
}

function addAtmosphericEntity(
  options: import('cesium').Entity.ConstructorOptions,
  layerIndex?: number,
): import('cesium').Entity | null {
  if (!viewer) return null
  const entity = viewer.entities.add(options)
  atmosphericEntities.push(entity)
  if (layerIndex !== undefined) atmosphericEntityIndices.set(entity, layerIndex)
  return entity
}

function drawAtmosphericColumn() {
  try {
    drawAtmosphericColumnUnsafe()
    atmosphericDrawError.value = null
  } catch (err: unknown) {
    const message = (err as Error)?.message ?? String(err)
    atmosphericDrawError.value = message
    console.warn('[MissionMap] atmospheric redraw failed:', err)
  } finally {
    viewer?.scene.requestRender?.()
  }
}

function drawAtmosphericColumnUnsafe() {
  clearAtmosphericEntities()
  if (!viewer || !Cesium || !props.atmosphericMode || !props.launch) return

  const C = Cesium
  const layers = displayedAtmosphericLayers.value
  if (layers.length === 0) return

  const baseHeightM = props.launch.altHae ?? props.launch.alt ?? 0
  const maxAltitudeM = Math.max(0, ...layers.map((layer) => layer.altitude_m))
  const discRadiusM = Math.min(5000, Math.max(500, maxAltitudeM * 0.06))

  addAtmosphericEntity({
    name: 'Authored wind sounding mast',
    polyline: {
      positions: C.Cartesian3.fromDegreesArrayHeights([
        props.launch.lon,
        props.launch.lat,
        baseHeightM,
        props.launch.lon,
        props.launch.lat,
        baseHeightM + maxAltitudeM,
      ]),
      width: 1.5,
      material: C.Color.fromCssColorString('#4DD0E1').withAlpha(0.38),
      arcType: C.ArcType.NONE,
    },
  })

  for (const layer of layers) {
    const selected = layer.originalIndex === props.selectedWindLayerIndex
    const worldHeightM = baseHeightM + layer.altitude_m
    const stratification = layer.altitude_m / Math.max(1, maxAltitudeM)
    const layerColor = C.Color.fromCssColorString(
      selected ? '#A5F3FC' : stratification > 0.55 ? '#67B8F7' : '#4DD0E1',
    )

    addAtmosphericEntity(
      {
        name: `Wind sample ${layer.originalIndex + 1} · ${formatWindValue(layer.altitude_m)} m AGL`,
        position: C.Cartesian3.fromDegrees(
          props.launch.lon,
          props.launch.lat,
          worldHeightM,
        ),
        ellipse: {
          semiMajorAxis: discRadiusM,
          semiMinorAxis: discRadiusM,
          height: worldHeightM,
          material: layerColor.withAlpha(selected ? 0.17 : 0.075),
          outline: true,
          outlineColor: layerColor.withAlpha(selected ? 1 : 0.62),
          outlineWidth: selected ? 4 : 2,
        },
      },
      layer.originalIndex,
    )

    addAtmosphericEntity(
      {
        name: `Wind sample ${layer.originalIndex + 1} selector`,
        position: C.Cartesian3.fromDegrees(
          props.launch.lon,
          props.launch.lat,
          worldHeightM,
        ),
        point: {
          pixelSize: selected ? 13 : 7,
          color: layerColor,
          outlineColor: C.Color.fromCssColorString('#071216'),
          outlineWidth: selected ? 3 : 1,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: selected
          ? {
              text: `L${layer.originalIndex + 1} · ${formatWindValue(layer.altitude_m)} m AGL`,
              font: '11px monospace',
              pixelOffset: new C.Cartesian2(0, -18),
              fillColor: C.Color.WHITE,
              showBackground: true,
              backgroundColor: C.Color.fromCssColorString(
                'rgba(7,18,22,0.88)',
              ),
              disableDepthTestDistance: Number.POSITIVE_INFINITY,
            }
          : undefined,
      },
      layer.originalIndex,
    )
    if (layer.speed_mps <= 0) continue
    const arrowLengthM = layer.speed_mps * WIND_ARROW_METRES_PER_MPS
    const halfLengthM = arrowLengthM / 2
    const towardRad = layer.toward_deg * D2R
    const start = destinationLla(
      props.launch.lat * D2R,
      props.launch.lon * D2R,
      towardRad + Math.PI,
      halfLengthM,
    )
    const end = destinationLla(
      props.launch.lat * D2R,
      props.launch.lon * D2R,
      towardRad,
      halfLengthM,
    )
    addAtmosphericEntity(
      {
        name: `Wind ${formatWindValue(layer.from_deg)}° ${layer.from_cardinal} FROM toward ${formatWindValue(layer.toward_deg)}° ${layer.toward_cardinal}`,
        polyline: {
          positions: C.Cartesian3.fromDegreesArrayHeights([
            start.lon * R2D,
            start.lat * R2D,
            worldHeightM,
            end.lon * R2D,
            end.lat * R2D,
            worldHeightM,
          ]),
          width: selected ? 7 : 5,
          material: new C.PolylineArrowMaterialProperty(layerColor),
          arcType: C.ArcType.NONE,
        },
      },
      layer.originalIndex,
    )
  }
}

function fitAtmosphericColumn() {
  try {
    fitAtmosphericColumnUnsafe()
  } catch (err: unknown) {
    const message = (err as Error)?.message ?? String(err)
    atmosphericDrawError.value = message
    console.warn('[MissionMap] atmospheric camera fit failed:', err)
  }
}

function fitAtmosphericColumnUnsafe() {
  if (!viewer || !Cesium || !props.atmosphericMode || !props.launch) return
  const maxAltitudeM = Math.max(
    1000,
    ...projectedWindLayers.value.map((layer) => layer.altitude_m),
  )
  const baseHeightM = props.launch.altHae ?? props.launch.alt ?? 0
  const center = Cesium.Cartesian3.fromDegrees(
    props.launch.lon,
    props.launch.lat,
    baseHeightM + maxAltitudeM / 2,
  )
  viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(center, 1), {
    offset: new Cesium.HeadingPitchRange(
      Cesium.Math.toRadians(-35),
      Cesium.Math.toRadians(-30),
      Math.max(9000, maxAltitudeM * 2.25 + 7000),
    ),
    duration: 0.9,
  })
}

// ---------------------------------------------------------------------------
// Rendering helpers
// ---------------------------------------------------------------------------

function redraw() {
  if (!viewer || !Cesium) return
  // ── Defense-in-depth (J-R7.8.1 BUG-01 fix) ───────────────────────────
  // Cesium entity ops can throw on transient internal state (texture
  // decode fail, Cartesian3 of NaN coords, viewer mid-destroy, etc).
  // The map is decorative — a partial draw is fine, but a thrown
  // exception bubbles into Vue's render pipeline and tears down the
  // whole page (the user reported "An error occurred while rendering").
  // We surface the error in console + drawError ref but keep the page
  // alive.
  try {
    drawLaunch()
    if (props.atmosphericMode) {
      // Page 2.6 is a sounding instrument. Preserve terrain + launch identity,
      // but remove target, footprint, and P0–P4 trajectory annotations so the
      // authored wind rings/arrows own the visual hierarchy.
      _clearTargetEntities()
      clearTrajectory()
    } else {
      drawTargetView()
      if (props.showTrajectory) drawTrajectoryPreview()
      else clearTrajectory()
    }
    drawConstraintOverlay()
    drawError.value = null
  } catch (err: unknown) {
    const msg = (err as Error)?.message ?? String(err)
    drawError.value = msg
    console.warn('[MissionMap] redraw failed:', err)
  } finally {
    viewer?.scene.requestRender?.()
  }
}

// ---------------------------------------------------------------------------
// Page 2.7 authored constraint geometry
// ---------------------------------------------------------------------------

function clearConstraintEntities() {
  if (viewer) {
    for (const entity of constraintEntities) viewer.entities.remove(entity)
  }
  constraintEntities.length = 0
}

function addConstraintEntity(
  options: import('cesium').Entity.ConstructorOptions,
): import('cesium').Entity | null {
  if (!viewer) return null
  const entity = viewer.entities.add(options)
  constraintEntities.push(entity)
  return entity
}

function drawConstraintOverlay() {
  clearConstraintEntities()
  const overlay = props.constraintOverlay
  if (!viewer || !Cesium || !props.launch || !overlay) return
  const C = Cesium

  if (overlay.maxRangeM > 0) {
    const rangeDegrees = sampleTargetRingDegrees(
      { latDeg: props.launch.lat, lonDeg: props.launch.lon },
      overlay.maxRangeM,
      CONSTRAINT_RING_SAMPLES,
    )
    if (rangeDegrees.length >= 16) {
      addConstraintEntity({
        name: 'Configured geofence max range',
        polyline: {
          positions: C.Cartesian3.fromDegreesArray(rangeDegrees),
          width: 2.5,
          material: new C.PolylineDashMaterialProperty({
            color: C.Color.fromCssColorString('#4DD0E1').withAlpha(0.9),
            dashLength: 18,
          }),
          clampToGround: true,
        },
      })
    }
  }

  if (overlay.lateralBoundM > 0 && overlay.corridorLengthM > 0) {
    const headingRad = overlay.headingDeg * D2R
    const startLatRad = props.launch.lat * D2R
    const startLonRad = props.launch.lon * D2R
    const end = destinationLla(
      startLatRad,
      startLonRad,
      headingRad,
      overlay.corridorLengthM,
    )
    const leftBearing = headingRad - Math.PI / 2
    const rightBearing = headingRad + Math.PI / 2
    const startLeft = destinationLla(
      startLatRad,
      startLonRad,
      leftBearing,
      overlay.lateralBoundM,
    )
    const startRight = destinationLla(
      startLatRad,
      startLonRad,
      rightBearing,
      overlay.lateralBoundM,
    )
    const endLeft = destinationLla(
      end.lat,
      end.lon,
      leftBearing,
      overlay.lateralBoundM,
    )
    const endRight = destinationLla(
      end.lat,
      end.lon,
      rightBearing,
      overlay.lateralBoundM,
    )
    const corridorPositions = C.Cartesian3.fromDegreesArray([
      startLeft.lon * R2D,
      startLeft.lat * R2D,
      endLeft.lon * R2D,
      endLeft.lat * R2D,
      endRight.lon * R2D,
      endRight.lat * R2D,
      startRight.lon * R2D,
      startRight.lat * R2D,
    ])

    addConstraintEntity({
      name: 'Configured geofence lateral corridor',
      polygon: {
        hierarchy: new C.PolygonHierarchy(corridorPositions),
        material: C.Color.fromCssColorString('#4DD0E1').withAlpha(0.10),
        outline: false,
        height: GROUND_OVERLAY_ALT_M,
      },
      polyline: {
        positions: [...corridorPositions, corridorPositions[0]],
        width: 2,
        material: C.Color.fromCssColorString('#4DD0E1').withAlpha(0.75),
        clampToGround: true,
      },
    })
  }
}

function drawLaunch() {
  if (!viewer || !Cesium || !props.launch) return
  const C = Cesium
  const resolvedAltitudeM =
    props.launch.altHae ?? props.launch.alt ?? GROUND_OVERLAY_ALT_M
  const hasResolvedAltitude =
    Number.isFinite(props.launch.altHae) || Number.isFinite(props.launch.alt)
  const heightReference = hasResolvedAltitude
    ? C.HeightReference.NONE
    : C.HeightReference.CLAMP_TO_GROUND
  const pos = C.Cartesian3.fromDegrees(
    props.launch.lon,
    props.launch.lat,
    resolvedAltitudeM,
  )
  if (launchEntity) {
    viewer.entities.remove(launchEntity)
    launchEntity = null
  }
  launchEntity = viewer.entities.add({
    name: 'Launch site',
    position: pos,
    point: {
      pixelSize: 10,
      color: C.Color.fromCssColorString('#5DD39E'),
      outlineColor: C.Color.fromCssColorString('#0F1F18'),
      outlineWidth: 2,
      heightReference,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: {
      text: 'Launch',
      font: '11px sans-serif',
      pixelOffset: new C.Cartesian2(0, -16),
      fillColor: C.Color.fromCssColorString('#E7EAEC'),
      style: C.LabelStyle.FILL,
      showBackground: true,
      backgroundColor: C.Color.fromCssColorString('rgba(15,31,24,0.85)'),
      heightReference,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
  })
}

/**
 * Resolve the effective target view: prefer the kind-aware `targetView`
 * prop; fall back to the legacy simple `target` prop as a stationary
 * authored marker for backward compatibility with old callers.
 */
function _effectiveTargetView(): MissionTargetView | null {
  if (props.targetView) return props.targetView
  if (props.target) {
    return {
      kind: 'stationary',
      lat_deg: props.target.lat,
      lon_deg: props.target.lon,
      alt_m: props.target.alt ?? 0,
      heightMode: 'absolute',
      variant: 'authored',
    }
  }
  return null
}

const targetAccuracyView = computed(() => {
  if (!props.targetAccuracyMode) return null
  const view = _effectiveTargetView()
  return view?.variant === 'authored' && view.kind === 'stationary'
    ? view
    : null
})

const targetAccuracyRingView = computed(() =>
  targetAccuracyFromMissionView(targetAccuracyView.value),
)

const targetRadiusMetres = computed(() =>
  targetAccuracyRingView.value?.physicalRadiusM ?? null,
)
const targetCepMetres = computed(() =>
  targetAccuracyRingView.value?.requiredAccuracyRadiusM ?? null,
)

function formatTargetRingMetres(value: number | null): string {
  if (value === null) return t('missionMap.targetRingsUnavailable')
  return `${Number.isInteger(value) ? value.toFixed(0) : String(value)} m`
}

function toggleTargetRadius(): void {
  if (targetRadiusMetres.value === null) return
  showTargetRadius.value = !showTargetRadius.value
}

function toggleTargetCep(): void {
  if (targetCepMetres.value === null) return
  showTargetCep.value = !showTargetCep.value
}

function _sampleTargetRingPositions(
  view: MissionTargetView,
  radiusM: number,
  altitudeM: number,
  clampToGround: boolean,
): import('cesium').Cartesian3[] {
  if (!Cesium) return []
  const degrees = sampleTargetRingDegrees(
    { latDeg: view.lat_deg, lonDeg: view.lon_deg },
    radiusM,
  )
  return clampToGround
    ? Cesium.Cartesian3.fromDegreesArray(degrees)
    : Cesium.Cartesian3.fromDegreesArrayHeights(
        withTargetRingHeights(degrees, altitudeM),
      )
}

function drawTargetAccuracyRings(
  view: MissionTargetView,
  markerPosition: import('cesium').Cartesian3,
  markerAltitudeM: number,
  clampToGround: boolean,
  heightReference: import('cesium').HeightReference,
): void {
  if (!viewer || !Cesium || !props.targetAccuracyMode) return
  if (view.variant !== 'authored' || view.kind !== 'stationary') return
  const C = Cesium
  const radiusM = positiveFiniteMetres(view.targetRadiusM)
  const cepM = positiveFiniteMetres(view.cepM)

  if (radiusM !== null && showTargetRadius.value) {
    targetEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.physical.fillEntityName,
        position: markerPosition,
        ellipse: {
          semiMajorAxis: radiusM,
          semiMinorAxis: radiusM,
          material: C.Color.fromCssColorString(
            TARGET_ACCURACY_RING_STYLE.physical.fillColor,
          ),
          outline: false,
          height: clampToGround ? GROUND_OVERLAY_ALT_M : markerAltitudeM,
          heightReference,
        },
        properties: {
          overlayKind: 'target-radius-fill',
          radius_m: radiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.physical.semantics,
        },
      }),
    )
    targetEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.physical.entityName,
        polyline: {
          positions: _sampleTargetRingPositions(
            view,
            radiusM,
            markerAltitudeM,
            clampToGround,
          ),
          width: 3,
          material: C.Color.fromCssColorString(
            TARGET_ACCURACY_RING_STYLE.physical.color,
          ),
          clampToGround,
        },
        properties: {
          overlayKind: 'target-radius',
          radius_m: radiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.physical.semantics,
        },
      }),
    )
  }

  if (cepM !== null && showTargetCep.value) {
    targetEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.accuracy.entityName,
        polyline: {
          positions: _sampleTargetRingPositions(
            view,
            cepM,
            markerAltitudeM,
            clampToGround,
          ),
          width: 3,
          material: new C.PolylineDashMaterialProperty({
            color: C.Color.fromCssColorString(
              TARGET_ACCURACY_RING_STYLE.accuracy.color,
            ),
            dashLength: TARGET_ACCURACY_RING_STYLE.accuracy.dashLength,
          }),
          clampToGround,
        },
        properties: {
          overlayKind: 'cep-required-accuracy',
          cep_m: cepM,
          semantics: TARGET_ACCURACY_RING_STYLE.accuracy.semantics,
        },
      }),
    )
  }
}

function fitTargetAccuracyRings(): void {
  const view = targetAccuracyView.value
  if (!viewer || !Cesium || view === null) return
  const targetHeightMode = view.heightMode ?? 'absolute'
  const hasAuthoritativeHae =
    targetHeightMode === 'ground' && Number.isFinite(view.worldAltitudeHaeM)
  const clampToGround =
    targetHeightMode === 'ground' && !hasAuthoritativeHae
  const altitudeM = hasAuthoritativeHae
    ? (view.worldAltitudeHaeM as number)
    : clampToGround
      ? GROUND_OVERLAY_ALT_M
      : view.alt_m
  const visibleRadiusM = Math.max(
    showTargetRadius.value ? (targetRadiusMetres.value ?? 0) : 0,
    showTargetCep.value ? (targetCepMetres.value ?? 0) : 0,
  )
  const center = Cesium.Cartesian3.fromDegrees(
    view.lon_deg,
    view.lat_deg,
    altitudeM,
  )
  viewer.camera.flyToBoundingSphere(
    new Cesium.BoundingSphere(center, Math.max(1, visibleRadiusM)),
    {
      offset: new Cesium.HeadingPitchRange(
        0,
        Cesium.Math.toRadians(-48),
        Math.max(MIN_TARGET_RING_FIT_RANGE_M, visibleRadiusM * 3.2),
      ),
      duration: 0.9,
    },
  )
}

/** Compose the marker label "Target (aircraft) (preview)". */
function _targetLabelText(v: MissionTargetView): string {
  const parts: string[] = ['Target']
  if (v.subKind !== undefined) parts.push(`(${v.subKind})`)
  if (v.variant === 'schematic') parts.push('(preview)')
  else if (v.heightMode === 'ground') parts.push('(terrain-locked)')
  else parts.push('(absolute MSL)')
  return parts.join(' ')
}

/** Wipe every persisted target sub-entity. */
function _clearTargetEntities(): void {
  if (!viewer) {
    targetEntities.length = 0
    return
  }
  for (const e of targetEntities) viewer.entities.remove(e)
  targetEntities.length = 0
}

/**
 * Kind-aware target renderer (J-MIS.TARGET-PREVIEW.1). Branches on
 * `view.kind` to pick the icon family + on `view.subKind` to refine
 * within the family; `view.variant === 'schematic'` shifts every
 * sub-entity to dashed / lower-opacity styling + a "(preview)" label
 * suffix so the operator cannot confuse a preview with an authored aim
 * point (Rule #36 honesty contract).
 *
 * We recreate the entity set on every redraw (cheap — the canvases
 * themselves are cached in `missionTargetIcons.ts`; Cesium uploads them
 * to a GPU texture exactly once per session).
 */
function drawTargetView() {
  if (!viewer || !Cesium) return
  _clearTargetEntities()

  const view = _effectiveTargetView()
  if (view === null) return

  const C = Cesium
  const labelText = _targetLabelText(view)
  const isSchematic = view.variant === 'schematic'
  const targetHeightMode = view.heightMode ?? 'absolute'
  const hasAuthoritativeHae =
    targetHeightMode === 'ground' && Number.isFinite(view.worldAltitudeHaeM)
  const clampMarkerToGround =
    targetHeightMode === 'schematic' ||
    (targetHeightMode === 'ground' && !hasAuthoritativeHae)
  const markerHeightReference = clampMarkerToGround
    ? C.HeightReference.CLAMP_TO_GROUND
    : C.HeightReference.NONE
  const markerAltitudeM = hasAuthoritativeHae
    ? (view.worldAltitudeHaeM as number)
    : clampMarkerToGround
      ? GROUND_OVERLAY_ALT_M
      : view.alt_m

  // Shared label spec (the marker primitive itself varies by kind).
  const labelSpec: import('cesium').Entity.ConstructorOptions['label'] = {
    text: labelText,
    font: '11px sans-serif',
    pixelOffset: new C.Cartesian2(0, -18),
    fillColor: C.Color.fromCssColorString('#E7EAEC'),
    style: C.LabelStyle.FILL,
    showBackground: true,
    backgroundColor: C.Color.fromCssColorString(
      isSchematic ? 'rgba(31,15,15,0.6)' : 'rgba(31,15,15,0.85)',
    ),
    heightReference: markerHeightReference,
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
  }

  const pos = C.Cartesian3.fromDegrees(
    view.lon_deg,
    view.lat_deg,
    markerAltitudeM,
  )

  // ─── 1. Main marker primitive — kind dispatch ─────────────────────────
  if (view.kind === 'stationary') {
    // Solid red point + label. Schematic dims the alpha so the preview
    // doesn't compete with an adjacent authored launch marker.
    const fill = isSchematic
      ? C.Color.fromCssColorString('rgba(230,128,128,0.6)')
      : C.Color.fromCssColorString('#E68080')
    targetEntities.push(
      viewer.entities.add({
        name: labelText,
        position: pos,
        point: {
          pixelSize: 10,
          color: fill,
          outlineColor: C.Color.fromCssColorString('#1F0F0F'),
          outlineWidth: 2,
          heightReference: markerHeightReference,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: labelSpec,
      }),
    )
    drawTargetAccuracyRings(
      view,
      pos,
      markerAltitudeM,
      clampMarkerToGround,
      markerHeightReference,
    )
  } else if (view.kind === 'moving') {
    // Canvas-billboard chevron rotated to the heading. Each vehicle
    // sub-kind has a distinct silhouette (aircraft / missile / ship /
    // ground) so picking "moving" → "ship" on Page 2.5 swaps the icon
    // immediately — the founding visual differentiation request.
    const subKind = view.subKind as
      | 'aircraft'
      | 'missile'
      | 'ship'
      | 'ground'
      | undefined
    const iconKind = subKind ? movingIconKindFor(subKind) : 'moving-aircraft'
    const icon = getMissionTargetIcon(iconKind, view.variant)

    // Cesium's `billboard.rotation` is counter-clockwise radians starting
    // at the screen-up axis. A NED heading of 0° is north → 0 rad; +90°
    // is east → -π/2 rad (clockwise in screen space = negative rotation
    // in Cesium's convention).
    const heading_rad =
      view.heading_deg !== undefined ? -view.heading_deg * D2R : 0

    if (icon !== null) {
      targetEntities.push(
        viewer.entities.add({
          name: labelText,
          position: pos,
          billboard: {
            image: icon,
            rotation: heading_rad,
            width: 28,
            height: 28,
            heightReference: markerHeightReference,
            verticalOrigin: C.VerticalOrigin.CENTER,
            horizontalOrigin: C.HorizontalOrigin.CENTER,
            disableDepthTestDistance: Number.POSITIVE_INFINITY,
          },
          label: labelSpec,
        }),
      )
    } else {
      // No DOM canvas (e.g. JSDOM in tests) — fall back to a coloured
      // point so the marker still appears.
      targetEntities.push(
        viewer.entities.add({
          name: labelText,
          position: pos,
          point: {
            pixelSize: 12,
            color: C.Color.fromCssColorString(
              isSchematic ? 'rgba(230,128,128,0.6)' : '#E68080',
            ),
            outlineColor: C.Color.fromCssColorString('#1F0F0F'),
            outlineWidth: 2,
            heightReference: markerHeightReference,
            disableDepthTestDistance: Number.POSITIVE_INFINITY,
          },
          label: labelSpec,
        }),
      )
    }

    // Heading-arrow polyline — 8 km long in the target heading direction,
    // so the operator sees which way a moving target is travelling. Only
    // rendered when the heading is meaningful (skipped on stationary).
    if (view.heading_deg !== undefined) {
      const ARROW_LENGTH_M = 8_000
      const tip = destinationLla(
        view.lat_deg * D2R,
        view.lon_deg * D2R,
        view.heading_deg * D2R,
        ARROW_LENGTH_M,
      )
      const tipPos = C.Cartesian3.fromDegrees(
        tip.lon * R2D,
        tip.lat * R2D,
        markerAltitudeM,
      )
      const arrowColor = isSchematic
        ? C.Color.fromCssColorString('rgba(230,128,128,0.55)')
        : C.Color.fromCssColorString('#E68080')
      const arrowMaterial = isSchematic
        ? new C.PolylineDashMaterialProperty({
            color: arrowColor,
            dashLength: 12,
          })
        : new C.PolylineArrowMaterialProperty(arrowColor)
      targetEntities.push(
        viewer.entities.add({
          name: `${labelText} heading`,
          polyline: {
            positions: [pos, tipPos],
            width: isSchematic ? 2 : 3,
            material: arrowMaterial,
            clampToGround: clampMarkerToGround,
          },
        }),
      )
    }
  } else if (view.kind === 'area') {
    // Circle → translucent red ellipse (Cesium expects ellipse axes in
    // metres; equal semi-major / semi-minor gives a perfect circle).
    // Polygon/rectangle → outline + translucent fill from the vertex list.
    const fillColor = isSchematic
      ? C.Color.fromCssColorString('rgba(230,128,128,0.18)')
      : C.Color.fromCssColorString('rgba(230,128,128,0.32)')
    const outlineColor = C.Color.fromCssColorString(
      isSchematic ? 'rgba(230,128,128,0.6)' : '#E68080',
    )

    const shape: 'circle' | 'polygon' | 'rectangle' =
      (view.subKind as 'circle' | 'polygon' | 'rectangle' | undefined) ??
      'circle'

    if (shape === 'circle') {
      const radius_m = Math.max(
        100,
        view.radius_m ?? 1_000, // small sane fallback so the ellipse is visible
      )
      targetEntities.push(
        viewer.entities.add({
          name: labelText,
          position: pos,
          ellipse: {
            semiMajorAxis: radius_m,
            semiMinorAxis: radius_m,
            material: fillColor,
            outline: true,
            outlineColor,
            outlineWidth: 2,
            height: markerAltitudeM,
            heightReference: markerHeightReference,
          },
          label: labelSpec,
        }),
      )
    } else if (view.polygon_deg && view.polygon_deg.length >= 6) {
      // Cesium.Cartesian3.fromDegreesArray expects flat [lon, lat, …];
      // our view model carries flat [lat, lon, …] (the on-the-wire shape
      // for AreaTargetSpec.geometry) — swap pairs on the way in.
      const lonLat: number[] = []
      const lonLatHeight: number[] = []
      for (let i = 0; i + 1 < view.polygon_deg.length; i += 2) {
        lonLat.push(view.polygon_deg[i + 1], view.polygon_deg[i])
        lonLatHeight.push(
          view.polygon_deg[i + 1],
          view.polygon_deg[i],
          markerAltitudeM,
        )
      }
      targetEntities.push(
        viewer.entities.add({
          name: labelText,
          polygon: {
            hierarchy: new C.PolygonHierarchy(
              clampMarkerToGround
                ? C.Cartesian3.fromDegreesArray(lonLat)
                : C.Cartesian3.fromDegreesArrayHeights(lonLatHeight),
            ),
            material: fillColor,
            outline: true,
            outlineColor,
            height: clampMarkerToGround ? 0 : markerAltitudeM,
            heightReference: markerHeightReference,
            perPositionHeight: !clampMarkerToGround,
          },
          label: labelSpec,
          position: pos, // anchor the label at the first vertex
        }),
      )
    } else {
      // No usable polygon yet (schematic with no vertices) — show the
      // ring billboard at the anchor so the operator still sees "area
      // here" feedback for their type pick.
      const ringIcon = getMissionTargetIcon('area-ring', view.variant)
      if (ringIcon !== null) {
        targetEntities.push(
          viewer.entities.add({
            name: labelText,
            position: pos,
            billboard: {
              image: ringIcon,
              width: 28,
              height: 28,
              heightReference: markerHeightReference,
              verticalOrigin: C.VerticalOrigin.CENTER,
              horizontalOrigin: C.HorizontalOrigin.CENTER,
              disableDepthTestDistance: Number.POSITIVE_INFINITY,
            },
            label: labelSpec,
          }),
        )
      } else {
        targetEntities.push(
          viewer.entities.add({
            name: labelText,
            position: pos,
            point: {
              pixelSize: 10,
              color: fillColor,
              outlineColor,
              outlineWidth: 2,
              heightReference: markerHeightReference,
              disableDepthTestDistance: Number.POSITIVE_INFINITY,
            },
            label: labelSpec,
          }),
        )
      }
    }
  }
}

function drawTrajectoryPreview() {
  clearTrajectory()
  if (!viewer || !Cesium || !props.launch) return
  // Trajectory needs a target endpoint. Pull it from whichever target
  // source is active (kind-aware view wins; legacy `target` prop is the
  // fallback). Schematic targets ARE rendered with a trajectory preview
  // too — the operator gets the same "where would the missile go" cue.
  const view = _effectiveTargetView()
  if (view === null) return
  const targetLat = view.lat_deg
  const targetLon = view.lon_deg
  const targetAlt = view.alt_m
  drawTrajectoryCoordinateTrack(targetLat, targetLon, targetAlt)

}

function drawTrajectoryCoordinateTrack(
  targetLat: number,
  targetLon: number,
  targetAltM: number,
) {
  if (!viewer || !Cesium || !props.launch) return
  const C = Cesium
  const launchAltM = props.launch.alt ?? 0
  const trackArr = sampleGreatCircleTrack(
    props.launch.lat * D2R,
    props.launch.lon * D2R,
    targetLat * D2R,
    targetLon * D2R,
    TRAJECTORY_TRACK_SAMPLES,
    GROUND_OVERLAY_ALT_M,
    GROUND_OVERLAY_ALT_M,
  )
  if (trackArr.length >= 6) {
    const e = viewer.entities.add({
      name: 'Launch-target coordinate track',
      polyline: {
        positions: C.Cartesian3.fromDegreesArrayHeights(trackArr),
        width: 3,
        material: new C.PolylineDashMaterialProperty({
          color: C.Color.fromCssColorString('rgba(231,234,236,0.82)'),
          dashLength: 14,
        }),
        clampToGround: true,
      },
    })
    trajectoryEntities.push(e)
  }

  const totalM = greatCircleRangeM(
    props.launch.lat * D2R,
    props.launch.lon * D2R,
    targetLat * D2R,
    targetLon * D2R,
  )
  const bearingRad = initialBearingRad(
    props.launch.lat * D2R,
    props.launch.lon * D2R,
    targetLat * D2R,
    targetLon * D2R,
  )
  const coordinatePointDenominator = Math.max(1, COORDINATE_POINT_COUNT - 1)
  for (let i = 0; i < COORDINATE_POINT_COUNT; i++) {
    const t = i / coordinatePointDenominator
    const p = destinationLla(
      props.launch.lat * D2R,
      props.launch.lon * D2R,
      bearingRad,
      totalM * t,
    )
    const latDeg = p.lat * R2D
    const lonDeg = p.lon * R2D
    const altM = launchAltM + (targetAltM - launchAltM) * t
    const label = `P${i}`
    const entity = viewer.entities.add({
      name: `Path coordinate ${label} (${latDeg.toFixed(5)}, ${lonDeg.toFixed(5)}, ${altM.toFixed(0)} m)`,
      position: C.Cartesian3.fromDegrees(
        lonDeg,
        latDeg,
        GROUND_OVERLAY_ALT_M,
      ),
      point: {
        pixelSize: i === 0 || i === COORDINATE_POINT_COUNT - 1 ? 7 : 5,
        color: C.Color.fromCssColorString('#4FB8D6'),
        outlineColor: C.Color.fromCssColorString('#071216'),
        outlineWidth: 2,
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
      },
      label: {
        text: label,
        font: '10px monospace',
        pixelOffset: new C.Cartesian2(0, 14),
        fillColor: C.Color.fromCssColorString('#E7EAEC'),
        style: C.LabelStyle.FILL,
        showBackground: true,
        backgroundColor: C.Color.fromCssColorString('rgba(7,18,22,0.78)'),
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
      },
    })
    trajectoryEntities.push(entity)
  }
}

function clearTrajectory() {
  if (!viewer) return
  for (const e of trajectoryEntities) viewer.entities.remove(e)
  trajectoryEntities.length = 0
}

// ---------------------------------------------------------------------------
// Reactivity wires
// ---------------------------------------------------------------------------

watch(
  () => [
    props.launch,
    props.target,
    props.targetView,
    props.targetAccuracyMode,
    props.constraintOverlay,
  ],
  () => redraw(),
  { deep: true },
)

// Auto-frame only when constraint geometry first becomes visible (route entry
// or the first non-zero bound) or the launch anchor changes. Numeric edits
// redraw immediately but never wrest camera control from the operator; the
// legend's explicit Fit action handles later envelope-size changes.
watch(
  () => [
    hasConstraintGeometry.value,
    props.launch?.lat ?? null,
    props.launch?.lon ?? null,
  ] as const,
  ([active, lat, lon], previous) => {
    if (!ready.value || !active) return
    const [wasActive, priorLat, priorLon] = previous ?? [false, null, null]
    if (!wasActive || lat !== priorLat || lon !== priorLon) {
      fitConstraintOverlay()
    }
  },
)

watch(() => props.showTrajectory, () => redraw())

watch([showTargetRadius, showTargetCep], () => redraw())

watch(
  () => props.targetAccuracyMode,
  (enabled, wasEnabled) => {
    if (enabled && !wasEnabled) {
      showTargetRadius.value = true
      showTargetCep.value = true
    }
    if (ready.value) redraw()
  },
)

watch(
  () => props.pickEnabled || props.allowSiteScan || props.atmosphericMode,
  (enabled) => {
    if (enabled) setupPickHandler()
    else {
      closeSiteScan()
      destroyPickHandler()
    }
  },
)

watch(
  () => [
    props.atmosphericMode,
    props.launch,
    props.windLayers,
    props.selectedWindLayerIndex,
  ],
  () => drawAtmosphericColumn(),
  { deep: true },
)

// Frame once when this already-mounted globe enters Page 2.6. Subsequent
// numeric edits update only the atmospheric collection and leave the camera
// under operator control; the in-map Fit button is the explicit re-frame.
watch(
  () => props.atmosphericMode,
  (enabled, wasEnabled) => {
    if (ready.value) redraw()
    if (enabled && !wasEnabled && ready.value) fitAtmosphericColumn()
    if (!enabled) clearAtmosphericEntities()
  },
)

// Leaving the launch-site page tears the scan overlay + markers down.
watch(
  () => props.allowSiteScan,
  (allow) => {
    if (!allow) closeSiteScan()
  },
)

// Re-export the projection helpers so callers can compute aim points, etc.
defineExpose({
  redraw,
  destinationLla,
  initialBearingRad,
  R2D,
  fitTargetAccuracyRings,
  drawConstraintOverlay,
  fitConstraintOverlay,
})

onBeforeUnmount(() => {
  closeSiteScan()
  destroyPickHandler()
  clearTrajectory()
  clearAtmosphericEntities()
  clearConstraintEntities()
  if (launchEntity && viewer) viewer.entities.remove(launchEntity)
  _clearTargetEntities()
})
</script>

<template>
  <div
    class="relative"
    :class="{ 'cursor-crosshair': mapCursorActive }"
  >
    <CesiumViewer
      ref="viewerRef"
      :anchor="props.launch"
      :height="props.height"
      @ready="onReady"
    />

    <aside
      v-if="props.constraintOverlay"
      class="absolute end-2 top-2 z-10 w-[calc(100%-1rem)] max-w-[270px] overflow-hidden rounded-md border border-accent/50 bg-[#03090d]/[0.98] text-text-secondary shadow-2xl"
      data-testid="constraint-map-legend"
      :aria-label="t('constraintsBody.mapLegendTitle')"
    >
      <header class="flex items-start justify-between gap-2 border-b border-line px-3 py-2.5">
        <div>
          <div class="text-[9px] uppercase tracking-[0.16em] text-accent">
            {{ t('constraintsBody.mapLegendEyebrow') }}
          </div>
          <div class="mt-0.5 text-xs font-medium text-text-primary">
            {{ t('constraintsBody.mapLegendTitle') }}
          </div>
        </div>
        <button
          type="button"
          class="grid h-7 w-7 shrink-0 place-items-center rounded border border-line bg-black/50 text-text-secondary transition hover:border-accent/70 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="!hasConstraintGeometry"
          :aria-label="t('constraintsBody.fitConstraintGeometry')"
          :title="t('constraintsBody.fitConstraintGeometry')"
          data-testid="fit-constraint-geometry"
          @click="fitConstraintOverlay"
        >
          <Maximize2 :size="13" aria-hidden="true" />
        </button>
      </header>
      <dl class="space-y-2 px-3 py-2.5 text-[10px]">
        <div class="flex items-center justify-between gap-3">
          <dt class="flex items-center gap-2 text-text-secondary">
            <span class="w-5 border-t-2 border-dashed border-accent" aria-hidden="true" />
            {{ t('constraintsBody.maxRange') }}
          </dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ formatConstraintKm(props.constraintOverlay.maxRangeM) }}
          </dd>
        </div>
        <div class="flex items-center justify-between gap-3">
          <dt class="flex items-center gap-2 text-text-secondary">
            <span class="h-2 w-5 border border-accent/70 bg-accent/10" aria-hidden="true" />
            {{ t('constraintsBody.lateralBound') }}
          </dt>
          <dd class="font-mono tabular-nums text-text-primary">
            <template v-if="props.constraintOverlay.lateralBoundM > 0">
              ±{{ formatConstraintKm(props.constraintOverlay.lateralBoundM) }}
            </template>
            <template v-else>{{ t('constraintsBody.meterDisabled') }}</template>
          </dd>
        </div>
        <div class="flex items-center justify-between gap-3">
          <dt class="text-text-secondary">{{ t('constraintsBody.maxAltitude') }}</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ formatConstraintKm(props.constraintOverlay.maxAltitudeM) }}
          </dd>
        </div>
        <div class="flex items-start justify-between gap-3 border-t border-line/60 pt-1.5">
          <dt class="text-text-secondary">{{ t('constraintsBody.noFlyZones') }}</dt>
          <dd
            class="max-w-[145px] text-end leading-snug"
            :class="props.constraintOverlay.noFlyZonesEnabled ? 'text-warning' : 'text-text-muted'"
          >
            {{
              props.constraintOverlay.noFlyZonesEnabled
                ? t('constraintsBody.noFlyGeometryUnavailable')
                : t('constraintsBody.noFlyDisabled')
            }}
          </dd>
        </div>
      </dl>
      <p class="border-t border-line px-3 py-2 text-[9px] leading-relaxed text-text-secondary">
        {{ t('constraintsBody.mapLegendSource') }}
      </p>
    </aside>

    <aside
      v-if="targetAccuracyView"
      class="absolute end-2 top-2 z-10 w-[calc(100%-1rem)] max-w-[270px] overflow-hidden rounded-md border border-line/80 bg-[#071216]/92 shadow-xl backdrop-blur"
      data-testid="target-rings-overlay"
      :aria-label="t('missionMap.targetRingsTitle')"
    >
      <header class="flex items-start justify-between gap-2 border-b border-line/70 px-3 py-2.5">
        <div class="min-w-0">
          <div class="text-[9px] uppercase tracking-[0.16em] text-accent">
            {{ t('missionMap.targetRingsEyebrow') }}
          </div>
          <div class="mt-0.5 text-xs font-medium text-text-primary">
            {{ t('missionMap.targetRingsTitle') }}
          </div>
        </div>
        <button
          type="button"
          class="grid h-7 w-7 shrink-0 place-items-center rounded border border-line bg-black/30 text-text-muted transition hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          :aria-label="t('missionMap.fitTargetRings')"
          :title="t('missionMap.fitTargetRings')"
          data-testid="fit-target-rings"
          @click="fitTargetAccuracyRings"
        >
          <Maximize2 :size="13" aria-hidden="true" />
        </button>
      </header>

      <div class="grid gap-1.5 p-2">
        <button
          type="button"
          class="grid min-w-0 grid-cols-[1.5rem_minmax(0,1fr)_auto] items-center gap-2 rounded border border-transparent px-2 py-2 text-start transition hover:border-amber-400/35 hover:bg-amber-400/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60 disabled:cursor-not-allowed disabled:opacity-60"
          :class="{ 'opacity-50': targetRadiusMetres !== null && !showTargetRadius }"
          :disabled="targetRadiusMetres === null"
          :aria-pressed="targetRadiusMetres !== null && showTargetRadius"
          :aria-label="t('missionMap.toggleTargetRadius', { value: formatTargetRingMetres(targetRadiusMetres) })"
          data-testid="toggle-target-radius"
          @click="toggleTargetRadius"
        >
          <span class="h-0 w-5 border-t-2 border-solid border-amber-400" aria-hidden="true" />
          <span class="min-w-0">
            <span class="block text-[10px] font-medium text-amber-200">
              {{ t('missionMap.targetRadiusLabel') }}
            </span>
            <span class="block text-[9px] leading-tight text-text-muted">
              {{ t('missionMap.targetRadiusMeaning') }}
            </span>
          </span>
          <strong class="font-mono text-[10px] font-normal tabular-nums text-text-primary" data-testid="target-radius-value">
            {{ formatTargetRingMetres(targetRadiusMetres) }}
          </strong>
        </button>

        <button
          type="button"
          class="grid min-w-0 grid-cols-[1.5rem_minmax(0,1fr)_auto] items-center gap-2 rounded border border-transparent px-2 py-2 text-start transition hover:border-sky-400/35 hover:bg-sky-400/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 disabled:cursor-not-allowed disabled:opacity-60"
          :class="{ 'opacity-50': targetCepMetres !== null && !showTargetCep }"
          :disabled="targetCepMetres === null"
          :aria-pressed="targetCepMetres !== null && showTargetCep"
          :aria-label="t('missionMap.toggleTargetCep', { value: formatTargetRingMetres(targetCepMetres) })"
          data-testid="toggle-target-cep"
          @click="toggleTargetCep"
        >
          <span class="h-0 w-5 border-t-2 border-dashed border-sky-400" aria-hidden="true" />
          <span class="min-w-0">
            <span class="block text-[10px] font-medium text-sky-200">
              {{ t('missionMap.targetCepLabel') }}
            </span>
            <span class="block text-[9px] leading-tight text-text-muted">
              {{ t('missionMap.targetCepMeaning') }}
            </span>
          </span>
          <strong class="font-mono text-[10px] font-normal tabular-nums text-text-primary" data-testid="target-cep-value">
            {{ formatTargetRingMetres(targetCepMetres) }}
          </strong>
        </button>
      </div>
      <p class="border-t border-line/60 px-3 py-2 text-[9px] leading-relaxed text-text-muted">
        {{ t('missionMap.targetRingsDisclosure') }}
      </p>
    </aside>

    <template v-if="props.atmosphericMode">
      <div
        v-if="!props.launch"
        class="absolute inset-x-3 top-3 z-10 rounded-md border border-accent/25 bg-black/75 px-3 py-2 text-2xs leading-relaxed text-text-secondary shadow-lg backdrop-blur"
        data-testid="wind-column-waiting"
        role="status"
      >
        {{ t('environmentBody.windWaitingForLaunch') }}
      </div>

      <div
        v-else-if="projectedWindLayers.length === 0"
        class="absolute inset-x-3 top-3 z-10 rounded-md border border-line/80 bg-black/75 px-3 py-2 text-2xs leading-relaxed text-text-secondary shadow-lg backdrop-blur"
        data-testid="wind-column-off"
        role="status"
      >
        {{ t('environmentBody.windProfileOffMap') }}
      </div>

      <div
        v-else-if="selectedAtmosphericLayer"
        class="absolute right-2 top-2 z-10 w-[calc(100%-1rem)] max-w-[230px] rounded-md border border-accent/30 bg-[#071216]/90 p-2 shadow-xl backdrop-blur sm:max-w-[270px] sm:p-3"
        data-testid="atmospheric-wind-readout"
      >
        <div class="flex items-start justify-between gap-2">
          <div>
            <div class="text-[9px] uppercase tracking-[0.16em] text-accent">
              {{ t('environmentBody.atmosphericColumn') }}
            </div>
            <div class="mt-1 font-mono text-xs text-text-primary">
              L{{ selectedAtmosphericLayer.originalIndex + 1 }} ·
              {{ formatWindValue(selectedAtmosphericLayer.altitude_m) }} m AGL
            </div>
          </div>
          <button
            type="button"
            class="grid h-7 w-7 shrink-0 place-items-center rounded border border-line bg-black/30 text-text-muted transition hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
            :aria-label="t('environmentBody.fitWindColumn')"
            :title="t('environmentBody.fitWindColumn')"
            data-testid="fit-wind-column"
            @click="fitAtmosphericColumn"
          >
            <Maximize2
              :size="13"
              aria-hidden="true"
            />
          </button>
        </div>
        <div class="mt-2 grid grid-cols-2 gap-2 font-mono text-[10px]">
          <span class="text-text-muted">
            {{ t('environmentBody.speed') }}
            <b class="font-normal text-text-primary">
              {{ formatWindValue(selectedAtmosphericLayer.speed_mps) }} m/s
            </b>
          </span>
          <span
            v-if="selectedAtmosphericLayer.speed_mps > 0"
            class="text-text-muted"
          >
            {{ t('environmentBody.from') }}
            <b class="font-normal text-text-primary">
              {{ formatWindValue(selectedAtmosphericLayer.from_deg) }}°
              {{ selectedAtmosphericLayer.from_cardinal }}
            </b>
          </span>
          <span
            v-if="selectedAtmosphericLayer.speed_mps > 0"
            class="col-span-2 text-text-muted"
          >
            → {{ t('environmentBody.toward') }}
            <b class="font-normal text-accent">
              {{ formatWindValue(selectedAtmosphericLayer.toward_deg) }}°
              {{ selectedAtmosphericLayer.toward_cardinal }}
            </b>
          </span>
          <span
            v-else
            class="text-accent"
          >
            {{ t('environmentBody.calm') }}
          </span>
        </div>
        <p
          class="mt-2 hidden border-t border-line/60 pt-2 text-[9px] leading-relaxed text-text-muted sm:block"
        >
          {{ t('environmentBody.atmosphericDisclosure') }}
          <span
            v-if="projectedWindLayers.length > displayedAtmosphericLayers.length"
          >
            {{ displayedAtmosphericLayers.length }}/{{ projectedWindLayers.length }}
          </span>
        </p>
      </div>

    </template>

    <!-- Launch-site scan arm control (Stage 2.2). Hidden while results show. -->
    <div
      v-if="props.allowSiteScan && !siteScanResult && !siteScanLoading"
      class="absolute left-2 top-2 z-10 flex flex-col items-start gap-1"
    >
      <button
        type="button"
        class="pointer-events-auto flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-2xs font-medium shadow-lg ring-1 transition"
        :class="
          siteScanArmed
            ? 'bg-emerald-500/25 text-emerald-100 ring-emerald-400/50'
            : 'bg-black/55 text-emerald-200 ring-white/10 hover:bg-black/70'
        "
        :aria-pressed="siteScanArmed"
        data-testid="site-scan-arm"
        @click="armSiteScan"
      >
        <Crosshair :size="14" :stroke-width="1.75" />
        {{ t('launchSiteScan.button') }}
      </button>
      <p
        v-if="siteScanArmed"
        class="pointer-events-none max-w-[220px] rounded bg-black/60 px-2 py-1 text-[10px] leading-snug text-emerald-200"
        data-testid="site-scan-hint"
      >
        {{ t('launchSiteScan.armedHint') }}
      </p>
      <p
        v-if="siteScanError"
        class="pointer-events-none max-w-[220px] rounded bg-warning/20 px-2 py-1 text-[10px] leading-snug text-warning"
        data-testid="site-scan-error"
      >
        {{ siteScanError }}
      </p>
    </div>

    <!-- Backend suitability scan in flight. -->
    <div
      v-if="siteScanLoading"
      class="absolute inset-0 z-20 grid place-items-center bg-black/40"
      data-testid="site-scan-loading"
    >
      <div
        class="flex items-center gap-2 rounded-md bg-black/70 px-3 py-2 font-mono text-2xs text-emerald-200"
      >
        <Loader2 :size="14" class="animate-spin" :stroke-width="1.75" />
        {{ t('launchSiteScan.scanning') }}
      </div>
    </div>

    <!-- Ranked launch-emplacement results. -->
    <LaunchSiteScanOverlay
      v-if="siteScanResult && !siteScanLoading"
      :candidates="siteScanResult.candidates"
      :criteria="siteScanResult.criteria"
      :evaluated-count="siteScanResult.evaluated_count"
      :compliant-count="siteScanResult.compliant_count"
      :excluded-count="siteScanResult.excluded_count"
      :eligible-count="siteScanResult.eligible_count"
      :terrain-source="siteScanResult.terrain_source"
      :exclusion-source="siteScanResult.exclusion_source"
      :exclusion-source-mode="siteScanResult.exclusion_source_mode"
      :exclusion-source-sha256="siteScanResult.exclusion_source_sha256"
      :exclusion-fetched-at="siteScanResult.exclusion_fetched_at"
      :exclusion-feature-count="siteScanResult.exclusion_feature_count"
      :selected-index="siteScanSelectedIndex"
      @select="selectSiteCandidate"
      @close="closeSiteScan"
    />

    <!-- Inline badge if entity drawing throws — page stays usable. -->
    <div
      v-if="drawError || atmosphericDrawError"
      class="absolute bottom-2 left-2 right-2 rounded-md border border-warning/40 bg-warning/[0.08] px-3 py-2 font-mono text-2xs text-warning"
    >
      {{ t('missionMap.overlayPaused') }} {{ drawError || atmosphericDrawError }}
    </div>
  </div>
</template>
