<script setup lang="ts">
/**
 * Shared geographic authoring surface for GCS launch and recovery workflows.
 *
 * CesiumViewer owns the globe lifecycle. This component owns only the
 * operator-authored entities and the drag-safe coordinate picker, so prop
 * changes redraw the spatial contract without rebuilding the viewer.
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { AlertTriangle, Crosshair, ScanSearch } from "lucide-vue-next";
import CesiumViewer from "@/components/cesium/CesiumViewer.vue";
import { t } from "@/i18n/useI18n";
import {
  cesiumTerrainStatusLabel,
  type CesiumTerrainStatus,
} from "@/lib/cesium/systemTerrain";

export interface GcsMapPoint {
  lat: number;
  lon: number;
  alt?: number;
  source?: string;
}

type CesiumNS = typeof import("cesium");

const props = withDefaults(
  defineProps<{
    mode: "launch" | "recovery";
    point?: GcsMapPoint | null;
    geofenceRadiusM?: number | null;
    recordedPoint?: GcsMapPoint | null;
    telemetryCandidate?: GcsMapPoint | null;
    height?: string;
  }>(),
  {
    point: null,
    geofenceRadiusM: null,
    recordedPoint: null,
    telemetryCandidate: null,
    height: "360px",
  },
);

const emit = defineEmits<{
  pick: [{ lat: number; lon: number }];
}>();

const viewerComponent = ref<InstanceType<typeof CesiumViewer> | null>(null);
const ready = ref(false);
const loadError = ref<string | null>(null);
const terrainStatusText = ref<string | null>(null);

let Cesium: CesiumNS | null = null;
let viewer: import("cesium").Viewer | null = null;
let pickHandler: import("cesium").ScreenSpaceEventHandler | null = null;
const ownedEntities: import("cesium").Entity[] = [];

const anchor = computed(
  () =>
    validPoint(props.point) ??
    validPoint(props.recordedPoint) ??
    validPoint(props.telemetryCandidate),
);

const readoutPoint = computed(() => anchor.value);
const hasRecordedPoint = computed(() => validPoint(props.recordedPoint) !== null);
const hasTelemetryCandidate = computed(
  () => validPoint(props.telemetryCandidate) !== null,
);
const hasDraftPoint = computed(() => validPoint(props.point) !== null);

function validPoint(point: GcsMapPoint | null | undefined): GcsMapPoint | null {
  if (!point) return null;
  if (!Number.isFinite(point.lat) || !Number.isFinite(point.lon)) return null;
  if (point.lat < -90 || point.lat > 90 || point.lon < -180 || point.lon > 180)
    return null;
  return point;
}

function formatCoordinate(value: number | undefined): string {
  return Number.isFinite(value) ? Number(value).toFixed(6) : "—";
}

function onReady(nextViewer: import("cesium").Viewer): void {
  const namespace = viewerComponent.value?.getCesium() ?? null;
  if (!namespace) {
    loadError.value = "Cesium namespace unavailable after viewer readiness";
    return;
  }
  viewer = nextViewer;
  Cesium = namespace;
  ready.value = true;
  loadError.value = null;
  setupPickHandler();
  redraw();
}

function onError(message: string): void {
  ready.value = false;
  loadError.value = message;
}

function onTerrainStatus(status: CesiumTerrainStatus): void {
  terrainStatusText.value = cesiumTerrainStatusLabel(status);
}

function clearEntities(): void {
  if (!viewer) return;
  for (const entity of ownedEntities.splice(0)) viewer.entities.remove(entity);
}

function addSurfaceMarker(
  point: GcsMapPoint | null | undefined,
  options: {
    name: string;
    label: string;
    color: string;
    labelOffsetY: number;
    pixelSize?: number;
  },
): void {
  if (!viewer || !Cesium) return;
  const valid = validPoint(point);
  if (!valid) return;
  const C = Cesium;
  ownedEntities.push(
    viewer.entities.add({
      name: options.name,
      position: C.Cartesian3.fromDegrees(valid.lon, valid.lat, 0),
      point: {
        pixelSize: options.pixelSize ?? 10,
        color: C.Color.fromCssColorString(options.color),
        outlineColor: C.Color.fromCssColorString("#090B0D"),
        outlineWidth: 2,
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
      },
      label: {
        text: options.label,
        font: "10px JetBrains Mono",
        pixelOffset: new C.Cartesian2(0, options.labelOffsetY),
        fillColor: C.Color.fromCssColorString(options.color),
        showBackground: true,
        backgroundColor: C.Color.fromCssColorString("rgba(9,11,13,0.88)"),
        backgroundPadding: new C.Cartesian2(6, 4),
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
      },
    }),
  );
}

function redraw(): void {
  if (!viewer || !Cesium) return;
  clearEntities();
  const C = Cesium;

  if (props.mode === "launch") {
    const launch = validPoint(props.point);
    if (
      launch &&
      Number.isFinite(props.geofenceRadiusM) &&
      Number(props.geofenceRadiusM) > 0
    ) {
      ownedEntities.push(
        viewer.entities.add({
          name: "Launch geofence",
          position: C.Cartesian3.fromDegrees(launch.lon, launch.lat, 0),
          ellipse: {
            semiMajorAxis: Number(props.geofenceRadiusM),
            semiMinorAxis: Number(props.geofenceRadiusM),
            material: C.Color.fromCssColorString("rgba(79,184,214,0.13)"),
            outline: true,
            outlineColor: C.Color.fromCssColorString("#4FB8D6"),
            outlineWidth: 2,
            height: 0,
            heightReference: C.HeightReference.CLAMP_TO_GROUND,
          },
        }),
      );
    }
    addSurfaceMarker(launch, {
      name: "Authored launch site",
      label: t("gcs.locationMap.launchMarker"),
      color: "#4FB8D6",
      labelOffsetY: -19,
      pixelSize: 11,
    });
    viewer.scene.requestRender?.();
    return;
  }

  // Draw secondary context first; the authoritative saved fix remains on top.
  addSurfaceMarker(props.telemetryCandidate, {
    name: "Telemetry recovery candidate",
    label: t("gcs.locationMap.telemetryMarker"),
    color: "#E0B065",
    labelOffsetY: 20,
    pixelSize: 9,
  });
  addSurfaceMarker(props.recordedPoint, {
    name: "Recorded recovery fix",
    label: t("gcs.locationMap.recordedMarker", {
      source: props.recordedPoint?.source ?? t("gcs.locationMap.unknownSource"),
    }),
    color: "#5DD39E",
    labelOffsetY: -20,
    pixelSize: 12,
  });
  addSurfaceMarker(props.point, {
    name: "Recovery draft",
    label: t("gcs.locationMap.draftMarker", {
      source: props.point?.source ?? t("gcs.locationMap.unsavedSource"),
    }),
    color: "#4FB8D6",
    labelOffsetY: -38,
    pixelSize: 8,
  });
  viewer.scene.requestRender?.();
}

function setupPickHandler(): void {
  if (!viewer || !Cesium || pickHandler) return;
  const C = Cesium;
  pickHandler = new C.ScreenSpaceEventHandler(viewer.scene.canvas);

  let downPosition: import("cesium").Cartesian2 | null = null;
  let dragDistancePx = 0;

  pickHandler.setInputAction(
    (down: { position: import("cesium").Cartesian2 }) => {
      downPosition = down.position;
      dragDistancePx = 0;
    },
    C.ScreenSpaceEventType.LEFT_DOWN,
  );
  pickHandler.setInputAction(
    (move: { endPosition: import("cesium").Cartesian2 }) => {
      if (!downPosition) return;
      const dx = move.endPosition.x - downPosition.x;
      const dy = move.endPosition.y - downPosition.y;
      dragDistancePx = Math.max(dragDistancePx, Math.hypot(dx, dy));
    },
    C.ScreenSpaceEventType.MOUSE_MOVE,
  );
  pickHandler.setInputAction(() => {
    downPosition = null;
  }, C.ScreenSpaceEventType.LEFT_UP);
  pickHandler.setInputAction(
    (click: { position: import("cesium").Cartesian2 }) => {
      if (!viewer || !Cesium) return;
      if (dragDistancePx > 6) {
        dragDistancePx = 0;
        return;
      }

      let cartesian: import("cesium").Cartesian3 | null = null;
      if (viewer.scene.pickPositionSupported) {
        cartesian = viewer.scene.pickPosition(click.position) ?? null;
      }
      if (!cartesian) {
        cartesian =
          viewer.camera.pickEllipsoid(
            click.position,
            viewer.scene.globe.ellipsoid,
          ) ?? null;
      }
      if (!cartesian) return;
      const cartographic = Cesium.Cartographic.fromCartesian(cartesian);
      if (!cartographic) return;
      const lat = Cesium.Math.toDegrees(cartographic.latitude);
      const lon = Cesium.Math.toDegrees(cartographic.longitude);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
      if (lat < -90 || lat > 90 || lon < -180 || lon > 180) return;
      emit("pick", { lat, lon });
      dragDistancePx = 0;
    },
    C.ScreenSpaceEventType.LEFT_CLICK,
  );
}

function recenter(): void {
  if (!viewer || !Cesium || !anchor.value) return;
  const C = Cesium;
  const point = anchor.value;
  viewer.camera.flyToBoundingSphere(
    new C.BoundingSphere(C.Cartesian3.fromDegrees(point.lon, point.lat, 0), 1),
    {
      offset: new C.HeadingPitchRange(0, -C.Math.toRadians(55), 5_000),
      duration: 0.8,
    },
  );
}

function fitGeometry(): void {
  if (!viewer || !Cesium || !anchor.value) return;
  const C = Cesium;
  const point = anchor.value;
  const radiusM =
    props.mode === "launch"
      ? Math.max(500, Number(props.geofenceRadiusM) || 0)
      : 1_000;
  viewer.camera.flyToBoundingSphere(
    new C.BoundingSphere(
      C.Cartesian3.fromDegrees(point.lon, point.lat, 0),
      radiusM,
    ),
    {
      offset: new C.HeadingPitchRange(0, -C.Math.toRadians(55), radiusM * 2.8),
      duration: 0.8,
    },
  );
}

watch(
  () => [
    props.mode,
    props.point?.lat,
    props.point?.lon,
    props.point?.source,
    props.geofenceRadiusM,
    props.recordedPoint?.lat,
    props.recordedPoint?.lon,
    props.recordedPoint?.source,
    props.telemetryCandidate?.lat,
    props.telemetryCandidate?.lon,
  ],
  redraw,
);

onBeforeUnmount(() => {
  pickHandler?.destroy();
  pickHandler = null;
  clearEntities();
  viewer = null;
  Cesium = null;
});
</script>

<template>
  <section
    class="relative overflow-hidden rounded-lg border border-line bg-graphite-deeper"
    data-testid="gcs-location-map"
  >
    <CesiumViewer
      ref="viewerComponent"
      :anchor="anchor"
      :height="height"
      :camera-distance="
        mode === 'launch' ? Math.max(1800, (geofenceRadiusM ?? 0) * 2.8) : 5000
      "
      :show-terrain-status="false"
      :show-load-error="false"
      @ready="onReady"
      @error="onError"
      @terrain-status="onTerrainStatus"
    />

    <div
      class="absolute left-3 top-3 flex items-center gap-1.5"
      data-testid="gcs-location-map-controls"
    >
      <button
        type="button"
        class="grid h-8 w-8 place-items-center rounded border border-line bg-graphite-deeper/90 text-text-secondary backdrop-blur transition-colors hover:border-accent/60 hover:text-accent focus:outline-none focus:ring-1 focus:ring-accent"
        :aria-label="t('gcs.locationMap.recenter')"
        data-testid="gcs-location-recenter"
        :disabled="!ready || !anchor"
        @click="recenter"
      >
        <Crosshair
          :size="13"
          :stroke-width="1.6"
        />
      </button>
      <button
        type="button"
        class="grid h-8 w-8 place-items-center rounded border border-line bg-graphite-deeper/90 text-text-secondary backdrop-blur transition-colors hover:border-accent/60 hover:text-accent focus:outline-none focus:ring-1 focus:ring-accent"
        :aria-label="t('gcs.locationMap.fit')"
        data-testid="gcs-location-fit"
        :disabled="!ready || !anchor"
        @click="fitGeometry"
      >
        <ScanSearch
          :size="13"
          :stroke-width="1.6"
        />
      </button>
    </div>

    <div
      v-if="terrainStatusText && !loadError"
      class="pointer-events-none absolute right-3 top-3 rounded border border-line/80 bg-graphite-deeper/90 px-2.5 py-1.5 font-mono text-3xs text-text-muted backdrop-blur"
      data-testid="gcs-location-terrain-status"
    >
      {{ terrainStatusText }}
    </div>

    <div
      v-if="loadError"
      class="absolute inset-x-3 bottom-14 flex items-start gap-2 rounded border border-warning/40 bg-graphite-deeper/95 p-3 text-2xs text-warning"
      role="alert"
      data-testid="gcs-location-map-error"
    >
      <AlertTriangle
        :size="13"
        :stroke-width="1.6"
        class="mt-0.5 shrink-0"
      />
      <span>{{
        t("gcs.locationMap.unavailable", { message: loadError })
      }}</span>
    </div>

    <div
      class="absolute inset-x-3 bottom-3 flex flex-wrap items-end justify-between gap-2"
    >
      <div
        class="rounded border border-line/80 bg-graphite-deeper/90 px-2.5 py-1.5 font-mono text-3xs tabular-nums text-text-secondary backdrop-blur"
        data-testid="gcs-location-readout"
      >
        {{ formatCoordinate(readoutPoint?.lat) }} ·
        {{ formatCoordinate(readoutPoint?.lon) }}
        <template v-if="mode === 'launch' && Number.isFinite(geofenceRadiusM)">
          · R {{ ((geofenceRadiusM ?? 0) / 1000).toFixed(1) }} km · Ø
          {{ (((geofenceRadiusM ?? 0) * 2) / 1000).toFixed(1) }} km
        </template>
      </div>

      <div
        v-if="
          mode === 'launch' ||
            hasRecordedPoint ||
            hasTelemetryCandidate ||
            hasDraftPoint
        "
        class="flex flex-wrap items-center gap-2 rounded border border-line/80 bg-graphite-deeper/90 px-2.5 py-1.5 text-3xs text-text-secondary backdrop-blur"
        data-testid="gcs-location-legend"
      >
        <template v-if="mode === 'launch'">
          <span class="h-1.5 w-1.5 rounded-full bg-accent" />
          <span>{{ t("gcs.locationMap.launchLegend") }}</span>
        </template>
        <template v-else>
          <template v-if="hasRecordedPoint">
            <span class="h-1.5 w-1.5 rounded-full bg-success" />
            <span data-testid="gcs-location-legend-recorded">{{
              t("gcs.locationMap.recordedLegend")
            }}</span>
          </template>
          <template v-if="hasTelemetryCandidate">
            <span class="ml-1 h-1.5 w-1.5 rounded-full bg-warning" />
            <span data-testid="gcs-location-legend-telemetry">{{
              t("gcs.locationMap.telemetryLegend")
            }}</span>
          </template>
          <template v-if="hasDraftPoint">
            <span class="ml-1 h-1.5 w-1.5 rounded-full bg-accent" />
            <span data-testid="gcs-location-legend-draft">{{
              t("gcs.locationMap.draftLegend")
            }}</span>
          </template>
        </template>
      </div>
    </div>
  </section>
</template>
