<script setup lang="ts">
/**
 * Stage 4.4 — Cinema (DESIGN_VISION §6 · Mode 4 X-Plane-like).
 *
 * Cinematic 3D replay of the trajectory. Camera follows the rocket with a
 * configurable orbit lag; scene is the JIHAD `RocketComposer` rocket flying
 * along the precomputed telemetry. HUD overlay shows live altitude, speed,
 * G-load, attitude, and a phase marker.
 *
 * Reuses Three.js (already a dependency) — no new heavy import.
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import type * as THREE from "three";
// J-CINEMA-HYBRID — runtime THREE (lights) + a neutral sky IBL for the
// transparent-over-Cesium lighting. `ThreeNS` avoids clashing with the
// type-only `THREE` alias used throughout this file.
import * as ThreeNS from "three";
import { buildSkyEnvironment } from "@/lib/three/lighting/proceduralSky";
import {
  setModelQuaternionFromBodyToLaunchNed,
  setModelQuaternionFromNedEuler,
} from "@/lib/three/modelAttitude";
import { t } from "@/i18n/useI18n";

import { useGraphicsSettings } from "@/composables/useGraphicsSettings";
// J-R7.FINDING6 (Rule #15 + #23) — shared scrubber-index resolver.
// Pre-fix: `t / 0.05` + `Math.round(scrubberT / 0.05)` hardcoded a 50ms
// spacing that silently drifted whenever a run used `history_min_dt !=
// 0.05`. Affects the lerp-interpolated `currentSample` (HUD) AND the
// trail-emission catch-up loop AND the slider step.
import { bracketSampleIndices } from "@/lib/telemetry-index";
import { FileText, Wind, X } from "lucide-vue-next";
import SimHud from "@/components/playground/SimHud.vue";
import ExternalFlightImporter from "@/components/playground/ExternalFlightImporter.vue";
import PreviewCinematic from "@/components/preview/PreviewCinematic.vue";
// J-CINEMA-CESIUM — georeferenced Cesium replay world (satellite imagery,
// physical sky, and local 3D terrain when installed). It is Cinema's sole
// world authority; Three.js is only the transparent vehicle/effects layer.
import PreviewCinematicCesium, {
  type CesiumCameraSyncFrame,
} from "@/components/preview/PreviewCinematicCesium.vue";
import type { CesiumTerrainStatus } from "@/lib/cesium/systemTerrain";
import PreviewMultiView from "@/components/preview/PreviewMultiView.vue";
import TargetAccuracyReadout from "@/components/preview/TargetAccuracyReadout.vue";
import {
  usePreviewCinematicSceneLifecycle,
  type PreviewCinematicSceneSetupContext,
} from "@/components/preview/usePreviewCinematicSceneLifecycle";
import { usePreviewCinematicComposer } from "@/components/preview/usePreviewCinematicComposer";
import {
  buildPreviewCinematicThreeScene,
  type BuiltPreviewCinematicThreeScene,
} from "@/components/preview/usePreviewCinematicThreeScene";
import {
  buildPreviewCinematicEffectsScene,
  type BuiltPreviewCinematicEffectsScene,
} from "@/components/preview/usePreviewCinematicEffectsScene";
import { usePreviewTimeCursor } from "@/composables/usePreviewTimeCursor";
import { CachedTrajectorySource } from "@/lib/preview/cachedTrajectorySource";
import { targetAccuracyFromRunMetadata } from "@/lib/targetAccuracyRings";
import { stage4ReplayLabel } from "@/lib/preview/stage4ReplayLabel";
import CameraModeToggle from "@/components/playground/CameraModeToggle.vue";
import { telemetrySampleToSnapshot } from "@/components/playground/useSimHud";
import {
  flightPhaseLabel,
  phaseStringToInt,
} from "@/components/playground/useSimHud";
import CrashSummaryPanel from "@/components/playground/CrashSummaryPanel.vue";
import RunStalenessBanner from "@/components/verify/RunStalenessBanner.vue";
import RunVehicleMismatchBanner from "@/components/verify/RunVehicleMismatchBanner.vue";
import VisualPhysicsDecouplingBanner from "@/components/verify/VisualPhysicsDecouplingBanner.vue";
// J-GNC-SURFACE Work B — post-run sidecar reports + history curves. Both
// self-hide when their data is absent (Rule #36), so they add nothing to
// the Cinema surface until a run resolves.
import RunReportPanels from "@/components/verify/RunReportPanels.vue";
import RunHistoryCharts from "@/components/verify/RunHistoryCharts.vue";
import RunEnvelopeCharts from "@/components/verify/RunEnvelopeCharts.vue";
import CinemaProgressionDock from "@/components/wizard/CinemaProgressionDock.vue";
import { SOURCE_TAG } from "@/lib/runSourceTag";
// J-STAGE4-LIVE.RETIRE — `WasmAeroOverrides` type unused (the aero
// override fetch system is gone with `useSimLoop`).
// J-STAGE4-LIVE.RETIRE — `useSimLoop` import deleted. The WASM-driven
// live loop is no longer mounted; Cinema is replay-only since
// J-STAGE4-LIVE.1, so the `live` instance, the 2 reactive watchers,
// and the `aeroOverride` system are all dead code we remove here. The
// `playRef` (replay scrubber play/pause via parent watcher) carries
// the only remaining play/pause discipline.
import { useSimStore } from "@/stores/useSimStore";
import { useSoundStore } from "@/stores/useSoundStore";
// J-STAGE4-LIVE.RETIRE — `fetchWasmAeroConfig` + `wasmAeroConfigToOverrides`
// dropped (WASM-aero override system was a `useSimLoop`-only feature,
// and `useSimLoop` is gone).
import { vehicleDraftToDesignSpec } from "@/composers/draftToDesignSpec";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useRocketStore } from "@/stores/useRocketStore";
import {
  buildPreviewCinematicVehicleScene,
  measurePreviewCinematicRocketReferenceGeometry,
  exportPreviewCinematicRocketGlbUrl,
  exportPreviewCinematicStageGlbVariants,
  exportPreviewCinematicLauncherGlbUrl,
  measurePreviewCinematicControlSurfaceGeometry,
  resolvePreviewCinematicLauncherSelection,
  setPreviewCinematicVehicleLayerVisible,
  type BuiltPreviewCinematicVehicleScene,
  type PreviewCinematicRocketReferenceGeometry,
  type PreviewCinematicControlSurfaceGeometry,
  type PreviewCinematicLauncherSelection,
  type PreviewCinematicStageModelVariant,
} from "@/components/preview/usePreviewCinematicVehicleScene";
import type { VehicleGroundContactEnvelope } from "@/lib/cesium/vehicleGroundContact";
import { createPreviewCinematicReplayFrameDriver } from "@/components/preview/usePreviewCinematicReplayFrame";
import type { CinemaCameraMode } from "@/components/preview/usePreviewCinematicCameraFrame";
import { createPreviewCinematicEffectsFrameDriver } from "@/components/preview/usePreviewCinematicEffectsFrame";
import { createPreviewCinematicCrashFrameDriver } from "@/components/preview/usePreviewCinematicCrashFrame";
import { createPreviewCinematicFinFrameDriver } from "@/components/preview/usePreviewCinematicFinFrame";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useToastStore } from "@/stores/useToastStore";
import { freshLaunchSiteSpec } from "@/types/simulationScenario";
import { resolveReplayLaunchSite } from "@/lib/cesium/replayLaunchSite";
import {
  replayAxisCorrectionQuaternion,
  type ReplayAxisConvention,
} from "@/lib/replayAxisConvention";

type CinematicBuiltRocket = NonNullable<
  BuiltPreviewCinematicVehicleScene["built"]
>;
type CinematicTrail = BuiltPreviewCinematicEffectsScene["trail"];
type CinematicParticles = BuiltPreviewCinematicEffectsScene["particles"];
type CinematicExhaustPlume = BuiltPreviewCinematicEffectsScene["exhaustPlume"];
type CinematicEngineGlow = BuiltPreviewCinematicEffectsScene["engineGlow"];
type CinematicEngineThrustSound =
  BuiltPreviewCinematicEffectsScene["engineThrustSound"];
type CinematicSonicCone = BuiltPreviewCinematicEffectsScene["sonicCone"];
type CinematicHeatShimmer = BuiltPreviewCinematicEffectsScene["heatShimmer"];

const sim = useSimStore();
const mission = useSimulationScenarioStore();
const toast = useToastStore();

const vehicle = useVehicleStore();
const rocketStore = useRocketStore();
const sound = useSoundStore(); // J-CINEMA.4.2 — global mute = impact-audio opt-out

// External recordings do not carry a trustworthy render mesh. Their explicit
// importer choice is snapshotted into the replay source and never aliases the
// mutable Stage 1 draft.
const externalReplayOriginLabel = computed(() =>
  sim.externalReplaySource?.geodeticOrigin === "mission-rebased"
    ? t("cinemaBody.externalOriginMission")
    : t("cinemaBody.externalOriginRecorded"),
);
const cinematicVehicleDraft = computed(
  () =>
    sim.externalReplaySource?.visualSelection.draft ??
    sim.lastRunSnapshot?.vehicleDraftAtRun ??
    vehicle.draft,
);
const replayAxisConvention = computed<ReplayAxisConvention>(
  () => sim.externalReplaySource?.visualSelection.axisConvention ?? "ned-frd",
);
const replayAxisConventionLabel = computed(() =>
  replayAxisConvention.value === "ned-frd"
    ? t("cinemaBody.externalAxisNedFrd")
    : t("cinemaBody.externalAxisReverse"),
);
const externalVisualDisclosure = computed(() => {
  const selection = sim.externalReplaySource?.visualSelection;
  if (!selection) return "";
  return `${t("cinemaBody.externalDisplayModel")}: ${selection.label} — ${t("cinemaBody.externalNotEmbedded")} · ${replayAxisConventionLabel.value}`;
});
const cinematicLauncherSelection = computed<PreviewCinematicLauncherSelection>(
  () =>
    sim.externalReplaySource
      ? sim.lastRunSnapshot
        ? resolvePreviewCinematicLauncherSelection({
            runSnapshot: sim.lastRunSnapshot,
            liveLaunchMode: null,
          })
        : { archetype: null, explicitConfig: undefined, source: "run_snapshot" }
      : resolvePreviewCinematicLauncherSelection({
          runSnapshot: sim.lastRunSnapshot,
          liveLaunchMode: mission.draft.launchMode,
        }),
);

// A fresh/re-imported run can arrive while Cinema is already mounted. Keying
// the canvas host by exact run identity makes the lifecycle dispose the stale
// scene and rebuild its rocket + launcher from the new snapshot.
const cinemaVisualIdentity = computed(() => {
  if (sim.externalReplaySource) {
    const visual = sim.externalReplaySource.visualSelection;
    return `external-${sim.lastRunSnapshot?.requestHash ?? "no-snapshot"}-${visual.source}-${visual.id ?? "current"}-${sim.externalReplaySource.label}`;
  }
  const snapshot = sim.lastRunSnapshot;
  if (snapshot) return `run-${snapshot.requestHash}`;
  const selection = cinematicLauncherSelection.value;
  return `legacy-${selection.archetype ?? "none"}-${JSON.stringify(
    selection.explicitConfig ?? {},
  )}`;
});

// J-STAGE4-LIVE.RETIRE — `designSpec` is kept for the 3D mesh builder
// (it still needs the geometry spec). The WASM
// aero override fetch system (the `aeroOverride` ref, the
// `loadAeroForCloneSource` helper, the `aeroFetchInFlightFor`
// guard, and the `vehicle.draft.cloneSource` watcher) is deleted —
// they fed `useSimLoop`, and the in-browser sim is gone (Cinema is
// replay-only since J-STAGE4-LIVE.1, so the server's `/api/runs` is
// the single physics engine, Rule #85 + #51 single-source closure).
//
// `aeroReachesSim` is replaced with a constant `false` — see the
// `bannerVariant` simplification below. The Rule #85 advisory banner
// self-hides via `visualPhysicsDecoupled` which is now constant false
// (no WASM sim ⇒ no decoupling source).
const designSpec = computed(() =>
  vehicleDraftToDesignSpec(cinematicVehicleDraft.value),
);

const plumeThrustRefN = computed(() => {
  let maxThrustN = 0;
  for (const sample of sim.telemetry?.samples ?? []) {
    const thrustN = sample.thrust;
    if (Number.isFinite(thrustN) && thrustN > maxThrustN) {
      maxThrustN = thrustN;
    }
  }
  return maxThrustN > 0 ? maxThrustN : FALLBACK_PLUME_THRUST_REF_N;
});

/**
 * J-CINEMA.RERUN-FIX (2026-06-17) — Rule #73 (Run-Result Identity Binding)
 * remediation. The staleness / vehicle-mismatch banners fire a "Re-run"
 * button when the operator has edited the vehicle or mission since the last
 * run. The pre-fix handler pushed a retired `stage4.run` route name that NO
 * LONGER EXISTS: Stage 4.1 Run was removed and Cinema (`stage.simulate.
 * cinema`) is now the SOLE run surface (the old simulate sub-pages redirect
 * here). So the button navigated nowhere (vue-router throws on an unknown
 * named route) and the operator was stranded with a stale result and no
 * working remediation. Cinema IS the trigger now, so re-run in place — the
 * SAME `sim.startMockRun()` path the on-mount auto-run uses. Rule #13
 * fail-loud: a failed run sets `sim.draft.lastError`, surfaced by the
 * existing `RunStalenessBanner` / `!hasData` block (same swallow as the
 * on-mount auto-run), so no silent fallback.
 */
