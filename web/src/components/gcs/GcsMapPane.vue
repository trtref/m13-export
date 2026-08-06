<script setup lang="ts">
/**
 * GcsMapPane — live Cesium globe pane for the GCS Live view.
 *
 *  • Reuses the system CesiumViewer boundary, so connected global terrain and
 *    offline Yemen imagery/terrain are identical in Mission, Preview, and Cinema.
 *  • Subscribes to the shared flight store's rolling telemetry buffer
 *    and redraws the ground track + live billboard on every push.
 *  • Anchors the launch site at the first received frame, so the map
 *    scopes itself even when the rocket starts somewhere unexpected.
 *  • Emits readiness only — the map remains a read-only visualisation.
 *
 * The streaming entities remain GCS-specific; only globe ownership is shared.
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Globe2, Loader2, Target, Crosshair } from "lucide-vue-next";
import CesiumViewer from "@/components/cesium/CesiumViewer.vue";
import { useFlightStore } from "@/stores/useFlightStore";
import { useI18n } from "@/i18n/useI18n";
import { resolveTelemetryWorldAltitudeM } from "@/lib/cesium/worldAltitude";
import type { TelemetryFrame } from "@/api/gcs";
import {
  cesiumTerrainStatusLabel,
  type CesiumTerrainStatus,
} from "@/lib/cesium/systemTerrain";

const { t } = useI18n();

const emit = defineEmits<{
  /**
   * Fired once the Cesium viewer is fully initialised. Overlay components
   * (R5.14.5 MilSymbolLayer, R5.14.6 PredictiveTrajectoryLayer, …) listen
   * on this hook so they can register entities into the same viewer
   * instance instead of bootstrapping their own globe.
   */
  ready: [
    payload: {
      viewer: import("cesium").Viewer;
      Cesium: typeof import("cesium");
    },
  ];
}>();

const flight = useFlightStore();

const ready = ref(false);
const loadError = ref<string | null>(null);

type CesiumNS = typeof import("cesium");
interface CesiumViewerHandle {
  getCesium: () => CesiumNS | null;
}

let Cesium: CesiumNS | null = null;
let viewer: import("cesium").Viewer | null = null;
let trackEntity: import("cesium").Entity | null = null;
let liveEntity: import("cesium").Entity | null = null;
let launchEntity: import("cesium").Entity | null = null;
let geofenceEntity: import("cesium").Entity | null = null;
let launchDatumPromise: Promise<void> | null = null;
let launchDatumKey: string | null = null;
let launchDatumRequestId = 0;

// Reactive handles exposed to slot consumers — overlays template against
// these via `<template #layers="{ viewer, Cesium }">`. We keep the imperative
// `viewer` / `Cesium` references for the existing redraw path so this
// refactor is purely additive.
const viewerRef = ref<import("cesium").Viewer | null>(null);
const cesiumRef = ref<CesiumNS | null>(null);
const viewerComponentRef = ref<CesiumViewerHandle | null>(null);
const terrainStatus = ref<CesiumTerrainStatus>({
  state: "loading",
  source: null,
});
const sampledLaunchAltitudeM = ref<number | null>(null);
const terrainStatusText = computed(() =>
  cesiumTerrainStatusLabel(terrainStatus.value),
);

// ── Helpers ────────────────────────────────────────────────────────────
type PlottableTelemetryFrame = TelemetryFrame & {
  lat: number;
  lon: number;
  alt: number;
};

function isPlottableFrame(
  frame: TelemetryFrame,
): frame is PlottableTelemetryFrame {
  return (
    typeof frame.lat === "number" &&
    Number.isFinite(frame.lat) &&
    typeof frame.lon === "number" &&
    Number.isFinite(frame.lon) &&
    typeof frame.alt === "number" &&
    Number.isFinite(frame.alt) &&
    (frame.lat !== 0 || frame.lon !== 0)
  );
}

