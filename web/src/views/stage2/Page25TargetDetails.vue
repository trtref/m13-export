<script setup lang="ts">
/**
 * Stage 2.5 — Target Details (DESIGN_VISION §4).
 *
 * Form shape switches based on `mission.draft.targetType`:
 *   stationary → lat/lon/alt + facility + radius + CEP + TOT
 *   moving     → vehicle + initial position + speed + heading + maneuverability
 *   area       → shape + geometry placeholder
 *   none       → test kind + measurement goals
 */
import { computed, inject, onMounted, ref, watch, watchEffect } from "vue";
import type { Ref } from "vue";
import { Lock } from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import { t } from "@/i18n/useI18n";
import { fetchRecommendedMission } from "@/api/rockets";
import type { RocketProperties } from "@/api/rockets";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useMissionVehicleBindingStore } from "@/stores/useMissionVehicleBindingStore";
import { useRocketStore } from "@/stores/useRocketStore";
import {
  elevationProvenance,
  fetchElevation,
} from "@/api/elevation";
import {
  DEFAULT_INTEGRATION_FRAME,
  SIMULATION_SCENARIO_PAGES,
  type AreaTargetSpec,
  type IntegrationFrame,
  type MovingTargetSpec,
  type NoneTargetSpec,
  type RecommendedMission,
  type StationaryTargetSpec,
  type TargetSpec,
} from "@/types/simulationScenario";
import {
  buildQuickPickOptions,
  type QuickPickOption,
} from "@/lib/targetQuickPick";
import {
  decideTargetEnvelope,
  measuredEnvelopeMaxRangeM,
} from "@/lib/targetEnvelopeDecision";

const mission = useSimulationScenarioStore();
const physics = useMissionVehicleBindingStore();
const rocket = useRocketStore();