async function onRerunRequested(): Promise<void> {
  try {
    await sim.startMockRun();
  } catch {
    // Store sets `sim.draft.lastError`; the existing banner stack surfaces
    // it. Catch so an uncaught rejection doesn't bubble out of the handler.
  }
}

async function returnToMissionSimulation(): Promise<void> {
  await onRerunRequested();
}

/**
 * J-R7.RULE85.INFRA.1 (Rule #85 §Pattern 3 advisory_only) — the
 * Visual-Physics decoupling banner fires only in Live mode. Replay
 * mode is unaffected because the REST telemetry IS the user's
 * vehicle (verified by Page 4.5 Review's mount path + the existing
 * Rule #36 truth-source tags on `meta.maxG` / `meta.apogee_m` /
 * `meta.max_q_pa`).
 *
 * J-CINEMA.1.1-AERO-C — the banner now disambiguates three coupling
 * states via the `variant` prop:
 *
 *   1. NONE (banner hidden) — both spec + catalog aero reach the sim
 *      ⇒ Cinema Live ↔ /api/runs KPI parity (the AERO-C closure for
 *      saved vehicles).
 *
 *   2. 'scalars_only' — spec reaches the sim (user's scalars apply)
 *      but the aero stays synthetic. Common case for UNSAVED drafts
 *      (no cloneSource, no catalog aero to fetch). Operator action:
 *      save the vehicle.
 *
 *   3. 'decoupled' — neither spec nor aero reach the sim (incomplete
 *      draft → default factory rocket). Catastrophic-identity case
 *      from F-EXPERT-1 that originally founded the banner.
 *
 *   4. 'aero_fetch_failed' — spec reaches the sim but the catalog
 *      aero fetch returned an error (404 / 422 / 503). Different
 *      remediation than 'scalars_only' (the operator already saved;
 *      the server is the issue).
 */
type DecouplingVariant =
  | "none"
  | "decoupled"
  | "scalars_only"
  | "aero_fetch_failed";

type PreviewCinematicHandle = {
  getCanvasElement: () => HTMLCanvasElement | null;
};

/**
 * True iff the operator selected a cataloged vehicle and the aero
 * fetch returned an error (vs. simply not having a cloneSource).
 * J-STAGE4-LIVE.RETIRE — the variant computed is collapsed to a
 * constant `'none'` because:
 *   * Cinema is replay-only (`cinemaMode` is the literal `'replay'`
 *     since J-STAGE4-LIVE.1).
 *   * The WASM aero override system is deleted (no `useSimLoop`,
 *     no `aeroOverride` ref, no fetch helper). `aeroReachesSim` is
 *     constant false, `aeroFetchFailed` is constant false.
 *
 * Rule #85 visual-physics coupling: closed by REMOVING the divergence
 * source (Cinema reads the server's `/api/runs` telemetry, the same
 * source as the GNC Live Lab + Stage 5 Verify — single physics
 * engine). `visualPhysicsDecoupled` therefore evaluates to `false`
 * forever, so the `VisualPhysicsDecouplingBanner` mount in the
 * template self-hides through its `:active` prop.
 */
const bannerVariant = computed<DecouplingVariant>(() => "none");

const visualPhysicsDecoupled = computed(() => bannerVariant.value !== "none");
// J-EXPERT-D2.RULE88 — Rule #88 source-badge computed lives further
// down in this file, just after `hudSnapshot` is defined (line ~850),
// so the `if (!hudSnapshot.value)` short-circuit reads a defined ref.

const cinematicRef = ref<PreviewCinematicHandle | null>(null);
const canvasEl = computed(() => cinematicRef.value?.getCanvasElement() ?? null);
const replaySourceTitle = computed(() => {
  const source = sim.externalReplaySource;
  if (!source) {
    return sim.lastRunSnapshot?.vehicleIdAtRun
      ? "Signed mission simulation"
      : "Current mission simulation";
  }
  if (source.kind === "gnc-design") {
    return `GNC DESIGN REPLAY · SIMULATION ONLY · ${source.label}`;
  }
  return `${t("cinemaBody.externalRecording")} · ${source.label}`;
});
const cachedPreviewSource = computed(() => {
  if (!sim.telemetry) return null;
  // GAP-29/30 — the label must not claim "verified run" once the result is
  // stale (vehicle / mission edited since the run, or the stage was opened by
  // a direct link with prerequisites now invalid so a fresh run can't be
  // reproduced). `runResultIsStale` is the SAME reactive predicate the
  // <RunStalenessBanner> reads (Rule #73), so the label + banner agree.
  return CachedTrajectorySource.fromDataset(sim.telemetry, {
    label: sim.externalReplaySource
      ? replaySourceTitle.value
      : stage4ReplayLabel(sim.runResultIsStale),
  });
});
// Target geometry + verdicts stay bound to the immutable run dataset. Never
// read the live mission draft here: a post-run edit must not relabel a replay.
const simulationTargetAccuracy = computed(() =>
  targetAccuracyFromRunMetadata(cachedPreviewSource.value?.metadata),
);
const previewTimeRange = computed(() => ({
  start_s: cachedPreviewSource.value?.timeRange.start_s ?? 0,
  end_s: cachedPreviewSource.value?.timeRange.end_s ?? 0,
}));
const previewCursor = usePreviewTimeCursor({
  timeRange: previewTimeRange,
  resumeOnRangeExpand: false,
});
const playing = previewCursor.isPlaying;
const playSpeed = previewCursor.playSpeed;

watch(previewCursor.currentSimTime, (t_s) => {
  if (Math.abs(sim.scrubberT - t_s) > 1e-6) {
    sim.setScrubberT(t_s);
  }
});

watch(
  () => sim.scrubberT,
  (t_s) => {
    if (Math.abs(previewCursor.currentSimTime.value - t_s) > 1e-6) {
      previewCursor.seek(t_s);
    }
  },
);

watch(playing, (isPlaying) => {
  if (isPlaying) {
    void engineThrustSound?.prime(!sound.muted);
  } else {
    engineThrustSound?.stop();
  }
});

// J-CINEMA.THEATER (2026-06-17; always-on revised 2026-07-02) — Cinema now
// always fills the PreviewMultiView foreground display. It does not leave the
// display surface, and it is no longer a user-toggleable mode. HUD, camera
// modes, and transport remain inside that filled display. The shared cinematic
// lifecycle watches the canvas parent (the stage <section>), so the renderer +
// camera aspect re-fit automatically when the section grows/shrinks — no manual
// resize() needed.
const theater = ref(true);
const cinemaHudCollapsed = ref(false);
const cinemaStageRef = ref<HTMLElement | null>(null);
const cinemaImmersiveHeight = ref("calc(100vh - 40px)");
/** J-REPORT-DISP Work B — post-run reports live in a scrollable drawer because
 *  Cinema locks page scroll (`overflow-hidden` + `@wheel.prevent`). Placing
 *  them below the 72vh stage made them unreachable (Rule #94). */
const reportsDrawerOpen = ref(false);
let previousBodyOverflow: string | null = null;
let previousHtmlOverflow: string | null = null;

// J-ENV-MSIS Phase 5D — atmosphere density overlay. Default OFF (Rule #94 — the
// HUD must not clutter by default; the operator opts in). When on, a compact
// ρ = X kg/m³ @ alt Y km readout tracks the replay cursor, reading the SAME
// per-sample density the C++ Simulator integrated (never re-derived here —
// Rule #36). The density is already interpolated onto `currentSample.density`
// by the replay lerp above (Phase 4 forwarded it through `mapRunResponse`).
const atmosphereOverlayEnabled = ref(false);

function lockCinemaPageScroll(): void {
  if (previousBodyOverflow !== null || previousHtmlOverflow !== null) return;
  previousBodyOverflow = document.body.style.overflow;
  previousHtmlOverflow = document.documentElement.style.overflow;
  document.body.style.overflow = "hidden";
  document.documentElement.style.overflow = "hidden";
  window.scrollTo(0, 0);
}

function unlockCinemaPageScroll(): void {
  if (previousBodyOverflow !== null) {
    document.body.style.overflow = previousBodyOverflow;
    previousBodyOverflow = null;
  }
  if (previousHtmlOverflow !== null) {
    document.documentElement.style.overflow = previousHtmlOverflow;
    previousHtmlOverflow = null;
  }
}

function updateCinemaImmersiveHeight(): void {
  const stage = cinemaStageRef.value;
  if (!stage) return;
  const topPx = stage.getBoundingClientRect().top;
  const bottomChromePx = 0;
  const nextHeightPx = Math.max(
    520,
    window.innerHeight - topPx - bottomChromePx,
  );
  cinemaImmersiveHeight.value = `${Math.floor(nextHeightPx)}px`;
}

// J-STAGE4-LIVE.1 (2026-06-06) — Cinema is now REPLAY-ONLY.
//
// User decision (GNC_LIVE_COMPARISON_PLAN §12.3): «العرض الحيّ يَعرِض
// نَفس تَشغيلَة /api/runs» — Cinema must play the same trajectory the
// server simulator produced (the trajectory the user already saw in
// the GNC Live Lab + Stage 5 Verify will sign), NOT a separate WASM
// in-browser simulator. Single physics engine ⇒ no F85 decoupling.
//
// Implementation: `cinemaMode` is now a literal constant — every
// `v-if="cinemaMode === 'live'"` template branch (the WASM toggle,
// the VisualPhysicsDecouplingBanner, the aero-hint, the LiveModeToggle
// chip) collapses automatically. The `useSimLoop` instance + the two
// reactive watchers + the live snapshot fallback all become dead code
// and were retired in J-STAGE4-LIVE.RETIRE.
//
// Rule #20 bit-exact: the replay path is byte-identical to pre-fix
// (only the live branch goes inert). Rule #85 (Visual-Physics) is
// satisfied — Cinema now consumes the same TelemetryDataset the Live
// Lab + Stage 5 consume; there is no second physics engine to drift
// against. F85 closed by removal of the divergence source.
const cinemaMode = "replay" as const;
// A true-scale slender vehicle needs inspection framing to expose its body
// diameter and control surfaces. Close composes the unchanged 1:1 mesh at
// roughly half the viewport height; operators can still select Follow when
// environmental context is more important than silhouette recognition.
const cameraMode = ref<CinemaCameraMode>("close");

// Cinema has one world authority: Cesium. The old persisted Cesium/legacy
// selector was removed so a stale localStorage value cannot reopen the
// procedural world and diverge from the georeferenced replay.
const cesiumTerrainStatus = ref<CesiumTerrainStatus>({
  state: "loading",
  source: null,
});

function onCesiumTerrainStatus(status: CesiumTerrainStatus): void {
  cesiumTerrainStatus.value = status;
}

// J-CINEMA-HYBRID — latest Cesium chase-camera pose (ENU). In Cesium mode the
// Three.js layer COPIES this so both engines share ONE camera + ONE path: the
// rocket sits at the scene origin and the camera is placed at this ENU offset,
// matching the Cesium view exactly (no "two rockets / two cameras / two paths").
let lastCameraSync: CesiumCameraSyncFrame | null = null;
function onCesiumCameraSync(frame: CesiumCameraSyncFrame): void {
  lastCameraSync = frame;
}