const trail = computed<PlottableTelemetryFrame[]>(() =>
  flight.telemetry.filter(isPlottableFrame),
);
const hasData = computed(() => trail.value.length >= 1);

const launchAltitudeM = computed<number | null>(() => {
  const altitudeM = flight.detail?.launchSite?.alt;
  if (Number.isFinite(altitudeM)) return altitudeM as number;
  return sampledLaunchAltitudeM.value;
});

// Resolve the geofence centre + radius from the flight detail. For raw ingest
// without FlightDetail, the horizontal origin comes from the first fix and its
// vertical datum is sampled from the installed terrain before drawing.
const launchSite = computed(() => {
  const ls = flight.detail?.launchSite;
  if (ls && (ls.lat || ls.lon))
    return { lat: ls.lat, lon: ls.lon, alt: ls.alt };
  if (trail.value.length > 0) {
    const f = trail.value[0];
    return { lat: f.lat, lon: f.lon, alt: launchAltitudeM.value ?? 0 };
  }
  return null;
});
const geofenceRadiusM = computed(() => flight.detail?.geofenceRadiusM ?? 0);

function frameWorldAltitudeM(
  frame: { alt: number },
  originAltitudeM: number | null = launchAltitudeM.value,
): number {
  return resolveTelemetryWorldAltitudeM(
    frame,
    originAltitudeM,
    "launch_relative",
  );
}

async function ensureLaunchAltitudeDatum(): Promise<void> {
  if (Number.isFinite(flight.detail?.launchSite?.alt)) return;
  if (!viewer || !Cesium || trail.value.length === 0) return;

  const first = trail.value[0];
  const key = `${first.lon},${first.lat}`;
  if (launchDatumKey !== key) {
    launchDatumKey = key;
    sampledLaunchAltitudeM.value = null;
    launchDatumRequestId += 1;
    launchDatumPromise = null;
  }
  if (Number.isFinite(sampledLaunchAltitudeM.value) || launchDatumPromise) {
    return launchDatumPromise ?? Promise.resolve();
  }

  const C = Cesium;
  const activeViewer = viewer;
  const requestId = ++launchDatumRequestId;
  const request = C.sampleTerrainMostDetailed(activeViewer.terrainProvider, [
    C.Cartographic.fromDegrees(first.lon, first.lat),
  ])
    .then((positions) => {
      const heightM = positions[0]?.height;
      if (
        requestId !== launchDatumRequestId ||
        viewer !== activeViewer ||
        !Number.isFinite(heightM)
      ) {
        return;
      }
      sampledLaunchAltitudeM.value = heightM as number;
      redraw();
    })
    .catch((error: unknown) => {
      if (requestId === launchDatumRequestId) {
        console.warn("[GcsMapPane] launch terrain datum unavailable:", error);
      }
    })
    .finally(() => {
      if (requestId === launchDatumRequestId) launchDatumPromise = null;
    });
  launchDatumPromise = request;
  await request;
}

// Live breach state — true once the head sample crosses the fence.
const inBreach = computed(() => {
  if (
    !launchSite.value ||
    geofenceRadiusM.value <= 0 ||
    trail.value.length === 0
  )
    return false;
  const head = trail.value[trail.value.length - 1];
  // Haversine, mirroring the server-side rule.
  const R = 6_371_000;
  const φ1 = (launchSite.value.lat * Math.PI) / 180;
  const φ2 = (head.lat * Math.PI) / 180;
  const dφ = ((head.lat - launchSite.value.lat) * Math.PI) / 180;
  const dλ = ((head.lon - launchSite.value.lon) * Math.PI) / 180;
  const a =
    Math.sin(dφ / 2) ** 2 + Math.cos(φ1) * Math.cos(φ2) * Math.sin(dλ / 2) ** 2;
  const range = 2 * R * Math.asin(Math.sqrt(a));
  return range > geofenceRadiusM.value;
});