// J-R7.76 — signed/frozen read-only state, provided by MissionWizardLayout
// (Rule #23, mirrors Page 2.2 / 2.3 / 2.4). When the mission is signed the
// store's update() guard (J-R7.53) already rejects edits; this makes every
// input visibly read-only (`:disabled`) + bails the local mutation handlers
// AND the target-bootstrap watchEffect, so the operator gets an honest signal
// instead of typing into fields that are silently ignored (Rule #31 category 6).
// Page 2.5 was the lone Stage-2 authoring page missing this contract.
const legacySigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const injectedWizardLocked = inject<Ref<boolean> | null>("wizardLocked", null);
const isSigned = computed(
  () => injectedWizardLocked?.value ?? legacySigned.value,
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

// ── Input bounds — mirror the Pydantic StationaryTargetSpec / MovingTargetSpec
//    Field constraints in py_glue/m13_py/server/missions.py (Rule #14 parity /
//    Rule #32 envelope). HTML min/max only constrains the spinner arrows; a
//    TYPED out-of-range value would otherwise reach the draft and 422 the
//    PATCH /api/simulationScenarios/{id}/draft (extra="forbid" + ge/le), which the store
//    flush() swallows to serverState='error' (invisible here) — surfacing only
//    as a vague failure at sign time. Clamping on input keeps the draft
//    always-valid so the 422 never fires (Rule #31 category 4 / Rule #13).
const LAT_MIN_DEG = -90;
const LAT_MAX_DEG = 90;
const LON_MIN_DEG = -180;
const LON_MAX_DEG = 180;
const ALT_MIN_M = -500;
// Target altitude envelope (stationary alt_m + moving initial_alt_m). 20 km
// (≈ 65 000 ft) covers every ground target and every air-breathing aerial
// target (the highest aircraft service ceilings — U-2 / SR-71 class — top out
// ~21 km). It is DELIBERATELY below the missile's own flight envelope: an
// exo-atmospheric / mid-course ballistic-missile target (100s of km) is NOT a
// supported engagement here because the 6-DOF intercept + US-Standard-1976
// atmosphere modeling is validated for endo-atmospheric geometry only. Raising
// this to enable high-altitude intercept is a deliberate envelope expansion
// (it would imply exo-atmospheric capability the engagement model does not yet
// validate — Rule #32: a bound without a backing model is the Ariane-501 trap),
// tracked in MOCK_DEBT::mission-target-altitude-exo-atmospheric. Mirrors the
// Pydantic MovingTargetSpec.initial_alt_m / StationaryTargetSpec.alt_m le bound.
const ALT_MAX_M = 20_000;
const FACILITY_MAX_LEN = 120;
const RADIUS_MAX_M = 100_000;
const CEP_MAX_M = 100_000;
// The runnable simulation-scenario contract requires a real physical footprint and
// CEP threshold (> 0). Drafts imported from historical catalogs may still
// carry 0 as an "unknown" sentinel, but the first operator edit must move the
// value into the signable domain instead of reproducing the server-side 422.
const POSITIVE_TARGET_DISTANCE_MIN_M = 0.1;
const TOT_MAX_S = 10_000;
const SPEED_MAX_MPS = 2_000;

// Ch.6 "Practical Evasive Maneuvers" — the realizable target maneuver profiles
// wired into the closed-loop run (J-R7.CH6.1). Ramp / parabolic / optimal
// roll-reversal stay design-only (Ch.6 analysis disturbances / "unrealistic").
const MANEUVER_KINDS = computed(() => [
  {
    value: "constant" as const,
    label: t("targetDetailsBody.maneuverConstantLabel"),
    hint: t("targetDetailsBody.maneuverConstantHint"),
  },
  {
    value: "weave" as const,
    label: t("targetDetailsBody.maneuverWeaveLabel"),
    hint: t("targetDetailsBody.maneuverWeaveHint"),
  },
  {
    value: "vertical_s" as const,
    label: t("targetDetailsBody.maneuverVerticalSLabel"),
    hint: t("targetDetailsBody.maneuverVerticalSHint"),
  },
]);

/**
 * Parse a numeric input string and clamp it to [min, max]; empty / non-finite
 * ⇒ 0 (inside every field's range here). The single clamp gate every numeric
 * @input routes through so no field can write an out-of-range value to the
 * draft (Rule #23 shared helper, Rule #25 named bounds).
 */
function clampInput(raw: string, min: number, max: number): number {
  const v = parseFloat(raw);
  return Math.min(max, Math.max(min, Number.isFinite(v) ? v : 0));
}

const targetType = computed(() => mission.draft.targetType);

// Bootstrap a fresh target whenever targetType changes (or first mount).
watchEffect(() => {
  if (!targetType.value) return;
  // A signed draft is frozen — never bootstrap / re-shape its target.
  if (isSigned.value) return;
  const current = mission.draft.target;
  if (current && current.type === targetType.value) return;

  switch (targetType.value) {
    case "stationary":
      mission.update({
        target: {
          type: "stationary",
          lat_deg: 0,
          lon_deg: 0,
          alt_m: 0,
          facility: "",
          radius_m: 5,
          cep_m: 5,
          tot_s: null,
        } satisfies StationaryTargetSpec,
      });
      break;
    case "moving":
      mission.update({
        target: {
          type: "moving",
          vehicle: "aircraft",
          initial_lat_deg: 0,
          initial_lon_deg: 0,
          initial_alt_m: 5000,
          speed_mps: 250,
          heading_deg: 90,
          maneuverability_g: 0,
          // Default to a non-maneuvering target (constant velocity): the
          // commanded maneuver is opt-in so the legacy path stays bit-exact.
          maneuver_g: 0,
          maneuver_dir: "right",
          // Ch.6 evasive shaping — constant (Ch.5 step) by default (J-R7.CH6.1).
          maneuver_kind: "constant",
          maneuver_freq_rad_s: 1,
        } satisfies MovingTargetSpec,
      });
      break;
    case "area":
      mission.update({
        target: {
          type: "area",
          shape: "circle",
          geometry: [0, 0, 50],
          centerAltM: 0,
          altitudeMode: "absolute",
          elevationProvenance: null,
        } satisfies AreaTargetSpec,
      });
      break;
    case "none":
      mission.update({
        target: {
          type: "none",
          testKind: "full-envelope",
          measurementGoals: ["max-Q", "max-G", "apogee"],
        } satisfies NoneTargetSpec,
      });
      break;
  }
});

const target = computed<TargetSpec | null>(() => mission.draft.target);

// GEODETIC_TARGET_ECEF_MASTER_PLAN §1.4 / step 4 — on a LOCKED catalog
// reference the stationary target is a display-only point the backend derived
// from the catalog's relative capability range (`ned_to_geodetic` at the launch
// origin); it is not a surveyed aim point. Show the disclosure for that exact
// context (the run still flies the relative range directly, acceptance A1). An
// operator-authored / customized target owns its coordinate, so it is excluded.
const showDerivedTargetDisclosure = computed(
  () =>
    mission.draft.targetPose !== null &&
    target.value?.type === "stationary",
);

// ── Earth model (integration frame) — GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 ──
//
// The operator's EXPLICIT choice of trajectory-integration frame. A pure
// manual choice (§5.2): there is deliberately NO `auto` member, NO range
// threshold, and NO curvature warning. `ecef` is the system-owned default;
// `flat_ned` is an explicit legacy-compatibility choice.
//
// PHASE 3 (LIVE): the choice is now plumbed onto the run payload
// (RunRequest.integration_frame) — 'ecef' selects the J2 round-earth propagator;
// flat_ned stays an explicit bit-exact compatibility path. Both frames are
// selectable; null resolves to the ECEF system default. The
// server requires a launch-site latitude for 'ecef' (J2/Coriolis are anchored at
// the pad) and returns a clear 422 if it is missing.
const EARTH_MODELS: ReadonlyArray<{
  value: IntegrationFrame;
  available: boolean;
}> = [
  { value: "ecef", available: true },
  { value: "flat_ned", available: true },
];

// null is a historical persistence sentinel, not a runtime policy. Editable
// work resolves it to the system-owned ECEF default.
const integrationFrame = computed<IntegrationFrame>(
  () => mission.draft.integrationFrame ?? DEFAULT_INTEGRATION_FRAME,
);

function selectFrame(frame: IntegrationFrame, available: boolean): void {
  if (isSigned.value) return;
  if (!available) return; // `ecef` is gated until Phase 3 — no-op.
  mission.update({ integrationFrame: frame });
}

// ── J-MIS.3.2 — Rule #18-extended envelope reach indicator ───────────────────
//
// J-GAP18 — rocket id + display identity come from the Rule #75 binding
// SSOT. Pre-fix this always resolved cloneSource → "Qabthah1" even when
// the mission pinned a differently-named / differently-massed signed
// vehicle, so the operator saw "Qabthah1 verified reach 3.5 km" as if
// that were the pinned vehicle's reach.
const reachDisplayId = computed(() => physics.binding.displayId);
const catalogAncestorDiffers = computed(
  () => physics.binding.catalogAncestorDiffers,
);
const catalogAncestorId = computed(
  () => physics.binding.rocketModelId,
);

// The rocket's VERIFIED mission-campaign point (`recommended_mission.target.
// range_m`). `fetchRecommendedMission` collapses 404 → null (a valid "no
// verified mission" state, not a failure) and only throws on a real error,
// which we surface non-blockingly (Rule #13). This is historical evidence for
// one successful campaign run, NOT the current target's envelope verdict and
// NOT a maximum-range boundary. The current-target decision below is allowed
// to read only `mission_envelope.max_range_m` (Rule #15/#36 SSOT).
const reach = ref<RecommendedMission | null>(null);
const reachError = ref<string | null>(null);
let reachToken = 0;
watch(
  () => physics.binding.rocketModelId,
  (id) => {
    const token = ++reachToken;
    reach.value = null;
    reachError.value = null;
    if (!id) return;
    void fetchRecommendedMission(id)
      .then((m) => {
        if (token === reachToken) reach.value = m;
      })
      .catch((e: unknown) => {
        if (token !== reachToken) return;
        reach.value = null;
        reachError.value = e instanceof Error ? e.message : String(e);
      });
  },
  { immediate: true },
);

const reachRangeM = computed<number | null>(
  () => reach.value?.target?.range_m ?? null,
);

// Earth mean radius (IUGG R1) for the great-circle ground range. The target on
// this page is geographic (lat/lon), while the catalog envelope is a launch-
// site-relative downrange bound. We compare the great-circle SURFACE distance
// from the launch site to that measured bound — a real, honestly labelled
// quantity (Rule #36), NOT a fabricated NED projection. When the launch site
// (Page 2.2) or a geographic target is missing we show the catalog facts only
// and claim no current-target verdict (Rule #38).
const EARTH_MEAN_RADIUS_M = 6_371_008.8;

function greatCircleRangeM(
  aLatDeg: number,
  aLonDeg: number,
  bLatDeg: number,
  bLonDeg: number,
): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(bLatDeg - aLatDeg);
  const dLon = toRad(bLonDeg - aLonDeg);
  const lat1 = toRad(aLatDeg);
  const lat2 = toRad(bLatDeg);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_MEAN_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

// Geographic aim point: stationary lat/lon, moving initial lat/lon, or an
// area-circle centre. `none` test flights have no aim point → null (no range
// check applies).
const targetGeo = computed<{ lat: number; lon: number } | null>(() => {
  const t = target.value;
  if (!t) return null;
  if (t.type === "stationary") return { lat: t.lat_deg, lon: t.lon_deg };
  if (t.type === "moving")
    return { lat: t.initial_lat_deg, lon: t.initial_lon_deg };
  if (t.type === "area" && t.geometry.length >= 2)
    return { lat: t.geometry[0], lon: t.geometry[1] };
  return null;
});

const groundRangeM = computed<number | null>(() => {
  const ls = mission.draft.launchSite;
  const tg = targetGeo.value;
  if (!ls || !tg) return null;
  return greatCircleRangeM(ls.lat_deg, ls.lon_deg, tg.lat, tg.lon);
});

// ── J-MIS-TARGET-QUICK-PICK — preset coordinates at canonical distances ─────
//
// The user's 2026-06-05 request: a dropdown of ready-to-apply target
// coordinates at 2 / 3 / 5 / 50 km from the launch site, scaled to the
// selected rocket's range capability. Built from THREE inputs:
//
//   1. Launch site (Page 2.2 `mission.draft.launchSite`) — the establisher
//      of the geographic origin.
//   2. Launch heading (Page 2.3 `mission.draft.launchSetup.azimuth_deg`) —
//      the bearing default. So "5 km away" means "5 km along the direction
//      you said you'd fire", which is the natural cross-page handoff
//      (Rule #41 — registered in QUANTITY_HANDOFF.yaml::launch-site-to-
//      target-quick-pick).
//   3. Rocket's `mission_envelope.max_range_m` — a measured sweep benchmark,
//      with `range_limit_kind=validated_upper_bound` required before it may
//      become an in/out verdict. The verified
//      `recommended_mission.target.range_m` remains the fallback (the
//      catalog only ships the envelope block for rockets that ran J-AIR.6
//      `tools/compute_rocket_mission_envelope.py`). Rule #37 input-derived
//      physics: a 4 km Qabthah1 never shows a 50 km option, and a 42 km
//      AIM-9 Lite shows up to 42 km.
//
// The quick-pick may use a benchmark to keep suggestions practical. The
// advisory verdict remains unknown unless the backend explicitly validates an
// upper bound; a finite passive sweep cannot disprove a guided trajectory.
//
// Real rocket id for envelope properties (rejects unbound / family-alias).
const realRocketId = computed<string | null>(
  () => physics.binding.rocketModelId,
);

// Lazy-fetch the full RocketProperties block (cached in the store). We need
// only the `mission_envelope.max_range_m` scalar — the rest of the block is
// already cached for other consumers, so this `propertiesFor` is free after
// the first hit (Rule #23 single fetch path).
const rocketProps = ref<RocketProperties | null>(null);
let propsToken = 0;
watch(
  realRocketId,
  async (id) => {
    const token = ++propsToken;
    rocketProps.value = null;
    if (!id) return;
    try {
      // Make sure the catalog is loaded so propertiesFor knows the id.
      await rocket.ensureLoaded();
      if (token !== propsToken) return;
      const props = await rocket.propertiesFor(id);
      if (token === propsToken) rocketProps.value = props;
    } catch {
      // The family-alias loud-raise + any 404 / network error is non-fatal
      // here — the quick-pick simply falls back to the verified-reach
      // range source (Rule #13 — failure is visible via the existing reach
      // advisor + the dropdown's empty / hint state).
      if (token === propsToken) rocketProps.value = null;
    }
  },
  { immediate: true },
);

// Measured sweep benchmark used for display and quick-pick scaling. The
// decision helper independently requires `validated_upper_bound`; this value
// alone is never promoted into a hard physical limit (Rule #36 honest).
const envelopeMaxRangeM = computed<number | null>(() =>
  measuredEnvelopeMaxRangeM(rocketProps.value?.mission_envelope),
);
const envelopeRangeBasisLabel = computed<string>(() => {
  const envelope = rocketProps.value?.mission_envelope;
  if (envelope?.range_limit_kind === "validated_upper_bound") {
    return t("targetDetailsBody.rangeBasisValidatedUpperBound");
  }
  if (envelope?.range_basis === "passive_ballistic_ground_impact_sweep") {
    return t("targetDetailsBody.rangeBasisPassiveBallistic");
  }
  if (envelope?.range_basis === "air_launch_guided_flight_sweep") {
    return t("targetDetailsBody.rangeBasisAirLaunchSweep");
  }
  return t("targetDetailsBody.rangeBasisEmpiricalSweep");
});

// One current-target decision, sourced from the same catalog semantics the
// backend Rule #18 collector consumes. Only an explicitly validated upper
// bound votes. Benchmark-only, missing, or malformed data produces `unknown`,
// never a fabricated red or green verdict (Rule #13/#36).
const targetEnvelopeDecision = computed(() =>
  decideTargetEnvelope(
    groundRangeM.value,
    rocketProps.value?.mission_envelope,
  ),
);
const targetEnvelopeVerdict = computed(
  () => targetEnvelopeDecision.value.verdict,
);

// Advisory only (Rule #34 sandbox): a target outside the measured catalog
// envelope is flagged but NEVER disabled. The backend
// `rule-18-mission-range` collector remains authoritative on the run.
const exceedsReach = computed<boolean>(
  () => targetEnvelopeVerdict.value === "out",
);

const quickPickMaxRangeM = computed<number | null>(
  () => envelopeMaxRangeM.value ?? reachRangeM.value,
);
const quickPickRangeSource = computed<"envelope" | "verified" | null>(() => {
  if (envelopeMaxRangeM.value !== null) return "envelope";
  if (reachRangeM.value !== null) return "verified";
  return null;
});

// The launch heading (compass °, 0 = N) from Page 2.3. null on a fresh
// draft — the helper defaults to 0° / N + the label spells the bearing out
// so the defaulting is visible.
const launchAzimuthDeg = computed<number | null>(
  () =>
    mission.draft.launchSetup?.azimuth_mode === "target"
      ? null
      : (mission.draft.launchSetup?.azimuth_deg ?? null),
);

// The launch site mapped into the GeoOrigin shape the helper consumes.
const launchOrigin = computed(() => {
  const ls = mission.draft.launchSite;
  if (!ls) return null;
  return { lat: ls.lat_deg, lon: ls.lon_deg, alt: ls.alt_m };
});

const quickPickOptions = computed<QuickPickOption[]>(() =>
  buildQuickPickOptions(
    launchOrigin.value,
    quickPickMaxRangeM.value,
    launchAzimuthDeg.value,
  ),
);

// Track which option is currently selected ONLY for the visual feedback
// (the matching distance highlights in the menu). The applied state lives
// in the draft itself — this is just a "did the operator just pick X" flag
// that resets when the menu opens.
const lastPickedDistanceM = ref<number | null>(null);

/**
 * Apply a quick-pick option to the active target shape. Routes through the
 * same `patchStationary` / `patchMoving` / `patchArea*` helpers as the raw
 * inputs so the signed-draft guard + type guard are shared (Rule #23). No
 * write happens when the draft is signed (the same guard the inputs use).
 */
function applyQuickPick(opt: QuickPickOption): void {
  if (isSigned.value) return;
  const t = target.value;
  if (!t) return;
  lastPickedDistanceM.value = opt.distance_m;

  switch (t.type) {
    case "stationary":
      patchStationary({ lat_deg: opt.lat_deg, lon_deg: opt.lon_deg });
      break;
    case "moving":
      patchMoving({
        initial_lat_deg: opt.lat_deg,
        initial_lon_deg: opt.lon_deg,
      });
      break;
    case "area":
      // Write the circle centre (geometry[0], geometry[1]). The radius
      // (geometry[2]) is left untouched — the operator may have already
      // tuned it on this page.
      patchAreaGeometry(0, opt.lat_deg);
      patchAreaGeometry(1, opt.lon_deg);
      break;
    // 'none' has no aim point — the dropdown is hidden in that branch.
  }
}

// Make sure the catalog is loaded early so the dropdown can populate without
// waiting for the user to interact with another widget first.
onMounted(() => {
  void rocket.ensureLoaded().catch(() => {
    // Non-fatal for this advisory picker: missing catalog data already
    // collapses quick-pick options to the visible empty / no-range state.
  });
});

function patchStationary(p: Partial<Omit<StationaryTargetSpec, "type">>) {
  if (isSigned.value) return;
  if (target.value?.type !== "stationary") return;
  const editsCoordinate =
    "lat_deg" in p || "lon_deg" in p || "alt_m" in p;
  mission.update({
    target: {
      ...target.value,
      ...(editsCoordinate && !("altitudeMode" in p)
        ? { altitudeMode: "absolute" as const, elevationProvenance: null }
        : {}),
      ...p,
    },
  });
}

// J-MIS.ELEVATION-LOCAL — auto-fill stationary target altitude from the
// offline DEM when the operator manually edits lat or lon. Same debounced
// pattern as Page 2.2: only fires when alt_m is 0 (unset), so a hand-
// entered altitude is never overwritten.
let _elevTimer: ReturnType<typeof setTimeout> | null = null;
watchEffect((onCleanup) => {
  const tgt = target.value;
  if (!tgt || isSigned.value) return;
  if (tgt.type !== "stationary") return;
  if (tgt.alt_m !== 0) return;
  const lat = tgt.lat_deg;
  const lon = tgt.lon_deg;
  if (lat === 0 && lon === 0) return;
  if (_elevTimer) clearTimeout(_elevTimer);
  _elevTimer = setTimeout(async () => {
    const elev = await fetchElevation(lat, lon);
    if (
      elev !== null &&
      elev.authoritative &&
      target.value?.type === "stationary" &&
      target.value.alt_m === 0
    ) {
      patchStationary({
        alt_m: elev.alt_m,
        altitudeMode: "ground",
        elevationProvenance: elevationProvenance(elev),
      });
    }
  }, 600);
  onCleanup(() => {
    if (_elevTimer) clearTimeout(_elevTimer);
  });
});
function patchMoving(p: Partial<Omit<MovingTargetSpec, "type">>) {
  if (isSigned.value) return;
  if (target.value?.type !== "moving") return;
  const invalidatesGroundSample =
    "initial_lat_deg" in p ||
    "initial_lon_deg" in p ||
    "initial_alt_m" in p ||
    "vehicle" in p;
  mission.update({
    target: {
      ...target.value,
      ...(invalidatesGroundSample && !("altitudeMode" in p)
        ? { altitudeMode: "absolute" as const, elevationProvenance: null }
        : {}),
      ...p,
    },
  });
}
function patchArea(p: Partial<Omit<AreaTargetSpec, "type">>) {
  if (isSigned.value) return;
  if (target.value?.type !== "area") return;
  mission.update({ target: { ...target.value, ...p } });
}
function patchNone(p: Partial<Omit<NoneTargetSpec, "type">>) {
  if (isSigned.value) return;
  if (target.value?.type !== "none") return;
  mission.update({ target: { ...target.value, ...p } });
}

// ── Area / circle geometry authoring (J-R7.80) ───────────────────────────────
// A circle's geometry is the flat triple [center_lat_deg, center_lon_deg,
// radius_m]. Before this the area form exposed ONLY the shape picker, so the
// geometry stayed at the un-authorable [0, 0, 50] bootstrap default and every
// area mission silently aimed at lat 0 / lon 0 (null island) — the Rule #16
// reach gap / Rule #36 honesty gap the Page 2.5 re-inspection found. The three
// inputs below (mirroring the stationary lat/lon + radius pattern) make the
// circle centre reach the sim (`target_pose`) and the radius gate the run
// (`success_radius_m`). polygon/rectangle VERTEX placement needs the Cesium
// globe drawing tool (Stage 5c.4) — those shapes stay disabled in the picker +
// tracked in MOCK_DEBT::mission-target-area-polygon-authoring (Rule #16 b).
const areaCircleLat = computed(() =>
  target.value?.type === "area" ? (target.value.geometry[0] ?? 0) : 0,
);
const areaCircleLon = computed(() =>
  target.value?.type === "area" ? (target.value.geometry[1] ?? 0) : 0,
);
const areaCircleRadius = computed(() =>
  target.value?.type === "area" ? (target.value.geometry[2] ?? 0) : 0,
);

/**
 * Patch one element of a circle's `[lat, lon, radius]` geometry. Routes through
 * `patchArea` so the signed-draft guard + type guard are shared (Rule #23). The
 * geometry is padded to length 3 first so a legacy/short array can't drop an
 * element (Rule #14 — the Python AreaTargetSpec requires len ≥ 3 for circle).
 */
function patchAreaGeometry(idx: 0 | 1 | 2, value: number) {
  if (target.value?.type !== "area") return;
  const g = [...target.value.geometry];
  while (g.length < 3) g.push(0);
  g[idx] = value;
  patchArea({
    geometry: g,
    ...(idx < 2
      ? {
          altitudeMode: "absolute" as const,
          elevationProvenance: null,
        }
      : {}),
  });
}

const canContinue = computed(() => target.value !== null);

const fieldShellClass =
  "flex items-center gap-3 rounded-lg border border-line/80 bg-gradient-to-b from-graphite-elevated/50 to-graphite-surface/20 px-4 py-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.30)] transition-all duration-200 focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/40 focus-within:shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_28px_rgba(79,184,214,0.18)]";
const numericInputClass =
  "w-full min-w-0 border-0 bg-transparent p-0 font-display text-lg font-light tabular-nums text-text-primary focus:outline-none focus:ring-0 disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
const textInputClass =
  "w-full rounded-lg border border-line/80 bg-gradient-to-b from-graphite-elevated/50 to-graphite-surface/20 px-4 py-3 font-display text-base text-text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.30)] transition-all duration-200 placeholder:text-text-muted/60 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/40 focus:shadow-[inset_0_1px_0_rgba(255,255,255,0.08),0_0_28px_rgba(79,184,214,0.18)] disabled:cursor-not-allowed disabled:opacity-100 disabled:text-text-primary disabled:[-webkit-text-fill-color:var(--color-text-primary)]";
const choiceButtonBaseClass =
  "rounded-lg border px-4 py-2 font-display text-2xs font-medium transition-all duration-200";
const compactChoiceButtonBaseClass =
  "rounded-lg border px-3 py-1.5 text-2xs transition-all duration-200";

function emphasizedChoiceClass(
  active: boolean,
  disabled = false,
  readOnlyDisabled = false,
): string[] {
  return [
    choiceButtonBaseClass,
    disabled
      ? readOnlyDisabled
        ? active
          ? "cursor-not-allowed border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_28px_rgba(79,184,214,0.22)]"
          : "cursor-not-allowed border-line/90 bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.28)] hover:border-line/90"
        : "cursor-not-allowed border-line bg-gradient-to-b from-graphite-surface/25 to-graphite-deeper/20 text-text-muted opacity-45 shadow-none grayscale hover:border-line"
      : active
        ? "border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.42),0_0_28px_rgba(79,184,214,0.22)]"
        : "border-line bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 text-text-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.28)] hover:-translate-y-0.5 hover:border-text-muted/70 hover:text-text-primary hover:shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_0_20px_rgba(79,184,214,0.12)]",
  ];
}

function compactChoiceClass(
  active: boolean,
  disabled = false,
  readOnlyDisabled = false,
): string[] {
  return [
    compactChoiceButtonBaseClass,
    disabled
      ? readOnlyDisabled
        ? active
          ? "cursor-not-allowed border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_0_24px_rgba(79,184,214,0.20)]"
          : "cursor-not-allowed border-line/90 bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 text-text-secondary hover:border-line/90"
        : "cursor-not-allowed border-line bg-gradient-to-b from-graphite-surface/25 to-graphite-deeper/20 text-text-muted opacity-45 shadow-none grayscale hover:border-line"
      : active
        ? "border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] text-accent ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_0_24px_rgba(79,184,214,0.20)]"
        : "border-line bg-gradient-to-b from-graphite-elevated/55 to-graphite-surface/20 text-text-secondary hover:-translate-y-0.5 hover:border-text-muted/70 hover:text-text-primary",
  ];
}
</script>

<template>
  <div
    class="space-y-12"
    :class="
      isCatalogReferenceReadOnly
        ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
        : ''
    "
    data-testid="target-details-readonly-surface"
  >
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.5" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page25.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page25.subtitle") }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      data-testid="target-details-readonly-notice"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
      role="status"
      aria-live="polite"
    >
      <Lock
        :size="16"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0 text-warning"
        aria-hidden="true"
      />
      <div class="space-y-1">
        <div class="font-medium text-warning">
          {{ t("targetDetailsBody.readOnlyTitle") }}
        </div>
        <p class="leading-relaxed">
          {{ t("targetDetailsBody.readOnlyBody") }}
        </p>
      </div>
    </div>

    <!-- ── Earth model (integration frame) — GEODETIC_TARGET_ECEF_MASTER_PLAN
         §5.1 / §6 (Phase 3, LIVE) ────────────────────────────────────────────
         The operator's EXPLICIT choice of trajectory-integration frame. A pure
         manual choice (§5.2): no `auto`, no range threshold, no curvature
         warning. `ecef` is the system default; `flat_ned` is an explicit
         compatibility choice. Phase 3 plumbs
         the choice onto the run payload (RunRequest.integration_frame); 'ecef'
         requires a launch-site latitude (the server returns a clear 422
         otherwise). The `available` flag / "not yet available" affordance is
         retained but inert — kept for a future per-frame gate. -->
    <section class="space-y-3" data-testid="earth-model-selector">
      <div class="text-2xs text-text-muted">
        {{ t("targetDetailsBody.earthModelTitle") }}
      </div>
      <div
        class="flex flex-wrap gap-2"
        role="radiogroup"
        :aria-label="t('targetDetailsBody.earthModelAria')"
      >
        <button
          v-for="m in EARTH_MODELS"
          :key="m.value"
          type="button"
          role="radio"
          :aria-checked="integrationFrame === m.value"
          :disabled="isSigned || !m.available"
          :data-testid="`earth-model-${m.value}`"
          :title="
            !m.available
              ? t('targetDetailsBody.earthModelEcefUnavailable')
              : undefined
          "
          :class="
            emphasizedChoiceClass(
              integrationFrame === m.value,
              isSigned || !m.available,
              isCatalogReferenceReadOnly && m.available,
            )
          "
          @click="selectFrame(m.value, m.available)"
        >
          {{ t("targetDetailsBody.earthModel_" + m.value) }}
          <span
            v-if="!m.available"
            class="ml-1 text-3xs lowercase text-text-muted"
          >
            ({{ t("targetDetailsBody.earthModelEcefUnavailable") }})
          </span>
        </button>
      </div>
      <p class="text-3xs leading-relaxed text-text-muted">
        {{ t("targetDetailsBody.earthModelNote") }}
      </p>
    </section>

    <!-- ── J-MIS.3.2 Envelope reach indicator (Rule #18-extended) ───────────
         Two catalog facts have different meanings and MUST NOT vote on the
         same verdict: recommended_mission.target.range_m is one historical
         campaign point; mission_envelope.max_range_m is a measured sweep
         benchmark. It becomes a verdict boundary only when range_limit_kind
         explicitly says validated_upper_bound. NON-BLOCKING (Rule #34). -->
    <section
      v-if="reachRangeM !== null || envelopeMaxRangeM !== null"
      class="space-y-2 rounded-md border border-line bg-graphite-surface/30 p-3"
      data-testid="envelope-reach-indicator"
    >
      <div
        v-if="reachRangeM !== null"
        class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-2xs"
        data-testid="verified-campaign-point"
      >
        <span class="text-text-muted">{{
          t("targetDetailsBody.verifiedCampaignPoint", { id: reachDisplayId })
        }}</span>
        <span class="font-mono tabular-nums text-text-secondary">
          {{ (reachRangeM / 1000).toFixed(1) }} km
        </span>
      </div>
      <div
        v-if="envelopeMaxRangeM !== null"
        class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-2xs"
        data-testid="measured-envelope-limit"
      >
        <span class="text-text-muted">{{
          t("targetDetailsBody.measuredEnvelopeLimit", { id: reachDisplayId })
        }}</span>
        <span class="font-mono tabular-nums text-text-secondary">
          {{ (envelopeMaxRangeM / 1000).toFixed(1) }} km
        </span>
        <span
          class="text-3xs text-text-muted"
          data-testid="measured-envelope-basis"
        >
          {{ envelopeRangeBasisLabel }}
        </span>
      </div>
      <p
        v-if="reachError"
        class="text-3xs leading-relaxed text-text-muted"
        data-testid="envelope-reach-error"
      >
        {{
          t("targetDetailsBody.reachLoadError", {
            id: reachDisplayId,
            err: reachError,
          })
        }}
      </p>
      <p
        v-if="catalogAncestorDiffers && catalogAncestorId"
        class="text-3xs leading-relaxed text-text-muted"
        data-testid="envelope-catalog-ancestor-note"
      >
        {{
          t("targetDetailsBody.catalogAncestorReachNote", {
            catalogId: catalogAncestorId,
          })
        }}
      </p>
      <div v-if="groundRangeM !== null" class="text-2xs text-text-muted">
        {{ t("targetDetailsBody.targetGroundRange") }}
        <span class="font-mono tabular-nums text-text-secondary">
          {{ (groundRangeM / 1000).toFixed(1) }} km
        </span>
        {{ t("targetDetailsBody.greatCircleSuffix") }}
        <span
          v-if="targetEnvelopeVerdict !== 'unknown'"
          class="ml-1 font-mono"
          :class="
            targetEnvelopeVerdict === 'in' ? 'text-accent' : 'text-warning'
          "
          data-testid="target-envelope-verdict"
        >
          {{
            targetEnvelopeVerdict === "in"
              ? t("targetDetailsBody.inEnvelope")
              : t("targetDetailsBody.outOfEnvelope")
          }}
        </span>
      </div>
      <p
        v-if="exceedsReach"
        role="alert"
        data-testid="envelope-range-warning"
        class="rounded-md border border-warning/40 bg-warning/[0.06] p-2 text-2xs leading-relaxed text-warning"
      >
        {{ t("targetDetailsBody.exceedsReachWarning", { id: reachDisplayId }) }}
      </p>
      <p
        v-else-if="groundRangeM === null"
        class="text-3xs leading-relaxed text-text-muted"
      >
        {{ t("targetDetailsBody.setLaunchSiteNote") }}
      </p>
      <p class="text-3xs leading-relaxed text-text-muted">
        {{
          envelopeMaxRangeM !== null
            ? t("targetDetailsBody.referenceNote")
            : t("targetDetailsBody.referenceUnknownNote")
        }}
      </p>
    </section>
    <p
      v-else-if="reachError"
      class="text-2xs leading-relaxed text-text-muted"
      data-testid="envelope-reach-error"
    >
      {{
        t("targetDetailsBody.reachLoadError", { id: reachDisplayId, err: reachError })
      }}
    </p>

    <!-- No target type yet -->
    <div
      v-if="!targetType"
      class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
    >
      {{ t("targetDetailsBody.selectTypeFirst") }}
    </div>
    <div
      v-else-if="!target"
      class="rounded-md border border-line bg-graphite-surface/30 p-3 text-2xs leading-relaxed text-text-secondary"
      data-testid="target-details-missing"
    >
      This catalog reference defines its target as a relative range (shown
      above), which the simulation uses directly. A geographic
      (latitude / longitude) coordinate is derived automatically once a
      <span class="text-text-primary">launch site is set</span> (Stage 2.2) —
      the great-circle point at that range and bearing from the pad. Until a
      launch site exists there is no map anchor, so
      <span class="text-text-primary">no synthetic zero-coordinate target</span>
      is inserted.
    </div>

    <!-- GEODETIC_TARGET_ECEF_MASTER_PLAN §1.4 / step 4 — derived-from-capability
         disclosure. On a locked catalog reference the stationary target is a
         DISPLAY-ONLY point derived from the catalog's relative capability range
         (ned_to_geodetic at the launch origin), not a surveyed aim point. The
         simulation flies the relative range directly (acceptance A1); this
         coordinate just lets the operator see WHERE that range lands. -->
    <div
      v-if="showDerivedTargetDisclosure"
      class="rounded-md border border-accent/30 bg-accent/[0.06] p-3 text-2xs leading-relaxed text-text-secondary"
      data-testid="target-details-derived"
    >
      These coordinates are
      <span class="text-text-primary">derived from the catalog capability range</span>
      — the great-circle point at the recommended range/bearing from the launch
      site. The simulation flies the relative range directly; the coordinate is
      shown so you can see where that range lands.
    </div>

    <!-- ── J-MIS-TARGET-QUICK-PICK — ready-made target coordinates ──
         Preset distances from the launch site (Page 2.2) scaled to the
         rocket's mission_envelope.max_range_m (Rule #37 input-derived).
         Bearing defaults to the launch heading (Page 2.3 azimuth_deg)
         so "5 km away" means "5 km along the direction you'd fire" —
         the natural Stage 2.3 → 2.5 cross-page handoff (Rule #41 —
         registered in QUANTITY_HANDOFF.yaml::launch-site-to-target-
         quick-pick). Rendered for stationary + moving + area-circle —
         the only target shapes with an aim point. -->
    <section
      v-if="
        target &&
        target.type !== 'none' &&
        !(target.type === 'area' && target.shape !== 'circle')
      "
      class="space-y-2"
      data-testid="target-quick-pick"
    >
      <details
        class="rounded-lg border border-line/80 bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_12px_rgba(0,0,0,0.30)]"
      >
        <summary
          class="flex cursor-pointer items-baseline justify-between gap-3 rounded-lg px-3 py-2 text-2xs font-medium text-text-secondary transition-colors hover:bg-graphite-surface/50"
          :class="{
            'cursor-not-allowed': quickPickOptions.length === 0 || isSigned,
            'opacity-50': quickPickOptions.length === 0,
          }"
        >
          <span>
            {{ t("targetDetailsBody.quickTitle") }}
          </span>
          <span class="font-mono text-3xs text-text-muted">
            <template v-if="quickPickOptions.length > 0">
              {{
                t("targetDetailsBody.optionsCount", {
                  n: quickPickOptions.length,
                })
              }}
            </template>
            <template v-else-if="!mission.draft.launchSite">
              {{ t("targetDetailsBody.setLaunchFirst") }}
            </template>
            <template v-else-if="quickPickMaxRangeM === null">
              {{ t("targetDetailsBody.noRangeSource") }}
            </template>
            <template v-else> — </template>
          </span>
        </summary>

        <div
          v-if="quickPickOptions.length > 0"
          class="space-y-2 border-t border-line px-3 py-3"
        >
          <p class="text-3xs leading-relaxed text-text-muted">
            <span v-if="quickPickRangeSource === 'envelope'">
              {{
                t("targetDetailsBody.scaledEnvelope", {
                  km: (quickPickMaxRangeM! / 1000).toFixed(1),
                })
              }}
            </span>
            <span v-else-if="quickPickRangeSource === 'verified'">
              {{
                t("targetDetailsBody.scaledVerified", {
                  km: (quickPickMaxRangeM! / 1000).toFixed(1),
                })
              }}
            </span>
            {{ t("targetDetailsBody.bearing") }}
            <span class="font-mono text-text-secondary">{{
              launchAzimuthDeg !== null
                ? String(Math.round(launchAzimuthDeg)).padStart(3, "0") + "°"
                : t("targetDetailsBody.bearingDefault")
            }}</span
            >.
            {{ t("targetDetailsBody.pickOverwrite") }}
          </p>

          <div class="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
            <button
              v-for="opt in quickPickOptions"
              :key="opt.distance_m"
              type="button"
              :disabled="isSigned"
              :data-testid="`quick-pick-${opt.distance_m}`"
              :aria-label="
                t('targetDetailsBody.setTargetAria', { label: opt.label })
              "
              class="text-left font-mono tabular-nums"
              :class="
                compactChoiceClass(
                  lastPickedDistanceM === opt.distance_m,
                  isSigned,
                  isCatalogReferenceReadOnly,
                )
              "
              :title="`lat ${opt.lat_deg.toFixed(4)}°, lon ${opt.lon_deg.toFixed(4)}°`"
              @click="applyQuickPick(opt)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>
      </details>
    </section>

    <!-- ── Stationary ─────────────────────────────────────────── -->
    <template v-if="target?.type === 'stationary'">
      <section class="grid grid-cols-2 gap-6">
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-lat">{{
            t("targetDetailsBody.latitude")
          }}</label>
          <ModifiedBadge
            field-path="target.lat_deg"
            :label="t('targetDetailsBody.latitude')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-lat"
                type="number"
                step="0.0001"
                :min="LAT_MIN_DEG"
                :max="LAT_MAX_DEG"
                :disabled="isSigned"
                :value="target.lat_deg"
                :class="numericInputClass"
                @input="
                  patchStationary({
                    lat_deg: clampInput(
                      ($event.target as HTMLInputElement).value,
                      LAT_MIN_DEG,
                      LAT_MAX_DEG,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">°N</span>
            </div>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-lon">{{
            t("targetDetailsBody.longitude")
          }}</label>
          <ModifiedBadge
            field-path="target.lon_deg"
            :label="t('targetDetailsBody.longitude')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-lon"
                type="number"
                step="0.0001"
                :min="LON_MIN_DEG"
                :max="LON_MAX_DEG"
                :disabled="isSigned"
                :value="target.lon_deg"
                :class="numericInputClass"
                @input="
                  patchStationary({
                    lon_deg: clampInput(
                      ($event.target as HTMLInputElement).value,
                      LON_MIN_DEG,
                      LON_MAX_DEG,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">°E</span>
            </div>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-alt">{{
            t("targetDetailsBody.altitude")
          }}</label>
          <ModifiedBadge
            field-path="target.alt_m"
            :label="t('targetDetailsBody.altitude')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-alt"
                type="number"
                step="1"
                :min="ALT_MIN_M"
                :max="ALT_MAX_M"
                :disabled="isSigned"
                :value="target.alt_m"
                :class="numericInputClass"
                @input="
                  patchStationary({
                    alt_m: clampInput(
                      ($event.target as HTMLInputElement).value,
                      ALT_MIN_M,
                      ALT_MAX_M,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">m MSL</span>
            </div>
            <p
              v-if="target.altitudeMode === 'ground' && target.elevationProvenance"
              class="mt-1 text-[10px] text-emerald-300/80"
            >
              Terrain-locked · {{ target.elevationProvenance.source }} /
              {{ target.elevationProvenance.sourceTile }} ·
              ≈{{ Math.round(target.elevationProvenance.resolutionM ?? 0) }} m
              resolution · EGM96 MSL
            </p>
            <p v-else class="mt-1 text-[10px] text-amber-300/80">
              Absolute operator altitude (MSL), not terrain-locked
            </p>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-facility">{{
            t("targetDetailsBody.facility")
          }}</label>
          <input
            id="target-facility"
            type="text"
            :maxlength="FACILITY_MAX_LEN"
            :disabled="isSigned"
            :value="target.facility"
            :placeholder="t('targetDetailsBody.facilityPlaceholder')"
            :class="textInputClass"
            @input="
              patchStationary({
                facility: ($event.target as HTMLInputElement).value.slice(
                  0,
                  FACILITY_MAX_LEN,
                ),
              })
            "
          />
        </div>
      </section>
      <section class="grid grid-cols-3 gap-6 border-t border-line pt-6">
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-radius">{{
            t("targetDetailsBody.targetRadius")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-radius"
              type="number"
              step="0.1"
              :min="POSITIVE_TARGET_DISTANCE_MIN_M"
              :max="RADIUS_MAX_M"
              :disabled="isSigned"
              :value="target.radius_m"
              :class="numericInputClass"
              @input="
                patchStationary({
                  radius_m: clampInput(
                    ($event.target as HTMLInputElement).value,
                    POSITIVE_TARGET_DISTANCE_MIN_M,
                    RADIUS_MAX_M,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-cep">{{
            t("targetDetailsBody.cepRequired")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-cep"
              type="number"
              step="0.1"
              :min="POSITIVE_TARGET_DISTANCE_MIN_M"
              :max="CEP_MAX_M"
              :disabled="isSigned"
              :value="target.cep_m"
              :class="numericInputClass"
              @input="
                patchStationary({
                  cep_m: clampInput(
                    ($event.target as HTMLInputElement).value,
                    POSITIVE_TARGET_DISTANCE_MIN_M,
                    CEP_MAX_M,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-tot">{{
            t("targetDetailsBody.totOptional")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-tot"
              type="number"
              step="0.1"
              min="0"
              :max="TOT_MAX_S"
              :disabled="isSigned"
              :value="target.tot_s ?? ''"
              placeholder="—"
              :class="numericInputClass"
              @input="
                patchStationary({
                  tot_s: ($event.target as HTMLInputElement).value
                    ? clampInput(
                        ($event.target as HTMLInputElement).value,
                        0,
                        TOT_MAX_S,
                      )
                    : null,
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">s</span>
          </div>
        </div>
      </section>
    </template>

    <!-- ── Moving ─────────────────────────────────────────────── -->
    <template v-else-if="target?.type === 'moving'">
      <section class="space-y-3">
        <div class="text-2xs text-text-muted">
          {{ t("targetDetailsBody.vehicle") }}
        </div>
        <div
          class="flex flex-wrap gap-2"
          role="radiogroup"
          :aria-label="t('targetDetailsBody.vehicleAria')"
        >
          <button
            v-for="v in ['aircraft', 'missile', 'ground', 'ship'] as const"
            :key="v"
            role="radio"
            :aria-checked="target.vehicle === v"
            :disabled="isSigned"
            :class="
              emphasizedChoiceClass(
                target.vehicle === v,
                isSigned,
                isCatalogReferenceReadOnly,
              )
            "
            @click="patchMoving({ vehicle: v })"
          >
            {{ t("targetDetailsBody.vehicle_" + v) }}
          </button>
        </div>
      </section>
      <section class="grid grid-cols-2 gap-6 border-t border-line pt-6">
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-initial-lat">{{
            t("targetDetailsBody.initialLat")
          }}</label>
          <ModifiedBadge
            field-path="target.initial_lat_deg"
            :label="t('targetDetailsBody.initialLat')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-initial-lat"
                type="number"
                step="0.0001"
                :min="LAT_MIN_DEG"
                :max="LAT_MAX_DEG"
                :disabled="isSigned"
                :value="target.initial_lat_deg"
                :class="numericInputClass"
                @input="
                  patchMoving({
                    initial_lat_deg: clampInput(
                      ($event.target as HTMLInputElement).value,
                      LAT_MIN_DEG,
                      LAT_MAX_DEG,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">°N</span>
            </div>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-initial-lon">{{
            t("targetDetailsBody.initialLon")
          }}</label>
          <ModifiedBadge
            field-path="target.initial_lon_deg"
            :label="t('targetDetailsBody.initialLon')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-initial-lon"
                type="number"
                step="0.0001"
                :min="LON_MIN_DEG"
                :max="LON_MAX_DEG"
                :disabled="isSigned"
                :value="target.initial_lon_deg"
                :class="numericInputClass"
                @input="
                  patchMoving({
                    initial_lon_deg: clampInput(
                      ($event.target as HTMLInputElement).value,
                      LON_MIN_DEG,
                      LON_MAX_DEG,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">°E</span>
            </div>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-initial-alt">{{
            t("targetDetailsBody.initialAlt")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-initial-alt"
              type="number"
              step="10"
              :min="ALT_MIN_M"
              :max="ALT_MAX_M"
              :disabled="isSigned"
              :value="target.initial_alt_m"
              :class="numericInputClass"
              @input="
                patchMoving({
                  initial_alt_m: clampInput(
                    ($event.target as HTMLInputElement).value,
                    ALT_MIN_M,
                    ALT_MAX_M,
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-speed">{{
            t("targetDetailsBody.speed")
          }}</label>
          <ModifiedBadge
            field-path="target.speed_mps"
            :label="t('targetDetailsBody.speed')"
            style="display: block"
          >
            <div :class="fieldShellClass">
              <input
                id="target-speed"
                type="number"
                step="1"
                min="0"
                :max="SPEED_MAX_MPS"
                :disabled="isSigned"
                :value="target.speed_mps"
                :class="numericInputClass"
                @input="
                  patchMoving({
                    speed_mps: clampInput(
                      ($event.target as HTMLInputElement).value,
                      0,
                      SPEED_MAX_MPS,
                    ),
                  })
                "
              />
              <span class="font-mono text-sm text-text-muted">m/s</span>
            </div>
          </ModifiedBadge>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-heading">{{
            t("targetDetailsBody.heading")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-heading"
              type="number"
              step="0.5"
              :disabled="isSigned"
              :value="target.heading_deg"
              :class="numericInputClass"
              @input="
                patchMoving({
                  heading_deg:
                    ((parseFloat(($event.target as HTMLInputElement).value) ||
                      0) +
                      360) %
                    360,
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">°</span>
          </div>
        </div>
      </section>

      <!-- Commanded CONSTANT maneuver (Zarchan Ch.5 step disturbance, fixed -->
      <!-- direction). Worst-case time-varying evasion (Ch.6) is NOT modeled —  -->
      <!-- see the note below + APPROXIMATION_REGISTRY::production_target_maneuver_constant. -->
      <section class="grid grid-cols-2 gap-6 border-t border-line pt-6">
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="target-maneuver">{{
            t("targetDetailsBody.maneuverConstantG")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="target-maneuver"
              type="number"
              step="0.5"
              min="0"
              max="20"
              :disabled="isSigned"
              :value="target.maneuver_g"
              :class="numericInputClass"
              @input="
                patchMoving({
                  maneuver_g: Math.min(
                    20,
                    Math.max(
                      0,
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    ),
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">g</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted">{{
            t("targetDetailsBody.turnDirection")
          }}</label>
          <div
            class="flex gap-2 pt-1"
            role="radiogroup"
            :aria-label="t('targetDetailsBody.turnDirAria')"
          >
            <button
              v-for="d in ['left', 'right'] as const"
              :key="d"
              type="button"
              role="radio"
              :aria-checked="target.maneuver_dir === d"
              :disabled="isSigned || !(target.maneuver_g > 0)"
              class="capitalize"
              :class="
                emphasizedChoiceClass(
                  target.maneuver_dir === d,
                  isSigned || !(target.maneuver_g > 0),
                  isCatalogReferenceReadOnly && target.maneuver_g > 0,
                )
              "
              @click="patchMoving({ maneuver_dir: d })"
            >
              {{ t("targetDetailsBody.dir_" + d) }}
            </button>
          </div>
        </div>

        <!-- Ch.6 "Practical Evasive Maneuvers" (J-R7.CH6.1): how the commanded -->
        <!-- maneuver amplitude is shaped over time in the closed-loop run. -->
        <div class="col-span-2 space-y-1.5">
          <label class="text-2xs text-text-muted">{{
            t("targetDetailsBody.evasiveProfile")
          }}</label>
          <div
            class="flex flex-wrap gap-2 pt-1"
            role="radiogroup"
            :aria-label="t('targetDetailsBody.evasiveAria')"
          >
            <button
              v-for="k in MANEUVER_KINDS"
              :key="k.value"
              type="button"
              role="radio"
              :aria-checked="target.maneuver_kind === k.value"
              :disabled="isSigned || !(target.maneuver_g > 0)"
              :class="
                emphasizedChoiceClass(
                  target.maneuver_kind === k.value,
                  isSigned || !(target.maneuver_g > 0),
                  isCatalogReferenceReadOnly && target.maneuver_g > 0,
                )
              "
              :title="k.hint"
              @click="
                patchMoving({
                  maneuver_kind: k.value,
                  maneuver_freq_rad_s:
                    k.value !== 'constant' && !(target.maneuver_freq_rad_s > 0)
                      ? 1
                      : target.maneuver_freq_rad_s,
                })
              "
            >
              {{ k.label }}
            </button>
          </div>
        </div>
        <div
          v-if="target.maneuver_kind !== 'constant'"
          class="col-span-2 space-y-1.5"
        >
          <label class="text-2xs text-text-muted" for="target-maneuver-freq">
            {{ t("targetDetailsBody.maneuverFreq") }}
          </label>
          <div :class="fieldShellClass">
            <input
              id="target-maneuver-freq"
              type="number"
              step="0.1"
              min="0.1"
              max="10"
              :disabled="isSigned"
              :value="target.maneuver_freq_rad_s"
              :class="numericInputClass"
              @input="
                patchMoving({
                  maneuver_freq_rad_s: Math.min(
                    10,
                    Math.max(
                      0.1,
                      parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    ),
                  ),
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">
              {{ t("targetDetailsBody.periodSuffix") }}
              {{
                (target.maneuver_freq_rad_s > 0
                  ? (2 * Math.PI) / target.maneuver_freq_rad_s
                  : 0
                ).toFixed(1)
              }}
              {{ t("targetDetailsBody.periodSecond") }}
            </span>
          </div>
        </div>

        <p class="col-span-2 text-2xs leading-relaxed text-text-muted">
          {{ t("targetDetailsBody.maneuverExplain") }}
        </p>
        <p
          v-if="target.maneuver_g > 0 && target.maneuver_kind === 'constant'"
          class="col-span-2 rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs leading-relaxed text-warning"
        >
          {{ t("targetDetailsBody.constantWarning") }}
        </p>
        <p
          v-else-if="target.maneuver_g > 0"
          class="col-span-2 rounded-md border border-info/30 bg-info/[0.06] p-3 text-2xs leading-relaxed text-text-secondary"
        >
          {{
            t("targetDetailsBody.timeVaryingInfo", {
              kind:
                target.maneuver_kind === "weave" ? "barrel-roll" : "Vertical-S",
            })
          }}
        </p>
      </section>
    </template>

    <!-- ── Area ───────────────────────────────────────────────── -->
    <template v-else-if="target?.type === 'area'">
      <section class="space-y-3">
        <div class="text-2xs text-text-muted">
          {{ t("targetDetailsBody.shape") }}
        </div>
        <div
          class="flex flex-wrap gap-2"
          role="radiogroup"
          :aria-label="t('targetDetailsBody.shapeAria')"
        >
          <button
            v-for="s in ['circle', 'polygon', 'rectangle'] as const"
            :key="s"
            role="radio"
            :aria-checked="target.shape === s"
            :disabled="isSigned || s !== 'circle'"
            :title="
              s !== 'circle'
                ? t('targetDetailsBody.shapeDisabledTitle')
                : undefined
            "
            :class="
              emphasizedChoiceClass(
                target.shape === s,
                isSigned || s !== 'circle',
                isCatalogReferenceReadOnly && s === 'circle',
              )
            "
            @click="patchArea({ shape: s })"
          >
            {{ t("targetDetailsBody.shape_" + s) }}
          </button>
        </div>
      </section>

      <!-- Circle geometry = [center lat, center lon, radius]. Authored here so -->
      <!-- the area centre reaches target_pose (aim point) AND the radius gates -->
      <!-- the run (success_radius_m) — the Rule #16 reach closure (J-R7.80). -->
      <section
        v-if="target.shape === 'circle'"
        class="grid grid-cols-3 gap-6 border-t border-line pt-6"
      >
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="area-center-lat">{{
            t("targetDetailsBody.centerLat")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="area-center-lat"
              type="number"
              step="0.0001"
              :min="LAT_MIN_DEG"
              :max="LAT_MAX_DEG"
              :disabled="isSigned"
              :value="areaCircleLat"
              :class="numericInputClass"
              @input="
                patchAreaGeometry(
                  0,
                  clampInput(
                    ($event.target as HTMLInputElement).value,
                    LAT_MIN_DEG,
                    LAT_MAX_DEG,
                  ),
                )
              "
            />
            <span class="font-mono text-sm text-text-muted">°N</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="area-center-lon">{{
            t("targetDetailsBody.centerLon")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="area-center-lon"
              type="number"
              step="0.0001"
              :min="LON_MIN_DEG"
              :max="LON_MAX_DEG"
              :disabled="isSigned"
              :value="areaCircleLon"
              :class="numericInputClass"
              @input="
                patchAreaGeometry(
                  1,
                  clampInput(
                    ($event.target as HTMLInputElement).value,
                    LON_MIN_DEG,
                    LON_MAX_DEG,
                  ),
                )
              "
            />
            <span class="font-mono text-sm text-text-muted">°E</span>
          </div>
        </div>
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="area-radius">{{
            t("targetDetailsBody.radius")
          }}</label>
          <div :class="fieldShellClass">
            <input
              id="area-radius"
              type="number"
              step="1"
              min="0"
              :max="RADIUS_MAX_M"
              :disabled="isSigned"
              :value="areaCircleRadius"
              :class="numericInputClass"
              @input="
                patchAreaGeometry(
                  2,
                  clampInput(
                    ($event.target as HTMLInputElement).value,
                    0,
                    RADIUS_MAX_M,
                  ),
                )
              "
            />
            <span class="font-mono text-sm text-text-muted">m</span>
          </div>
        </div>
      </section>

      <section
        v-if="target.shape === 'circle'"
        class="grid grid-cols-2 gap-6"
      >
        <div class="space-y-1.5">
          <label class="text-2xs text-text-muted" for="area-center-altitude">
            {{ t("targetDetailsBody.altitude") }}
          </label>
          <div :class="fieldShellClass">
            <input
              id="area-center-altitude"
              type="number"
              step="1"
              :min="ALT_MIN_M"
              :max="ALT_MAX_M"
              :disabled="isSigned"
              :value="target.centerAltM ?? 0"
              :class="numericInputClass"
              @input="
                patchArea({
                  centerAltM: clampInput(
                    ($event.target as HTMLInputElement).value,
                    ALT_MIN_M,
                    ALT_MAX_M,
                  ),
                  altitudeMode: 'absolute',
                  elevationProvenance: null,
                })
              "
            />
            <span class="font-mono text-sm text-text-muted">m MSL</span>
          </div>
        </div>
        <p class="self-end text-2xs leading-relaxed text-text-muted">
          <template
            v-if="target.altitudeMode === 'ground' && target.elevationProvenance"
          >
            Terrain-locked · {{ target.elevationProvenance.source }} /
            {{ target.elevationProvenance.sourceTile }} · ≈{{
              Math.round(target.elevationProvenance.resolutionM ?? 0)
            }} m
          </template>
          <template v-else>Absolute MSL altitude (manual).</template>
        </p>
      </section>

      <p
        v-if="target.shape !== 'circle'"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
      >
        {{ t("targetDetailsBody.polygonWarning") }}
      </p>
    </template>

    <!-- ── None (test flight) ────────────────────────────────── -->
    <template v-else-if="target?.type === 'none'">
      <section class="space-y-3">
        <div class="text-2xs text-text-muted">
          {{ t("targetDetailsBody.testKind") }}
        </div>
        <div
          class="flex flex-wrap gap-2"
          role="radiogroup"
          :aria-label="t('targetDetailsBody.testKindAria')"
        >
          <button
            v-for="k in ['boost', 'full-envelope', 'endurance'] as const"
            :key="k"
            role="radio"
            :aria-checked="target.testKind === k"
            :disabled="isSigned"
            :class="
              emphasizedChoiceClass(
                target.testKind === k,
                isSigned,
                isCatalogReferenceReadOnly,
              )
            "
            @click="patchNone({ testKind: k })"
          >
            {{ t("targetDetailsBody.test_" + k) }}
          </button>
        </div>
      </section>
      <section class="space-y-3 border-t border-line pt-6">
        <div class="text-2xs text-text-muted">
          {{ t("targetDetailsBody.measurementGoals") }}
        </div>
        <div
          class="flex flex-wrap gap-2"
          role="group"
          :aria-label="t('targetDetailsBody.goalsAria')"
        >
          <button
            v-for="g in [
              'max-Q',
              'max-G',
              'apogee',
              'range',
              'terminal-v',
              'fuel',
            ]"
            :key="g"
            :aria-pressed="target.measurementGoals.includes(g)"
            :disabled="isSigned"
            :class="
              compactChoiceClass(
                target.measurementGoals.includes(g),
                isSigned,
                isCatalogReferenceReadOnly,
              )
            "
            @click="
              patchNone({
                measurementGoals: target.measurementGoals.includes(g)
                  ? target.measurementGoals.filter((x) => x !== g)
                  : [...target.measurementGoals, g],
              })
            "
          >
            {{ t("targetDetailsBody.goal_" + g) }}
          </button>
        </div>
      </section>
    </template>

    <!-- Sandbox Mode (J-MIS.4.3) — per-page "modified from the per-rocket
         recommended_mission baseline" panel, scoped to the `target.*` mission
         section. Self-hides when no baseline is present (safe before the Stage 2
         layout wires the mission baseline + draftDiff). -->
    <PageDiffPanel page-prefix="target" />

    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>
</template>