/** Launch site for the Cesium world (real coordinates the rocket flies over). */
const cesiumLaunchSite = computed(() => {
  return cinemaGroundImageryLaunchSite();
});

/**
 * Rocket GLB URL for the Cesium world's vehicle model. Resolves the same
 * catalog id the Three.js scene uses (`cloneSource` → default rocket), so the
 * Cesium replay flies the operator's actual vehicle mesh (Rule #85 identity),
 * not a generic marker. `null` ⇒ the Cesium world falls back to a procedural
 * body.
 */
const generatedCesiumModelUrl = ref<string | null>(null);
const generatedCesiumLauncherModelUrl = ref<string | null>(null);
const generatedCesiumReferenceGeometry =
  ref<PreviewCinematicRocketReferenceGeometry | null>(null);
const generatedCesiumControlSurfaceGeometry =
  ref<PreviewCinematicControlSurfaceGeometry | null>(null);
const generatedCesiumStageVariants = ref<
  readonly PreviewCinematicStageModelVariant[]
>([]);
const catalogCesiumModelUrl = computed<string | null>(() => {
  const id =
    cinematicVehicleDraft.value.cloneSource ??
    (sim.externalReplaySource ? null : rocketStore.defaultRocketId);
  return id ? `/data/rocket_models/${id}/model.glb` : null;
});
const activeCinemaStageIndex = computed(() => {
  const stageIndex = currentSample.value?.current_stage ?? 0;
  return Number.isInteger(stageIndex) && stageIndex >= 0 ? stageIndex : 0;
});
const activeCesiumStageVariant = computed(
  () =>
    generatedCesiumStageVariants.value.find(
      (variant) => variant.stageIndex === activeCinemaStageIndex.value,
    ) ?? null,
);
const cesiumModelUrl = computed<string | null>(() => {
  if (activeCinemaStageIndex.value > 0) {
    return activeCesiumStageVariant.value?.modelUrl ?? null;
  }
  return generatedCesiumModelUrl.value ?? catalogCesiumModelUrl.value;
});

function replaceGeneratedCesiumModelUrl(
  nextUrl: string | null,
  referenceGeometry: PreviewCinematicRocketReferenceGeometry | null = null,
  controlSurfaceGeometry: PreviewCinematicControlSurfaceGeometry | null = null,
): void {
  if (generatedCesiumModelUrl.value) {
    URL.revokeObjectURL(generatedCesiumModelUrl.value);
  }
  generatedCesiumModelUrl.value = nextUrl;
  generatedCesiumReferenceGeometry.value = nextUrl ? referenceGeometry : null;
  generatedCesiumControlSurfaceGeometry.value = nextUrl
    ? controlSurfaceGeometry
    : null;
}

function replaceGeneratedCesiumLauncherModelUrl(nextUrl: string | null): void {
  if (generatedCesiumLauncherModelUrl.value) {
    URL.revokeObjectURL(generatedCesiumLauncherModelUrl.value);
  }
  generatedCesiumLauncherModelUrl.value = nextUrl;
}

function replaceGeneratedCesiumStageVariants(
  nextVariants: readonly PreviewCinematicStageModelVariant[],
): void {
  for (const variant of generatedCesiumStageVariants.value) {
    URL.revokeObjectURL(variant.modelUrl);
  }
  generatedCesiumStageVariants.value = nextVariants;
}

/**
 * Real vehicle dimensions (m) for the Cesium world — read from the authored
 * frame so the missile is rendered at its ACTUAL size (Rule #36/#37: no
 * invented dimensions). The vehicle is not inflated for readability; close
 * inspection is handled by camera placement.
 */
const cesiumVehicleDims = computed(() => {
  const activeVariant = activeCesiumStageVariant.value;
  if (activeVariant) {
    return {
      lengthM: activeVariant.lengthM,
      diameterM: activeVariant.diameterM,
    };
  }
  const frame = cinematicVehicleDraft.value.frame;
  const lengthM =
    frame && Number.isFinite(frame.length_m) && frame.length_m > 0
      ? frame.length_m
      : 1.094;
  const diameterM =
    frame && Number.isFinite(frame.diameter_m) && frame.diameter_m > 0
      ? frame.diameter_m
      : 0.13;
  return { lengthM, diameterM };
});

const cesiumVehicleContactEnvelope = computed<VehicleGroundContactEnvelope>(
  () =>
    activeCesiumStageVariant.value?.referenceGeometry ??
    generatedCesiumReferenceGeometry.value ?? {
      forwardExtentM: cesiumVehicleDims.value.lengthM / 2,
      aftExtentM: cesiumVehicleDims.value.lengthM / 2,
      radialExtentM: cesiumVehicleDims.value.diameterM / 2,
    },
);
const cesiumControlSurfaceGeometry = computed(
  () =>
    activeCesiumStageVariant.value?.controlSurfaceGeometry ??
    generatedCesiumControlSurfaceGeometry.value,
);

// R4.5.6 — Crash detection + summary. The frame-level detector/statistics
// live in the PreviewCinematic crash driver; Page44 still owns save/replay UI.
const crashFrame = createPreviewCinematicCrashFrameDriver();
const crashFrameState = ref(crashFrame.state);
const crashEvent = computed(() => crashFrameState.value.event);
const flightStats = computed(() => crashFrameState.value.flightStats);

// R4.5.7 — Particle effects. Owned by setupScene(); torn down through
// disposeScene() when the shared cinematic lifecycle unmounts.
//
// J-R7.35.1 (PHYSICS_RENDERING_PLAN Phase B+C+D) — the legacy
// `CinemaParticleSystem` is retained for *dust* + *debris* one-shots
// (no replacement spec'd in R7.35). The continuous *plume* is replaced
// by `ExhaustPlume` which is physics-coupled to SnapshotJs.thrust /
// altitude / mass / flightPhase. EngineGlow/SonicCone/HeatShimmer are
// physics-visible effects. UncertaintyCloud is
// instantiated empty (Cinema doesn't carry MC paths yet — wired into
// a future MissionOrbitView per MOCK_DEBT::physics-rendering-keplerian).
let trail: CinematicTrail | null = null;
let particles: CinematicParticles | null = null;
let plumeWasEmitting = false;
let dustBurstFired = false;

// R7.35.1 — New physics-coupled effects (see PHYSICS_RENDERING_PLAN §2-§11).
let exhaustPlume: CinematicExhaustPlume | null = null;
let engineGlow: CinematicEngineGlow | null = null;
let engineThrustSound: CinematicEngineThrustSound | null = null;
let sonicCone: CinematicSonicCone | null = null;
let heatShimmer: CinematicHeatShimmer | null = null;

/**
 * Fallback thrust reference (N) for ExhaustPlume + EngineGlow normalisation
 * when a legacy/mock dataset has no positive thrust samples. Normal replay
 * uses `plumeThrustRefN`, the actual peak thrust from this run, so smoke/glow
 * amplitude follows the run's thrust curve instead of saturating against a
 * fixed default-rocket value.
 * @req SR-UX-070 SR-UX-071
 */
const FALLBACK_PLUME_THRUST_REF_N = 1900;

/**
 * Disable plume opacity attenuation by a fixed dry-mass reference. The real
 * thrust curve already shuts emission off at burnout; using an 80 kg default
 * dry mass made smaller rockets (for example Qabthah-scale vehicles) render
 * zero-alpha smoke even while `snapshot.thrust` was positive.
 */
const DISABLE_PLUME_MASS_ATTENUATION = 0;

/**
 * Reference rocket length in metres before the built vehicle metadata is
 * ready. Frame wiring converts it to Cinema scene units with the same
 * metre-to-scene scale used by the NED trajectory.
 * @req SR-UX-072
 */
const FALLBACK_ROCKET_LENGTH_M = 1.8;
const FALLBACK_NOZZLE_EXIT_RADIUS_M = 0.04;

/**
 * J-CINEMA-HYBRID-TRUE-SIZE — in the Cesium-backed world, one Three.js scene
 * unit is one metre. The rocket body is no longer marker-scaled for visibility;
 * close inspection must come from camera placement (`Close`), not by inflating
 * the vehicle against the Earth backdrop.
 */
const HYBRID_SCENE_UNITS_PER_METER = 1;

// J-STAGE4-LIVE.RETIRE — `useSimLoop` instance + the 2 reactive
// watchers deleted. The WASM in-browser sim is gone (Cinema is
// replay-only since J-STAGE4-LIVE.1), so:
//   * `live.snapshot` / `live.play()` / `live.pause()` /
//     `live.restart()` callsites are removed (see `hudSnapshot`,
//     `togglePlay`, and the former cinema-mode lifecycle watcher).
//   * `designSpec` reactive swap watcher is gone — Replay reads the
//     server's `/api/runs` telemetry, which is rebuilt by
//     `useSimStore.startMockRun()` on the operator's `Re-run` action.
//   * `aeroOverride` reactive swap watcher is gone — there's no
//     in-browser Simulator to rebuild.
// Rule #85 (visual-physics): single physics engine (server's
// `/api/runs`); the root-cause divergence source is removed. Rule
// #15 (root-cause): the proper structural fix vs a banner workaround.

// Three.js handles
let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let built: CinematicBuiltRocket | null = null;
let threeScene: BuiltPreviewCinematicThreeScene | null = null;
let effectsScene: BuiltPreviewCinematicEffectsScene | null = null;
// J-CINEMA-HYBRID — neutral sky IBL used when the Cesium world renders behind
// the transparent Three.js layer (there is no procedural world to light from).
let hybridSkyEnv: { texture: THREE.Texture; dispose(): void } | null = null;
let vehicleScene: BuiltPreviewCinematicVehicleScene | null = null;

const settings = useGraphicsSettings();
// Cesium already owns the visible vehicle, terrain, launcher, and flight trail.
// A transparent Three.js effects canvas therefore adds a second full-viewport
// WebGL renderer. Keep that enhancement on high/ultra GPUs only; the
// conservative medium/low profiles use one renderer so replay cadence remains
// usable on the integrated GPU class that auto-detection selects.
const cinemaEffectsLayerEnabled = computed(
  () => settings.features.value.layeredWebglEffects,
);
let stopQualityWatch: (() => void) | null = null;

const cinematicComposer = usePreviewCinematicComposer({
  canvas: () => canvasEl.value,
  scene: () => scene,
  camera: () => camera,
  renderer: () => renderer,
  quality: () => settings.quality.value,
  heatShimmer: () => heatShimmer,
  // J-CINEMA-HYBRID — when the Cesium world renders behind, the Three.js layer
  // (rocket + plume/glow/trail effects) composites transparently over it.
  transparent: () => true,
});
const replayFrame = createPreviewCinematicReplayFrameDriver();
const effectsFrame = createPreviewCinematicEffectsFrameDriver();
const finFrame = createPreviewCinematicFinFrameDriver();

function syncEffectHandles(): void {
  trail = effectsScene?.trail ?? null;
  particles = effectsScene?.particles ?? null;
  exhaustPlume = effectsScene?.exhaustPlume ?? null;
  engineGlow = effectsScene?.engineGlow ?? null;
  engineThrustSound = effectsScene?.engineThrustSound ?? null;
  sonicCone = effectsScene?.sonicCone ?? null;
  heatShimmer = effectsScene?.heatShimmer ?? null;
}

function rocketLengthM(): number {
  return built?.metadata?.total_length_m ?? FALLBACK_ROCKET_LENGTH_M;
}

function rocketNozzleExitRadiusM(): number {
  const authoredRadiusM = built?.metadata?.nozzle_exit_radius_m;
  return authoredRadiusM != null &&
    Number.isFinite(authoredRadiusM) &&
    authoredRadiusM > 0
    ? authoredRadiusM
    : FALLBACK_NOZZLE_EXIT_RADIUS_M;
}

function rocketNozzleExitOffsetM(): number {
  const authoredOffsetM = built?.metadata?.nozzle_exit_offset_from_center_m;
  return authoredOffsetM != null &&
    Number.isFinite(authoredOffsetM) &&
    authoredOffsetM > 0
    ? authoredOffsetM
    : rocketLengthM() * 0.5;
}

function cinemaGroundImageryLaunchSite(): {
  latDeg: number;
  lonDeg: number;
  altM: number;
} {
  return resolveReplayLaunchSite(
    sim.telemetry?.meta.launchSite,
    mission.draft.launchSite,
    freshLaunchSiteSpec(),
  );
}