function onViewerReady(nextViewer: import("cesium").Viewer): void {
  const C = viewerComponentRef.value?.getCesium() ?? null;
  if (!C) {
    loadError.value = "Cesium namespace unavailable after viewer readiness";
    return;
  }
  viewer = nextViewer;
  Cesium = C;
  viewer.scene.backgroundColor = C.Color.fromCssColorString("#060708");
  if (viewer.scene.skyAtmosphere) viewer.scene.skyAtmosphere.show = true;
  viewer.scene.globe.enableLighting = false;
  // Publish only after the shared viewer has settled its terrain source.
  viewerRef.value = viewer;
  cesiumRef.value = C;
  ready.value = true;
  emit("ready", { viewer, Cesium: C });
  redraw();
}

function onViewerError(message: string): void {
  loadError.value = message;
}

function onTerrainStatus(status: CesiumTerrainStatus): void {
  terrainStatus.value = status;
}

function redraw() {
  if (!viewer || !Cesium) return;
  if (trail.value.length === 0) return;
  const worldDatumM = launchAltitudeM.value;
  if (worldDatumM === null || !Number.isFinite(worldDatumM)) {
    void ensureLaunchAltitudeDatum();
    return;
  }
  const C = Cesium;
  const samples = trail.value;
  const launch = samples[0];
  const head = samples[samples.length - 1];
  const positions = samples.map((s) =>
    C.Cartesian3.fromDegrees(s.lon, s.lat, frameWorldAltitudeM(s, worldDatumM)),
  );

  // Persist entities across frames so we don't churn the GPU.
  // Anchor the launch pin to the flight's declared site (so it doesn't
  // wander when the first noisy fix lands a few metres off).
  const site = launchSite.value ?? launch;
  if (!launchEntity) {
    launchEntity = viewer.entities.add({
      name: "Launch",
      position: C.Cartesian3.fromDegrees(site.lon, site.lat, site.alt),
      point: {
        pixelSize: 8,
        color: C.Color.fromCssColorString("#5DD39E"),
        outlineColor: C.Color.fromCssColorString("#0B0C0E"),
        outlineWidth: 2,
      },
      label: {
        text: "LAUNCH",
        font: "10px JetBrains Mono",
        pixelOffset: new C.Cartesian2(0, -16),
        fillColor: C.Color.fromCssColorString("#5DD39E"),
        showBackground: true,
        backgroundColor: C.Color.fromCssColorString("rgba(11,12,14,0.85)"),
        backgroundPadding: new C.Cartesian2(6, 4),
      },
    });
    // First-fix camera fly. Subsequent updates keep the user's view.
    const camDist = Math.max(6_000, geofenceRadiusM.value * 2.2);
    viewer.camera.flyTo({
      destination: C.Cartesian3.fromDegrees(
        site.lon,
        site.lat - 0.05,
        site.alt + camDist,
      ),
      orientation: { heading: 0, pitch: -C.Math.toRadians(35), roll: 0 },
      duration: 1.5,
    });
  } else {
    launchEntity.position = C.Cartesian3.fromDegrees(
      site.lon,
      site.lat,
      site.alt,
    ) as unknown as import("cesium").PositionProperty;
  }

  // ── Geofence circle ──────────────────────────────────────────────────
  // Cesium ellipses are drawn in metres, so a circle is `semiMajor =
  // semiMinor = radius`. We re-create only when the fence parameters
  // change to avoid noisy GPU churn.
  if (geofenceRadiusM.value > 0) {
    if (geofenceEntity) viewer.entities.remove(geofenceEntity);
    const fillCss = inBreach.value
      ? "rgba(230,128,128,0.16)"
      : "rgba(79,184,214,0.10)";
    const outlineCss = inBreach.value ? "#E68080" : "#4FB8D6";
    geofenceEntity = viewer.entities.add({
      name: "Geofence",
      position: C.Cartesian3.fromDegrees(site.lon, site.lat, site.alt),
      ellipse: {
        semiMajorAxis: geofenceRadiusM.value,
        semiMinorAxis: geofenceRadiusM.value,
        material: C.Color.fromCssColorString(fillCss),
        outline: true,
        outlineColor: C.Color.fromCssColorString(outlineCss),
        outlineWidth: 2,
        height: 0,
        heightReference: C.HeightReference.CLAMP_TO_GROUND,
      },
    });
  }

  if (trackEntity) {
    // Update the dynamic positions array directly.
    if (trackEntity.polyline) {
      trackEntity.polyline.positions =
        positions as unknown as import("cesium").PositionProperty;
    }
  } else {
    trackEntity = viewer.entities.add({
      name: "Trajectory",
      polyline: {
        positions,
        width: 2.5,
        material: C.Color.fromCssColorString("#4FB8D6"),
        clampToGround: false,
      },
    });
  }

  const headPos = C.Cartesian3.fromDegrees(
    head.lon,
    head.lat,
    frameWorldAltitudeM(head, worldDatumM),
  );
  if (liveEntity) {
    liveEntity.position =
      headPos as unknown as import("cesium").PositionProperty;
  } else {
    liveEntity = viewer.entities.add({
      name: "Vehicle",
      position: headPos,
      point: {
        pixelSize: 10,
        color: C.Color.fromCssColorString("#E0B065"),
        outlineColor: C.Color.fromCssColorString("#0B0C0E"),
        outlineWidth: 2,
      },
      label: {
        text: head.phase ? head.phase.toUpperCase().replace("_", " ") : "LIVE",
        font: "10px JetBrains Mono",
        pixelOffset: new C.Cartesian2(0, 16),
        fillColor: C.Color.fromCssColorString("#E0B065"),
        showBackground: true,
        backgroundColor: C.Color.fromCssColorString("rgba(11,12,14,0.85)"),
        backgroundPadding: new C.Cartesian2(6, 4),
      },
    });
  }
  viewer.scene.requestRender?.();
}

