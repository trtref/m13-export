<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 7 -- shared Cesium ground-track renderer for PreviewMultiView.

import { computed, onBeforeUnmount, ref, watch } from "vue";

import CesiumViewer from "@/components/cesium/CesiumViewer.vue";
import TargetAccuracyReadout from "@/components/preview/TargetAccuracyReadout.vue";
import { nedToGeographic, segmentByLongitudeWrap } from "@/lib/geo-projection";
import type { GeoOrigin } from "@/lib/geo-projection";
import type { TelemetrySample } from "@/lib/mock-telemetry";
import { downsampleSamples, RENDER_CAPS } from "@/lib/telemetry-downsample";
import {
  sampleTargetRingDegrees,
  TARGET_ACCURACY_RING_STYLE,
  targetAccuracyFromRunMetadata,
} from "@/lib/targetAccuracyRings";
import type {
  TickState,
  TrajectorySource,
} from "@/lib/preview/trajectoryTypes";

type CesiumNS = typeof import("cesium");
type PreviewMapEntity = import("cesium").Entity;

interface PreviewMapPoint {
  lat: number;
  lon: number;
  alt: number;
}

interface CesiumViewerHandle {
  getCesium: () => CesiumNS | null;
}

const props = withDefaults(
  defineProps<{
    source: TrajectorySource | null;
    currentTimeS: number;
    height?: string;
    compact?: boolean;
    showTargetAccuracyReadout?: boolean;
  }>(),
  {
    height: "420px",
    compact: false,
    showTargetAccuracyReadout: true,
  },
);

const viewerRef = ref<CesiumViewerHandle | null>(null);
const ready = ref(false);
const drawError = ref<string | null>(null);

let viewer: import("cesium").Viewer | null = null;
let Cesium: CesiumNS | null = null;
let launchEntity: PreviewMapEntity | null = null;
let impactEntity: PreviewMapEntity | null = null;
let currentEntity: PreviewMapEntity | null = null;
let cepEntity: PreviewMapEntity | null = null;
let targetEntity: PreviewMapEntity | null = null;
const targetAccuracyEntities: PreviewMapEntity[] = [];
const trackEntities: PreviewMapEntity[] = [];

const sourceSamples = computed(() => props.source?.samples ?? []);

const renderSamples = computed(() =>
  downsampleSamples(sourceSamples.value, RENDER_CAPS.cesiumPolyline, {
    launch: 0,
    apogee: props.source?.metadata.apogeeIndex,
    maxQ: props.source?.metadata.maxQIndex,
    impact: sourceSamples.value.length - 1,
    stageEvents: props.source?.metadata.stageEventIndices,
  }),
);

const origin = computed<PreviewMapPoint | null>(() => {
  const launch = props.source?.metadata.launchSite;
  const launchPoint = normaliseGeoPoint(launch);
  if (launchPoint) return launchPoint;

  for (const sample of sourceSamples.value) {
    const point = pointFromLatLon(sample);
    if (point) return point;
  }
  return null;
});

const groundTrack = computed<PreviewMapPoint[]>(() => {
  const o = origin.value;
  const out: PreviewMapPoint[] = [];
  for (const sample of renderSamples.value) {
    const point = pointFromState(sample, o);
    if (point) out.push(point);
  }
  return out;
});

const trackSegments = computed(() => segmentByLongitudeWrap(groundTrack.value));

const launchPoint = computed<PreviewMapPoint | null>(() => {
  return origin.value ?? groundTrack.value[0] ?? null;
});

const impactPoint = computed<PreviewMapPoint | null>(() => {
  return (
    normaliseGeoPoint(props.source?.metadata.impactSite) ??
    groundTrack.value[groundTrack.value.length - 1] ??
    null
  );
});

const cepRadiusM = computed(() => {
  const radius =
    props.source?.metadata.launcher_release_metrics?.initial_dispersion_cep_m;
  return typeof radius === "number" && Number.isFinite(radius) && radius > 0
    ? radius
    : 0;
});

const targetAccuracy = computed(() =>
  targetAccuracyFromRunMetadata(props.source?.metadata),
);

const currentPoint = computed<PreviewMapPoint | null>(() => {
  const source = props.source;
  if (!source) return null;
  return pointFromState(source.tickAt(props.currentTimeS), origin.value);
});

const currentReadout = computed(() => {
  const point = currentPoint.value;
  if (!point) return "no position";
  return `${point.lat.toFixed(5)}, ${point.lon.toFixed(5)}`;
});

function onReady(nextViewer: import("cesium").Viewer): void {
  viewer = nextViewer;
  Cesium = viewerRef.value?.getCesium() ?? null;
  ready.value = true;
  redrawStatic();
  drawCurrent();
}