const hasData = computed(() => sim.telemetry !== null);

function markVisited() {
  if (sim.draft.cinema === null && hasData.value) {
    sim.update({ cinema: { visited: true } });
  }
}

// ─── Sample lookup (linear interp) ───────────────────────────────────────────
// R4.5.1 — surface the same sample to the SimHud overlay below via the
// ``hudSnapshot`` projection. The Three.js scene continues to drive
// rocket attitude from the original Euler-angle telemetry in replay mode
// (or from `live.snapshot` in Live mode); the HUD only reads scalar KPIs
// from the adapter.
const currentSample = computed(() => {
  if (!sim.telemetry) return null;
  const samples = sim.telemetry.samples;
  if (samples.length === 0) return null;
  // J-CINEMA-IMPACT-FREEZE (2026-07-02) — Root-cause frontend fix for
  // post-impact drift. `meta.impactEvent` is the backend-authoritative
  // end-of-run verdict. When `kind === 'ground_impact'`, any scrubber
  // position past `impactEvent.t_s` previously fell into the tail of the
  // samples array (the impact tick itself or — pre-C++ J-SIM-IMPACT-INTERP
  // — a below-ground overshoot sample). The lerp then animated the rocket
  // mesh drifting past / sinking below the impact point for one or two
  // final frames. We now clamp the effective scrubber time to
  // `impactEvent.t_s` on a ground_impact verdict so the pose, HUD scalars,
  // and trail all freeze at the honest impact instant. This pairs with the
  // C++ J-SIM-IMPACT-INTERP back-projection (which guarantees the last
  // recorded *reference-point* sample sits on the configured surface). The
  // finite authored body contact is handled separately by the shared renderer
  // envelope; this clamp only prevents post-event reference-path drift.
  // Bit-exact on every non-impact run: kind != 'ground_impact' ⇒ no clamp.
  // Rule #20: deterministic — the clamp depends only on the backend
  // impactEvent, not on frame timing or local state.
  const impact = sim.telemetry.meta.impactEvent;
  const rawT = sim.scrubberT;
  const t =
    impact && impact.kind === "ground_impact" && Number.isFinite(impact.t_s)
      ? Math.min(rawT, impact.t_s)
      : rawT;
  // J-R7.FINDING6 — `bracketSampleIndices` does a binary search on the
  // actual `samples[i].t`, returning the lerp-friendly `{i0, i1, frac}`
  // pair. Robust to any `history_min_dt` (0.05, 0.1, adaptive) and to
  // duplicate timestamps at stage-separation events (frac clamps to 0).
  const { i0, i1, frac } = bracketSampleIndices(samples, t);
  const a = samples[i0];
  const b = samples[i1];
  // J-SIM-IMPACT-FREEZE-LERP (2026-07-02) — ground-crossing guard for legacy
  // telemetry that carries a sub-ground final sample (pre-J-SIM-IMPACT-INTERP
  // runs). When the lerp would produce altitude <= 0 (below ground) on a
  // ground_impact run, we clamp the effective fraction to the ground-crossing
  // point so the legacy flat-NED reference pose freezes at its pad plane instead
  // of sliding forward. Route-DEM runs use impactEvent.t_s + the explicit
  // ground_clearance_m wire instead; their pad-relative altitude need not be 0.
  let effectiveFrac = frac;
  if (impact && impact.kind === "ground_impact" && a.alt > 0 && b.alt < 0) {
    const f_ground = a.alt / (a.alt - b.alt);
    if (frac > f_ground) effectiveFrac = f_ground;
  }
  // J-R7.RULE53.1 — D4-D closure (frame-rate vs snapshot-rate aliasing).
  //
  // The scalar fields (alt/speed/g/pitch/roll/yaw/q + north/east) already
  // interpolate linearly between the bracketing snapshots — this gives
  // the renderer a smooth 60 Hz value even when snapshots arrive at
  // 20 Hz (history_min_dt = 0.05 s). The 6 categories of `phase` are
  // discrete (preflight / boost / coast / apogee / terminal / safe) so
  // they cannot lerp; pre-fix we picked the LEFT-bracketing snapshot's
  // phase, which delayed every transition by up to a full
  // `history_min_dt` (~50 ms typical, ~25 ms expected average) past
  // the real C++ tick boundary — the plume kept burning through 25 ms
  // of Burnout, the badge flashed Coast 25 ms too late, etc.
  //
  // The fix: pick the NEAREST snapshot (round on `frac`) so the phase
  // flips half-way between bracketing snapshots. That moves the visual
  // transition forward by `dt/2` on average and bounds the worst-case
  // lag at `dt/2` (12.5 ms @ 20 Hz) instead of the pre-fix `dt`.
  // Bit-exact at `frac=0` (replay scrubbed exactly on a snapshot) and
  // at `frac=1` (between two identical-phase snapshots, the nearest
  // pick is unchanged). Rule #20 deterministic boundary at `frac=0.5`:
  // a tie goes to `b` (the right-bracketing sample), so phase
  // transitions never linger one frame longer than necessary.
  const nearestPhase = frac >= 0.5 ? b.phase : a.phase;
  // Vehicle configuration is a physical discontinuity, not a display label:
  // never switch it half a history interval early.  `bracketSampleIndices`
  // returns the last row at a duplicate timestamp, so an exact preserved
  // separation row becomes `a`; the final endpoint is the only `frac === 1`
  // case that must select `b` explicitly.
  const activeConfigurationSample = frac === 1 ? b : a;
  return {
    t,
    alt: lerp(a.alt, b.alt, effectiveFrac),
    speed: lerp(a.speed, b.speed, frac),
    g: lerp(a.g, b.g, frac),
    pitch: lerp(a.pitch, b.pitch, frac),
    roll: lerp(a.roll, b.roll, frac),
    yaw: lerp(a.yaw, b.yaw, frac),
    quat_body_to_launch_ned: slerpQuaternionScalarFirstOptional(
      a.quat_body_to_launch_ned,
      b.quat_body_to_launch_ned,
      effectiveFrac,
    ),
    phase: nearestPhase,
    current_stage: activeConfigurationSample.current_stage ?? 0,
    num_stages: activeConfigurationSample.num_stages ?? 1,
    stage_separation_event:
      activeConfigurationSample.stage_separation_event ?? false,
    q: lerp(a.q, b.q, frac),
    mach: lerpOptional(a.mach, b.mach, frac),
    density: lerpOptional(a.density, b.density, frac),
    temperature: lerpOptional(a.temperature, b.temperature, frac),
    speed_of_sound: lerpOptional(a.speed_of_sound, b.speed_of_sound, frac),
    mass_flow: lerpOptional(a.mass_flow, b.mass_flow, frac),
    alpha: lerpOptional(a.alpha, b.alpha, frac),
    beta: lerpOptional(a.beta, b.beta, frac),
    CA: lerpOptional(a.CA, b.CA, frac),
    CN: lerpOptional(a.CN, b.CN, frac),
    CM: lerpOptional(a.CM, b.CM, frac),
    drag_force_n: lerpOptional(a.drag_force_n, b.drag_force_n, frac),
    omega_body: lerpVec3Optional(a.omega_body, b.omega_body, frac),
    forces_body: lerpVec3Optional(a.forces_body, b.forces_body, frac),
    moments_body: lerpVec3Optional(a.moments_body, b.moments_body, frac),
    vel_ned: lerpVec3Optional(a.vel_ned, b.vel_ned, frac),
    ground_clearance_m: lerpOptional(
      a.ground_clearance_m ?? undefined,
      b.ground_clearance_m ?? undefined,
      effectiveFrac,
    ),
    // J-CINEMA.FIN-THRUST-PARITY (2026-06-17) — thread the REAL backend
    // control + propulsion telemetry into the replay sample. The HUD adapter
    // (`telemetrySampleToSnapshot`) already reads `s.thrust` and (after this
    // fix) `s.finDeflections`, but this sample previously omitted them — so the
    // plume/glow/dust always saw `thrust = 0` and the 3D fins always got a
    // hardcoded `[0,0,0,0]` vector, decoupling the scene from the run's actual
    // engine + fin-control state even though the data was present in
    // `sim.telemetry.samples`. thrust is a scalar → lerp like alt/speed/g; fins
    // lerp element-wise when the count is stable, else nearest-pick across the
    // stage-separation boundary (Rule #20 deterministic).
    thrust: lerp(a.thrust, b.thrust, frac),
    // J-CINEMA.MASS-FIX (2026-06-17) — the real per-sample vehicle mass now
    // reaches the dataset (mapRunResponse forwards SnapshotOut.mass), so the HUD
    // shows the true airframe mass + fuel fraction instead of the synthetic
    // full-tank default. Guarded like north_m/east_m: a source without mass
    // (mock preview) leaves it undefined and the adapter falls back (Rule #36).
    mass:
      a.mass != null && b.mass != null ? lerp(a.mass, b.mass, frac) : undefined,
    finDeflections: finDeflectionsAt(
      a.fin_deflections,
      b.fin_deflections,
      effectiveFrac,
    ),
    // J-AIR.6.4 — carry the REAL horizontal NED track when the run supplies it
    // (live/backend telemetry), else undefined for mock preview so the replay
    // marker falls back to the vertical axis (Rule #36 no fabricated track).
    north_m:
      a.north_m != null && b.north_m != null
        ? lerp(a.north_m, b.north_m, effectiveFrac)
        : undefined,
    east_m:
      a.east_m != null && b.east_m != null
        ? lerp(a.east_m, b.east_m, effectiveFrac)
        : undefined,
  };
});

function lerp(a: number, b: number, f: number) {
  return a + (b - a) * f;
}

function slerpQuaternionScalarFirstOptional(
  a: readonly number[] | undefined,
  b: readonly number[] | undefined,
  fraction: number,
): [number, number, number, number] | undefined {
  if (
    !a ||
    !b ||
    a.length !== 4 ||
    b.length !== 4 ||
    !a.every(Number.isFinite) ||
    !b.every(Number.isFinite)
  ) {
    return undefined;
  }
  const aNorm = Math.hypot(a[0], a[1], a[2], a[3]);
  const bNorm = Math.hypot(b[0], b[1], b[2], b[3]);
  if (aNorm <= 1e-12 || bNorm <= 1e-12) return undefined;
  const qa = a.map((component) => component / aNorm);
  let qb = b.map((component) => component / bNorm);
  let dot = qa.reduce(
    (sum, component, index) => sum + component * qb[index],
    0,
  );
  if (dot < 0) {
    qb = qb.map((component) => -component);
    dot = -dot;
  }
  dot = Math.max(-1, Math.min(1, dot));
  let result: number[];
  if (dot > 0.9995) {
    result = qa.map(
      (component, index) => component + (qb[index] - component) * fraction,
    );
  } else {
    const theta = Math.acos(dot);
    const sinTheta = Math.sin(theta);
    const aWeight = Math.sin((1 - fraction) * theta) / sinTheta;
    const bWeight = Math.sin(fraction * theta) / sinTheta;
    result = qa.map(
      (component, index) => component * aWeight + qb[index] * bWeight,
    );
  }
  const resultNorm = Math.hypot(result[0], result[1], result[2], result[3]);
  if (!Number.isFinite(resultNorm) || resultNorm <= 1e-12) return undefined;
  return result.map((component) => component / resultNorm) as [
    number,
    number,
    number,
    number,
  ];
}

function lerpOptional(
  a: number | undefined,
  b: number | undefined,
  f: number,
): number | undefined {
  return typeof a === "number" &&
    Number.isFinite(a) &&
    typeof b === "number" &&
    Number.isFinite(b)
    ? lerp(a, b, f)
    : undefined;
}

function lerpVec3Optional(
  a: readonly number[] | undefined,
  b: readonly number[] | undefined,
  f: number,
): [number, number, number] | undefined {
  if (
    !Array.isArray(a) ||
    !Array.isArray(b) ||
    a.length !== 3 ||
    b.length !== 3
  ) {
    return undefined;
  }
  return [lerp(a[0], b[0], f), lerp(a[1], b[1], f), lerp(a[2], b[2], f)];
}

