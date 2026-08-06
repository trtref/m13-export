<script setup lang="ts">
/**
 * R5.14.6 — Predictive trajectory + dispersion ellipses overlay.
 *
 * Renders three artefacts on top of the live globe:
 *
 *   1. **Predicted trajectory line** — dashed polyline from the current
 *      vehicle position to the nominal predicted impact point.
 *   2. **σ₁ dispersion ellipse** — k=1 covariance shell at the impact
 *      mean (≈39.3 % probability content in 2-D).
 *   3. **σ₃ dispersion ellipse** — k=3 outer shell (≈98.9 % content).
 *
 * Inputs are read from props and translated into Cesium entities via
 * a small NED→geographic helper (`geo-projection.ts`). All entities
 * are created lazily — when a prop goes null, the corresponding entity
 * is removed; when it reappears, we re-add (the cockpit may legally
 * pause + resume the prediction stream during operator interaction).
 *
 * Performance:
 *   • Polyline positions update in place (no GPU churn per tick).
 *   • Ellipse semi-axes / rotation are recomputed only when the
 *     covariance changes — the parent's polling loop caches the
 *     awareness response and only re-emits on a new payload.
 *   • Default refresh budget: 5 Hz (SR-IMP-002).
 *
 * @req SR-IMP-002 SR-UX-055
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import type { ImpactEllipse, Vector3 } from '@/api/awareness'
import { nedToGeographic, type GeoOrigin } from '@/lib/geo-projection'

type CesiumNS = typeof import('cesium')

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const props = defineProps<{
  /** Live Cesium viewer (from `GcsMapPane.ready`). */
  viewer: import('cesium').Viewer | null
  /** Live Cesium namespace. */
  Cesium: CesiumNS | null
  /**
   * Launch site — anchors the NED frame the awareness backend reports
   * positions in. When null, the layer disables itself (can't project
   * NED without a reference).
   */
  origin: GeoOrigin | null
  /** Current vehicle geographic position (used as polyline anchor). */
  current: { lat: number; lon: number; alt?: number } | null
  /**
   * Predicted impact in the launch-anchored NED frame, as returned by
   * `/api/awareness/impact.predicted_impact_pos_ned_m`. The z-axis is
   * positive downward (NED).
   */
  predictedImpactNed: Vector3 | null
  /** σ₁ dispersion ellipse (null when MC dispersion is off). */
  sigma1?: ImpactEllipse | null
  /** σ₃ dispersion ellipse (null when MC dispersion is off). */
  sigma3?: ImpactEllipse | null
}>()

// ---------------------------------------------------------------------------
// Entity registry
// ---------------------------------------------------------------------------

type LayerKind = 'trajectory' | 'impact' | 'sigma1' | 'sigma3'

const entities = ref<Map<LayerKind, import('cesium').Entity>>(new Map())

function safeRemove(viewer: import('cesium').Viewer | null, kind: LayerKind): void {
  const e = entities.value.get(kind)
  if (!e) return
  try {
    viewer?.entities.remove(e)
  } catch {
    // Viewer destroyed first — purge our handle either way.
  }
  entities.value.delete(kind)
}

function clearAll(viewer: import('cesium').Viewer | null): void {
  for (const kind of Array.from(entities.value.keys())) {
    safeRemove(viewer, kind)
  }
}

// ---------------------------------------------------------------------------
// Derived geographic outputs
// ---------------------------------------------------------------------------

/**
 * Project the predicted impact NED point into lat/lon using the launch
 * site as the origin. Returns null when the inputs are incomplete.
 */
const impactGeo = computed(() => {
  if (!props.origin || !props.predictedImpactNed) return null
  return nedToGeographic(props.origin, {
    north_m: props.predictedImpactNed.x,
    east_m:  props.predictedImpactNed.y,
    down_m:  props.predictedImpactNed.z,
  })
})

/**
 * Project the *mean* MC landing point (centre of the dispersion
 * ellipse). May differ slightly from the nominal pointwise impact
 * because MC perturbs wind / drag / mass.
 */
function ellipseCentreGeo(
  ellipse: ImpactEllipse | null | undefined,
): { lat: number; lon: number } | null {
  if (!ellipse || !props.origin) return null
  return nedToGeographic(props.origin, {
    north_m: ellipse.center_north_m,
    east_m:  ellipse.center_east_m,
  })
}

// ---------------------------------------------------------------------------
// Entity upsert helpers
// ---------------------------------------------------------------------------

function upsertTrajectory(viewer: import('cesium').Viewer, C: CesiumNS): void {
  const start = props.current
  const end = impactGeo.value
  if (!start || !end) {
    safeRemove(viewer, 'trajectory')
    return
  }
  const positions = [
    C.Cartesian3.fromDegrees(
      start.lon,
      start.lat,
      Number.isFinite(start.alt) ? (start.alt as number) : 0,
    ),
    C.Cartesian3.fromDegrees(
      end.lon,
      end.lat,
      Number.isFinite(end.alt) ? (end.alt as number) : 0,
    ),
  ]
  const existing = entities.value.get('trajectory')
  if (existing) {
    if (existing.polyline) {
      existing.polyline.positions = positions as unknown as import('cesium').PositionProperty
    }
    return
  }
  const entity = viewer.entities.add({
    name: 'PredictiveTrajectory',
    polyline: {
      positions,
      width: 2,
      // Dashed material highlights this is a *prediction*, not the real path.
      material: new C.PolylineDashMaterialProperty({
        color: C.Color.fromCssColorString('#E0B065'),
        dashLength: 12,
      }),
      clampToGround: false,
    },
  })
  entities.value.set('trajectory', entity)
}