function recenter() {
  if (!viewer || !Cesium || trail.value.length === 0) return;
  const C = Cesium;
  const head = trail.value[trail.value.length - 1];
  viewer.camera.flyTo({
    destination: C.Cartesian3.fromDegrees(
      head.lon,
      head.lat - 0.04,
      frameWorldAltitudeM(head) + 4_000,
    ),
    orientation: { heading: 0, pitch: -C.Math.toRadians(35), roll: 0 },
    duration: 1.0,
  });
}

watch(
  trail,
  () => {
    if (ready.value) redraw();
  },
  { deep: false },
);

watch(
  () => flight.detail?.launchSite,
  () => {
    if (ready.value) redraw();
  },
  { deep: true },
);

onBeforeUnmount(() => {
  // CesiumViewer owns destruction. Clear the slot handles first so overlay
  // children can release their entity references before that boundary dies.
  viewerRef.value = null;
  cesiumRef.value = null;
  viewer = null;
  Cesium = null;
  launchDatumRequestId += 1;
  launchDatumPromise = null;
  launchDatumKey = null;
  sampledLaunchAltitudeM.value = null;
  ready.value = false;
  trackEntity = null;
  liveEntity = null;
  launchEntity = null;
  geofenceEntity = null;
});

defineExpose({
  /** Imperative escape hatch for tests + parent-driven recentering. */
  getViewer: () => viewerRef.value,
  getCesium: () => cesiumRef.value,
  recenter,
  ready,
});

const trailStat = computed(() => {
  if (trail.value.length === 0) return null;
  const head = trail.value[trail.value.length - 1];
  const launch = trail.value[0];
  // Great-circle distance in meters using haversine.
  const R = 6_371_000;
  const φ1 = (launch.lat * Math.PI) / 180;
  const φ2 = (head.lat * Math.PI) / 180;
  const dφ = ((head.lat - launch.lat) * Math.PI) / 180;
  const dλ = ((head.lon - launch.lon) * Math.PI) / 180;
  const a =
    Math.sin(dφ / 2) ** 2 + Math.cos(φ1) * Math.cos(φ2) * Math.sin(dλ / 2) ** 2;
  const dGround = 2 * R * Math.asin(Math.sqrt(a));
  return {
    samples: trail.value.length,
    groundRangeKm: dGround / 1_000,
    altKm: head.alt / 1_000,
  };
});
</script>