/**
 * J-CINEMA.FIN-THRUST-PARITY — interpolate a fin-deflection vector between the
 * two bracketing telemetry samples. Element-wise lerp gives smooth hinge
 * motion when the fin count is stable; at a stage-separation boundary the two
 * samples can carry different-length vectors, so we nearest-pick instead of
 * lerping mismatched indices. Empty/absent left vector ⇒ fall to the right
 * (fins that appear after separation). Robust to mock-preview samples that
 * omit fin data (returns []), which the fin animation reads as `?? 0`.
 */
function finDeflectionsAt(
  a: number[] | undefined,
  b: number[] | undefined,
  f: number,
): number[] {
  const aa = a ?? [];
  const bb = b ?? [];
  if (aa.length === 0) return bb;
  if (aa.length !== bb.length) return f >= 0.5 ? bb : aa;
  return aa.map((v, i) => lerp(v, bb[i], f));
}

// ─── Scene wiring ────────────────────────────────────────────────────────────
async function setupScene({
  canvas,
  signal,
  observeCanvasParent,
  startFrameLoop,
}: PreviewCinematicSceneSetupContext) {
  // J-CINEMA.4.1 (F-EXPERT-7) — guard the async build against an unmount that
  // races the awaits below (HDR env + rocket spec fetch). The J-PMV scene
  // lifecycle composable owns the AbortController; every await re-checks the
  // signal before touching the scene.
  const effectsLayerEnabled = cinemaEffectsLayerEnabled.value;
  if (effectsLayerEnabled) {
    threeScene = buildPreviewCinematicThreeScene({
      canvas,
      maxDpr: settings.features.value.maxDpr,
      // Cesium owns the globe and terrain receiver. Three.js is permanently a
      // transparent vehicle/effects layer and therefore has no shadow receiver.
      shadows: false,
      transparent: true,
    });
    scene = threeScene.scene;
    camera = threeScene.camera;
    renderer = threeScene.renderer;
    cinematicComposer.configureRenderer();

    // Cesium is the sole world. The transparent effects layer keeps a neutral
    // sky IBL so the rocket skin remains naturally lit without recreating a
    // selectable procedural ground/sky world.
    const env = buildSkyEnvironment(renderer);
    scene.environment = env.texture;
    hybridSkyEnv = env;
    const sun = new ThreeNS.DirectionalLight(0xfff2da, 2.6);
    sun.position.set(0.5, 1.0, 0.4);
    scene.add(sun);
    scene.add(new ThreeNS.HemisphereLight(0xbfd8ef, 0x556040, 1.0));

    // J-PMV Phase 5H — trail + particle/effect ownership is delegated to the
    // PreviewCinematic effects host. Page44 keeps per-frame updates and crash
    // decisions for this phase.
    effectsScene = buildPreviewCinematicEffectsScene({ scene });
    syncEffectHandles();

    // Composer pipeline driven by quality preset (R-PBR.A.5).
    cinematicComposer.rebuild();

    // Live quality switching within an effects-enabled preset rebuilds the
    // composer. Crossing the effects boundary remounts the shell (key below)
    // so the optional WebGL renderer is deterministically created/disposed.
    stopQualityWatch = watch(
      () => settings.quality.value,
      () => cinematicComposer.rebuild(),
    );
  } else {
    // Model production is required Cinema functionality, not a high-quality
    // visual effect. A plain renderer-free scene is sufficient for composing
    // the selected vehicle and exporting its true geometry to Cesium. This
    // keeps medium/low on one WebGL context without falling back to a surrogate.
    scene = new ThreeNS.Scene();
  }

  // J-PMV Phase 5F — rocket + launcher construction is delegated to the
  // PreviewCinematic vehicle host. Page44 keeps the per-frame replay logic,
  // trail/effects, camera mode, and crash handling for this phase.
  vehicleScene = await buildPreviewCinematicVehicleScene({
    scene,
    signal,
    vehicleDraft: cinematicVehicleDraft.value,
    launcherSelection: cinematicLauncherSelection.value,
    ensureRocketStoreLoaded: () => rocketStore.ensureLoaded(),
    getDefaultRocketId: () => rocketStore.defaultRocketId,
    getDefaultRocketName: () => rocketStore.defaultRocket?.display_name,
    allowDefaultRocketFallback: sim.externalReplaySource === null,
  });
  if (signal.aborted || !scene) return;
  built = vehicleScene?.built ?? null;
  let sceneReferenceGeometry: PreviewCinematicRocketReferenceGeometry | null =
    null;
  try {
    const wetCgFromNoseM =
      cinematicVehicleDraft.value.massProperties?.wet.cg_x_m ?? null;
    const referenceGeometry = built
      ? measurePreviewCinematicRocketReferenceGeometry(built, wetCgFromNoseM)
      : null;
    sceneReferenceGeometry = referenceGeometry;
    const controlSurfaceGeometry =
      built && referenceGeometry
        ? measurePreviewCinematicControlSurfaceGeometry(
            built,
            referenceGeometry,
          )
        : null;
    replaceGeneratedCesiumModelUrl(
      await exportPreviewCinematicRocketGlbUrl(built, referenceGeometry),
      referenceGeometry,
      controlSurfaceGeometry,
    );
  } catch (error) {
    replaceGeneratedCesiumModelUrl(null);
    console.warn("[Page44Cinema] authored rocket GLB export failed:", error);
  }
  try {
    replaceGeneratedCesiumStageVariants(
      await exportPreviewCinematicStageGlbVariants(
        built,
        cinematicVehicleDraft.value,
      ),
    );
  } catch (error) {
    replaceGeneratedCesiumStageVariants([]);
    console.warn(
      "[Page44Cinema] authored post-separation rocket GLB export failed:",
      error,
    );
  }
  try {
    replaceGeneratedCesiumLauncherModelUrl(
      await exportPreviewCinematicLauncherGlbUrl(
        vehicleScene?.launcher ?? null,
        built?.metadata.total_length_m ?? null,
        sceneReferenceGeometry,
      ),
    );
  } catch (error) {
    replaceGeneratedCesiumLauncherModelUrl(null);
    console.warn("[Page44Cinema] authored launcher GLB export failed:", error);
  }
  if (signal.aborted || !scene) return;
  // Cesium must own the visible vehicle body in the geographic world. A
  // Three.js body composited in a separate transparent canvas cannot share
  // Cesium's terrain depth buffer, so it remains visible even when physically
  // behind the ground at impact. Keep the hidden group as the telemetry pose
  // and effect anchor; the Cesium entity below is the only visible body.
  setPreviewCinematicVehicleLayerVisible(vehicleScene, false);

  if (effectsLayerEnabled) {
    resize();
    observeCanvasParent();
    startFrameLoop();
  }
  markVisited();
}

function resize() {
  cinematicComposer.resize();
}

let lastT = performance.now();
let cameraElapsed = 0;

// J-CINEMA-HYBRID scratch (allocated once — no per-frame GC).
const _hybCamPos = new ThreeNS.Vector3();
const _hybLookAt = new ThreeNS.Vector3();
const _hybUp = new ThreeNS.Vector3();
const _hybRocketPos = new ThreeNS.Vector3();
const _hybRocketFwd = new ThreeNS.Vector3();
const _hybAxisCorrection = new ThreeNS.Quaternion();
const _hybCameraFrame = {
  rocketPosition: _hybRocketPos,
  rocketForward: _hybRocketFwd,
};

/**
 * J-CINEMA-HYBRID — place the rocket at the scene origin with its telemetry
 * attitude, and COPY the Cesium chase camera (ENU offset) onto the Three.js
 * camera so both engines render the SAME view of the SAME vehicle over the real
 * world. ENU (east, north, up) maps to the Three.js scene axes used by
 * `modelAttitude`/`nedToScenePoint`: scene X = north, Y = up, Z = east.
 */
function applyHybridRocketPoseAndCamera(): void {
  const group = built?.group ?? null;
  if (group) {
    // The rocket sits at the scene origin at true metre scale. The Three.js
    // camera copies Cesium's chase camera; when the operator needs inspection,
    // the `Close` mode moves the camera near the body instead of scaling the
    // mesh into a false Earth-relative size.
    group.scale.setScalar(HYBRID_SCENE_UNITS_PER_METER);
    group.position.set(0, 0, 0);
    const pose = currentSample.value;
    if (pose) {
      if (pose.quat_body_to_launch_ned) {
        setModelQuaternionFromBodyToLaunchNed(
          group.quaternion,
          pose.quat_body_to_launch_ned,
        );
      } else {
        setModelQuaternionFromNedEuler(
          group.quaternion,
          pose.pitch,
          pose.roll,
          pose.yaw,
        );
      }
      const correction = replayAxisCorrectionQuaternion(
        replayAxisConvention.value,
        "three-y-forward",
      );
      _hybAxisCorrection.set(...correction);
      group.quaternion.multiply(_hybAxisCorrection).normalize();
    }
    // Nose-forward geometry for the exhaust effects (nose = +Y local).
    _hybRocketPos.copy(group.position);
    _hybRocketFwd.set(0, 1, 0).applyQuaternion(group.quaternion).normalize();
  }
  if (!camera || !lastCameraSync) return;
  const s = lastCameraSync;
  // ENU → scene axes: x=north, y=up, z=east.
  _hybCamPos.set(s.camNorth, s.camUp, s.camEast);
  _hybUp.set(s.upNorth, s.upUp, s.upEast).normalize();
  // Look target = camera position + look direction (ENU → scene).
  _hybLookAt.set(
    s.camNorth + s.dirNorth,
    s.camUp + s.dirUp,
    s.camEast + s.dirEast,
  );
  camera.position.copy(_hybCamPos);
  camera.up.copy(_hybUp);
  camera.lookAt(_hybLookAt);
  const fovDeg = ThreeNS.MathUtils.radToDeg(s.fovYRad);
  if (Number.isFinite(fovDeg) && Math.abs(camera.fov - fovDeg) > 1e-3) {
    camera.fov = fovDeg;
    camera.updateProjectionMatrix();
  }
}

function tick(now: number) {
  const dt = Math.min(0.05, (now - lastT) / 1000);
  lastT = now;
  // Camera orbit only advances while replay is playing — freezes on
  // pause/impact so the view doesn't drift after the rocket stops.
  if (playing.value) cameraElapsed += dt;
  if (!renderer || !cinematicComposer.isReady() || !scene || !camera) return;

  // ----- R4.5.6 — Flight statistics + crash detection ---------------
  // We feed the active snapshot (live or replay-adapted) so the
  // summary panel shows the same peaks the HUD has been displaying.
  const activeSnapshot = hudSnapshot.value;
  const debrisOrigin: [number, number, number] | null =
    particles && built
      ? [built.group.position.x, built.group.position.y, built.group.position.z]
      : null;
  crashFrameState.value = crashFrame.applyFrame({
    activeSnapshot,
    elapsedSec: now / 1000,
    soundEnabled: !sound.muted,
    debrisOrigin,
    burstDebris: particles ? (origin) => particles?.debris.burst(origin) : null,
  });

  // ----- Replay scrubber advance ------------------------------------
  // J-PMV Phase 5A — playback time is now advanced by the shared
  // `usePreviewTimeCursor` composable. The render tick only consumes
  // `sim.scrubberT`, which is synchronized from that cursor above.

  // ----- Drive rocket attitude + camera -----------------------------
  // J-CINEMA-HYBRID — ONE camera, ONE path. Cesium permanently owns the
  // geographic path + camera; Three.js only copies that pose for effects.
  applyHybridRocketPoseAndCamera();

  // ----- R4.5.7 + R7.35.1 — per-frame effects ----------------------
  const nextEffectsState = effectsFrame.applyFrame({
    handles: {
      particles,
      exhaustPlume,
      engineGlow,
      engineThrustSound,
      sonicCone,
      heatShimmer,
    },
    rocketGroup: built?.group ?? null,
    // J-CINEMA-HYBRID — in Cesium mode the chase-camera geometry comes from the
    // origin-centred rocket (nose forward) so the plume/glow still anchor to the
    // tail while Cesium owns the georeferenced camera frame.
    cameraFrame: _hybCameraFrame,
    activeSnapshot,
    // Particle integration follows replay time, not display refresh time.
    // Pause freezes the plume; playback speed changes how much simulated time
    // advances without changing smoke density per metre of flown trajectory.
    dt: playing.value ? dt * playSpeed.value : 0,
    elapsedSec: now / 1000,
    crashed: crashFrameState.value.crashed,
    lastAltitudeM: flightStats.value.lastAltitudeM,
    rocketLengthSceneUnits: rocketLengthM() * HYBRID_SCENE_UNITS_PER_METER,
    nozzleExitOffsetSceneUnits:
      rocketNozzleExitOffsetM() * HYBRID_SCENE_UNITS_PER_METER,
    nozzleRadiusSceneUnits:
      rocketNozzleExitRadiusM() * HYBRID_SCENE_UNITS_PER_METER,
    // Cesium keeps the rocket mesh at the local origin while its camera moves
    // through the geographic world. Store smoke in launch-NED scene space so
    // old puffs remain over the pad / along the flown path instead of following
    // the origin-centred vehicle overlay.
    exhaustWorldAnchorSceneUnits: activeSnapshot
      ? [
          activeSnapshot.posNed[0] * HYBRID_SCENE_UNITS_PER_METER,
          -activeSnapshot.posNed[2] * HYBRID_SCENE_UNITS_PER_METER,
          activeSnapshot.posNed[1] * HYBRID_SCENE_UNITS_PER_METER,
        ]
      : null,
    thrustRefN: plumeThrustRefN.value,
    massAttenuationDryMassKg: DISABLE_PLUME_MASS_ATTENUATION,
    soundEnabled: !sound.muted && playing.value,
    playbackRate: playSpeed.value,
    state: { dustBurstFired, plumeWasEmitting },
  });
  dustBurstFired = nextEffectsState.dustBurstFired;
  plumeWasEmitting = nextEffectsState.plumeWasEmitting;

  // ----- R4.5.3 FinVisualizer (best effort) -------------------------
  finFrame.applyFrame({
    rocket: built,
    activeSnapshot,
  });

  cinematicComposer.render();
}

