<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
//
// J-CINEMA-CESIUM (prototype) — a real-world cinematic replay built on the
// Cesium globe engine instead of the procedural Three.js "flat-stage" world.
//
// Why: the legacy Cinema (`worldEnvironment.ts`) hand-builds a sky dome + a
// flat ground disc + billboard trees/ridges + circle "clouds". Against a real
// engine (the DCS reference the operator flagged) it reads as a toy stage. This
// component flies the SAME run telemetry over Cesium's WGS84 globe + satellite
// imagery + physical sky/atmosphere + sun, anchored at the run's launch site.
//
// Design (fixes the "flat map, no rocket" prototype-1 bugs):
//   * The vehicle is a Cesium ENTITY tracked by `viewer.trackedEntity`, which
//     gives Cesium's native OBLIQUE chase camera (prototype-1 hand-rolled a
//     top-down camera → read as a flat map).
//   * The entity may carry a POINT beacon for location, but the vehicle body
//     itself stays metre-scale. Close inspection is handled by camera modes,
//     not by inflating the rocket against the Earth backdrop.
//   * Separate sampled properties preserve semantics: the raw CG/reference path
//     drives the trail, source attitude drives the body, and a visual-only
//     finite-body position prevents terrain penetration near contact.
//   * Connected runs use worldwide terrain; air-gapped runs use the complete
//     Yemen cache (with a legacy Sanaa fallback). The component reports an
//     explicit smooth-ellipsoid state when no terrain source is available.
//
// Physics/identity untouched — this is a rendering surface swap only (Rule #85:
// the telemetry replayed here is the server run, same as the legacy Cinema).

import { computed, onBeforeUnmount, ref, watch } from "vue";

/**
 * J-CINEMA-HYBRID camera-sync frame. Emitted every render so a Three.js overlay
 * (the real rocket) can COPY the Cesium chase camera exactly — one camera, one
 * path. All vectors are in the vehicle's local ENU frame (east, north, up),
 * origin at the vehicle. The overlay places its origin-centred rocket + camera
 * with these so the two engines' views coincide (no "two rockets / two paths").
 */
export interface CesiumCameraSyncFrame {
  /** Camera position offset from the vehicle, ENU metres. */
  camEast: number;
  camNorth: number;
  camUp: number;
  /** Camera look direction, ENU unit vector. */
  dirEast: number;
  dirNorth: number;
  dirUp: number;
  /** Camera up vector, ENU unit vector. */
  upEast: number;
  upNorth: number;
  upUp: number;
  /** Vertical field of view (radians). */
  fovYRad: number;
  /** Monotonic frame id so consumers can detect a fresh pose. */
  frameId: number;
}

import CesiumViewer from "@/components/cesium/CesiumViewer.vue";
import TargetAccuracyReadout from "@/components/preview/TargetAccuracyReadout.vue";
import { nedToGeographic } from "@/lib/geo-projection";
import type { GeoOrigin } from "@/lib/geo-projection";
import type { TelemetrySample } from "@/lib/mock-telemetry";
import { probeAssetExists } from "@/lib/probeAsset";
import {
  resolveTelemetryWorldAltitudeM,
  type TelemetryAltitudeReference,
} from "@/lib/cesium/worldAltitude";
import {
  cesiumTerrainStatusLabel,
  type CesiumTerrainStatus,
} from "@/lib/cesium/systemTerrain";
import { downsampleSamples, RENDER_CAPS } from "@/lib/telemetry-downsample";
import { bracketSampleIndices } from "@/lib/telemetry-index";
import { useGraphicsSettings } from "@/composables/useGraphicsSettings";
import {
  cameraTargetDirection,
  cameraTargetLockNeedsRefresh,
  closeCameraCompositionM,
  projectedVehicleStandoffM,
} from "@/components/preview/cinematicCameraProjection";
import {
  finiteBodyGroundContactOffsetM,
  finiteBodyRenderedTerrainOffsetFromFootprintM,
  vehicleGroundEnvelopeSurfaceOffsetsM,
  vehicleGroundSupportM,
  vehicleReferenceGroundClearanceM,
  type VehicleGroundContactEnvelope,
  type VehicleLocalEnuOffsetM,
} from "@/lib/cesium/vehicleGroundContact";
import { cesiumVehicleQuaternionFromLaunchNedAttitude } from "@/lib/cesium/vehicleAttitude";
import { replayTerrainDatumOffsetM } from "@/lib/cesium/replayTerrainAnchor";
import {
  replayAxisCorrectionQuaternion,
  type ReplayAxisConvention,
} from "@/lib/replayAxisConvention";
import { createCesiumFinNodeTransformations } from "@/components/preview/cesiumFinNodeTransformations";
import {
  sampleTargetRingDegrees,
  TARGET_ACCURACY_RING_STYLE,
  withTargetRingHeights,
  type TargetAccuracyRingView,
} from "@/lib/targetAccuracyRings";
import {
  CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO,
  cinemaLocalSolarNoonOffsetS,
} from "@/components/preview/cinematicDaylight";

type CesiumNS = typeof import("cesium");

interface CesiumViewerHandle {
  getViewer: () => import("cesium").Viewer | null;
  getCesium: () => CesiumNS | null;
}

interface LaunchSite {
  latDeg: number;
  lonDeg: number;
  altM?: number;
}

interface WorldPoint {
  lat: number;
  lon: number;
  alt: number;
}

interface RenderTrackPoint {
  sample: TelemetrySample;
  world: WorldPoint;
  visualOffsetM: number;
}

interface PreparedRenderTrackPoint extends RenderTrackPoint {
  when: import("cesium").JulianDate;
  rawPosition: import("cesium").Cartesian3;
  forwardEnu: VehicleLocalEnuOffsetM;
  sourceSupportM: number;
}

const props = withDefaults(
  defineProps<{
    /** Ordered flight samples (same array the legacy Cinema replays). */
    samples: readonly TelemetrySample[];
    /** Authored launch site — anchors the NED→geographic projection + camera. */
    launchSite: LaunchSite | null;
    /** Scrubber time (s). Drives the rocket position + chase camera. */
    currentTimeS: number;
    /** Post-actuator fin positions from the same interpolated run-log sample. */
    finDeflections?: readonly number[];
    /** Active hinge station along vehicle +forward from exported CG/reference. */
    finStationFromReferenceM?: number | null;
    /** Physical active-fin envelope used only for true-scale optical framing. */
    finInspectionSpanM?: number | null;
    /** Semantic reference carried by `TelemetrySample.alt`. */
    sampleAltitudeReference?: TelemetryAltitudeReference;
    /** Rocket GLB URL (the operator's vehicle mesh). `null` renders no substitute body. */
    modelUrl?: string | null;
    /**
     * Authored launcher GLB from the same buildLauncher() group used by the
     * legacy Cinema. It remains fixed at the georeferenced launch site.
     */
    launcherModelUrl?: string | null;
    /** Local model-axis correction; source trajectory and telemetry stay raw. */
    axisConvention?: ReplayAxisConvention;
    /** External replay only: align t=0 finite-body support to rendered terrain. */
    anchorLaunchToTerrain?: boolean;
    /** Real vehicle length (m) from the authored frame. */
    lengthM?: number;
    /** Real vehicle diameter (m) from the authored frame. */
    diameterM?: number;
    /** Immutable target thresholds + verdicts from this replay's run metadata. */
    targetAccuracy?: TargetAccuracyRingView | null;
    /** Page-level chrome may dock the same readout outside this canvas. */
    showTargetAccuracyReadout?: boolean;
    /** Exact authored body envelope around the exported telemetry reference. */
    contactEnvelope?: VehicleGroundContactEnvelope | null;
    /**
     * Camera mode — mirrors the Cinema camera toggle so switching it actually
     * changes the Cesium chase view:
     *   chase  — close behind the vehicle along its motion (default)
     *   follow — slow orbit around the vehicle
     *   close — tight body-side inspection shot
     *   director — professional three-quarter tracking shot
     *   flyby — professional side-on broadcast tracking pass
     *   ground — anchored at the launch pad, looking at the vehicle
     *   target — anchored at the run-snapshot target point, looking at launch
     *   free   — user-controlled (Cesium mouse controls; auto-camera off)
     */
    cameraMode?:
      | "chase"
      | "follow"
      | "close"
      | "fins"
      | "director"
      | "flyby"
      | "ground"
      | "target"
      | "free";
    /** Follow the vehicle with the tracking chase camera while true. */
    follow?: boolean;
    /**
     * World-only mode: render the real terrain/imagery/sky + the flight trail +
     * launch pin, but NOT a vehicle body. Used when a Three.js overlay draws the
     * real rocket mesh on top (hybrid renderer) so the operator sees their exact
     * selected vehicle instead of a Cesium primitive.
     */
    worldOnly?: boolean;
    height?: string;
  }>(),
  {
    modelUrl: null,
    launcherModelUrl: null,
    axisConvention: "ned-frd",
    anchorLaunchToTerrain: false,
    lengthM: 1.094,
    diameterM: 0.13,
    targetAccuracy: null,
    showTargetAccuracyReadout: true,
    contactEnvelope: null,
    cameraMode: "chase",
    sampleAltitudeReference: "launch_relative",
    follow: true,
    worldOnly: false,
    height: "100%",
    finDeflections: () => [],
    finStationFromReferenceM: null,
    finInspectionSpanM: null,
  },
);
const graphicsSettings = useGraphicsSettings();
const cinemaMaximumScreenSpaceError = computed(
  () =>
    ({
      ultra: 1.5,
      high: 2,
      medium: 3,
      low: 4,
    })[graphicsSettings.quality.value],
);

// J-CINEMA-HYBRID — emit the chase camera pose (ENU) each render so a Three.js
// overlay copies it exactly (one camera, one path).
const emit = defineEmits<{
  (e: "camera-sync", frame: CesiumCameraSyncFrame): void;
  (e: "terrain-status", status: CesiumTerrainStatus): void;
}>();