watch(
  () => props.source,
  () => {
    redrawStatic();
    drawCurrent();
  },
  { flush: "post" },
);

watch(
  () => props.currentTimeS,
  () => {
    drawCurrent();
  },
  { flush: "post" },
);

function redrawStatic(): void {
  if (!viewer || !Cesium) return;
  try {
    drawTrack();
    drawLaunch();
    drawImpact();
    drawCep();
    drawTargetAccuracy();
    drawError.value = null;
  } catch (err: unknown) {
    drawError.value = (err as Error)?.message ?? String(err);
    console.warn("[PreviewMap] redraw failed:", err);
  } finally {
    viewer?.scene?.requestRender?.();
  }
}

function drawTrack(): void {
  clearTrack();
  if (!viewer || !Cesium) return;
  const C = Cesium;
  for (const segment of trackSegments.value) {
    if (segment.length < 2) continue;
    trackEntities.push(
      viewer.entities.add({
        name: "Preview ground track",
        polyline: {
          positions: segment.map((p) => toMapCartesian(C, p)),
          width: props.compact ? 2 : 3,
          material: C.Color.fromCssColorString("#4FB8D6"),
          clampToGround: true,
        },
      }),
    );
  }
}

function drawLaunch(): void {
  const point = launchPoint.value;
  if (!viewer || !Cesium || !point) {
    launchEntity = removeEntity(launchEntity);
    return;
  }
  const C = Cesium;
  const position = toMapCartesian(C, point);
  if (launchEntity) {
    launchEntity.position =
      position as unknown as import("cesium").PositionProperty;
    return;
  }
  launchEntity = viewer.entities.add({
    name: "Preview launch site",
    position,
    point: {
      pixelSize: props.compact ? 8 : 10,
      color: C.Color.fromCssColorString("#5DD39E"),
      outlineColor: C.Color.fromCssColorString("#07110D"),
      outlineWidth: 2,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: labelSpec(C, "Launch", "#5DD39E", -18),
  });
}

function drawImpact(): void {
  const point = impactPoint.value;
  if (!viewer || !Cesium || !point) {
    impactEntity = removeEntity(impactEntity);
    return;
  }
  const C = Cesium;
  const position = toMapCartesian(C, point);
  if (impactEntity) {
    impactEntity.position =
      position as unknown as import("cesium").PositionProperty;
    return;
  }
  impactEntity = viewer.entities.add({
    name: "Preview impact point",
    position,
    point: {
      pixelSize: props.compact ? 8 : 10,
      color: C.Color.fromCssColorString("#E68080"),
      outlineColor: C.Color.fromCssColorString("#1F0F0F"),
      outlineWidth: 2,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: labelSpec(C, "Impact", "#E68080", -18),
  });
}

function drawCep(): void {
  const point = impactPoint.value;
  const radius = cepRadiusM.value;
  if (!viewer || !Cesium || !point || radius <= 0) {
    cepEntity = removeEntity(cepEntity);
    return;
  }
  const C = Cesium;
  const position = toMapCartesian(C, point);
  if (cepEntity && cepEntity.ellipse) {
    cepEntity.position =
      position as unknown as import("cesium").PositionProperty;
    cepEntity.ellipse.semiMajorAxis = new C.ConstantProperty(radius);
    cepEntity.ellipse.semiMinorAxis = new C.ConstantProperty(radius);
    return;
  }
  cepEntity = viewer.entities.add({
    name: `Launcher release dispersion CEP ${radius.toFixed(1)} m`,
    position,
    ellipse: {
      semiMajorAxis: radius,
      semiMinorAxis: radius,
      material: C.Color.fromCssColorString("rgba(192,132,252,0.14)"),
      outline: true,
      outlineColor: C.Color.fromCssColorString("#C084FC"),
      outlineWidth: 1.5,
      height: 0,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
    },
  });
}

function drawTargetAccuracy(): void {
  clearTargetAccuracy();
  const target = targetAccuracy.value;
  if (!viewer || !Cesium || !target) return;
  const C = Cesium;
  const position = C.Cartesian3.fromDegrees(
    target.centre.lonDeg,
    target.centre.latDeg,
    0,
  );
  targetEntity = viewer.entities.add({
    name: "Run snapshot target point",
    position,
    point: {
      pixelSize: props.compact ? 8 : 10,
      color: C.Color.fromCssColorString("#F8FAFC"),
      outlineColor: C.Color.fromCssColorString("#071216"),
      outlineWidth: 2,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: labelSpec(C, "Target", "#F8FAFC", -18),
    properties: { source: "run-snapshot" },
  });

  if (target.physicalRadiusM !== null) {
    const degrees = sampleTargetRingDegrees(
      target.centre,
      target.physicalRadiusM,
    );
    targetAccuracyEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.physical.fillEntityName,
        position,
        ellipse: {
          semiMajorAxis: target.physicalRadiusM,
          semiMinorAxis: target.physicalRadiusM,
          material: C.Color.fromCssColorString(
            TARGET_ACCURACY_RING_STYLE.physical.fillColor,
          ),
          outline: false,
          height: 0,
          heightReference: C.HeightReference.CLAMP_TO_GROUND,
        },
        properties: {
          source: "run-snapshot",
          radius_m: target.physicalRadiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.physical.semantics,
        },
      }),
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.physical.entityName,
        polyline: {
          positions: C.Cartesian3.fromDegreesArray(degrees),
          width: 3,
          material: C.Color.fromCssColorString(
            TARGET_ACCURACY_RING_STYLE.physical.color,
          ),
          clampToGround: true,
        },
        properties: {
          source: "run-snapshot",
          radius_m: target.physicalRadiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.physical.semantics,
        },
      }),
    );
  }

  if (target.requiredAccuracyRadiusM !== null) {
    const degrees = sampleTargetRingDegrees(
      target.centre,
      target.requiredAccuracyRadiusM,
    );
    targetAccuracyEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.accuracy.entityName,
        polyline: {
          positions: C.Cartesian3.fromDegreesArray(degrees),
          width: 3,
          material: new C.PolylineDashMaterialProperty({
            color: C.Color.fromCssColorString(
              TARGET_ACCURACY_RING_STYLE.accuracy.color,
            ),
            dashLength: TARGET_ACCURACY_RING_STYLE.accuracy.dashLength,
          }),
          clampToGround: true,
        },
        properties: {
          source: "run-snapshot",
          cep_m: target.requiredAccuracyRadiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.accuracy.semantics,
        },
      }),
    );
  }
}