function togglePlay() {
  if (!sim.telemetry) return;
  previewCursor.togglePlay();
}
function reset() {
  previewCursor.reset();
  sim.setScrubberT(0);
}
function setSpeed(s: number) {
  previewCursor.setSpeed(s);
}
function seekPreview(t_s: number) {
  previewCursor.seek(t_s);
}

usePreviewCinematicSceneLifecycle({
  canvas: () => canvasEl.value,
  setup: setupScene,
  frame: tick,
  resize,
  dispose: disposeScene,
});

// J-STAGE4-LIVE.2 (2026-06-06) — auto-run on mount.
//
// User decision (GNC_LIVE_COMPARISON_PLAN §12.2): «تشغيل تلقائيّ
// للتشغيلة الرسميّة عند الدخول (أو زرّ واحد) يغذّي العرض الحيّ». Cinema
// is now Stage 4's hero page — an operator who lands here should see
// their rocket fly without having to bounce through Page 4.1 first.
//
// We only fire the run when the operator has NOT already produced a
// telemetry payload (e.g. they came from Page 4.1, the GNC Live Lab
// "Run", or an earlier visit). If `sim.telemetry` is already set the
// auto-run would just re-run the same draft — wasteful + would
// surprise the operator who explicitly tuned + ran from the Lab.
//
// Rule #13 fail-loud: a failed run leaves `sim.draft.lastError` set
// (the existing `runReference` / `startMockRun` error path), which
// the existing banner stack surfaces — no silent fallback. Rule #20
// determinism: same draft → same telemetry; the auto-run is a no-op
// on re-mount of the same draft after a successful first fire.
onMounted(async () => {
  lockCinemaPageScroll();
  updateCinemaImmersiveHeight();
  window.addEventListener("resize", updateCinemaImmersiveHeight);
  if (sim.telemetry !== null) return;
  try {
    // J-NO-IMPLICIT-TIMEOUT — after a hard refresh the cached draft exists,
    // but signedAt (and therefore legacy timeout authorship) does not. Refresh
    // the authoritative mission record before the Stage-4 run is built so a
    // sealed explicit timeout is neither dropped nor invented locally.
    const missionReady = await mission.rehydrateServerRecord();
    if (!missionReady) {
      toast.error(
        "Simulation run blocked",
        mission.lastError ??
          "Could not refresh the authoritative mission record.",
      );
      return;
    }
    await sim.startMockRun();
  } catch {
    // The store sets `sim.draft.lastError` on failure; the existing
    // `RunStalenessBanner` / `<div v-if="!hasData">` block surfaces
    // it. We catch here so an uncaught promise rejection doesn't
    // bubble out of the Cinema mount.
  }
});

onBeforeUnmount(() => {
  reportsDrawerOpen.value = false;
  window.removeEventListener("resize", updateCinemaImmersiveHeight);
  unlockCinemaPageScroll();
});

watch(hasData, async () => {
  await nextTick();
  updateCinemaImmersiveHeight();
});

function disposeScene(): void {
  stopQualityWatch?.();
  stopQualityWatch = null;
  replaceGeneratedCesiumModelUrl(null);
  replaceGeneratedCesiumStageVariants([]);
  replaceGeneratedCesiumLauncherModelUrl(null);
  vehicleScene?.dispose();
  vehicleScene = null;
  built = null;
  effectsScene?.dispose();
  effectsScene = null;
  syncEffectHandles();
  // Dispose the neutral sky IBL used by the transparent effects layer.
  if (scene && hybridSkyEnv && scene.environment === hybridSkyEnv.texture) {
    scene.environment = null;
  }
  hybridSkyEnv?.dispose();
  hybridSkyEnv = null;
  // HeatShimmer's ShaderPass is owned by the composer once inserted; the
  // effects host clears the reference above, and composer.dispose() frees the
  // pass from the post-processing chain.
  cinematicComposer.dispose();
  threeScene?.dispose();
  threeScene = null;
  renderer = null;
  scene = null;
  camera = null;
}

watch(
  () => sim.telemetry,
  () => markVisited(),
);

// R4.5.5 — Live mode lifecycle. Watch the toggle and run/pause the
// WASM loop accordingly. Replay leaves the WASM untouched so the
// existing scrubber path keeps working.
// J-STAGE4-LIVE.RETIRE — cinemaMode lifecycle watcher deleted. Cinema
// is replay-only (constant `'replay'` since J-STAGE4-LIVE.1), so
// `live.play()` / `live.pause()` callsites are gone with the
// `useSimLoop` instance.

// R4.5.1 — Replay-only HUD snapshot adapter. The `live.snapshot`
// branch is gone (no WASM sim); the legacy `TelemetrySample` adapter
// (`telemetrySampleToSnapshot`) is the only path now. Downstream UI
// (SimHud, FlightStats) still sees one canonical `SnapshotJs` shape.
const hudSnapshot = computed(() => {
  return currentSample.value
    ? telemetrySampleToSnapshot(currentSample.value)
    : null;
});

// J-ENV-MSIS Phase 5D — the density-@-altitude readout for the atmosphere
// overlay badge. Reads the interpolated per-sample density (kg/m³) + altitude
// (m → km) at the current replay cursor. `density` is optional on the sample
// (mock previews omit it) → the badge renders "—" rather than a fabricated
// zero (Rule #36). This is the SAME density the run consumed, not a re-query.
const hudDensityReadout = computed<{
  densityKgM3: number | null;
  altKm: number | null;
}>(() => {
  const s = currentSample.value;
  if (!s) return { densityKgM3: null, altKm: null };
  const rho =
    typeof s.density === "number" && Number.isFinite(s.density)
      ? s.density
      : null;
  const altKm =
    typeof s.alt === "number" && Number.isFinite(s.alt) ? s.alt / 1000 : null;
  return { densityKgM3: rho, altKm };
});

const hudDensityReadoutText = computed(() => {
  const { densityKgM3, altKm } = hudDensityReadout.value;
  const rhoTxt = densityKgM3 == null ? "—" : densityKgM3.toExponential(3);
  const altTxt = altKm == null ? "—" : altKm.toFixed(1);
  return t("stage4.page44.densityReadout", { rho: rhoTxt, alt: altTxt });
});

// R4.5 — Trail replay state is owned by the PreviewCinematic replay-frame
// driver; Page44 still owns high-level replay/crash events.

const phaseColor = computed(() => {
  // J-R7.RULE52.1 / F15 — F-EXPERT-4 closure (phase indicator drift).
  // Pre-fix the pill switched on the 6-bucket UI category
  // (`currentSample.value.phase`) and missed the
  // 'preflight' state entirely. Now we color by the 6-bucket category
  // explicitly (the same source the canonical label below resolves
  // through). Safe mode gets its own danger color.
  const p = currentSample.value?.phase;
  switch (p) {
    case "preflight":
      return "text-text-muted";
    case "boost":
      return "text-warning";
    case "coast":
      return "text-accent";
    case "apogee":
      return "text-success";
    case "terminal":
      return "text-danger";
    case "safe":
      return "text-danger";
    default:
      return "text-text-muted";
  }
});

/**
 * F15 (phase indicator drift, F-EXPERT-4) closure — Rule #52 §canonical
 * naming. The top-left pill now renders the SAME canonical 17-bucket
 * `flightPhaseLabel(...)` string the SimHud component does, so the
 * operator never sees "coast" on the pill and "CoastAscent" 30 px
 * below it on the HUD for the same data point.
 *
 * Maps the 6-bucket UI category → representative C++ FlightPhase int
 * (`phaseStringToInt`) → canonical label (`flightPhaseLabel`). The
 * fallback "Idle" matches the pre-fix string so an no-telemetry state
 * remains visually identical.
 */
const phaseLabelText = computed<string>(() => {
  const p = currentSample.value?.phase;
  if (p == null) return "idle";
  return flightPhaseLabel(phaseStringToInt(p));
});

/**
 * J-EXPERT-D2.RULE88 (2026-06-05) — Rule #88 Disclosure Proximity
 * Discipline. Closes F-EXPERT-D2: the 3 banners above the canvas
 * (VisualPhysics + Staleness + Provenance) are geographically separated
 * from the KPI grid the operator's eye lands on. This computed maps
 * the current Cinema + sim-store state to one of 6 source variants
 * (see `SimHudSourceBadge.vue`) and is passed into `<SimHud :source>`
 * so the badge sits INSIDE the same KPI grid card as Apogee / Speed /
 * G-load — same visual region as the values it disclaims.
 *
 * Decision ladder (first match wins):
 *   1. No snapshot yet → 'idle' (badge self-hides)
 *   2. Live mode + visual-physics decoupled → 'live-default'
 *      (catastrophic: 3D mesh = your vehicle, physics = default factory)
 *   3. Replay mode + run is stale (Rule #73) → 'replay-stale'
 *      (vehicle edited after the run; KPIs are for the old version)
 *   4. Replay mode + signed vehicle (Rule #75) → 'replay-signed'
 *   5. Replay mode + sandbox or legacy run (Rule #75) → 'replay-sandbox'
 *
 * The vehicle name surfaced on the badge is `useVehicleStore.draft.name`
 * (e.g. "AIM-9 Lite"), so the disclosure carries the same identifier
 * the operator chose, not a hash.
 */
const hudSourceVehicleName = computed<string | null>(() => {
  const name = vehicle.draft.name.trim();
  return name && name.length > 0 ? name : null;
});

const hudSource = computed(() => {
  if (!hudSnapshot.value) return "idle" as const;
  // J-EXPERT-D4.RULE89 (2026-06-05) — Vehicle SWITCH detection takes
  // PRECEDENCE over every other variant. A switched vehicle is the
  // catastrophic case (KPIs for vehicle A, 3D mesh + sidebar for
  // vehicle B); the operator must see this BEFORE any
  // staleness/provenance/visual-physics nuance.
  if (sim.runVehicleMismatched) return "mismatch-vehicle" as const;
  if (visualPhysicsDecoupled.value) return "live-default" as const;
  if (sim.runResultIsStale) return "replay-stale" as const;
  const prov = sim.runVehicleProvenance;
  if (prov === "signed") return "replay-signed" as const;
  // Both 'sandbox' and 'none' (legacy run without provenance metadata)
  // surface as sandbox so the chip is honest about the lack of signed
  // backing — never a false positive "signed" claim.
  return "replay-sandbox" as const;
});