const FOLLOW_ORBIT_RATE_RAD_PER_S = 0.08;
const CHASE_LIFT_BASE_RATIO = 0.28;
const CHASE_LIFT_ALTITUDE_RATIO = 0.35;
// Aft three-quarter inspection: enough body-axis separation to see the whole
// tail set, with side/lift retained so deflection does not collapse edge-on.
const FINS_SIDE_RATIO = 0.62;
const FINS_BACK_RATIO = 1.15;
const FINS_LIFT_RATIO = 0.42;
const CINEMA_SUN_GLOW_FACTOR = 2.2;
const DIRECTOR_SIDE_BASE_RATIO = 0.45;
const DIRECTOR_SIDE_SWAY_RATIO = 0.08;
const DIRECTOR_SIDE_SWAY_RATE_RAD_PER_S = 0.11;
const DIRECTOR_STANDOFF_RATIO = 0.78;
const DIRECTOR_LIFT_RATIO = 0.85;
const DIRECTOR_LOOK_AHEAD_RATIO = 0.26;
const DIRECTOR_LOOK_UP_RATIO = 0.14;
const FLYBY_SIDE_RATIO = 0.88;
const FLYBY_SIDE_SWAY_RATIO = 0.06;
const FLYBY_SIDE_SWAY_RATE_RAD_PER_S = 0.07;
const FLYBY_BACK_RATIO = 0.25;
const FLYBY_LIFT_RATIO = 0.7;
const FLYBY_LOOK_AHEAD_RATIO = 0.22;
const FLYBY_LOOK_UP_RATIO = 0.12;
const DEFAULT_VERTICAL_FOV_RAD = (Math.PI / 180) * 45;
const CAMERA_POSITION_STABILITY_EPSILON_M = 1e-4;
const CAMERA_BASIS_STABILITY_EPSILON = 1e-10;
const TERRAIN_CONTACT_SAMPLE_TIMEOUT_MS = 20_000;
const TERRAIN_CONTACT_RADIAL_SEGMENTS = 16;
const TERRAIN_CONTACT_AXIAL_SEGMENTS = 4;
// Zero means the vehicle beacon/label always participate in Cesium's depth
// test. `POSITIVE_INFINITY` would deliberately draw them through terrain and
// recreate the false "rocket hovering above the ground" terminal frame.
const VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M = 0;
// Five millimetres prevents depth-buffer z-fighting without creating a visible
// hover gap on metre-scale vehicles.
const VEHICLE_TERRAIN_CONTACT_MARGIN_M = 0.005;
const TARGET_CAMERA_EYE_HEIGHT_M = 1.7;
const TARGET_CAMERA_UNAVAILABLE_TEXT =
  "Target camera unavailable · using Chase";

const viewerRef = ref<CesiumViewerHandle | null>(null);
const ready = ref(false);
const buildError = ref<string | null>(null);
const initialSceneReady = ref(false);
const initialTileQueueLength = ref(0);
const sceneInfoOpen = ref(false);
const terrainNote = ref<string>(
  cesiumTerrainStatusLabel({ state: "loading", source: null }),
);
const latestTerrainStatus = ref<CesiumTerrainStatus>({
  state: "loading",
  source: null,
});
const externalTerrainAnchorDisclosure = computed(() =>
  props.anchorLaunchToTerrain && latestTerrainStatus.value.state === "ellipsoid"
    ? "External launch anchored to smooth ellipsoid · approximate ground"
    : "",
);
const targetCameraUnavailable = computed(
  () =>
    props.cameraMode === "target" &&
    props.follow &&
    (props.targetAccuracy?.source !== "run-snapshot" || !origin.value),
);
interface VisualContactOffsetSample {
  t: number;
  offsetM: number;
}
const visualContactOffsets = ref<readonly VisualContactOffsetSample[]>([]);
type VehicleRepresentation =
  | "checking-model"
  | "generated-design-model"
  | "selected-model"
  | "geometry-unavailable";
const vehicleRepresentation = ref<VehicleRepresentation>(
  props.modelUrl ? "checking-model" : "geometry-unavailable",
);
type LauncherRepresentation =
  | "none"
  | "checking-model"
  | "authored-model"
  | "unavailable";
const launcherRepresentation = ref<LauncherRepresentation>(
  props.launcherModelUrl ? "checking-model" : "none",
);

const vehicleRepresentationText = computed(() => {
  switch (vehicleRepresentation.value) {
    case "checking-model":
      return "Vehicle · checking selected GLB";
    case "selected-model":
      return "Vehicle · selected GLB · true scale";
    case "generated-design-model":
      return "Vehicle · generated design geometry · true scale";
    case "geometry-unavailable":
      return "Vehicle · geometry unavailable · no substitute rendered";
    default:
      return "Vehicle · invalid representation";
  }
});

function lerpFinite(
  a: number | null | undefined,
  b: number | null | undefined,
  fraction: number,
): number | null {
  if (!Number.isFinite(a) || !Number.isFinite(b)) return null;
  return (a as number) + ((b as number) - (a as number)) * fraction;
}

/**
 * Keep the Cinema's vertical references explicit. The main HUD `ALT` remains
 * the simulator's pad-relative flight quantity; HAE/MSL are displayed beside
 * the geographic scene only when the backend supplied those absolute values.
 */
const currentVerticalReference = computed(() => {
  const samples = props.samples;
  if (samples.length === 0) return null;
  const { i0, i1, frac } = bracketSampleIndices(samples, props.currentTimeS);
  const a = samples[i0];
  const b = samples[i1] ?? a;
  return {
    padRelativeM: lerpFinite(a.alt, b.alt, frac),
    haeM: lerpFinite(a.alt_world_m, b.alt_world_m, frac),
    mslM: lerpFinite(a.alt_msl_m, b.alt_msl_m, frac),
  };
});

const verticalReferenceText = computed(() => {
  const value = currentVerticalReference.value;
  if (!value) return "";
  const parts: string[] = [];
  if (value.padRelativeM !== null) {
    parts.push(`PAD REL ${value.padRelativeM.toFixed(1)} m`);
  }
  if (value.haeM !== null) parts.push(`HAE ${value.haeM.toFixed(1)} m`);
  if (value.mslM !== null) parts.push(`MSL ${value.mslM.toFixed(1)} m`);
  return parts.join(" · ");
});

const resolvedContactEnvelope = computed<VehicleGroundContactEnvelope>(
  () =>
    props.contactEnvelope ?? {
      forwardExtentM: Math.max(0.05, props.lengthM) / 2,
      aftExtentM: Math.max(0.05, props.lengthM) / 2,
      radialExtentM: Math.max(0.02, props.diameterM) / 2,
    },
);

function contactOffsetForSampleM(sample: TelemetrySample): number {
  return finiteBodyGroundContactOffsetM(
    sample,
    resolvedContactEnvelope.value,
    VEHICLE_TERRAIN_CONTACT_MARGIN_M,
  );
}

const currentGroundContactOffsetM = computed(() => {
  const terrainResolved = visualContactOffsets.value;
  if (terrainResolved.length > 0) {
    const { i0, i1, frac } = bracketSampleIndices(
      terrainResolved,
      props.currentTimeS,
    );
    const a = terrainResolved[i0]?.offsetM ?? 0;
    const b = terrainResolved[i1]?.offsetM ?? a;
    return a + (b - a) * frac;
  }

  const samples = props.samples;
  if (samples.length === 0) return 0;
  const { i0, i1, frac } = bracketSampleIndices(samples, props.currentTimeS);
  const a = contactOffsetForSampleM(samples[i0]);
  const b = contactOffsetForSampleM(samples[i1] ?? samples[i0]);
  return a + (b - a) * frac;
});

const currentGroundContactOffsetText = computed(() => {
  const offsetM = currentGroundContactOffsetM.value;
  return `${offsetM >= 0 ? "+" : ""}${offsetM.toFixed(3)}`;
});

let viewer: import("cesium").Viewer | null = null;
let Cesium: CesiumNS | null = null;
let rocketEntity: import("cesium").Entity | null = null;
let trailEntity: import("cesium").Entity | null = null;
let launcherEntity: import("cesium").Entity | null = null;
let launchEntity: import("cesium").Entity | null = null;
let targetEntity: import("cesium").Entity | null = null;
const targetAccuracyEntities: import("cesium").Entity[] = [];
let baseEpoch: import("cesium").JulianDate | null = null;
let trackStartT = 0;
let scratchTime: import("cesium").JulianDate | null = null;
let sceneBuildRevision = 0;
let cancelInitialTileReadiness: (() => void) | null = null;

const initialTileReadinessText = computed(() => {
  return initialTileQueueLength.value > 0
    ? `Preparing local terrain and imagery · ${initialTileQueueLength.value} tiles`
    : "Preparing local terrain and imagery";
});

function stopInitialTileReadiness(): void {
  cancelInitialTileReadiness?.();
  cancelInitialTileReadiness = null;
}

/**
 * The globe is visible immediately. This listener only keeps the small loading
 * badge until Cesium produces its first rendered frame; it never waits for the
 * external tile queue to converge and never gates the scene.
 */
function armInitialTileReadiness(): void {
  if (!viewer) return;
  stopInitialTileReadiness();
  initialSceneReady.value = false;
  initialTileQueueLength.value = 0;

  const scene = viewer.scene;
  const globe = scene.globe;
  let settled = false;

  const finish = (): void => {
    if (settled) return;
    settled = true;
    initialSceneReady.value = true;
    stopInitialTileReadiness();
  };
  const removeProgress = globe.tileLoadProgressEvent.addEventListener(
    (pendingTiles: number) => {
      initialTileQueueLength.value = Math.max(0, pendingTiles);
    },
  );
  const removePostRender = scene.postRender.addEventListener(() => {
    finish();
  });

  cancelInitialTileReadiness = () => {
    removeProgress();
    removePostRender();
  };
  scene.requestRender?.();
}

/** Launch anchor as a geodesy origin (geo-projection wants degrees). */
const origin = computed<GeoOrigin | null>(() => {
  const site = props.launchSite;
  if (!site) return null;
  if (!Number.isFinite(site.latDeg) || !Number.isFinite(site.lonDeg))
    return null;
  return { lat: site.latDeg, lon: site.lonDeg, alt: site.altM ?? 0 };
});

const anchorForViewer = computed(() => {
  const o = origin.value;
  return o ? { lat: o.lat, lon: o.lon, alt: o.alt ?? 0 } : null;
});

/** Down-sampled render track — keeps the polyline under the Cesium cap. */
const renderSamples = computed(() =>
  downsampleSamples(props.samples, RENDER_CAPS.cesiumPolyline, {
    launch: 0,
    impact: props.samples.length - 1,
  }),
);

/** Project a single sample to lat/lon/alt using its own geodetic fix when the
 * run supplies one, else the launch-anchored NED offset. */
function sampleToWorld(
  sample: TelemetrySample,
  o: GeoOrigin | null,
): WorldPoint | null {
  const worldAltitudeM = resolveTelemetryWorldAltitudeM(
    sample,
    o?.alt,
    props.sampleAltitudeReference,
  );
  const latOk = typeof sample.lat === "number" && Number.isFinite(sample.lat);
  const lonOk = typeof sample.lon === "number" && Number.isFinite(sample.lon);
  const authored = latOk && lonOk && (sample.lat !== 0 || sample.lon !== 0);
  if (authored) {
    return {
      lat: sample.lat,
      lon: sample.lon,
      alt: worldAltitudeM,
    };
  }
  const nOk =
    typeof sample.north_m === "number" && Number.isFinite(sample.north_m);
  const eOk =
    typeof sample.east_m === "number" && Number.isFinite(sample.east_m);
  if (o && nOk && eOk) {
    const projected = nedToGeographic(o, {
      north_m: sample.north_m as number,
      east_m: sample.east_m as number,
      down_m: (o.alt ?? 0) - worldAltitudeM,
    });
    return { lat: projected.lat, lon: projected.lon, alt: worldAltitudeM };
  }
  if (o) {
    return { lat: o.lat, lon: o.lon, alt: worldAltitudeM };
  }
  return null;
}