function drawCurrent(): void {
  const point = currentPoint.value;
  if (!viewer || !Cesium || !point) {
    currentEntity = removeEntity(currentEntity);
    viewer?.scene?.requestRender?.();
    return;
  }
  const C = Cesium;
  const position = toMapCartesian(C, point);
  if (currentEntity) {
    currentEntity.position =
      position as unknown as import("cesium").PositionProperty;
    viewer.scene?.requestRender?.();
    return;
  }
  currentEntity = viewer.entities.add({
    name: "Preview current position",
    position,
    point: {
      pixelSize: props.compact ? 9 : 12,
      color: C.Color.fromCssColorString("#F4B860"),
      outlineColor: C.Color.fromCssColorString("#0B0C0E"),
      outlineWidth: 2,
      heightReference: C.HeightReference.CLAMP_TO_GROUND,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: labelSpec(C, "Vehicle", "#F4B860", 18),
  });
  viewer.scene?.requestRender?.();
}

function labelSpec(
  C: CesiumNS,
  text: string,
  color: string,
  yOffset: number,
): import("cesium").Entity.ConstructorOptions["label"] {
  return {
    text,
    font: '11px "JetBrains Mono", monospace',
    pixelOffset: new C.Cartesian2(0, yOffset),
    fillColor: C.Color.fromCssColorString(color),
    style: C.LabelStyle.FILL,
    showBackground: !props.compact,
    backgroundColor: C.Color.fromCssColorString("rgba(11,12,14,0.82)"),
    backgroundPadding: new C.Cartesian2(6, 4),
    heightReference: C.HeightReference.CLAMP_TO_GROUND,
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
  };
}

function toCartesian(C: CesiumNS, point: PreviewMapPoint) {
  return C.Cartesian3.fromDegrees(point.lon, point.lat, Math.max(0, point.alt));
}

function toMapCartesian(C: CesiumNS, point: PreviewMapPoint) {
  // PreviewMap is a geographic ground-track view; altitude belongs in HUD/charts.
  // Drawing flight altitude here makes an oblique Cesium camera project the line
  // away from the launch pad, so the operator reads the launch site as misplaced.
  return toCartesian(C, { ...point, alt: 0 });
}

function clearTrack(): void {
  if (!viewer) {
    trackEntities.length = 0;
    return;
  }
  for (const entity of trackEntities) {
    try {
      viewer.entities.remove(entity);
    } catch {
      /* viewer may already be destroyed */
    }
  }
  trackEntities.length = 0;
}

function clearTargetAccuracy(): void {
  targetEntity = removeEntity(targetEntity);
  if (!viewer) {
    targetAccuracyEntities.length = 0;
    return;
  }
  for (const entity of targetAccuracyEntities) {
    try {
      viewer.entities.remove(entity);
    } catch {
      /* viewer may already be destroyed */
    }
  }
  targetAccuracyEntities.length = 0;
}

function removeEntity<T extends PreviewMapEntity | null>(entity: T): null {
  if (entity && viewer) {
    try {
      viewer.entities.remove(entity);
    } catch {
      /* viewer may already be destroyed */
    }
  }
  return null;
}

function pointFromState(
  state: TelemetrySample | TickState | null,
  o: GeoOrigin | null,
): PreviewMapPoint | null {
  if (!state) return null;

  const geo = pointFromLatLon(state);
  const northM = state.north_m;
  const eastM = state.east_m;
  const hasNed = hasFiniteNumber(northM) && hasFiniteNumber(eastM);
  const geoLooksAuthored = geo && (geo.lat !== 0 || geo.lon !== 0 || !o);
  if (geoLooksAuthored || (geo && !hasNed)) return geo;

  if (o && hasNed) {
    const projected = nedToGeographic(o, {
      north_m: northM,
      east_m: eastM,
      down_m: (o.alt ?? 0) - finiteOr(state.alt, o.alt ?? 0),
    });
    return normaliseGeoPoint(projected);
  }

  return geo;
}

function pointFromLatLon(
  state: Pick<TelemetrySample, "lat" | "lon" | "alt"> | Partial<TickState>,
): PreviewMapPoint | null {
  return normaliseGeoPoint({
    lat: state.lat,
    lon: state.lon,
    alt: state.alt,
  });
}

function normaliseGeoPoint(
  point: { lat?: number; lon?: number; alt?: number } | null | undefined,
): PreviewMapPoint | null {
  if (!point) return null;
  if (!hasFiniteNumber(point.lat) || !hasFiniteNumber(point.lon)) return null;
  if (Math.abs(point.lat) > 90 || Math.abs(point.lon) > 180) return null;
  return {
    lat: point.lat,
    lon: point.lon,
    alt: finiteOr(point.alt, 0),
  };
}

function hasFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function finiteOr(value: unknown, fallback: number): number {
  return hasFiniteNumber(value) ? value : fallback;
}

onBeforeUnmount(() => {
  clearTrack();
  launchEntity = removeEntity(launchEntity);
  impactEntity = removeEntity(impactEntity);
  currentEntity = removeEntity(currentEntity);
  cepEntity = removeEntity(cepEntity);
  clearTargetAccuracy();
});
</script>

<template>
  <section
    class="relative min-h-0 overflow-hidden rounded-lg border border-line bg-graphite-surface"
    data-testid="preview-map"
    :style="{ height: props.height }"
  >
    <CesiumViewer
      ref="viewerRef"
      :anchor="launchPoint"
      :height="props.height"
      @ready="onReady"
    />

    <div
      class="pointer-events-none absolute left-3 top-3 rounded-md border border-line/80 bg-graphite/85 px-3 py-2 text-2xs text-text-secondary backdrop-blur"
      data-testid="preview-map-readout"
    >
      <div class="font-mono tabular-nums text-text-primary">
        {{ props.currentTimeS.toFixed(2) }} s
      </div>
      <div class="font-mono tabular-nums">
        {{ currentReadout }}
      </div>
    </div>

    <TargetAccuracyReadout
      v-if="targetAccuracy && props.showTargetAccuracyReadout"
      :view="targetAccuracy"
    />

    <div
      v-if="!props.source"
      class="pointer-events-none absolute inset-0 grid place-items-center bg-graphite-deeper/70 text-2xs text-text-muted"
      data-testid="preview-map-empty"
    >
      No trajectory source
    </div>

    <div
      v-if="drawError"
      class="absolute bottom-3 left-3 right-3 rounded-md border border-warning/40 bg-warning/[0.08] px-3 py-2 font-mono text-2xs text-warning"
      data-testid="preview-map-error"
    >
      Preview map paused: {{ drawError }}
    </div>

    <div
      v-if="ready && props.source"
      class="pointer-events-none absolute bottom-3 right-3 rounded-md border border-line/80 bg-graphite/85 px-3 py-2 text-right text-2xs text-text-secondary backdrop-blur"
      data-testid="preview-map-legend"
    >
      <div>Track · {{ groundTrack.length }} pts</div>
      <div v-if="cepRadiusM > 0">Launcher dispersion CEP · {{ cepRadiusM.toFixed(1) }} m</div>
    </div>
  </section>
</template>