// R4.5.6 — Crash panel handlers.
// ``save`` hands the FlightStats snapshot to the sim store's verdict
// (so the Review page + /api/flights/save can pick it up). ``replay``
// rewinds the scrubber and switches back to replay mode so the user
// can watch the run again.
//
// J-EXPERT-D6.RULE90 (2026-06-05) — Rule #90 Origin-Stamp Integrity
// closure. Pre-fix this function spread `...v.kpis` over the previous
// real-backend stamp, so `verdict.kpis.source` stayed at 1 ("real
// backend") while the values became WASM default-factory numbers. The
// sign-off validator's `if (source === 0)` mock-only rejection missed
// it; F-EXPERT-D6 → certification chain accepts WASM defaults as if
// they were the real backend's output for the operator's vehicle.
//
// The fix is structural: every override of KPI values MUST set
// `source` together with them. We import the canonical SOURCE_TAG
// constant (Rule #23 single source of truth) and stamp WASM_LIVE so
// the validator's `isSignableSource(source)` check rejects this
// payload with a Rule #90-specific remediation ("Cinema crash save —
// trigger a real /api/runs before signing").
function handleCrashSave() {
  const v = sim.draft.verdict;
  if (v) {
    sim.update({
      verdict: {
        ...v,
        kpis: {
          ...v.kpis,
          // ── Rule #90: stamp BEFORE the value overrides so the gate
          // visually pairs (stamp, values) in the same object literal.
          source: SOURCE_TAG.WASM_LIVE,
          apogee_m: Math.round(flightStats.value.apogeeM),
          max_q_pa: Math.round(flightStats.value.maxDynamicPressurePa),
          max_g: Number(flightStats.value.maxGLoad.toFixed(2)),
          flight_time_s: Number(flightStats.value.flightTimeSec.toFixed(1)),
          impact_v_ms: crashEvent.value
            ? Math.round(crashEvent.value.impactSpeedMs)
            : 0,
          // J-CINEMA.4.3 (F-EXPERT-10) — informational impact severity
          // (nominal_landing / hard_landing / high_speed_impact /
          // catastrophic). No sign impact; just richer crash provenance.
          crash_kind: crashEvent.value?.kind ?? "none",
        },
      },
    });
  }
  crashFrameState.value = crashFrame.clearEvent();
}

function handleCrashReplay() {
  crashFrameState.value = crashFrame.reset();
  dustBurstFired = false;
  plumeWasEmitting = false;
  particles = effectsScene?.resetParticles() ?? particles;
  // R7.35.1 — rebuild the physics-coupled plume so the next run starts
  // with an empty particle pool (no leftover dead-particle bookkeeping).
  // EngineGlow / SonicCone / HeatShimmer hold no per-run
  // state and only need a `setEnabled(true)` to recover after a crash.
  exhaustPlume = effectsScene?.resetExhaustPlume() ?? exhaustPlume;
  engineThrustSound?.stop();
  engineGlow?.setEnabled(true);
  sonicCone?.setEnabled(true);
  heatShimmer?.setEnabled(true);
  replayFrame.resetTrail(trail);
  // Cinema is replay-only now; crash replay only needs to reset the scrubber.
  reset();
}

function handleCrashDismiss() {
  crashFrameState.value = crashFrame.clearEvent();
}
</script>