function onTerrainStatus(status: CesiumTerrainStatus): void {
  latestTerrainStatus.value = status;
  terrainNote.value = cesiumTerrainStatusLabel(status);
  emit("terrain-status", status);
}

async function buildScene(): Promise<void> {
  if (!viewer || !Cesium) return;
  const buildRevision = ++sceneBuildRevision;
  const C = Cesium;
  const o = origin.value;
  const samples = renderSamples.value;
  visualContactOffsets.value = [];
  if (samples.length < 2) {
    initialSceneReady.value = true;
    return;
  }

  // Probe the vehicle GLB up-front so a missing mesh never reaches Cesium as
  // Vite SPA-fallback HTML. A failed probe is disclosed and rendered only as a
  // locator point; we never invent a substitute vehicle shape. Rule #13/#114.
  const modelUsable = props.modelUrl
    ? await probeAssetExists(props.modelUrl)
    : false;
  const launcherModelUsable = props.launcherModelUrl
    ? await probeAssetExists(props.launcherModelUrl)
    : false;
  if (!viewer || !Cesium || buildRevision !== sceneBuildRevision) return;
  launcherRepresentation.value = launcherModelUsable
    ? "authored-model"
    : props.launcherModelUrl
      ? "unavailable"
      : "none";
  vehicleRepresentation.value = modelUsable
    ? props.modelUrl?.startsWith("blob:")
      ? "generated-design-model"
      : "selected-model"
    : "geometry-unavailable";

  try {
    // ── Physical world dressing — the realism swap. ──────────────────────
    const scene = viewer.scene;

    // ── Imagery quality — let Cesium refine to the highest level advertised
    // by the compact local profile. Also match the device pixel ratio so HiDPI
    // screens get sharp native tiles instead of unnecessarily upscaled ones.
    scene.globe.maximumScreenSpaceError = cinemaMaximumScreenSpaceError.value;
    viewer.resolutionScale = Math.min(
      window.devicePixelRatio ?? 1,
      graphicsSettings.features.value.maxDpr,
    );

    if (scene.skyAtmosphere) {
      scene.skyAtmosphere.show = true;
      // Keep the atmosphere subtle — a high light-intensity washed the whole
      // ground into a white haze at low chase altitudes (the "flat white map"
      // look). These values keep a blue sky without bleaching the terrain.
      scene.skyAtmosphere.atmosphereLightIntensity = 5;
      scene.skyAtmosphere.saturationShift = 0.1;
      scene.skyAtmosphere.brightnessShift = -0.1;
    }
    scene.globe.enableLighting = true; // sun-driven shading + terminator
    scene.globe.showGroundAtmosphere = true;
    // Ground-atmosphere brightness/haze — trimmed so imagery stays readable.
    if ("atmosphereBrightnessShift" in scene.globe) {
      (
        scene.globe as unknown as Record<string, number>
      ).atmosphereBrightnessShift = -0.1;
    }
    scene.fog.enabled = true;
    scene.fog.density = 1.5e-4;
    if ("screenSpaceError" in scene.fog) {
      (scene.fog as unknown as Record<string, number>).screenSpaceError = 2;
    }
    if (scene.highDynamicRangeSupported) scene.highDynamicRange = false;
    // Keep Cesium's astronomical sun as a real scene object (not a CSS disc).
    // Some viewer configurations omit it, so restore it explicitly; bloom and
    // a restrained flare make the solar disc readable against the day sky.
    if (!scene.sun) scene.sun = new C.Sun();
    scene.sun.show = true;
    scene.sun.glowFactor = CINEMA_SUN_GLOW_FACTOR;
    scene.sunBloom = true;
    if (scene.moon) scene.moon.show = false;

    const trackPoints: RenderTrackPoint[] = [];
    for (const sample of samples) {
      const world = sampleToWorld(sample, o);
      if (!world) continue;
      trackPoints.push({
        sample,
        world,
        visualOffsetM: props.anchorLaunchToTerrain
          ? 0
          : contactOffsetForSampleM(sample),
      });
    }
    if (trackPoints.length < 2) {
      initialSceneReady.value = true;
      return;
    }

    // ── Build the timeline so the clock maps scrubber-seconds → pose. ────
    // Cinema is an engineering replay, not a wall-clock planetarium. Anchor
    // Cesium at deterministic local solar noon so the same run never turns
    // into a night scene merely because the workstation clock changed.
    const daylightLongitudeDeg = o?.lon ?? trackPoints[0].world.lon;
    const daylightEquinoxNoonUtc = C.JulianDate.fromIso8601(
      CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO,
    );
    const startAbs = C.JulianDate.addSeconds(
      daylightEquinoxNoonUtc,
      cinemaLocalSolarNoonOffsetS(daylightLongitudeDeg),
      new C.JulianDate(),
    );
    const trackStart = trackPoints[0]?.sample.t ?? 0;
    const trackEnd =
      trackPoints[trackPoints.length - 1]?.sample.t ?? trackStart + 1;
    baseEpoch = startAbs;
    trackStartT = trackStart;

    // Keep the physics reference path immutable. The visible vehicle attitude
    // comes from the same source pitch/roll/yaw curves as the HUD and effects;
    // velocity remains a path/camera quantity only. This preserves real angle
    // of attack instead of forcing the rocket nose onto the velocity tangent.
    const trackPositions = new C.SampledPositionProperty();
    const vehicleOrientations = new C.SampledProperty(C.Quaternion);
    const attitudeAnchor = o
      ? C.Cartesian3.fromDegrees(o.lon, o.lat, o.alt ?? 0)
      : C.Cartesian3.fromDegrees(
          trackPoints[0].world.lon,
          trackPoints[0].world.lat,
          trackPoints[0].world.alt,
        );
    const axisCorrectionComponents = replayAxisCorrectionQuaternion(
      props.axisConvention,
      "cesium-x-forward",
    );
    const axisCorrection = new C.Quaternion(...axisCorrectionComponents);
    let renderedLaunchSurfaceAltitudeM = o?.alt ?? trackPoints[0].world.alt;

    // External recordings frequently carry a mission-relative altitude but no
    // trustworthy absolute vertical datum. Resolve the launch surface first,
    // then shift only this local render-track copy by one uniform offset. Raw
    // samples, HUD values, charts, and all relative altitude deltas stay exact.
    if (
      props.anchorLaunchToTerrain &&
      latestTerrainStatus.value.state !== "loading" &&
      trackPoints[0]
    ) {
      const launchPoint = trackPoints[0];
      try {
        let surfaceAltitudeM = 0;
        if (latestTerrainStatus.value.state === "terrain3d") {
          const terrainProviderAtBuild = viewer.terrainProvider;
          let timeoutId: number | null = null;
          const sampled = await Promise.race([
            C.sampleTerrainMostDetailed(terrainProviderAtBuild, [
              C.Cartographic.fromDegrees(
                launchPoint.world.lon,
                launchPoint.world.lat,
              ),
            ]),
            new Promise<never>((_resolve, reject) => {
              timeoutId = window.setTimeout(
                () =>
                  reject(new Error("launch-site terrain sampling timed out")),
                TERRAIN_CONTACT_SAMPLE_TIMEOUT_MS,
              );
            }),
          ]).finally(() => {
            if (timeoutId !== null) window.clearTimeout(timeoutId);
          });
          if (
            !viewer ||
            buildRevision !== sceneBuildRevision ||
            viewer.terrainProvider !== terrainProviderAtBuild
          )
            return;
          const sampledHeightM = sampled[0]?.height;
          if (!Number.isFinite(sampledHeightM)) {
            throw new TypeError("launch-site terrain height is unavailable");
          }
          surfaceAltitudeM = sampledHeightM as number;
        }
        renderedLaunchSurfaceAltitudeM = surfaceAltitudeM;

        const launchRawOrientation =
          cesiumVehicleQuaternionFromLaunchNedAttitude(
            C,
            attitudeAnchor,
            launchPoint.sample,
            new C.Quaternion(),
          );
        const launchVisibleOrientation = C.Quaternion.multiply(
          launchRawOrientation,
          axisCorrection,
          new C.Quaternion(),
        );
        const launchBodyToEcef = C.Matrix3.fromQuaternion(
          launchVisibleOrientation,
          new C.Matrix3(),
        );
        const launchForwardEcef = C.Matrix3.multiplyByVector(
          launchBodyToEcef,
          C.Cartesian3.UNIT_X,
          new C.Cartesian3(),
        );
        const launchPosition = C.Cartesian3.fromDegrees(
          launchPoint.world.lon,
          launchPoint.world.lat,
          launchPoint.world.alt,
        );
        const launchEnuToEcef = C.Transforms.eastNorthUpToFixedFrame(
          launchPosition,
          C.Ellipsoid.WGS84,
          new C.Matrix4(),
        );
        const launchEnuRotation = C.Matrix4.getMatrix3(
          launchEnuToEcef,
          new C.Matrix3(),
        );
        const launchForwardEnu = C.Matrix3.multiplyByVector(
          C.Matrix3.transpose(launchEnuRotation, new C.Matrix3()),
          launchForwardEcef,
          new C.Cartesian3(),
        );
        const supportM = vehicleGroundSupportM(
          resolvedContactEnvelope.value,
          launchForwardEnu.z,
        );
        const datumOffsetM = replayTerrainDatumOffsetM(
          launchPoint.world.alt,
          surfaceAltitudeM,
          supportM,
          VEHICLE_TERRAIN_CONTACT_MARGIN_M,
        );
        for (const point of trackPoints) point.world.alt += datumOffsetM;
      } catch (error) {
        console.warn(
          "[PreviewCinematicCesium] external launch terrain anchoring unavailable:",
          error,
        );
      }
    }
    const bodyToEcef = new C.Matrix3();
    const currentEnuToEcef = new C.Matrix4();
    const currentEnuRotation = new C.Matrix3();
    const currentEcefToEnu = new C.Matrix3();
    const bodyForwardEcef = new C.Cartesian3();
    const bodyForwardCurrentEnu = new C.Cartesian3();
    const preparedTrackPoints: PreparedRenderTrackPoint[] = [];
    for (const point of trackPoints) {
      const { sample: s, world: wp } = point;
      const when = C.JulianDate.addSeconds(
        startAbs,
        s.t - trackStart,
        new C.JulianDate(),
      );
      const rawPosition = C.Cartesian3.fromDegrees(wp.lon, wp.lat, wp.alt);
      trackPositions.addSample(when, rawPosition);
      const sourceBodyOrientation =
        cesiumVehicleQuaternionFromLaunchNedAttitude(
          C,
          attitudeAnchor,
          s,
          new C.Quaternion(),
        );
      const bodyOrientation = C.Quaternion.multiply(
        sourceBodyOrientation,
        axisCorrection,
        new C.Quaternion(),
      );
      vehicleOrientations.addSample(when, bodyOrientation);
      C.Matrix3.fromQuaternion(bodyOrientation, bodyToEcef);
      C.Matrix3.multiplyByVector(
        bodyToEcef,
        C.Cartesian3.UNIT_X,
        bodyForwardEcef,
      );
      C.Transforms.eastNorthUpToFixedFrame(
        rawPosition,
        C.Ellipsoid.WGS84,
        currentEnuToEcef,
      );
      C.Matrix4.getMatrix3(currentEnuToEcef, currentEnuRotation);
      C.Matrix3.transpose(currentEnuRotation, currentEcefToEnu);
      C.Matrix3.multiplyByVector(
        currentEcefToEnu,
        bodyForwardEcef,
        bodyForwardCurrentEnu,
      );
      const forwardEnu = {
        eastM: bodyForwardCurrentEnu.x,
        northM: bodyForwardCurrentEnu.y,
        upM: bodyForwardCurrentEnu.z,
      };
      preparedTrackPoints.push({
        ...point,
        when,
        rawPosition,
        forwardEnu,
        sourceSupportM: vehicleGroundSupportM(
          resolvedContactEnvelope.value,
          forwardEnu.upM,
        ),
      });
    }
    trackPositions.setInterpolationOptions({
      interpolationDegree: 2,
      interpolationAlgorithm: C.LagrangePolynomialApproximation,
    });
    vehicleOrientations.setInterpolationOptions({
      interpolationDegree: 1,
      interpolationAlgorithm: C.LinearApproximation,
    });

    // Reconcile the finite vehicle mesh with the exact high-resolution terrain
    // Cesium renders. Sampling only under the CG is wrong on a slope: the nose,
    // tail or a radial surface point can be the actual contact. First sample the
    // centres cheaply, then query the attitude-aware finite-body footprint only
    // for samples close enough to terrain to touch it.
    if (latestTerrainStatus.value.state === "terrain3d") {
      const terrainProviderAtBuild = viewer.terrainProvider;
      const sampleTerrainWithTimeout = async (
        queries: import("cesium").Cartographic[],
        label: string,
      ): Promise<import("cesium").Cartographic[]> => {
        let timeoutId: number | null = null;
        try {
          return await Promise.race([
            C.sampleTerrainMostDetailed(terrainProviderAtBuild, queries),
            new Promise<never>((_resolve, reject) => {
              timeoutId = window.setTimeout(
                () =>
                  reject(
                    new Error(
                      `${label} terrain sampling exceeded ${TERRAIN_CONTACT_SAMPLE_TIMEOUT_MS} ms`,
                    ),
                  ),
                TERRAIN_CONTACT_SAMPLE_TIMEOUT_MS,
              );
            }),
          ]);
        } finally {
          if (timeoutId !== null) window.clearTimeout(timeoutId);
        }
      };

      try {
        const centerTerrain = await sampleTerrainWithTimeout(
          preparedTrackPoints.map(({ world }) =>
            C.Cartographic.fromDegrees(world.lon, world.lat),
          ),
          "center",
        );
        if (
          !viewer ||
          !Cesium ||
          buildRevision !== sceneBuildRevision ||
          viewer.terrainProvider !== terrainProviderAtBuild
        ) {
          return;
        }

        interface FootprintQuery {
          pointIndex: number;
          bodyAltitudeM: number;
          cartographic: import("cesium").Cartographic;
        }
        const footprintQueries: FootprintQuery[] = [];
        const envelope = resolvedContactEnvelope.value;
        const maximumBodyReachM = Math.hypot(
          Math.max(envelope.forwardExtentM, envelope.aftExtentM),
          envelope.radialExtentM,
        );
        const enuToEcef = new C.Matrix4();
        const enuRotation = new C.Matrix3();
        const localOffset = new C.Cartesian3();
        const ecefOffset = new C.Cartesian3();
        const bodyPoint = new C.Cartesian3();

        preparedTrackPoints.forEach((point, pointIndex) => {
          const centerHeightM = centerTerrain[pointIndex]?.height;
          if (!Number.isFinite(centerHeightM)) return;
          const sourceClearanceM = vehicleReferenceGroundClearanceM(
            point.sample,
          );
          const renderedCenterClearanceM =
            point.world.alt - (centerHeightM as number);
          const closeToSourceSurface =
            sourceClearanceM !== null &&
            sourceClearanceM <=
              maximumBodyReachM + VEHICLE_TERRAIN_CONTACT_MARGIN_M;
          const closeToRenderedSurface =
            renderedCenterClearanceM <=
            maximumBodyReachM + VEHICLE_TERRAIN_CONTACT_MARGIN_M;
          if (!closeToSourceSurface && !closeToRenderedSurface) return;

          C.Transforms.eastNorthUpToFixedFrame(
            point.rawPosition,
            C.Ellipsoid.WGS84,
            enuToEcef,
          );
          C.Matrix4.getMatrix3(enuToEcef, enuRotation);
          for (const offset of vehicleGroundEnvelopeSurfaceOffsetsM(
            envelope,
            point.forwardEnu,
            TERRAIN_CONTACT_RADIAL_SEGMENTS,
            TERRAIN_CONTACT_AXIAL_SEGMENTS,
          )) {
            C.Cartesian3.fromElements(
              offset.eastM,
              offset.northM,
              offset.upM,
              localOffset,
            );
            C.Matrix3.multiplyByVector(enuRotation, localOffset, ecefOffset);
            C.Cartesian3.add(point.rawPosition, ecefOffset, bodyPoint);
            const cartographic = C.Cartographic.fromCartesian(
              bodyPoint,
              C.Ellipsoid.WGS84,
            );
            footprintQueries.push({
              pointIndex,
              bodyAltitudeM: cartographic.height,
              cartographic: new C.Cartographic(
                cartographic.longitude,
                cartographic.latitude,
              ),
            });
          }
        });

        if (footprintQueries.length > 0) {
          const footprintTerrain = await sampleTerrainWithTimeout(
            footprintQueries.map(({ cartographic }) => cartographic),
            "finite-body footprint",
          );
          if (
            !viewer ||
            !Cesium ||
            buildRevision !== sceneBuildRevision ||
            viewer.terrainProvider !== terrainProviderAtBuild
          ) {
            return;
          }
          const footprintByPoint = new Map<
            number,
            { bodyAltitudeM: number; terrainAltitudeM: number }[]
          >();
          footprintQueries.forEach((query, queryIndex) => {
            const terrainAltitudeM = footprintTerrain[queryIndex]?.height;
            if (!Number.isFinite(terrainAltitudeM)) return;
            const samplesForPoint = footprintByPoint.get(query.pointIndex);
            const footprintSample = {
              bodyAltitudeM: query.bodyAltitudeM,
              terrainAltitudeM: terrainAltitudeM as number,
            };
            if (samplesForPoint) {
              samplesForPoint.push(footprintSample);
            } else {
              footprintByPoint.set(query.pointIndex, [footprintSample]);
            }
          });
          footprintByPoint.forEach((footprint, pointIndex) => {
            const point = preparedTrackPoints[pointIndex];
            if (!point) return;
            point.visualOffsetM = finiteBodyRenderedTerrainOffsetFromFootprintM(
              point.sample,
              point.sourceSupportM,
              footprint,
              VEHICLE_TERRAIN_CONTACT_MARGIN_M,
            );
          });
        }
      } catch (error) {
        console.warn(
          "[PreviewCinematicCesium] rendered-terrain footprint reconciliation unavailable; " +
            "using backend ground clearance:",
          error,
        );
      }
      if (
        !viewer ||
        !Cesium ||
        buildRevision !== sceneBuildRevision ||
        viewer.terrainProvider !== terrainProviderAtBuild
      ) {
        return;
      }
    }

    visualContactOffsets.value = Object.freeze(
      preparedTrackPoints.map(({ sample, visualOffsetM }) => ({
        t: sample.t,
        offsetM: visualOffsetM,
      })),
    );

    const vehiclePositions = new C.SampledPositionProperty();
    for (const { when, world: wp, visualOffsetM } of preparedTrackPoints) {
      vehiclePositions.addSample(
        when,
        C.Cartesian3.fromDegrees(wp.lon, wp.lat, wp.alt + visualOffsetM),
      );
    }
    vehiclePositions.setInterpolationOptions({
      // Linear interpolation cannot overshoot a signed contact correction
      // between two solver samples; a quadratic polynomial can dip the body
      // through terrain even when both endpoints satisfy the invariant.
      interpolationDegree: 1,
      interpolationAlgorithm: C.LinearApproximation,
    });

    // Drive Cesium's own clock from the scrubber so the tracked camera +
    // velocity-orientation animate natively.
    const stopAbs = C.JulianDate.addSeconds(
      startAbs,
      Math.max(1, trackEnd - trackStart),
      new C.JulianDate(),
    );
    viewer.clock.startTime = startAbs.clone();
    viewer.clock.stopTime = stopAbs.clone();
    viewer.clock.currentTime = startAbs.clone();
    viewer.clock.clockRange = C.ClockRange.CLAMPED;
    viewer.clock.shouldAnimate = false; // the scrubber, not Cesium, owns time

    const orientation = vehicleOrientations;
    // Camera heading must come from simulation/path time, not render cadence.
    // A paused scrubber renders many identical frames; subtracting consecutive
    // rendered positions then collapsed to zero and fell back to local east,
    // turning the camera sideways to the actual route.
    chaseVelocity = new C.VelocityVectorProperty(trackPositions, false);

    // ── The vehicle — exact model when available, otherwise a locator only. ─
    // Real vehicle dimensions (m) — the missile is rendered at its ACTUAL size
    // (Rule #36/#37: no invented dimensions). A 1 m rocket may be sub-pixel on
    // a planetary globe; the correct operator workflow is to use a close camera
    // or the point beacon, not to inflate the model.
    const lengthM = Math.max(0.05, props.lengthM);
    chaseVehicleLengthM = lengthM; // camera stand-off scales with real size

    const model = modelUsable
      ? new C.ModelGraphics({
          uri: props.modelUrl as string,
          // The GLB is authored at real size; keep scale 1 (true-scale).
          scale: 1,
          runAnimations: false,
          color: C.Color.WHITE,
          colorBlendMode: C.ColorBlendMode.HIGHLIGHT,
        })
      : undefined;

    if (model) {
      // Cesium applies each rotation AFTER the node's authored hinge transform,
      // matching the Three.js local-X hinge convention exactly.
      model.nodeTransformations = createCesiumFinNodeTransformations(
        C,
        () => props.finDeflections,
      );
    }

    // A missing GLB gets no geometric stand-in. The locator and explicit label
    // keep its telemetry position observable without claiming a cone/cylinder
    // is the selected vehicle (representation fidelity, Rule #114).
    const locatorVisible = !model || props.cameraMode !== "close";
    rocketEntity = viewer.entities.add({
      name: "Vehicle",
      position: vehiclePositions,
      orientation,
      // Tracking chase offset (local ENU: east, north, up), scaled to the
      // real vehicle size so the missile fills a consistent frame fraction.
      viewFrom: new C.Cartesian3(-lengthM * 4, -lengthM * 16, lengthM * 9),
      model: props.worldOnly ? undefined : model,
      // Bright beacon so the vehicle is locatable at a glance.
      point: props.worldOnly
        ? undefined
        : {
            // Hide over an exact model in Close inspection, but retain the
            // locator when geometry is unavailable so the path remains usable.
            show: locatorVisible,
            pixelSize: model ? 7 : 12,
            color: C.Color.fromCssColorString("#ffd27f"),
            outlineColor: C.Color.fromCssColorString("#20140a"),
            outlineWidth: 2,
            disableDepthTestDistance: VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M,
          },
      label: props.worldOnly
        ? undefined
        : {
            show: locatorVisible,
            text: model ? "VEHICLE" : "VEHICLE · GEOMETRY UNAVAILABLE",
            font: '600 11px "JetBrains Mono", monospace',
            pixelOffset: new C.Cartesian2(0, -28),
            fillColor: C.Color.fromCssColorString("#ffd27f"),
            showBackground: true,
            backgroundColor: C.Color.fromCssColorString("rgba(11,12,14,0.82)"),
            disableDepthTestDistance: VEHICLE_DEPTH_TEST_DISABLE_DISTANCE_M,
            scaleByDistance: new C.NearFarScalar(1.0e3, 1.0, 1.0e6, 0.6),
          },
    });

    // ── Smoke/flight trail — a fading glow path the vehicle leaves behind. ─
    trailEntity = viewer.entities.add({
      name: "Flight trail",
      position: trackPositions,
      path: {
        resolution: 1,
        width: 4,
        leadTime: 0,
        trailTime: 1e9,
        material: new C.PolylineGlowMaterialProperty({
          glowPower: 0.28,
          color: C.Color.fromCssColorString("#ff8a3d"),
        }),
      },
    });

    // ── Fixed launcher at the vehicle's exact t=0 telemetry reference. ────
    // The launcher GLB was re-originated and re-based into the rocket frame by
    // usePreviewCinematicVehicleScene. Giving it the identical t=0 position +
    // body orientation makes the declared attachment point and axis coincide
    // with the vehicle, while the launcher remains fixed after lift-off.
    if (launcherModelUsable) {
      const launcherPosition = vehiclePositions.getValue(
        startAbs,
        new C.Cartesian3(),
      );
      const launcherOrientation = vehicleOrientations.getValue(
        startAbs,
        new C.Quaternion(),
      );
      if (launcherPosition && launcherOrientation) {
        launcherEntity = viewer.entities.add({
          name: "Launcher",
          position: launcherPosition,
          orientation: launcherOrientation,
          model: new C.ModelGraphics({
            uri: props.launcherModelUrl as string,
            scale: 1,
            runAnimations: false,
            color: C.Color.WHITE,
            colorBlendMode: C.ColorBlendMode.HIGHLIGHT,
          }),
        });
      }
    }

    // ── Launch-pad pin at the real ground coordinates. ────────────────────
    if (o) {
      // Ground-camera eye position: at the pad, a couple of vehicle-lengths up
      // + a few back so it looks along the ascent instead of straight up.
      chaseLaunchPad.v = C.Cartesian3.fromDegrees(
        o.lon,
        o.lat,
        renderedLaunchSurfaceAltitudeM + chaseVehicleLengthM * 3 + 4,
      );
      targetCameraLaunchLookAt.v = C.Cartesian3.fromDegrees(
        o.lon,
        o.lat,
        renderedLaunchSurfaceAltitudeM + TARGET_CAMERA_EYE_HEIGHT_M,
      );
      launchEntity = viewer.entities.add({
        name: "Launch",
        position: C.Cartesian3.fromDegrees(
          o.lon,
          o.lat,
          renderedLaunchSurfaceAltitudeM,
        ),
        point: {
          pixelSize: 9,
          color: C.Color.fromCssColorString("#5DD39E"),
          outlineColor: C.Color.fromCssColorString("#07110D"),
          outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: {
          text: "LAUNCH",
          font: '600 10px "JetBrains Mono", monospace',
          pixelOffset: new C.Cartesian2(0, -16),
          fillColor: C.Color.fromCssColorString("#5DD39E"),
          showBackground: true,
          backgroundColor: C.Color.fromCssColorString("rgba(7,17,13,0.82)"),
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
      });
    }

    drawTargetAccuracyRings(C);

    // ── Chase camera — explicit behind-above pursuit. Cesium's built-in
    //    `trackedEntity` was unreliable here (it kept the initial 9 km framing
    //    from CesiumViewer's fly-to), so we drive the camera ourselves every
    //    frame from the vehicle's motion. This is what makes it read as a
    //    flight, not a flat overhead map. ─────────────────────────────────────
    installChaseCamera();
    syncClockToScrubber();
    armInitialTileReadiness();
    buildError.value = null;
  } catch (err: unknown) {
    initialSceneReady.value = true;
    buildError.value = (err as Error)?.message ?? String(err);
    console.warn("[PreviewCinematicCesium] build failed:", err);
  }
}

function drawTargetAccuracyRings(C: CesiumNS): void {
  if (!viewer || !props.targetAccuracy) return;
  const target = props.targetAccuracy;
  const clampToGround = target.centre.altitudeMode === "ground";
  const altitudeM = clampToGround ? 0 : target.centre.altM;
  const position = C.Cartesian3.fromDegrees(
    target.centre.lonDeg,
    target.centre.latDeg,
    altitudeM,
  );
  targetEntity = viewer.entities.add({
    name: "Run snapshot target point",
    position,
    point: {
      pixelSize: 10,
      color: C.Color.fromCssColorString("#F8FAFC"),
      outlineColor: C.Color.fromCssColorString("#071216"),
      outlineWidth: 2,
      heightReference: clampToGround
        ? C.HeightReference.CLAMP_TO_GROUND
        : C.HeightReference.NONE,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    label: {
      text: "TARGET",
      font: '600 10px "JetBrains Mono", monospace',
      pixelOffset: new C.Cartesian2(0, -18),
      fillColor: C.Color.fromCssColorString("#F8FAFC"),
      showBackground: true,
      backgroundColor: C.Color.fromCssColorString("rgba(7,18,22,0.82)"),
      heightReference: clampToGround
        ? C.HeightReference.CLAMP_TO_GROUND
        : C.HeightReference.NONE,
      disableDepthTestDistance: Number.POSITIVE_INFINITY,
    },
    properties: { source: "run-snapshot" },
  });

  const positionsFor = (radiusM: number) => {
    const degrees = sampleTargetRingDegrees(target.centre, radiusM);
    return clampToGround
      ? C.Cartesian3.fromDegreesArray(degrees)
      : C.Cartesian3.fromDegreesArrayHeights(
          withTargetRingHeights(degrees, altitudeM),
        );
  };

  if (target.physicalRadiusM !== null) {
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
          height: altitudeM,
          heightReference: clampToGround
            ? C.HeightReference.CLAMP_TO_GROUND
            : C.HeightReference.NONE,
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
          positions: positionsFor(target.physicalRadiusM),
          width: 3,
          material: C.Color.fromCssColorString(
            TARGET_ACCURACY_RING_STYLE.physical.color,
          ),
          clampToGround,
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
    targetAccuracyEntities.push(
      viewer.entities.add({
        name: TARGET_ACCURACY_RING_STYLE.accuracy.entityName,
        polyline: {
          positions: positionsFor(target.requiredAccuracyRadiusM),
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
          source: "run-snapshot",
          cep_m: target.requiredAccuracyRadiusM,
          semantics: TARGET_ACCURACY_RING_STYLE.accuracy.semantics,
        },
      }),
    );
  }
}

// Explicit chase-camera scratch state (allocated once — no per-frame GC).
let onPreRender: (() => void) | null = null;
let onPreRenderSync: (() => void) | null = null;
let chaseVehicleLengthM = 1.094; // set from the real frame length in buildScene
const chaseVehiclePos = { v: null as import("cesium").Cartesian3 | null };
let chaseVelocity: import("cesium").VelocityVectorProperty | null = null;
// Launch-pad ECEF (for the 'ground' camera mode), set in buildScene.
const chaseLaunchPad = { v: null as import("cesium").Cartesian3 | null };
const targetCameraLaunchLookAt = {
  v: null as import("cesium").Cartesian3 | null,
};

let cameraSyncFrameId = 0;

function cameraVerticalFovRad(): number {
  if (!viewer) return DEFAULT_VERTICAL_FOV_RAD;
  const frustum = viewer.camera.frustum as unknown as {
    fovy?: number;
    fov?: number;
  };
  if (typeof frustum.fovy === "number" && Number.isFinite(frustum.fovy)) {
    return frustum.fovy;
  }
  if (typeof frustum.fov === "number" && Number.isFinite(frustum.fov)) {
    return frustum.fov;
  }
  return DEFAULT_VERTICAL_FOV_RAD;
}

function installChaseCamera(): void {
  if (!viewer || !Cesium) return;
  const C = Cesium;
  removeChaseCamera();
  // CesiumViewer starts with a 1.2 s anchor fly-to. Cinema takes camera
  // ownership immediately; cancelling that animation prevents it from
  // overwriting the first stable chase pose after our change guard engages.
  viewer.camera.cancelFlight();
  const camPos = new C.Cartesian3();
  const lookTarget = new C.Cartesian3();
  const enuUp = new C.Cartesian3();
  const heading = new C.Cartesian3();
  const closeSide = new C.Cartesian3();
  const finsSide = new C.Cartesian3();
  const directorSide = new C.Cartesian3();
  const flybySide = new C.Cartesian3();
  const scratch = new C.Cartesian3();
  const directionDelta = new C.Cartesian3();
  const desiredDirection = new C.Cartesian3();
  const targetCartographic = new C.Cartographic();
  const cameraUpHint = new C.Cartesian3();
  // ENU-projection scratch (vehicle-local frame → for the Three.js overlay).
  const enuMat = new C.Matrix4();
  const enuRot = new C.Matrix3();
  const enuRotInv = new C.Matrix3();
  const relCam = new C.Cartesian3();
  const camDir = new C.Cartesian3();
  const camUpV = new C.Cartesian3();
  const enuVec = new C.Cartesian3();
  const lastCamPos = new C.Cartesian3();
  const lastDirection = new C.Cartesian3();
  const lastUp = new C.Cartesian3();
  const cameraRight = new C.Cartesian3();
  const cameraUp = new C.Cartesian3();
  const safeCamPos = new C.Cartesian3();
  const liveTargetDirection = new C.Cartesian3();
  const finLocalOffset = new C.Cartesian3();
  const finWorldOffset = new C.Cartesian3();
  const vehicleRotation = new C.Matrix3();
  const vehicleOrientation = new C.Quaternion();
  const finBodyForward = new C.Cartesian3();
  const finBodySide = new C.Cartesian3();
  const finBodyUp = new C.Cartesian3();
  let hasStableCameraPose = false;
  let warnedTargetCameraUnavailable = false;

  function orthonormalCameraUp(
    direction: import("cesium").Cartesian3,
    upHint: import("cesium").Cartesian3,
    out: import("cesium").Cartesian3,
  ): import("cesium").Cartesian3 {
    C.Cartesian3.cross(direction, upHint, cameraRight);
    if (C.Cartesian3.magnitude(cameraRight) < 1e-6) {
      C.Cartesian3.cross(direction, heading, cameraRight);
    }
    if (C.Cartesian3.magnitude(cameraRight) < 1e-6) {
      C.Cartesian3.cross(direction, C.Cartesian3.UNIT_Z, cameraRight);
    }
    if (C.Cartesian3.magnitude(cameraRight) < 1e-6) {
      C.Cartesian3.cross(direction, C.Cartesian3.UNIT_X, cameraRight);
    }
    C.Cartesian3.normalize(cameraRight, cameraRight);
    C.Cartesian3.cross(cameraRight, direction, out);
    return C.Cartesian3.normalize(out, out);
  }

  function projectToEnu(
    vecEcef: import("cesium").Cartesian3,
    out: import("cesium").Cartesian3,
  ): import("cesium").Cartesian3 {
    // enuRotInv maps an ECEF vector into the vehicle's local ENU basis.
    return C.Matrix3.multiplyByVector(enuRotInv, vecEcef, out);
  }

  function targetCameraPointFromRunSnapshot(
    out: import("cesium").Cartesian3,
  ): import("cesium").Cartesian3 | null {
    const target = props.targetAccuracy;
    if (target?.source !== "run-snapshot") return null;
    const { centre } = target;
    if (
      !Number.isFinite(centre.latDeg) ||
      Math.abs(centre.latDeg) > 90 ||
      !Number.isFinite(centre.lonDeg) ||
      Math.abs(centre.lonDeg) > 180
    ) {
      return null;
    }

    let altitudeM = Number.isFinite(centre.altM) ? centre.altM : 0;
    if (centre.altitudeMode === "ground") {
      C.Cartographic.fromDegrees(
        centre.lonDeg,
        centre.latDeg,
        0,
        targetCartographic,
      );
      const sampledGroundM = viewer?.scene.globe.getHeight(targetCartographic);
      altitudeM =
        typeof sampledGroundM === "number" && Number.isFinite(sampledGroundM)
          ? sampledGroundM
          : altitudeM;
    }
    if (!Number.isFinite(altitudeM)) return null;
    return C.Cartesian3.fromDegrees(
      centre.lonDeg,
      centre.latDeg,
      altitudeM + TARGET_CAMERA_EYE_HEIGHT_M,
      C.Ellipsoid.WGS84,
      out,
    );
  }

  onPreRender = () => {
    if (!viewer || !Cesium || !rocketEntity || !baseEpoch) return;
    // Free mode: user drives the camera (Cesium mouse controls). Skip the
    // auto-camera entirely so dragging/zooming works.
    if (!props.follow || props.cameraMode === "free") return;
    const Cn = Cesium;
    const t = viewer.clock.currentTime;
    const p = rocketEntity.position?.getValue(
      t,
      chaseVehiclePos.v ?? new Cn.Cartesian3(),
    );
    if (!p) return;
    chaseVehiclePos.v = p;

    // Local up = geodetic surface normal at the vehicle.
    Cn.Cartesian3.normalize(
      Cn.Ellipsoid.WGS84.geodeticSurfaceNormal(p, enuUp) ??
        Cn.Cartesian3.normalize(p, enuUp),
      enuUp,
    );

    // Heading = horizontal component of the trajectory derivative at the
    // scrubber's simulation time (fallback: local east only for zero motion).
    const velocity = chaseVelocity?.getValue(t, heading);
    if (velocity) {
      // Remove the vertical component so the camera trails the ground track.
      const vDot = Cn.Cartesian3.dot(heading, enuUp);
      Cn.Cartesian3.subtract(
        heading,
        Cn.Cartesian3.multiplyByScalar(enuUp, vDot, scratch),
        heading,
      );
    }
    if (!velocity || Cn.Cartesian3.magnitude(heading) < 1e-3) {
      Cn.Cartesian3.cross(Cn.Cartesian3.UNIT_Z, p, heading);
    }
    Cn.Cartesian3.normalize(heading, heading);

    // Compose the true-size body optically. Each mode owns a projected-height
    // target; no mode changes the mesh scale. Altitude affects only the shot's
    // lift, and is launch-relative so a high-elevation pad cannot inflate the
    // camera distance before the vehicle has even moved.
    const carto = Cn.Cartographic.fromCartesian(p);
    const launchAltitudeM = origin.value?.alt ?? 0;
    const altitudeAboveLaunchM = Math.max(0, carto.height - launchAltitudeM);
    const verticalFovRad = cameraVerticalFovRad();
    const chaseStandoffM = projectedVehicleStandoffM(
      chaseVehicleLengthM,
      verticalFovRad,
      "chase",
    );
    const liftRatio =
      CHASE_LIFT_BASE_RATIO +
      Math.min(CHASE_LIFT_ALTITUDE_RATIO, altitudeAboveLaunchM / 28000);
    const chaseLiftM = chaseStandoffM * liftRatio;

    const mode = props.cameraMode ?? "chase";
    Cn.Cartesian3.clone(p, lookTarget);
    let hasFinBodyFrame = false;
    if (mode === "close" || mode === "fins") {
      const orientation = rocketEntity.orientation?.getValue(
        t,
        vehicleOrientation,
      );
      if (orientation) {
        Cn.Matrix3.fromQuaternion(orientation, vehicleRotation);
        const finStationFromReferenceM = props.finStationFromReferenceM;
        if (
          mode === "fins" &&
          finStationFromReferenceM !== null &&
          Number.isFinite(finStationFromReferenceM)
        ) {
          Cn.Cartesian3.fromElements(
            finStationFromReferenceM,
            0,
            0,
            finLocalOffset,
          );
          Cn.Matrix3.multiplyByVector(
            vehicleRotation,
            finLocalOffset,
            finWorldOffset,
          );
          Cn.Cartesian3.add(p, finWorldOffset, lookTarget);
        }
        Cn.Matrix3.multiplyByVector(
          vehicleRotation,
          Cn.Cartesian3.UNIT_X,
          finBodyForward,
        );
        Cn.Matrix3.multiplyByVector(
          vehicleRotation,
          Cn.Cartesian3.UNIT_Y,
          finBodySide,
        );
        Cn.Matrix3.multiplyByVector(
          vehicleRotation,
          Cn.Cartesian3.UNIT_Z,
          finBodyUp,
        );
        Cn.Cartesian3.normalize(finBodyForward, finBodyForward);
        Cn.Cartesian3.normalize(finBodySide, finBodySide);
        Cn.Cartesian3.normalize(finBodyUp, finBodyUp);
        hasFinBodyFrame = true;
      }
    }
    const targetCameraPoint =
      mode === "target" ? targetCameraPointFromRunSnapshot(camPos) : null;
    const targetCameraLaunchPoint = targetCameraLaunchLookAt.v;
    const hasTargetCameraPose =
      mode === "target" &&
      targetCameraPoint !== null &&
      targetCameraLaunchPoint !== null;
    if (hasTargetCameraPose) {
      // TARGET — camera is fixed at the immutable run-snapshot target site.
      // Replay time does not move either the camera or orientation: this is a
      // target-site observer looking back toward the launch site.
      Cn.Cartesian3.clone(targetCameraLaunchPoint, lookTarget);
      Cn.Cartesian3.normalize(
        Cn.Ellipsoid.WGS84.geodeticSurfaceNormal(camPos, cameraUpHint) ??
          Cn.Cartesian3.normalize(camPos, cameraUpHint),
        cameraUpHint,
      );
      warnedTargetCameraUnavailable = false;
    } else if (mode === "target") {
      if (!warnedTargetCameraUnavailable) {
        console.warn(
          "[PreviewCinematicCesium] Target camera unavailable: run-snapshot target or launch metadata missing; using Chase.",
        );
        warnedTargetCameraUnavailable = true;
      }
      // Fall through to CHASE below. No target is fabricated from live mission
      // draft state or mutable page data.
      Cn.Cartesian3.multiplyByScalar(heading, -chaseStandoffM, camPos);
      Cn.Cartesian3.add(p, camPos, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(enuUp, chaseLiftM, scratch),
        camPos,
      );
    } else if (mode === "ground" && chaseLaunchPad.v) {
      // GROUND — camera bolted to the launch pad, looking up at the vehicle.
      Cn.Cartesian3.clone(chaseLaunchPad.v, camPos);
    } else if (mode === "follow") {
      // FOLLOW — slow orbit around the vehicle. Angle advances with sim time so
      // it is deterministic + smooth. East/north basis from the ENU frame.
      const east = scratch; // reuse
      Cn.Cartesian3.cross(enuUp, Cn.Cartesian3.UNIT_Z, east); // ~west
      if (Cn.Cartesian3.magnitude(east) < 1e-6) {
        Cn.Cartesian3.clone(heading, east);
      }
      Cn.Cartesian3.normalize(east, east);
      const north = new Cn.Cartesian3();
      Cn.Cartesian3.cross(enuUp, east, north);
      Cn.Cartesian3.normalize(north, north);
      const rel = props.currentTimeS - trackStartT;
      const ang =
        (Number.isFinite(rel) ? rel : 0) * FOLLOW_ORBIT_RATE_RAD_PER_S;
      const ce = Math.cos(ang) * chaseStandoffM;
      const cn = Math.sin(ang) * chaseStandoffM;
      Cn.Cartesian3.clone(p, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(east, ce, new Cn.Cartesian3()),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(north, cn, new Cn.Cartesian3()),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(enuUp, chaseLiftM, new Cn.Cartesian3()),
        camPos,
      );
    } else if (mode === "close") {
      // CLOSE — body-frame three-quarter inspection. The inverse projection
      // includes longitudinal foreshortening, so nose-to-tail occupancy stays
      // within the declared target instead of collapsing in a tail-on view.
      const closeLengthM = props.contactEnvelope
        ? props.contactEnvelope.forwardExtentM +
          props.contactEnvelope.aftExtentM
        : chaseVehicleLengthM;
      const closeReferenceOffsetM = props.contactEnvelope
        ? (props.contactEnvelope.forwardExtentM -
            props.contactEnvelope.aftExtentM) /
          2
        : 0;
      const closeFrame = closeCameraCompositionM(closeLengthM, verticalFovRad);
      const closeForward = hasFinBodyFrame ? finBodyForward : heading;
      if (hasFinBodyFrame) {
        Cn.Cartesian3.clone(finBodySide, closeSide);
      } else {
        Cn.Cartesian3.cross(closeForward, enuUp, closeSide);
        if (Cn.Cartesian3.magnitude(closeSide) < 1e-6) {
          Cn.Cartesian3.cross(enuUp, Cn.Cartesian3.UNIT_Z, closeSide);
        }
        Cn.Cartesian3.normalize(closeSide, closeSide);
      }
      const closeUp = hasFinBodyFrame ? finBodyUp : enuUp;
      Cn.Cartesian3.add(
        p,
        Cn.Cartesian3.multiplyByScalar(
          closeForward,
          closeReferenceOffsetM,
          scratch,
        ),
        lookTarget,
      );
      Cn.Cartesian3.clone(lookTarget, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          closeForward,
          -closeFrame.backM,
          scratch,
        ),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(closeSide, closeFrame.sideM, scratch),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(closeUp, closeFrame.liftM, scratch),
        camPos,
      );
    } else if (mode === "fins") {
      // FINS — true-scale inspection of the active hinge station. The target
      // comes from the authored buildRocket hierarchy; the range comes from
      // its measured fin-set envelope, never from a mesh scale multiplier.
      const inspectionSpanM =
        props.finInspectionSpanM !== null &&
        Number.isFinite(props.finInspectionSpanM) &&
        props.finInspectionSpanM > 0
          ? props.finInspectionSpanM
          : Math.max(props.diameterM, 0.05);
      const finsRange = projectedVehicleStandoffM(
        inspectionSpanM,
        verticalFovRad,
        "fins",
      );
      const finsForward = hasFinBodyFrame ? finBodyForward : heading;
      const finsUp = hasFinBodyFrame ? finBodyUp : enuUp;
      if (hasFinBodyFrame) {
        Cn.Cartesian3.clone(finBodySide, finsSide);
      } else {
        Cn.Cartesian3.cross(finsForward, finsUp, finsSide);
        if (Cn.Cartesian3.magnitude(finsSide) < 1e-6) {
          Cn.Cartesian3.cross(finsUp, Cn.Cartesian3.UNIT_Z, finsSide);
        }
      }
      Cn.Cartesian3.normalize(finsSide, finsSide);
      Cn.Cartesian3.clone(lookTarget, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          finsForward,
          -finsRange * FINS_BACK_RATIO,
          scratch,
        ),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          finsSide,
          finsRange * FINS_SIDE_RATIO,
          scratch,
        ),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          finsUp,
          finsRange * FINS_LIFT_RATIO,
          scratch,
        ),
        camPos,
      );
    } else if (mode === "director") {
      // DIRECTOR — professional three-quarter tracking shot: behind, offset
      // to one side, lifted, and looking slightly ahead along the flight path.
      const rel = props.currentTimeS - trackStartT;
      const phase =
        (Number.isFinite(rel) ? rel : 0) * DIRECTOR_SIDE_SWAY_RATE_RAD_PER_S;
      const directorStandoffM = projectedVehicleStandoffM(
        chaseVehicleLengthM,
        verticalFovRad,
        "director",
      );
      const sideScale =
        directorStandoffM *
        (DIRECTOR_SIDE_BASE_RATIO + Math.sin(phase) * DIRECTOR_SIDE_SWAY_RATIO);
      Cn.Cartesian3.cross(heading, enuUp, directorSide);
      if (Cn.Cartesian3.magnitude(directorSide) < 1e-6) {
        Cn.Cartesian3.cross(enuUp, Cn.Cartesian3.UNIT_Z, directorSide);
      }
      Cn.Cartesian3.normalize(directorSide, directorSide);
      Cn.Cartesian3.multiplyByScalar(
        heading,
        -directorStandoffM * DIRECTOR_STANDOFF_RATIO,
        camPos,
      );
      Cn.Cartesian3.add(p, camPos, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(directorSide, sideScale, scratch),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          enuUp,
          directorStandoffM * liftRatio * DIRECTOR_LIFT_RATIO,
          scratch,
        ),
        camPos,
      );
      Cn.Cartesian3.add(
        lookTarget,
        Cn.Cartesian3.multiplyByScalar(
          heading,
          directorStandoffM * DIRECTOR_LOOK_AHEAD_RATIO,
          scratch,
        ),
        lookTarget,
      );
      Cn.Cartesian3.add(
        lookTarget,
        Cn.Cartesian3.multiplyByScalar(
          enuUp,
          directorStandoffM * liftRatio * DIRECTOR_LOOK_UP_RATIO,
          scratch,
        ),
        lookTarget,
      );
    } else if (mode === "flyby") {
      // FLYBY — environmental/context shot. Its dedicated projected-size
      // stand-off keeps a tactical rocket modest against city-scale terrain;
      // Chase's tight inspection distance is never reused here.
      const rel = props.currentTimeS - trackStartT;
      const phase =
        (Number.isFinite(rel) ? rel : 0) * FLYBY_SIDE_SWAY_RATE_RAD_PER_S;
      const flybyStandoffM = projectedVehicleStandoffM(
        chaseVehicleLengthM,
        verticalFovRad,
        "flyby",
      );
      const sideScale =
        flybyStandoffM *
        (FLYBY_SIDE_RATIO + Math.sin(phase) * FLYBY_SIDE_SWAY_RATIO);
      Cn.Cartesian3.cross(heading, enuUp, flybySide);
      if (Cn.Cartesian3.magnitude(flybySide) < 1e-6) {
        Cn.Cartesian3.cross(enuUp, Cn.Cartesian3.UNIT_Z, flybySide);
      }
      Cn.Cartesian3.normalize(flybySide, flybySide);
      Cn.Cartesian3.multiplyByScalar(
        heading,
        -flybyStandoffM * FLYBY_BACK_RATIO,
        camPos,
      );
      Cn.Cartesian3.add(p, camPos, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(flybySide, sideScale, scratch),
        camPos,
      );
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(
          enuUp,
          flybyStandoffM * FLYBY_LIFT_RATIO,
          scratch,
        ),
        camPos,
      );
      Cn.Cartesian3.add(
        lookTarget,
        Cn.Cartesian3.multiplyByScalar(
          heading,
          flybyStandoffM * FLYBY_LOOK_AHEAD_RATIO,
          scratch,
        ),
        lookTarget,
      );
      Cn.Cartesian3.add(
        lookTarget,
        Cn.Cartesian3.multiplyByScalar(
          enuUp,
          flybyStandoffM * FLYBY_LOOK_UP_RATIO,
          scratch,
        ),
        lookTarget,
      );
    } else {
      // CHASE (default) — close behind the vehicle along its motion + above.
      Cn.Cartesian3.multiplyByScalar(heading, -chaseStandoffM, camPos);
      Cn.Cartesian3.add(p, camPos, camPos);
      Cn.Cartesian3.add(
        camPos,
        Cn.Cartesian3.multiplyByScalar(enuUp, chaseLiftM, scratch),
        camPos,
      );
    }

    Cn.Cartesian3.subtract(lookTarget, camPos, directionDelta);
    if (Cn.Cartesian3.magnitude(directionDelta) < 1e-6) {
      Cn.Cartesian3.clone(heading, directionDelta);
    }
    const direction = Cn.Cartesian3.normalize(directionDelta, desiredDirection);
    const activeCameraUpHint = hasTargetCameraPose ? cameraUpHint : enuUp;
    orthonormalCameraUp(direction, activeCameraUpHint, cameraUp);
    const desiredCameraPoseChanged =
      !hasStableCameraPose ||
      !Cn.Cartesian3.equalsEpsilon(
        camPos,
        lastCamPos,
        0,
        CAMERA_POSITION_STABILITY_EPSILON_M,
      ) ||
      !Cn.Cartesian3.equalsEpsilon(
        direction,
        lastDirection,
        0,
        CAMERA_BASIS_STABILITY_EPSILON,
      ) ||
      !Cn.Cartesian3.equalsEpsilon(
        cameraUp,
        lastUp,
        0,
        CAMERA_BASIS_STABILITY_EPSILON,
      );
    if (desiredCameraPoseChanged) {
      viewer.camera.setView({
        destination: camPos,
        orientation: { direction, up: cameraUp },
      });
      Cn.Cartesian3.clone(camPos, lastCamPos);
      Cn.Cartesian3.clone(direction, lastDirection);
      Cn.Cartesian3.clone(cameraUp, lastUp);
      hasStableCameraPose = true;
    } else if (
      cameraTargetLockNeedsRefresh(
        viewer.camera.positionWC,
        viewer.camera.directionWC,
        lookTarget,
        CAMERA_BASIS_STABILITY_EPSILON,
      )
    ) {
      // Cesium's terrain-collision controller may lift the camera after our
      // `setView`. Preserve that safe live position, but recompute orientation
      // from it so the vehicle cannot leave a paused Follow/Chase frame.
      const targetDirection = cameraTargetDirection(
        viewer.camera.positionWC,
        lookTarget,
      );
      Cn.Cartesian3.fromElements(
        targetDirection.x,
        targetDirection.y,
        targetDirection.z,
        liveTargetDirection,
      );
      orthonormalCameraUp(liveTargetDirection, activeCameraUpHint, cameraUp);
      Cn.Cartesian3.clone(viewer.camera.positionWC, safeCamPos);
      viewer.camera.setView({
        destination: safeCamPos,
        orientation: { direction: liveTargetDirection, up: cameraUp },
      });
    }
  };
  viewer.scene.preRender.addEventListener(onPreRender);

  // ── Camera-sync emitter — runs EVERY frame (auto AND free modes) so the
  //    Three.js overlay always copies the LIVE Cesium camera. Reads the actual
  //    camera (positionWC/directionWC/upWC) + the vehicle, projects the offset
  //    + look basis into the vehicle's ENU frame, and emits. This is what keeps
  //    ONE camera + ONE path even when the user drags the free camera. ─────────
  onPreRenderSync = () => {
    if (!viewer || !Cesium || !rocketEntity || !baseEpoch) return;
    const Cn = Cesium;
    const t = viewer.clock.currentTime;
    const p = rocketEntity.position?.getValue(
      t,
      chaseVehiclePos.v ?? new Cn.Cartesian3(),
    );
    if (!p) return;
    Cn.Transforms.eastNorthUpToFixedFrame(p, Cn.Ellipsoid.WGS84, enuMat);
    Cn.Matrix4.getMatrix3(enuMat, enuRot);
    Cn.Matrix3.transpose(enuRot, enuRotInv);
    Cn.Cartesian3.subtract(viewer.camera.positionWC, p, relCam);
    projectToEnu(relCam, enuVec);
    const camE = enuVec.x;
    const camN = enuVec.y;
    const camU = enuVec.z;
    Cn.Cartesian3.clone(viewer.camera.directionWC, camDir);
    projectToEnu(camDir, enuVec);
    const dirE = enuVec.x;
    const dirN = enuVec.y;
    const dirU = enuVec.z;
    Cn.Cartesian3.clone(viewer.camera.upWC, camUpV);
    projectToEnu(camUpV, enuVec);
    const upE = enuVec.x;
    const upN = enuVec.y;
    const upU = enuVec.z;
    const fovY = cameraVerticalFovRad();
    cameraSyncFrameId += 1;
    emit("camera-sync", {
      camEast: camE,
      camNorth: camN,
      camUp: camU,
      dirEast: dirE,
      dirNorth: dirN,
      dirUp: dirU,
      upEast: upE,
      upNorth: upN,
      upUp: upU,
      fovYRad: fovY,
      frameId: cameraSyncFrameId,
    });
  };
  viewer.scene.postRender.addEventListener(onPreRenderSync);
}