<template>
  <section
    class="space-y-3 rounded-lg border border-line bg-graphite-surface/30 p-4"
  >
    <div class="flex items-center justify-between gap-3">
      <div
        class="inline-flex items-center gap-2 text-2xs"
        :class="inBreach ? 'text-warning' : 'text-text-muted'"
      >
        <Globe2 :size="12" :stroke-width="1.6" />
        <span>{{ t("gcsMap.mapLive") }}</span>
        <span
          class="ml-1 rounded border border-line/70 bg-graphite/70 px-1.5 py-0.5 font-mono text-3xs text-text-muted"
          data-testid="gcs-terrain-status"
        >
          {{ terrainStatusText }}
        </span>
        <span
          v-if="inBreach"
          class="ml-1 rounded-full border border-warning/40 bg-warning/[0.10] px-2 py-0.5 text-2xs text-warning"
        >
          {{ t("gcsMap.fenceBreached") }}
        </span>
      </div>
      <div class="flex items-center gap-3">
        <div
          v-if="trailStat"
          class="font-mono text-3xs tabular-nums text-text-muted"
        >
          {{
            t("gcsMap.stat", {
              range: trailStat.groundRangeKm.toFixed(2),
              alt: trailStat.altKm.toFixed(2),
              n: trailStat.samples,
            })
          }}
        </div>
        <button
          class="inline-flex items-center gap-1 rounded-full border border-line px-2.5 py-1 text-2xs text-text-muted transition-colors hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="!ready || trail.length === 0"
          @click="recenter"
        >
          <Crosshair :size="11" :stroke-width="1.6" />
          <span>{{ t("gcsMap.recenter") }}</span>
        </button>
      </div>
    </div>

    <div
      class="relative h-[420px] w-full overflow-hidden rounded-md border border-line bg-graphite-deeper"
    >
      <CesiumViewer
        ref="viewerComponentRef"
        class="absolute inset-0"
        height="100%"
        :show-terrain-status="false"
        @ready="onViewerReady"
        @error="onViewerError"
        @terrain-status="onTerrainStatus"
      />

      <!--
        Layer slot — overlay components (NATO symbology, predicted
        trajectory + dispersion ellipses, no-fly polygons, …) mount here.
        Slot props expose the live Cesium handles; children skip rendering
        until the globe finishes loading.
      -->
      <slot name="layers" :viewer="viewerRef" :Cesium="cesiumRef" />

      <!-- Loading overlay -->
      <div
        v-if="!ready && !loadError"
        class="absolute inset-0 grid place-items-center bg-graphite-deeper/95"
      >
        <div class="flex flex-col items-center gap-3 text-text-muted">
          <Loader2 :size="20" :stroke-width="1.5" class="animate-spin" />
          <div class="text-2xs">
            {{ t("gcsMap.loadingGlobe") }}
          </div>
        </div>
      </div>

      <!-- No-data overlay -->
      <div
        v-else-if="!hasData"
        class="pointer-events-none absolute inset-0 grid place-items-center bg-graphite-deeper/70"
      >
        <div class="flex flex-col items-center gap-2 text-text-muted">
          <Target :size="20" :stroke-width="1.5" />
          <div class="text-2xs">
            {{ t("gcsMap.waiting") }}
          </div>
        </div>
      </div>

      <!-- Error -->
      <div
        v-if="loadError"
        class="absolute inset-0 grid place-items-center bg-graphite-deeper/95 p-6 text-center"
      >
        <div class="text-2xs text-warning">
          {{ t("gcsMap.mapFailed", { error: loadError }) }}
        </div>
      </div>
    </div>
  </section>
</template>