<template>
  <div
    class="overflow-hidden"
    :class="hasData ? 'space-y-4' : 'space-y-8'"
    @wheel.prevent
  >
    <header v-if="!hasData" class="space-y-3" data-testid="cinema-page-intro">
      <div class="flex flex-wrap items-baseline gap-3">
        <div class="text-2xs text-text-muted">
          {{ t("wizardChrome.pageLabel", { page: "4.4" }) }}
        </div>
        <span
          class="rounded-full border border-accent/30 bg-accent/[0.08] px-2 py-0.5 text-2xs text-accent"
        >
          {{ t("stage4.page44.mode") }}
        </span>
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage4.page44.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage4.page44.subtitle") }}
      </p>
    </header>

    <!--
      Stage 4 is a single Cinema surface, but Verify remains protected by the
      signed simulate artifact. Keep that hand-off first and always visible in
      the page flow; its contained drawer hosts the canonical ApprovalGate and
      the Continue action still traverses the guarded `stage.verify` route.
    -->
    <CinemaProgressionDock />

    <!--
      J-R7.RULE85.INFRA.1 — Rule #85 §Pattern 3 advisory banner.
      J-CINEMA.1.1-AERO-C — extended with variant prop so the banner
      disambiguates 3 decoupling states:
        * 'decoupled' (default) — neither spec nor aero reach the sim
        * 'scalars_only' — spec reaches (Option د) but aero is synthetic
        * 'aero_fetch_failed' — catalog aero fetch errored (404/422/503)
      MUST sit BEFORE the HUD/canvas section so the operator reads the
      identity-decoupling disclosure before any KPI lands on screen.
      Self-hides in Replay mode (cinemaMode === 'replay') — REST
      telemetry IS the user's vehicle so there is no decoupling there.
      Self-hides when both spec + aero reach the sim (the AERO-C
      closure path — Cinema Live ↔ /api/runs parity).
      See `MOCK_DEBT::cinema-live-aero-from-default-factory-synthetic`
      for the J-CINEMA.1.1-AERO-C closure tracker.
      @req SR-RULE85-001 SR-CINEMA-AERO-001 Rule #85 Rule #36
    -->
    <VisualPhysicsDecouplingBanner
      :active="visualPhysicsDecoupled"
      :variant="bannerVariant === 'none' ? 'decoupled' : bannerVariant"
    />

    <!--
      J-EXPERT-D4.RULE89 (2026-06-05) — Rule #89 Vehicle Identity
      Continuity. Mounted SECOND (after the Visual-Physics advisory,
      BEFORE the staleness + provenance banners) because a vehicle
      SWITCH is the loudest of the four conditions: KPIs for vehicle
      A while the 3D mesh, the sidebar, and the wizard all show
      vehicle B. RED + animate-pulse + side-by-side UUID rendering.
      Self-hides when no mismatch (`sim.runVehicleMismatched: false`).
      @req SR-RULE89-001 Rule #89
    -->
    <RunVehicleMismatchBanner @re-run="onRerunRequested" />

    <!--
      J-R7.RULE73.2 (banner sweep) — Rule #73 (Run-Result Identity
      Binding). Mounted SECOND in the banner stack so the operator sees
      "the visual ≠ physics in Live mode" first, then "the run results
      may also be stale". Both self-hide when not applicable.
      @req SR-DSN-RUN-PROVENANCE-001 Rule #73
    -->
    <RunStalenessBanner @re-run="onRerunRequested" />

    <div
      v-if="!hasData"
      class="rounded-md border border-warning/30 bg-warning/[0.06] p-4 text-2xs text-warning"
    >
      {{ t("cinemaBody.noData") }}
    </div>

    <template v-else>
      <!-- ── Cinematic stage with HUD overlay ──────────────────── -->
      <!--
        J-CINEMA.THEATER — the stage is the hero of this page. Default height
        is now viewport-relative (`h-[72vh]`, was a fixed 560 px) so the 3D
        replay dominates the fold. Cinema now always fills the PreviewMultiView
        display surface without leaving it. The shared cinematic lifecycle
        observes the section and re-fits the renderer + camera aspect on mount.
      -->
      <div ref="cinemaStageRef">
        <PreviewMultiView
          :source="cachedPreviewSource"
          :current-time-s="sim.scrubberT"
          :is-playing="playing"
          :play-speed="playSpeed"
          :can-play="sim.telemetry !== null"
          :step-s="sim.telemetry?.meta.dtHistorySec ?? 0.05"
          :show-transport="!theater"
          :show-charts-pane="false"
          :show-mini-charts="true"
          :mini-charts-collapsible="true"
          :mini-charts-collapse-label="t('cinemaBody.miniChartsCollapse')"
          :mini-charts-expand-label="t('cinemaBody.miniChartsExpand')"
          :mini-charts-height="72"
          :decision-dock-active="simulationTargetAccuracy !== null"
          :show-map-target-accuracy-readout="false"
          chart-set="flight"
          :immersive="theater"
          :immersive-height="cinemaImmersiveHeight"
          @toggle-play="togglePlay"
          @reset="reset"
          @seek="seekPreview"
          @speed-change="setSpeed"
        >
          <template #decisionDock>
            <TargetAccuracyReadout
              v-if="simulationTargetAccuracy"
              variant="dock"
              :view="simulationTargetAccuracy"
            />
          </template>

          <template #cinematic>
            <PreviewCinematic
              ref="cinematicRef"
              :key="`cinema-world-cesium-${cinemaVisualIdentity}-${
                cinemaEffectsLayerEnabled ? 'effects' : 'model-only'
              }`"
              :theater="theater"
              :expand-label="t('cinemaBody.expand')"
              :collapse-label="t('cinemaBody.collapse')"
              :toggleable="false"
              :transparent-bg="true"
              :canvas-active="cinemaEffectsLayerEnabled"
              toolbar-anchor="top-left"
            >
              <!--
                J-CINEMA-DEPTH — the real-world Cesium globe and the visible
                vehicle share ONE renderer + ONE depth buffer. The transparent
                Three.js layer now carries effects only; its vehicle group stays
                hidden in Cesium mode because a cross-canvas body cannot be
                occluded by terrain. Same telemetry source, so the HUD overlays
                below keep reading the identical run (Rule #85).
              -->
              <template #worldBackdrop>
                <div
                  class="absolute inset-0 z-0"
                  data-testid="cinema-cesium-layer"
                >
                  <PreviewCinematicCesium
                    :samples="sim.telemetry?.samples ?? []"
                    :launch-site="cesiumLaunchSite"
                    sample-altitude-reference="launch_relative"
                    :model-url="cesiumModelUrl"
                    :launcher-model-url="generatedCesiumLauncherModelUrl"
                    :axis-convention="replayAxisConvention"
                    :anchor-launch-to-terrain="
                      sim.externalReplaySource?.geodeticOrigin ===
                      'mission-rebased'
                    "
                    :length-m="cesiumVehicleDims.lengthM"
                    :diameter-m="cesiumVehicleDims.diameterM"
                    :target-accuracy="simulationTargetAccuracy"
                    :show-target-accuracy-readout="false"
                    :contact-envelope="cesiumVehicleContactEnvelope"
                    :current-time-s="sim.scrubberT"
                    :fin-deflections="currentSample?.finDeflections ?? []"
                    :fin-station-from-reference-m="
                      cesiumControlSurfaceGeometry?.stationFromReferenceM ??
                      null
                    "
                    :fin-inspection-span-m="
                      cesiumControlSurfaceGeometry?.inspectionSpanM ?? null
                    "
                    :camera-mode="cameraMode"
                    :follow="cameraMode !== 'free'"
                    height="100%"
                    @camera-sync="onCesiumCameraSync"
                    @terrain-status="onCesiumTerrainStatus"
                  />
                </div>
              </template>

              <!-- R4.5.1 — Realistic HUD overlay (source-backed KPIs synced with the
             3D replay). Keep the 3D-owned HUD here so Cinema retains its
             original local overlay/layering; the map gets its own synchronized
             copy through `#sharedOverlay` below. -->
              <SimHud
                v-model:collapsed="cinemaHudCollapsed"
                :snapshot="hudSnapshot"
                :mode="cinemaMode"
                :collapsible="true"
                :show-header-badges="false"
                :transport-safe-area="true"
                panel-id="cinema-hud-panel"
                :collapse-label="t('cinemaBody.hudCollapse')"
                :expand-label="t('cinemaBody.hudExpand')"
                :source="hudSource"
                :source-vehicle-name="hudSourceVehicleName"
                :vehicle-spec="designSpec"
                :scheduler-rates="
                  sim.lastRunSnapshot?.schedulerRatesAtRun ?? null
                "
              />

              <!--
          J-STAGE4-LIVE.1 (2026-06-06) — Camera toggle only. The
          previous LiveModeToggle (WASM Live vs Replay) is gone:
          Cinema is replay-only now, playing the same /api/runs
          trajectory the operator already saw in the GNC Live Lab
          (single physics engine; F85 closed by removing the
          divergence source — Rule #85 + #20 + #51). The aero-hint
          self-hides because `cinemaMode === 'live'` is now constant
          false (the v-if collapses) — no need to delete it this
          session; Phase 2 (J-STAGE4-LIVE.RETIRE) tears the dead
          WASM machinery out wholesale.
        -->
              <template #toolbar>
                <button
                  v-if="sim.externalReplaySource?.kind === 'gnc-design'"
                  type="button"
                  class="pointer-events-auto inline-flex h-8 items-center gap-1.5 rounded-md border border-warning/40 bg-warning/10 px-3 font-mono text-2xs text-warning transition-colors hover:bg-warning/20"
                  data-testid="cinema-return-to-mission"
                  @click="returnToMissionSimulation"
                >
                  Run signed/current mission
                </button>
                <ExternalFlightImporter
                  :launch-site="mission.draft.launchSite"
                />

                <div class="relative" data-testid="cinema-secondary-tools-zone">
                  <details class="group" data-testid="cinema-tools-disclosure">
                    <summary
                      class="pointer-events-auto inline-flex h-8 cursor-pointer list-none items-center gap-1.5 rounded-md border border-white/10 bg-graphite/85 px-3 font-mono text-2xs text-text-secondary backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70"
                    >
                      <FileText :size="12" :stroke-width="1.6" />
                      <span>{{ t("cinemaBody.tools") }}</span>
                    </summary>
                    <div
                      class="pointer-events-auto absolute left-0 top-10 z-40 flex w-56 flex-col gap-1.5 rounded-md border border-white/10 bg-graphite/95 p-2 shadow-xl backdrop-blur-md"
                    >
                      <button
                        type="button"
                        class="inline-flex h-8 items-center gap-2 rounded-md px-2 font-mono text-2xs text-text-secondary transition-colors hover:bg-white/5 hover:text-accent"
                        data-testid="cinema-reports-drawer-toggle"
                        :title="t('stage4.page44.reportsDrawerHint')"
                        :aria-expanded="reportsDrawerOpen"
                        @click="reportsDrawerOpen = !reportsDrawerOpen"
                      >
                        <FileText :size="12" :stroke-width="1.6" />
                        <span>{{ t("stage4.page44.reportsDrawer") }}</span>
                      </button>
                      <button
                        type="button"
                        class="inline-flex h-8 items-center gap-2 rounded-md px-2 font-mono text-2xs transition-colors hover:bg-white/5"
                        :class="
                          atmosphereOverlayEnabled
                            ? 'text-accent'
                            : 'text-text-secondary hover:text-accent'
                        "
                        data-testid="cinema-atmosphere-overlay-toggle"
                        :title="t('stage4.page44.atmosphereOverlayHint')"
                        :aria-pressed="atmosphereOverlayEnabled"
                        @click="
                          atmosphereOverlayEnabled = !atmosphereOverlayEnabled
                        "
                      >
                        <Wind :size="12" :stroke-width="1.6" />
                        <span>{{ t("stage4.page44.atmosphereOverlay") }}</span>
                      </button>
                      <div
                        v-if="atmosphereOverlayEnabled"
                        class="flex items-center gap-1.5 rounded-md border border-accent/30 bg-accent/[0.08] px-2 py-1.5 font-mono text-3xs tabular-nums text-accent"
                        data-testid="cinema-atmosphere-density-readout"
                      >
                        <Wind
                          :size="11"
                          :stroke-width="1.6"
                          aria-hidden="true"
                        />
                        <span>{{ hudDensityReadoutText }}</span>
                      </div>
                      <dl
                        class="grid grid-cols-4 gap-x-2 border-t border-white/10 px-2 pt-2 font-mono text-3xs tabular-nums text-text-secondary"
                        data-testid="cinema-attitude-readout"
                      >
                        <div>
                          <dt>{{ t("cinemaBody.pitch") }}</dt>
                          <dd>
                            {{
                              currentSample
                                ? currentSample.pitch.toFixed(0)
                                : "—"
                            }}°
                          </dd>
                        </div>
                        <div>
                          <dt>{{ t("cinemaBody.roll") }}</dt>
                          <dd>
                            {{
                              currentSample
                                ? currentSample.roll.toFixed(0)
                                : "—"
                            }}°
                          </dd>
                        </div>
                        <div>
                          <dt>{{ t("cinemaBody.yaw") }}</dt>
                          <dd>
                            {{
                              currentSample
                                ? currentSample.yaw.toFixed(0)
                                : "—"
                            }}°
                          </dd>
                        </div>
                        <div>
                          <dt>{{ t("cinemaBody.aoa") }}</dt>
                          <dd>
                            {{
                              currentSample?.alpha != null &&
                              Number.isFinite(currentSample.alpha)
                                ? (
                                    currentSample.alpha *
                                    (180 / Math.PI)
                                  ).toFixed(1)
                                : "—"
                            }}°
                          </dd>
                        </div>
                      </dl>
                    </div>
                  </details>
                </div>

                <div data-testid="cinema-camera-zone">
                  <CameraModeToggle v-model="cameraMode" :compact="true" />
                </div>

                <div
                  v-if="cesiumTerrainStatus.state === 'ellipsoid'"
                  class="pointer-events-none inline-flex max-w-60 items-center rounded-md border border-warning/30 bg-graphite/85 px-2 py-1.5 font-mono text-3xs text-warning backdrop-blur-md"
                  data-testid="cinema-terrain-unavailable"
                  role="status"
                  :title="t('cinemaBody.terrainUnavailableHint')"
                >
                  {{ t("cinemaBody.terrainUnavailable") }}
                </div>
              </template>

              <!-- R4.5.6 — Crash summary overlay. Renders on top of the HUD
             once the crash detector fires; ``@save`` persists the
             flight KPIs, ``@replay`` rewinds the scrubber, ``@dismiss``
             just closes the panel. -->
              <CrashSummaryPanel
                v-if="crashEvent"
                :stats="flightStats"
                :event="crashEvent"
                :telemetry-samples="sim.telemetry?.samples ?? null"
                @save="handleCrashSave"
                @replay="handleCrashReplay"
                @dismiss="handleCrashDismiss"
              />

              <!--
          HUD: top-left phase pill.

          J-R7.RULE52.1 / F15 closure — the pill label is now derived
          via `flightPhaseLabel(phaseStringToInt(currentSample.phase))`
          so the operator sees the SAME canonical 17-bucket string
          that the SimHud overlay renders. Pre-fix the two
          showed different labels for the same data point (pill said
          "coast" while HUD said "CoastAscent"), a UX inconsistency
          flagged as F-EXPERT-4 in the deep audit.

          The color still switches on the 6-bucket UI category so a
          quick glance preserves the boost=orange / coast=cyan /
          apogee=green / terminal=red / safe=slate palette.
        -->
              <div
                class="pointer-events-none absolute left-1/2 top-2 z-20 flex max-w-48 -translate-x-1/2 flex-col items-center gap-1 rounded-md border border-white/10 bg-graphite/85 px-2.5 py-1.5 font-mono text-3xs backdrop-blur-md sm:max-w-64"
                data-testid="cinema-flight-status-zone"
              >
                <span class="flex items-center gap-2">
                  <span
                    class="inline-flex items-center gap-1"
                    :class="phaseColor"
                  >
                    <span
                      class="h-1.5 w-1.5 animate-pulse-soft rounded-full bg-current"
                    />
                    <span>{{ phaseLabelText }}</span>
                  </span>
                  <span class="text-text-muted">·</span>
                  <span class="tabular-nums text-text-secondary"
                    >T+ {{ sim.scrubberT.toFixed(2) }} s</span
                  >
                </span>
                <span
                  v-if="sim.externalReplaySource"
                  class="block w-full truncate border-t border-white/10 pt-1 text-center text-warning"
                  data-testid="cinema-external-replay-source"
                  :data-geodetic-origin="
                    sim.externalReplaySource.geodeticOrigin
                  "
                  :title="replaySourceTitle"
                  :data-replay-kind="sim.externalReplaySource.kind"
                >
                  {{ replaySourceTitle }}
                </span>
                <span
                  v-else
                  class="block w-full truncate border-t border-white/10 pt-1 text-center text-success"
                  data-testid="cinema-mission-run-source"
                  :title="replaySourceTitle"
                >
                  {{ replaySourceTitle }}
                </span>
                <span
                  v-if="sim.externalReplaySource"
                  class="block w-full truncate text-center text-text-muted"
                  data-testid="cinema-external-visual-disclosure"
                  :data-axis-convention="replayAxisConvention"
                  :title="externalVisualDisclosure"
                >
                  {{ externalVisualDisclosure }}
                </span>
                <span
                  v-if="sim.externalReplaySource"
                  class="block w-full truncate text-center text-text-muted"
                  data-testid="cinema-external-origin-provenance"
                  :title="externalReplayOriginLabel"
                >
                  {{ externalReplayOriginLabel }}
                </span>
              </div>
            </PreviewCinematic>
          </template>

          <template #sharedOverlay="{ activeView }">
            <div
              v-if="activeView === 'map' && sim.externalReplaySource"
              class="pointer-events-none absolute left-1/2 top-2 z-20 flex max-w-48 -translate-x-1/2 flex-col items-center rounded-md border border-white/10 bg-graphite/90 px-2.5 py-1.5 font-mono text-3xs backdrop-blur-md sm:max-w-64"
              data-testid="cinema-map-external-replay-source"
            >
              <span
                class="block w-full truncate text-center text-warning"
                :title="replaySourceTitle"
                :data-replay-kind="sim.externalReplaySource.kind"
              >
                {{ replaySourceTitle }}
              </span>
              <span
                v-if="sim.externalReplaySource"
                class="block w-full truncate text-center text-text-muted"
                :title="externalVisualDisclosure"
              >
                {{ externalVisualDisclosure }}
              </span>
              <span
                class="block w-full truncate text-center text-text-muted"
                :title="externalReplayOriginLabel"
              >
                {{ externalReplayOriginLabel }}
              </span>
            </div>

            <!-- R4.5.1 — Realistic HUD overlay (source-backed KPIs synced with active mode).
             J-EXPERT-D2.RULE88 — `:source` + `:source-vehicle-name` pass
             through to the in-card source badge so the disclosure sits
             in the same visual region as the KPIs (Rule #88 proximity
             discipline). Self-hides on `idle`.

             J-CINEMA.MAP-HUD — do not move the 3D HUD out of PreviewCinematic;
             add a synchronized map copy only. Hide it on Charts so it does not
             cover the plots. -->
            <SimHud
              v-if="activeView === 'map'"
              v-model:collapsed="cinemaHudCollapsed"
              :snapshot="hudSnapshot"
              :mode="cinemaMode"
              :collapsible="true"
              :show-header-badges="false"
              :transport-safe-area="true"
              panel-id="cinema-hud-panel"
              :collapse-label="t('cinemaBody.hudCollapse')"
              :expand-label="t('cinemaBody.hudExpand')"
              :source="hudSource"
              :source-vehicle-name="hudSourceVehicleName"
              :vehicle-spec="designSpec"
              :scheduler-rates="
                sim.lastRunSnapshot?.schedulerRatesAtRun ?? null
              "
            />
          </template>
        </PreviewMultiView>
      </div>

      <!-- J-REPORT-DISP Work B — scrollable reports drawer (page scroll is locked). -->
      <Teleport to="body">
        <div
          v-if="reportsDrawerOpen && hasData"
          class="fixed inset-0 z-[120]"
          data-testid="cinema-reports-drawer"
        >
          <button
            type="button"
            class="absolute inset-0 bg-black/55"
            :aria-label="t('stage4.page44.reportsDrawerClose')"
            @click="reportsDrawerOpen = false"
          />
          <aside
            class="absolute right-0 top-0 flex h-full w-[min(520px,94vw)] flex-col border-l border-line bg-graphite-deeper shadow-2xl"
            role="dialog"
            aria-modal="true"
            :aria-label="t('stage4.page44.reportsDrawerTitle')"
          >
            <header
              class="flex shrink-0 items-start justify-between gap-3 border-b border-line px-4 py-3"
            >
              <div>
                <h3 class="text-sm font-medium text-text-primary">
                  {{ t("stage4.page44.reportsDrawerTitle") }}
                </h3>
                <p class="mt-1 text-2xs leading-relaxed text-text-muted">
                  {{ t("stage4.page44.reportsDrawerHint") }}
                </p>
              </div>
              <button
                type="button"
                class="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-line text-text-secondary transition hover:border-accent/40 hover:text-text-primary"
                data-testid="cinema-reports-drawer-close"
                :aria-label="t('stage4.page44.reportsDrawerClose')"
                @click="reportsDrawerOpen = false"
              >
                <X :size="14" :stroke-width="1.8" />
              </button>
            </header>
            <div
              class="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3"
            >
              <RunReportPanels />
              <RunHistoryCharts />
              <RunEnvelopeCharts />
            </div>
          </aside>
        </div>
      </Teleport>
    </template>
  </div>
</template>