function removeChaseCamera(): void {
  if (viewer && onPreRender) {
    try {
      viewer.scene.preRender.removeEventListener(onPreRender);
    } catch {
      /* viewer may be gone */
    }
  }
  if (viewer && onPreRenderSync) {
    try {
      viewer.scene.postRender.removeEventListener(onPreRenderSync);
    } catch {
      /* viewer may be gone */
    }
  }
  onPreRender = null;
  onPreRenderSync = null;
}

function applyTracking(): void {
  if (props.follow) {
    installChaseCamera();
  } else {
    removeChaseCamera();
  }
}

function syncClockToScrubber(): void {
  if (!viewer || !Cesium || !baseEpoch) return;
  const C = Cesium;
  const rel = props.currentTimeS - trackStartT;
  scratchTime = C.JulianDate.addSeconds(
    baseEpoch,
    Number.isFinite(rel) ? rel : 0,
    scratchTime ?? new C.JulianDate(),
  );
  viewer.clock.currentTime = scratchTime.clone();
  // Force a render tick so the tracked camera + path update immediately even
  // though `shouldAnimate` is false (scrubber-driven, not Cesium-driven).
  viewer.scene.requestRender?.();
}

function clearEntities(): void {
  stopInitialTileReadiness();
  for (const e of [
    rocketEntity,
    trailEntity,
    launcherEntity,
    launchEntity,
    targetEntity,
    ...targetAccuracyEntities,
  ]) {
    if (e && viewer) {
      try {
        viewer.entities.remove(e);
      } catch {
        /* viewer may be gone */
      }
    }
  }
  rocketEntity = null;
  trailEntity = null;
  launcherEntity = null;
  launchEntity = null;
  targetEntity = null;
  targetAccuracyEntities.length = 0;
  chaseVelocity = null;
  targetCameraLaunchLookAt.v = null;
  visualContactOffsets.value = [];
}