function upsertImpactPoint(viewer: import('cesium').Viewer, C: CesiumNS): void {
  const end = impactGeo.value
  if (!end) {
    safeRemove(viewer, 'impact')
    return
  }
  const pos = C.Cartesian3.fromDegrees(
    end.lon,
    end.lat,
    Number.isFinite(end.alt) ? (end.alt as number) : 0,
  )
  const existing = entities.value.get('impact')
  if (existing) {
    existing.position = pos as unknown as import('cesium').PositionProperty
    return
  }
  const entity = viewer.entities.add({
    name: 'PredictedImpactPoint',
    position: pos,
    point: {
      pixelSize: 7,
      color: C.Color.fromCssColorString('#E0B065'),
      outlineColor: C.Color.fromCssColorString('#0B0C0E'),
      outlineWidth: 2,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: {
      text: 'PIP',
      font: '10px "JetBrains Mono", monospace',
      pixelOffset: new C.Cartesian2(0, -14),
      fillColor: C.Color.fromCssColorString('#E0B065'),
      showBackground: true,
      backgroundColor: C.Color.fromCssColorString('rgba(11,12,14,0.85)'),
      backgroundPadding: new C.Cartesian2(6, 4),
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
  })
  entities.value.set('impact', entity)
}

interface EllipseStyle {
  fillCss: string
  outlineCss: string
}

function upsertEllipse(
  viewer: import('cesium').Viewer,
  C: CesiumNS,
  kind: 'sigma1' | 'sigma3',
  ellipse: ImpactEllipse | null | undefined,
  style: EllipseStyle,
): void {
  if (!ellipse || !props.origin) {
    safeRemove(viewer, kind)
    return
  }
  // Cesium needs a positive radius; an MC pass with zero dispersion
  // (everything coincided) would otherwise crash the entity creation.
  const semiMajor = Math.max(1, ellipse.semi_major_m)
  const semiMinor = Math.max(1, ellipse.semi_minor_m)

  const centre = ellipseCentreGeo(ellipse)
  if (!centre) {
    safeRemove(viewer, kind)
    return
  }

  // Cesium's `ellipse.rotation` measures CCW from local-east (not north),
  // whereas our backend returns the angle from +North to the semi-major
  // axis. Conversion: rotation_cesium = π/2 − rotation_backend.
  const rotationCesium = Math.PI / 2 - ellipse.rotation_rad
  const centrePos = C.Cartesian3.fromDegrees(centre.lon, centre.lat, 0)

  const existing = entities.value.get(kind)
  if (existing && existing.ellipse) {
    // Hot path — update the *value* refs so Cesium picks up the change
    // without us recreating the entity (preserves picking / selection).
    existing.position = centrePos as unknown as import('cesium').PositionProperty
    existing.ellipse.semiMajorAxis = new C.ConstantProperty(semiMajor)
    existing.ellipse.semiMinorAxis = new C.ConstantProperty(semiMinor)
    existing.ellipse.rotation      = new C.ConstantProperty(rotationCesium)
    return
  }

  const entity = viewer.entities.add({
    name: kind === 'sigma1' ? 'Sigma1Ellipse' : 'Sigma3Ellipse',
    position: centrePos,
    ellipse: {
      semiMajorAxis: semiMajor,
      semiMinorAxis: semiMinor,
      rotation: rotationCesium,
      material: C.Color.fromCssColorString(style.fillCss),
      outline: true,
      outlineColor: C.Color.fromCssColorString(style.outlineCss),
      outlineWidth: 1.5,
      height: 0,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
    },
  })
  entities.value.set(kind, entity)
}

// ---------------------------------------------------------------------------
// Reconciliation
// ---------------------------------------------------------------------------

// Tone palette: σ₁ uses the warm "predicted" yellow (matches PIP marker);
// σ₃ uses a desaturated cyan outline so the two shells are visually distinct.
const SIGMA1_STYLE: EllipseStyle = {
  fillCss:    'rgba(224,176,101,0.18)',
  outlineCss: '#E0B065',
}
const SIGMA3_STYLE: EllipseStyle = {
  fillCss:    'rgba(79,184,214,0.08)',
  outlineCss: '#4FB8D6',
}

watch(
  [
    () => props.viewer,
    () => props.Cesium,
    () => props.origin,
    () => props.current,
    () => props.predictedImpactNed,
    () => props.sigma1,
    () => props.sigma3,
  ],
  ([viewer, C]) => {
    if (!viewer || !C) {
      clearAll(viewer)
      return
    }
    // Order matters — draw σ₃ first (largest, lowest z) so σ₁ + line + PIP
    // render on top of it. Cesium honours add-order for the same height.
    upsertEllipse(viewer, C, 'sigma3', props.sigma3, SIGMA3_STYLE)
    upsertEllipse(viewer, C, 'sigma1', props.sigma1, SIGMA1_STYLE)
    upsertTrajectory(viewer, C)
    upsertImpactPoint(viewer, C)
  },
  { immediate: true, deep: true },
)

onBeforeUnmount(() => {
  clearAll(props.viewer)
})

defineExpose({
  /** Test hook — number of live Cesium entities currently rendered. */
  entityCount: () => entities.value.size,
  /** Test hook — projected impact lat/lon (null when no inputs). */
  getImpactGeo: () => impactGeo.value,
})
</script>

<!-- eslint-disable-next-line vue/valid-template-root -->
<template>
  <!--
    No DOM — pure Cesium entity layer. Mounted into `GcsMapPane`'s
    #layers slot so it shares the parent's viewer instance.
  -->
</template>