async function onReady(v: import("cesium").Viewer): Promise<void> {
  viewer = v;
  Cesium = viewerRef.value?.getCesium() ?? null;
  viewer.scene.screenSpaceCameraController.enableInputs =
    props.cameraMode === "free" || !props.follow;
  ready.value = true;
  await buildScene();
}

// Rebuild when the trajectory or launch site changes.
watch(
  () =>
    [
      props.samples,
      props.launchSite,
      props.modelUrl,
      props.launcherModelUrl,
      props.axisConvention,
      props.anchorLaunchToTerrain,
      latestTerrainStatus.value.state,
      latestTerrainStatus.value.source,
      props.lengthM,
      props.diameterM,
      props.contactEnvelope?.forwardExtentM,
      props.contactEnvelope?.aftExtentM,
      props.contactEnvelope?.radialExtentM,
      props.targetAccuracy?.centre.latDeg,
      props.targetAccuracy?.centre.lonDeg,
      props.targetAccuracy?.centre.altM,
      props.targetAccuracy?.centre.altitudeMode,
      props.targetAccuracy?.physicalRadiusM,
      props.targetAccuracy?.requiredAccuracyRadiusM,
      props.targetAccuracy?.physicalHit,
      props.targetAccuracy?.accuracyGatePassed,
      props.worldOnly,
    ] as const,
  () => {
    if (!ready.value) return;
    vehicleRepresentation.value = props.modelUrl
      ? "checking-model"
      : "geometry-unavailable";
    launcherRepresentation.value = props.launcherModelUrl
      ? "checking-model"
      : "none";
    removeChaseCamera();
    clearEntities();
    void buildScene();
  },
  { flush: "post" },
);

// Follow toggle + camera mode — start/stop the chase camera + toggle Cesium's
// own input controls (only enabled in 'free' mode).
watch(
  () => [props.follow, props.cameraMode] as const,
  () => {
    applyTracking();
    if (viewer) {
      const free = props.cameraMode === "free" || !props.follow;
      viewer.scene.screenSpaceCameraController.enableInputs = free;
      if (rocketEntity?.point && Cesium) {
        rocketEntity.point.show = new Cesium.ConstantProperty(
          vehicleRepresentation.value === "geometry-unavailable" ||
            props.cameraMode !== "close",
        );
      }
      if (rocketEntity?.label && Cesium) {
        rocketEntity.label.show = new Cesium.ConstantProperty(
          vehicleRepresentation.value === "geometry-unavailable" ||
            props.cameraMode !== "close",
        );
      }
      viewer.scene.requestRender?.();
    }
  },
  { immediate: false },
);

// Scrubber → Cesium clock.
watch(
  () => props.currentTimeS,
  () => syncClockToScrubber(),
);

watch(
  () => props.finDeflections,
  () => viewer?.scene.requestRender?.(),
  { deep: true },
);

onBeforeUnmount(() => {
  sceneBuildRevision += 1;
  stopInitialTileReadiness();
  removeChaseCamera();
  clearEntities();
  viewer = null;
  Cesium = null;
});
</script>

<template>
  <section
    class="relative h-full min-h-0 overflow-hidden bg-black"
    data-testid="preview-cinematic-cesium"
    :data-launcher-representation="launcherRepresentation"
    :data-vehicle-representation="vehicleRepresentation"
    :style="{ height: props.height }"
  >
    <CesiumViewer
      ref="viewerRef"
      :anchor="anchorForViewer"
      :height="props.height"
      :camera-distance="9000"
      :maximum-screen-space-error="cinemaMaximumScreenSpaceError"
      :max-resolution-scale="graphicsSettings.features.value.maxDpr"
      scene3-d-only
      :order-independent-translucency="false"
      request-render-mode
      depth-test-against-terrain
      :show-terrain-status="false"
      @terrain-status="onTerrainStatus"
      @ready="onReady"
    />

    <TargetAccuracyReadout
      v-if="props.targetAccuracy && props.showTargetAccuracyReadout"
      :view="props.targetAccuracy"
    />

    <div
      v-if="targetCameraUnavailable"
      class="pointer-events-none absolute left-3 top-3 z-20 rounded-md border border-warning/40 bg-graphite/85 px-2.5 py-1 font-mono text-3xs text-warning backdrop-blur-md"
      data-testid="preview-cinematic-cesium-target-camera-unavailable"
      role="status"
    >
      {{ TARGET_CAMERA_UNAVAILABLE_TEXT }}
    </div>

    <div
      v-if="
        !props.worldOnly && vehicleRepresentation === 'geometry-unavailable'
      "
      class="pointer-events-none absolute left-3 top-12 z-20 rounded-md border border-warning/40 bg-graphite/90 px-2.5 py-1 font-mono text-3xs text-warning backdrop-blur-md"
      data-testid="preview-cinematic-cesium-vehicle-geometry-unavailable"
      role="status"
    >
      Vehicle geometry unavailable · no substitute rendered
    </div>

    <div
      v-if="!initialSceneReady && !buildError"
      class="pointer-events-none absolute left-1/2 top-12 z-20 flex max-w-[min(200px,40vw)] -translate-x-1/2 items-center gap-2 rounded-md border border-line/70 bg-graphite/80 px-3 py-2 text-text-muted shadow-lg backdrop-blur-md"
      data-testid="preview-cinematic-cesium-initial-tiles"
      role="status"
      aria-live="polite"
    >
      <span
        class="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-cyan"
      />
      <span class="truncate font-mono text-2xs">{{
        initialTileReadinessText
      }}</span>
    </div>

    <div
      class="absolute right-3 top-3 z-20 flex flex-col items-end gap-1.5"
      data-testid="preview-cinematic-cesium-scene-info-zone"
    >
      <button
        type="button"
        class="pointer-events-auto inline-flex h-7 items-center rounded-md border border-white/10 bg-graphite/80 px-2.5 font-mono text-3xs text-text-secondary backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
        data-testid="preview-cinematic-cesium-scene-info-toggle"
        aria-controls="preview-cinematic-cesium-scene-info"
        :aria-expanded="sceneInfoOpen"
        @click="sceneInfoOpen = !sceneInfoOpen"
      >
        Scene info
      </button>

      <div
        v-if="sceneInfoOpen"
        id="preview-cinematic-cesium-scene-info"
        class="pointer-events-none flex max-w-[min(360px,80vw)] flex-col items-end gap-1.5"
        data-testid="preview-cinematic-cesium-scene-info"
      >
        <div
          v-if="terrainNote"
          class="rounded-md border border-line/70 bg-graphite/80 px-2.5 py-1 font-mono text-2xs text-text-muted backdrop-blur"
          data-testid="preview-cinematic-cesium-terrain-note"
        >
          {{ terrainNote }}
        </div>

        <div
          v-if="externalTerrainAnchorDisclosure"
          class="rounded-md border border-warning/40 bg-graphite/85 px-2.5 py-1 font-mono text-2xs text-warning backdrop-blur"
          data-testid="preview-cinematic-cesium-external-anchor-approximation"
        >
          {{ externalTerrainAnchorDisclosure }}
        </div>

        <div
          v-if="!props.worldOnly"
          class="rounded-md border border-line/70 bg-graphite/80 px-2.5 py-1 font-mono text-2xs text-text-muted backdrop-blur"
          data-testid="preview-cinematic-cesium-vehicle-representation"
          :data-representation="vehicleRepresentation"
        >
          {{ vehicleRepresentationText }}
        </div>

        <div
          v-if="verticalReferenceText"
          class="rounded-md border border-line/70 bg-graphite/80 px-2.5 py-1 font-mono text-2xs text-text-muted backdrop-blur"
          data-testid="preview-cinematic-cesium-vertical-reference"
          title="PAD REL is the HUD ALT (height relative to the launch pad); HAE and MSL are absolute source-backed heights."
        >
          {{ verticalReferenceText }}
        </div>

        <div
          v-if="Math.abs(currentGroundContactOffsetM) > 0.0001"
          class="rounded-md border border-warning/40 bg-graphite/85 px-2.5 py-1 font-mono text-2xs text-warning backdrop-blur"
          data-testid="preview-cinematic-cesium-ground-contact-reference"
          title="The trail and HUD remain the raw CG/reference trajectory. Only the finite vehicle mesh is lifted enough to prevent terrain penetration."
        >
          CG track · finite-body contact {{ currentGroundContactOffsetText }} m
        </div>
      </div>
    </div>

    <div
      v-if="buildError"
      class="absolute bottom-3 left-3 right-3 rounded-md border border-warning/40 bg-warning/[0.08] px-3 py-2 font-mono text-2xs text-warning"
      data-testid="preview-cinematic-cesium-error"
    >
      Cinema paused: {{ buildError }}
    </div>
  </section>
</template>
