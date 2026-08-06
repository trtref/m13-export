<script setup lang="ts">
/**
 * R3.7.5 — Multi-stage propulsion composer pane.
 *
 * Operators define per-stage propulsion (solid / liquid / hybrid /
 * ramjet / scramjet) plus masses, and this pane displays per-stage
 * average thrust / Isp / burn-time / ΔV + a stacked Tsiolkovsky
 * roll-up. All numbers come from `/api/propulsion/preview`, which
 * constructs the real C++ `LiquidEngine`, `HybridEngine` (and applies
 * the textbook constant-thrust solid model) — no JS-side propulsion
 * math.
 *
 * J-R7.11.0 — Store-driven (root-cause closure for F12 multi-stage
 * UI defect).  Pre-fix the composer kept a LOCAL `reactive` copy of
 * `props.initialStages`, syncing only at mount and emitting patches
 * via `update:stages`.  When `setMissionClass('two-stage')` grew the
 * draft to 2 stages, the composer stayed stuck at 1 panel because
 * `props.initialStages` only fired on remount.  When Page13's
 * "+ Add stage" card button grew the draft, same problem.  The two
 * separate "+ Add Stage" buttons (one on the cards, one inside the
 * composer) wrote to different lists with broken bidirectional sync.
 *
 * After this rewrite the composer reads from `useVehicleStore().draft
 * .stages[i].propulsion` directly and writes via `vehicle.update(...)`.
 * Stage count is owned exclusively by Page 1.3 cards (the composer's
 * "+ Add Stage" + per-stage trash buttons are removed).  Same-kind
 * re-clicks remain no-ops (FOLLOWUP-2 idempotence) and different-kind
 * switches preserve other kinds' sub-specs (FOLLOWUP-3 cross-kind).
 *
 * Backend-First (Rule #1): every readable scalar in this pane is a
 * server response field. Component is presentation-only.
 *
 * J-R7.PAYLOAD-REVERT (2026-06-28) — The "Payload mass" input field
 * was REMOVED. mass_dry already includes the warhead (catalog
 * convention), so collecting payload_mass_kg separately and adding it
 * on top double-counted the warhead. The field was also misleadingly
 * labeled "used to compute CG" when CG actually comes from xcg_dry /
 * xcg_full anchors.
 *
 * @req SR-UX-PROP-COMPOSER-001 SR-DSN-MULTISTAGE-WIRE-002
 */
import { computed, inject, ref, watch, type Ref } from "vue";
import { useDebounceFn } from "@vueuse/core";
import { FileSpreadsheet, Lock, Plus, Upload } from "lucide-vue-next";
// Note: J-R7.11.0 — `Trash2` icon removed.  Per-stage trash + waypoint
// trash buttons are gone (composer's stage count is owned by Page 1.3
// cards; waypoint remove now uses a "×" character).

import {
  DEFAULT_STAGE_INPUT,
  HYBRID_DEFAULTS,
  LIQUID_DEFAULTS,
  RAMJET_DEFAULTS,
  SCRAMJET_DEFAULTS,
  TURBOFAN_DEFAULTS,
  TURBOJET_DEFAULTS,
  SOLID_DEFAULTS,
  previewPropulsion,
  type LiquidThrottlePolicy,
  type OperatorThrustCurvePoint,
  type PropulsionMode,
  type PropulsionPreviewResponse,
  type PropulsionPreviewState,
  type StageKind,
  type StagePreviewInput,
} from "@/api/propulsionPreview";
import {
  fetchThrustCurveDataByRef,
  parseThrustCurve,
  type ThrustCurveData,
} from "@/composers/loadCatalogPropulsion";
import { fetchPropulsionStatus, type PropulsionStatus } from "@/api/rockets";
import {
  integrateOperatorThrustCurve,
  downsampleCurveRows,
} from "@/lib/operatorThrustCurve";
import ThrustCurveChart from "@/components/wizard/ThrustCurveChart.vue";
import PropulsionKindGlyph from "@/components/wizard/PropulsionKindGlyph.vue";
import PropulsionSystemSchematic from "@/components/wizard/PropulsionSystemSchematic.vue";
import { applyStagePropulsionMassEdit } from "@/composers/stageMassReadiness";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { t } from "@/i18n/useI18n";

const emit = defineEmits<{
  previewState: [state: PropulsionPreviewState];
}>();

const vehicle = useVehicleStore();
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);

// ─────────────────────────────────────────────────────────────────────
// Store-driven state
// ─────────────────────────────────────────────────────────────────────

/**
 * READ: derive composer stages from `vehicle.draft.stages[].propulsion`.
 * Un-authored stages (propulsion === null, e.g. catalog clone before
 * `hydrateDraftPropulsion` completes) render with DEFAULT_STAGE_INPUT
 * scaffolding so the UI never shows blank inputs.  Editing such a
 * stage promotes it to a real authored object on first keystroke via
 * `patchStagePropulsion`.
 */
const stages = computed<StagePreviewInput[]>(() =>
  vehicle.draft.stages.map((s, i) => {
    if (s.propulsion) return s.propulsion;
    const name =
      i === 0
        ? t("propComposer.booster")
        : i === 1
          ? t("propComposer.sustainer")
          : t("propComposer.stageN", { n: i + 1 });
    return { ...DEFAULT_STAGE_INPUT, name };
  }),
);

/**
 * payload_mass_kg is no longer collected in the UI (J-R7.PAYLOAD-REVERT).
 * mass_dry already includes the warhead; collecting it separately caused
 * double-counting. The propulsion preview API still accepts the field
 * for backward compatibility but ignores it.
 */

const result = ref<PropulsionPreviewResponse | null>(null);
const error = ref<string | null>(null);
const loading = ref(false);
const curveDataByRef = ref<Record<string, ThrustCurveData>>({});
const curveLoadingByRef = ref<Record<string, boolean>>({});
const curveErrorByRef = ref<Record<string, boolean>>({});
const thrustUploadErrorByStage = ref<Record<number, string | null>>({});
const pendingCurveRefs = new Set<string>();
const propulsionStatusByStage = ref<Record<number, PropulsionStatus | null>>(
  {},
);
const propulsionStatusErrorByStage = ref<Record<number, string | null>>({});
const propulsionStatusLoading = ref(false);
let propulsionStatusGeneration = 0;

/**
 * Rule #103: catalog nozzle semantics are domain facts. They remain visible
 * after fork/edit and while signed; mode changes editing actions, not truth
 * visibility. Only a genuine library-clone lineage has a catalog endpoint to
 * query.
 */
const propulsionCatalogRocketId = computed<string | null>(() => {
  if (vehicle.draft.physicsLineage?.kind !== "library-clone") return null;
  return (
    vehicle.draft.cloneSource ??
    vehicle.draft.physicsLineage.representativeId ??
    null
  );
});

async function refreshPropulsionStatuses(
  rocketId: string | null,
  stageCount: number,
): Promise<void> {
  const generation = ++propulsionStatusGeneration;
  propulsionStatusByStage.value = {};
  propulsionStatusErrorByStage.value = {};
  if (!rocketId) {
    propulsionStatusLoading.value = false;
    return;
  }

  propulsionStatusLoading.value = true;
  const statuses: Record<number, PropulsionStatus | null> = {};
  const errors: Record<number, string | null> = {};
  await Promise.all(
    Array.from({ length: stageCount }, async (_, stageIndex) => {
      try {
        statuses[stageIndex] = await fetchPropulsionStatus(
          rocketId,
          stageIndex,
        );
        errors[stageIndex] = null;
      } catch (e) {
        statuses[stageIndex] = null;
        errors[stageIndex] = e instanceof Error ? e.message : String(e);
      }
    }),
  );
  if (generation !== propulsionStatusGeneration) return;
  propulsionStatusByStage.value = statuses;
  propulsionStatusErrorByStage.value = errors;
  propulsionStatusLoading.value = false;
}

watch(
  () => [propulsionCatalogRocketId.value, stages.value.length] as const,
  ([rocketId, stageCount]) => {
    void refreshPropulsionStatuses(rocketId, stageCount);
  },
  { immediate: true },
);

function propulsionStatusFor(stageIndex: number): PropulsionStatus | null {
  return propulsionStatusByStage.value[stageIndex] ?? null;
}

type NozzleValueSource = "catalog" | "default" | "custom";
const DEFAULT_NOZZLE_EXIT_PRESSURE_PA = 101_325;

function nozzleExitPressureValue(
  stage: StagePreviewInput,
  stageIndex: number,
): number | null {
  return (
    stage.solid?.nozzle_exit_pressure_pa ??
    propulsionStatusFor(stageIndex)?.nozzle_exit_pressure_pa ??
    DEFAULT_NOZZLE_EXIT_PRESSURE_PA
  );
}

function nozzleExitStationValue(
  stage: StagePreviewInput,
  stageIndex: number,
): number | null {
  const frameLengthM = vehicle.draft.frame?.length_m;
  const authoredStackLengthM = vehicle.draft.stages.reduce(
    (total, authoredStage) =>
      total +
      (Number.isFinite(authoredStage.length_m) &&
      Number(authoredStage.length_m) > 0
        ? Number(authoredStage.length_m)
        : 0),
    0,
  );
  return (
    stage.solid?.nozzle_exit_station_from_nose_m ??
    propulsionStatusFor(stageIndex)?.nozzle_exit_station_from_nose_m ??
    (Number.isFinite(frameLengthM) && Number(frameLengthM) > 0
      ? Number(frameLengthM)
      : authoredStackLengthM > 0
        ? authoredStackLengthM
        : null)
  );
}

function effectiveNozzleSource(
  authoredValue: number | null | undefined,
  effectiveValue: number,
  inheritedSource: "catalog" | "default",
): NozzleValueSource {
  if (authoredValue == null) return inheritedSource;
  const tolerance = Math.max(1e-9, Math.abs(effectiveValue) * 1e-12);
  return Math.abs(authoredValue - effectiveValue) <= tolerance
    ? inheritedSource
    : "custom";
}

function nozzleExitPressureSource(
  stage: StagePreviewInput,
  stageIndex: number,
): NozzleValueSource {
  const status = propulsionStatusFor(stageIndex);
  if (!status) {
    return stage.solid?.nozzle_exit_pressure_pa == null ? "default" : "custom";
  }
  return effectiveNozzleSource(
    stage.solid?.nozzle_exit_pressure_pa,
    status.nozzle_exit_pressure_pa,
    status.nozzle_exit_pressure_source,
  );
}

function nozzleExitStationSource(
  stage: StagePreviewInput,
  stageIndex: number,
): NozzleValueSource {
  const status = propulsionStatusFor(stageIndex);
  if (!status) {
    return stage.solid?.nozzle_exit_station_from_nose_m == null
      ? "default"
      : "custom";
  }
  return effectiveNozzleSource(
    stage.solid?.nozzle_exit_station_from_nose_m,
    status.nozzle_exit_station_from_nose_m,
    status.nozzle_exit_station_source,
  );
}

const previewState = computed<PropulsionPreviewState>(() => {
  if (loading.value) return { status: "loading", result: null, error: null };
  if (error.value !== null) {
    return { status: "error", result: null, error: error.value };
  }
  if (result.value !== null) {
    return { status: "ready", result: result.value, error: null };
  }
  return { status: "missing", result: null, error: null };
});

watch(previewState, (state) => emit("previewState", state), {
  immediate: true,
});

const activeCurveRefs = computed(() => {
  const refs = new Set<string>();
  for (const s of stages.value) {
    if (activeMode(s) === "curve" && s.thrust_curve_ref) {
      refs.add(s.thrust_curve_ref);
    }
  }
  return [...refs];
});

function hasCurveData(refValue: string): boolean {
  return Object.prototype.hasOwnProperty.call(curveDataByRef.value, refValue);
}

async function ensureCurveData(refValue: string) {
  if (
    hasCurveData(refValue) ||
    curveErrorByRef.value[refValue] ||
    pendingCurveRefs.has(refValue)
  ) {
    return;
  }

  pendingCurveRefs.add(refValue);
  curveLoadingByRef.value = { ...curveLoadingByRef.value, [refValue]: true };
  try {
    const curve = await fetchThrustCurveDataByRef(refValue);
    if (curve) {
      curveDataByRef.value = { ...curveDataByRef.value, [refValue]: curve };
    } else {
      curveErrorByRef.value = { ...curveErrorByRef.value, [refValue]: true };
    }
  } finally {
    pendingCurveRefs.delete(refValue);
    curveLoadingByRef.value = { ...curveLoadingByRef.value, [refValue]: false };
  }
}

watch(
  activeCurveRefs,
  (refs) => {
    for (const refValue of refs) void ensureCurveData(refValue);
  },
  { immediate: true },
);

function curveDataFor(s: StagePreviewInput): ThrustCurveData | null {
  const refValue = s.thrust_curve_ref;
  if (!refValue) return null;
  return curveDataByRef.value[refValue] ?? null;
}

function curveLoadingFor(s: StagePreviewInput): boolean {
  const refValue = s.thrust_curve_ref;
  return refValue ? (curveLoadingByRef.value[refValue] ?? false) : false;
}

function curveErrorFor(s: StagePreviewInput): string | null {
  const refValue = s.thrust_curve_ref;
  if (!refValue || !curveErrorByRef.value[refValue]) return null;
  return t("propComposer.curveChartLoadFailed");
}

function activeMode(s: StagePreviewInput): PropulsionMode {
  if (s.propulsion_mode) return s.propulsion_mode;
  return s.thrust_curve_ref ? "curve" : "manual";
}

function isCurveBackedSolid(s: StagePreviewInput): boolean {
  return (
    s.kind === "solid" &&
    typeof s.thrust_curve_ref === "string" &&
    s.thrust_curve_ref.length > 0
  );
}

const DEFAULT_OPERATOR_CURVE: OperatorThrustCurvePoint[] = [
  { t_s: 0, thrust_N: 0 },
  { t_s: 0.05, thrust_N: 5_000 },
  { t_s: 1.0, thrust_N: 5_000 },
  { t_s: 1.05, thrust_N: 0 },
];

function normalizeOperatorCurve(
  curve: OperatorThrustCurvePoint[] | null | undefined,
): OperatorThrustCurvePoint[] {
  return (curve ?? []).map((p) => ({
    t_s: Number(p.t_s),
    thrust_N: Number(p.thrust_N),
    mdot_kg_s:
      p.mdot_kg_s != null && Number.isFinite(Number(p.mdot_kg_s))
        ? Number(p.mdot_kg_s)
        : null,
  }));
}

function operatorCurveError(s: StagePreviewInput): string | null {
  const points = normalizeOperatorCurve(s.operator_thrust_curve);
  if (points.length < 2) return t("propComposer.tableNeedTwo");
  if (Math.abs(points[0]!.t_s) > 1e-9) return t("propComposer.tableStartZero");
  const hasMdot = points.some((p) => p.mdot_kg_s != null);
  let hasPositive = false;
  for (let i = 0; i < points.length; i++) {
    const p = points[i]!;
    if (!Number.isFinite(p.t_s) || !Number.isFinite(p.thrust_N)) {
      return t("propComposer.tableFinite");
    }
    if (p.t_s < 0 || p.thrust_N < 0) return t("propComposer.tableNonNegative");
    if (hasMdot && p.mdot_kg_s == null)
      return t("propComposer.tableMdotComplete");
    if (p.mdot_kg_s != null && p.mdot_kg_s < 0) {
      return t("propComposer.tableMdotNonNegative");
    }
    if (i > 0 && p.t_s <= points[i - 1]!.t_s) {
      return t("propComposer.tableStrictTime");
    }
    if (p.thrust_N > 0) hasPositive = true;
  }
  return hasPositive ? null : t("propComposer.tablePositive");
}

function operatorCurveDataFor(s: StagePreviewInput): ThrustCurveData | null {
  const points = normalizeOperatorCurve(s.operator_thrust_curve);
  if (points.length < 2 || operatorCurveError(s)) return null;

  // GAP-26 — integrate through the SHARED helper (Rule #23) so this
  // chart/preview and the design-constraint badges
  // (`draftToDesignSpec.extractPropulsionFromStage`) can never disagree
  // on the same table (Rule #100 sim-path convergence).
  const integ = integrateOperatorThrustCurve(points);
  if (!integ) return null;
  return {
    points: points.map((p) => ({ ...p, mdot_kg_s: p.mdot_kg_s ?? null })),
    peak_thrust_N: integ.peak_thrust_N,
    nominal_thrust_N: integ.avg_thrust_N,
    burn_time_s: integ.burn_time_s,
    total_impulse_Ns: integ.total_impulse_Ns,
    sample_count: integ.sample_count,
    has_mdot: false,
    mean_mdot_kg_s: Number.NaN,
  };
}

function operatorCurveFileLabel(s: StagePreviewInput): string {
  return (s.thrust_profile_filename || "thrust_curve.csv").toUpperCase();
}

// The operator thrust table (and its `stages_override[].thrust_profile` wire
// projection) is capped at 256 samples server-side
// (`StageOverrideSpec.thrust_profile` validator). A catalog thrust_curve.csv
// (e.g. Qabthah1 = 5726 rows) therefore cannot be loaded verbatim — it must be
// reduced first, or the run 422s. `downsampleCurveRows` (shared SSOT in
// `@/lib/operatorThrustCurve`, Rule #23) keeps the first + last + peak sample.
const MAX_OPERATOR_CURVE_POINTS = 256;

function uploadedCurveRows(curve: ThrustCurveData): OperatorThrustCurvePoint[] {
  const raw = curve.points.map((p) => ({
    t_s: p.t_s,
    thrust_N: p.thrust_N,
    mdot_kg_s: p.mdot_kg_s,
  }));
  // Reserve one slot for the possible synthetic (t=0, thrust=0) prepend below.
  const rows = downsampleCurveRows(raw, MAX_OPERATOR_CURVE_POINTS - 1);
  if (rows.length > 0 && rows[0]!.t_s > 0) {
    const hasMdot = rows.some((p) => p.mdot_kg_s != null);
    return [{ t_s: 0, thrust_N: 0, mdot_kg_s: hasMdot ? 0 : null }, ...rows];
  }
  return rows;
}

const KIND_OPTIONS = computed<
  Array<{ value: StageKind; label: string; hint: string }>
>(() => [
  {
    value: "solid",
    label: t("propComposer.kindSolid"),
    hint: t("propComposer.kindSolidHint"),
  },
  {
    value: "liquid",
    label: t("propComposer.kindLiquid"),
    hint: t("propComposer.kindLiquidHint"),
  },
  {
    value: "hybrid",
    label: t("propComposer.kindHybrid"),
    hint: t("propComposer.kindHybridHint"),
  },
  {
    value: "turbofan",
    label: t("propComposer.kindTurbofan"),
    hint: t("propComposer.kindTurbofanHint"),
  },
  {
    value: "turbojet",
    label: t("propComposer.kindTurbojet"),
    hint: t("propComposer.kindTurbojetHint"),
  },
  {
    value: "ramjet",
    label: t("propComposer.kindRamjet"),
    hint: t("propComposer.kindRamjetHint"),
  },
  {
    value: "scramjet",
    label: t("propComposer.kindScramjet"),
    hint: t("propComposer.kindScramjetHint"),
  },
  {
    value: "coast",
    label: t("propComposer.kindCoast"),
    hint: t("propComposer.kindCoastHint"),
  },
]);

// ─────────────────────────────────────────────────────────────────────
// Store patchers — single sink for every operator edit
// ─────────────────────────────────────────────────────────────────────

const FUEL_MASS_KINDS = new Set<StageKind>([
  "turbofan",
  "turbojet",
  "ramjet",
  "scramjet",
]);

function activeFuelMassPatch(
  cur: StagePreviewInput,
  patch: Partial<StagePreviewInput>,
): StagePreviewInput {
  const next: StagePreviewInput = { ...cur, ...patch };
  if (!FUEL_MASS_KINDS.has(next.kind)) return next;

  const kind = next.kind as
    | "turbofan"
    | "turbojet"
    | "ramjet"
    | "scramjet";
  const activeBlob = next[kind];
  if (activeBlob == null) return next;

  const kindPatch = patch[kind] as
    | Partial<typeof activeBlob>
    | null
    | undefined;
  const patchedFuelMass = kindPatch?.fuel_mass_kg;
  const switchedIntoKind = patch.kind === kind;
  const fuelMassKg =
    patch.propellant_mass_kg ??
    patchedFuelMass ??
    (switchedIntoKind ? activeBlob.fuel_mass_kg : null);
  if (fuelMassKg == null) return next;

  return {
    ...next,
    propellant_mass_kg: fuelMassKg,
    [kind]: { ...activeBlob, fuel_mass_kg: fuelMassKg },
  };
}

/**
 * Patch one stage's `propulsion` blob in the vehicle draft.  Merges
 * `patch` onto the current `StagePreviewInput`; non-touched fields are
 * preserved.  Replaces the full `vehicle.draft.stages` array so the
 * store's deep watch fires + debounced PATCH to `/api/vehicles`.
 */
function patchStagePropulsion(idx: number, patch: Partial<StagePreviewInput>) {
  if (isSigned.value) return;
  const cur = stages.value[idx];
  if (!cur) return;
  // Air-breathing editors expose the same physical fuel through their typed
  // engine blob. Keep that alias atomic with the canonical stage propellant
  // anchor so an engine edit cannot leave wet mass behind.
  const next = activeFuelMassPatch(cur, patch);
  // J-MASS-SINGLE-SOURCE (2026-06-28) — propulsion owns the wet/dry mass
  // anchors (dry_mass_kg + propellant_mass_kg). Page 1.6 no longer lets the
  // operator edit mass, so keep any already-authored `massProperties.mass_kg`
  // synced to the new propulsion here. Otherwise downstream consumers (the
  // WASM design estimator, Page 1.9 review snapshot) would read a stale mass
  // the operator can never correct (Rule #3 single-source + Rule #36 honesty).
  const massProjection = applyStagePropulsionMassEdit(vehicle.draft, idx, next);
  vehicle.update({
    stages: massProjection.stages,
    massProperties: massProjection.massProperties,
  });
}

/**
 * Patch a per-kind sub-spec (solid/liquid/hybrid/ramjet/scramjet) on
 * one stage.  Convenience over `patchStagePropulsion` for nested
 * blob mutations like `s.solid.nominal_thrust_N = X`.
 */
function patchStageKindBlob<
  K extends
    | "solid"
    | "liquid"
    | "hybrid"
    | "turbofan"
    | "turbojet"
    | "ramjet"
    | "scramjet",
>(idx: number, kind: K, patch: Partial<NonNullable<StagePreviewInput[K]>>) {
  const cur = stages.value[idx];
  if (!cur) return;
  const curBlob = (cur[kind] ?? {}) as Record<string, unknown>;
  const nextBlob = { ...curBlob, ...patch };
  patchStagePropulsion(idx, { [kind]: nextBlob } as Partial<StagePreviewInput>);
}

/** Coerce input event → finite number, then patch top-level field. */
function patchStageNumber<K extends keyof StagePreviewInput>(
  idx: number,
  field: K,
  ev: Event,
) {
  const value = parseFloat((ev.target as HTMLInputElement).value);
  if (Number.isFinite(value)) {
    patchStagePropulsion(idx, { [field]: value } as Partial<StagePreviewInput>);
  }
}

/** Patch top-level string field (e.g. `name`). */
function patchStageText<K extends keyof StagePreviewInput>(
  idx: number,
  field: K,
  ev: Event,
) {
  const value = (ev.target as HTMLInputElement).value;
  patchStagePropulsion(idx, { [field]: value } as Partial<StagePreviewInput>);
}

/** Coerce input event → finite number, then patch kind-specific blob field. */
function patchKindBlobNumber<
  K extends
    | "solid"
    | "liquid"
    | "hybrid"
    | "turbofan"
    | "turbojet"
    | "ramjet"
    | "scramjet",
>(idx: number, kind: K, field: string, ev: Event) {
  const value = parseFloat((ev.target as HTMLInputElement).value);
  if (Number.isFinite(value)) {
    patchStageKindBlob(idx, kind, { [field]: value } as Partial<
      NonNullable<StagePreviewInput[K]>
    >);
  }
}

// ─────────────────────────────────────────────────────────────────────
// Kind picker (idempotent + cross-kind state preservation)
// ─────────────────────────────────────────────────────────────────────

/**
 * J-R7.11.12 Phase F.12 — Toggle the dual-thrust mode on a solid stage.
 *
 * When activated for the first time we seed sensible AIM-9-class
 * defaults (boost 30 kN × 1 s + sustain 5 kN × 10 s) so the operator
 * sees populated inputs immediately. When deactivated we keep the
 * 4 boost/sustain fields (cross-toggle state preservation, same
 * pattern as the cross-kind preservation in `setKind`).
 *
 * @req SR-DSN-MULTISTAGE-DUAL-THRUST-001
 */
function onDualThrustToggle(idx: number, checked: boolean) {
  const cur = stages.value[idx];
  if (!cur || !cur.solid) return;
  const patch: Partial<NonNullable<StagePreviewInput["solid"]>> = {
    dual_thrust: checked,
  };
  if (checked) {
    // Seed defaults the first time the toggle activates. AIM-9-class
    // typical signature: 30 kN boost over ~1 s + 5 kN sustain over ~10 s.
    if (cur.solid.boost_thrust_N == null) patch.boost_thrust_N = 30_000;
    if (cur.solid.boost_duration_s == null) patch.boost_duration_s = 1.0;
    if (cur.solid.sustain_thrust_N == null) patch.sustain_thrust_N = 5_000;
    if (cur.solid.sustain_duration_s == null) patch.sustain_duration_s = 10.0;
  }
  patchStageKindBlob(idx, "solid", patch);
}

function setKind(idx: number, kind: StageKind) {
  const cur = stages.value[idx];
  if (!cur || cur.kind === kind) return;
  // J-R7.10.5-FOLLOWUP-3 — preserve OTHER kinds' sub-specs across the
  // switch.  Only seed defaults for the NEW kind when not already
  // populated.  Server `StagePreviewInput` accepts multiple Optional
  // sub-specs and reads only the `kind`-matching one.
  const patch: Partial<StagePreviewInput> = { kind };
  if (kind === "solid" && !cur.solid) patch.solid = { ...SOLID_DEFAULTS };
  if (kind === "liquid" && !cur.liquid) patch.liquid = { ...LIQUID_DEFAULTS };
  if (kind === "hybrid" && !cur.hybrid) patch.hybrid = { ...HYBRID_DEFAULTS };
  if (kind === "turbofan" && !cur.turbofan)
    patch.turbofan = { ...TURBOFAN_DEFAULTS };
  if (kind === "turbojet" && !cur.turbojet)
    patch.turbojet = { ...TURBOJET_DEFAULTS };
  if (kind === "ramjet" && !cur.ramjet) patch.ramjet = { ...RAMJET_DEFAULTS };
  if (kind === "scramjet" && !cur.scramjet)
    patch.scramjet = { ...SCRAMJET_DEFAULTS };
  if (kind === "coast") {
    patch.propellant_mass_kg = 0;
  }
  patchStagePropulsion(idx, patch);
}

function setPropulsionMode(idx: number, mode: PropulsionMode) {
  const cur = stages.value[idx];
  if (!cur) return;
  // Solid stages backed by a thrust-curve file should be edited through
  // the curve table path, not scalar manual knobs.
  if (mode === "manual" && isCurveBackedSolid(cur)) {
    return;
  }
  if (mode === "curve") {
    if (!cur.thrust_curve_ref) return;
    patchStagePropulsion(idx, { propulsion_mode: "curve" });
    return;
  }
  if (mode === "table") {
    const existing = normalizeOperatorCurve(cur.operator_thrust_curve);
    patchStagePropulsion(idx, {
      propulsion_mode: "table",
      kind: cur.kind || "solid",
      solid: cur.solid ?? { ...SOLID_DEFAULTS },
      operator_thrust_curve:
        existing.length >= 2
          ? existing
          : DEFAULT_OPERATOR_CURVE.map((p) => ({ ...p })),
      thrust_profile_source: cur.thrust_profile_source ?? "operator_table",
      thrust_profile_filename: cur.thrust_profile_filename ?? null,
    });
    thrustUploadErrorByStage.value = {
      ...thrustUploadErrorByStage.value,
      [idx]: null,
    };
    return;
  }
  patchStagePropulsion(idx, { propulsion_mode: "manual" });
}

async function convertCurveToEditableTable(idx: number) {
  const cur = stages.value[idx];
  if (!cur || !cur.thrust_curve_ref || isSigned.value) return;

  await ensureCurveData(cur.thrust_curve_ref);
  const curve = curveDataByRef.value[cur.thrust_curve_ref] ?? null;
  if (!curve) {
    thrustUploadErrorByStage.value = {
      ...thrustUploadErrorByStage.value,
      [idx]: t("propComposer.curveChartLoadFailed"),
    };
    return;
  }

  patchStagePropulsion(idx, {
    propulsion_mode: "table",
    kind: cur.kind || "solid",
    solid: cur.solid ?? { ...SOLID_DEFAULTS },
    operator_thrust_curve: uploadedCurveRows(curve),
    thrust_profile_source: "operator_table",
    thrust_profile_filename: cur.thrust_curve_ref,
  });
  thrustUploadErrorByStage.value = {
    ...thrustUploadErrorByStage.value,
    [idx]: null,
  };
}

function patchOperatorCurvePoint(
  idx: number,
  rowIdx: number,
  field: keyof OperatorThrustCurvePoint,
  ev: Event,
) {
  const raw = (ev.target as HTMLInputElement).value;
  const value = parseFloat(raw);
  if (field !== "mdot_kg_s" && !Number.isFinite(value)) return;
  const cur = stages.value[idx];
  if (!cur) return;
  const rows = normalizeOperatorCurve(cur.operator_thrust_curve);
  const nextRows = rows.map((p, i) =>
    i === rowIdx
      ? {
          ...p,
          [field]:
            field === "mdot_kg_s" && raw.trim() === ""
              ? null
              : Number.isFinite(value)
                ? value
                : p.mdot_kg_s,
        }
      : p,
  );
  patchStagePropulsion(idx, {
    operator_thrust_curve: nextRows,
    propulsion_mode: "table",
    thrust_profile_source: cur.thrust_profile_source ?? "operator_table",
  });
}

function nextOperatorCurveThrust(rows: OperatorThrustCurvePoint[]): number {
  const finiteRows = rows.filter(
    (p) => Number.isFinite(p.t_s) && Number.isFinite(p.thrust_N),
  );
  const last = finiteRows[finiteRows.length - 1];
  const prev = finiteRows[finiteRows.length - 2];
  if (last && prev) {
    const slope = last.thrust_N - prev.thrust_N;
    if (Math.abs(slope) > 1e-9) {
      return Number(Math.max(0, last.thrust_N + slope).toFixed(3));
    }
    if (last.thrust_N > 0) return Number(last.thrust_N.toFixed(3));
  }
  const firstPositive = finiteRows.find((p) => p.thrust_N > 0);
  return firstPositive ? Number(firstPositive.thrust_N.toFixed(3)) : 0;
}

function addOperatorCurvePoint(idx: number) {
  const cur = stages.value[idx];
  if (!cur) return;
  const rows = normalizeOperatorCurve(cur.operator_thrust_curve);
  if (rows.length >= 256) return;
  const last = rows[rows.length - 1] ?? { t_s: 0, thrust_N: 0 };
  const prev = rows[rows.length - 2];
  const dt = prev ? Math.max(0.1, last.t_s - prev.t_s) : 1.0;
  patchStagePropulsion(idx, {
    operator_thrust_curve: [
      ...rows,
      {
        t_s: Number((last.t_s + dt).toFixed(3)),
        thrust_N: nextOperatorCurveThrust(rows),
        mdot_kg_s: last.mdot_kg_s ?? null,
      },
    ],
    propulsion_mode: "table",
    thrust_profile_source: cur.thrust_profile_source ?? "operator_table",
  });
}

function removeOperatorCurvePoint(idx: number, rowIdx: number) {
  const cur = stages.value[idx];
  if (!cur) return;
  const rows = normalizeOperatorCurve(cur.operator_thrust_curve);
  if (rows.length <= 2) return;
  patchStagePropulsion(idx, {
    operator_thrust_curve: rows.filter((_, i) => i !== rowIdx),
    propulsion_mode: "table",
    thrust_profile_source: cur.thrust_profile_source ?? "operator_table",
  });
}

async function onThrustCsvUpload(idx: number, ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  try {
    const parsed = parseThrustCurve(await file.text());
    patchStagePropulsion(idx, {
      propulsion_mode: "table",
      kind: stages.value[idx]?.kind || "solid",
      solid: stages.value[idx]?.solid ?? { ...SOLID_DEFAULTS },
      operator_thrust_curve: uploadedCurveRows(parsed),
      thrust_profile_source: "uploaded_csv",
      thrust_profile_filename: file.name,
    });
    thrustUploadErrorByStage.value = {
      ...thrustUploadErrorByStage.value,
      [idx]: null,
    };
  } catch (err) {
    thrustUploadErrorByStage.value = {
      ...thrustUploadErrorByStage.value,
      [idx]: err instanceof Error ? err.message : String(err),
    };
  } finally {
    input.value = "";
  }
}

// ─────────────────────────────────────────────────────────────────────
// J-R3.7.4-THROTTLE — throttle-policy helpers (now store-driven)
// @req SR-PROP-THROTTLE-001
// ─────────────────────────────────────────────────────────────────────

type ThrottleMode = LiquidThrottlePolicy["mode"];

const THROTTLE_MODE_OPTIONS = computed<
  Array<{ value: ThrottleMode; label: string; hint: string }>
>(() => [
  {
    value: "constant",
    label: t("propComposer.thrConstant"),
    hint: t("propComposer.thrConstantHint"),
  },
  {
    value: "linear-ramp",
    label: t("propComposer.thrLinear"),
    hint: t("propComposer.thrLinearHint"),
  },
  {
    value: "waypoints",
    label: t("propComposer.thrWaypoints"),
    hint: t("propComposer.thrWaypointsHint"),
  },
]);

function getThrottleMode(s: StagePreviewInput): ThrottleMode {
  return s.liquid?.throttle_policy?.mode ?? "constant";
}

function setThrottleMode(idx: number, mode: ThrottleMode) {
  const cur = stages.value[idx];
  if (!cur?.liquid) return;
  let policy: LiquidThrottlePolicy;
  if (mode === "constant") {
    policy = { mode: "constant" };
  } else if (mode === "linear-ramp") {
    policy = {
      mode: "linear-ramp",
      start: 0.5,
      end: 1.0,
      ramp_duration_s: 2.0,
    };
  } else {
    policy = {
      mode: "waypoints",
      waypoints: [
        { t: 0.0, throttle: 1.0 },
        { t: 10.0, throttle: 1.0 },
      ],
      interp: "zoh",
    };
  }
  patchStageKindBlob(idx, "liquid", { throttle_policy: policy });
}

function patchWaypoint(
  idx: number,
  wpIdx: number,
  field: "t" | "throttle",
  ev: Event,
) {
  const cur = stages.value[idx];
  const policy = cur?.liquid?.throttle_policy;
  if (!policy || policy.mode !== "waypoints") return;
  const value = parseFloat((ev.target as HTMLInputElement).value);
  if (!Number.isFinite(value)) return;
  const nextWaypoints = policy.waypoints.map((wp, i) =>
    i === wpIdx ? { ...wp, [field]: value } : wp,
  );
  patchStageKindBlob(idx, "liquid", {
    throttle_policy: { ...policy, waypoints: nextWaypoints },
  });
}

function patchWaypointInterp(idx: number, ev: Event) {
  const cur = stages.value[idx];
  const policy = cur?.liquid?.throttle_policy;
  if (!policy || policy.mode !== "waypoints") return;
  const interp = (ev.target as HTMLSelectElement).value as "zoh" | "linear";
  patchStageKindBlob(idx, "liquid", { throttle_policy: { ...policy, interp } });
}

function patchRampField(
  idx: number,
  field: "start" | "end" | "ramp_duration_s",
  ev: Event,
) {
  const cur = stages.value[idx];
  const policy = cur?.liquid?.throttle_policy;
  if (!policy || policy.mode !== "linear-ramp") return;
  const value = parseFloat((ev.target as HTMLInputElement).value);
  if (!Number.isFinite(value)) return;
  patchStageKindBlob(idx, "liquid", {
    throttle_policy: { ...policy, [field]: value },
  });
}

function addWaypoint(idx: number) {
  const cur = stages.value[idx];
  const policy = cur?.liquid?.throttle_policy;
  if (!policy || policy.mode !== "waypoints") return;
  if (policy.waypoints.length >= 16) return;
  const last = policy.waypoints[policy.waypoints.length - 1];
  patchStageKindBlob(idx, "liquid", {
    throttle_policy: {
      ...policy,
      waypoints: [
        ...policy.waypoints,
        { t: last.t + 1.0, throttle: last.throttle },
      ],
    },
  });
}

function removeWaypoint(idx: number, wpIdx: number) {
  const cur = stages.value[idx];
  const policy = cur?.liquid?.throttle_policy;
  if (!policy || policy.mode !== "waypoints") return;
  if (policy.waypoints.length <= 2) return;
  patchStageKindBlob(idx, "liquid", {
    throttle_policy: {
      ...policy,
      waypoints: policy.waypoints.filter((_, i) => i !== wpIdx),
    },
  });
}

// ─────────────────────────────────────────────────────────────────────
// Backend call (debounced)
// ─────────────────────────────────────────────────────────────────────

const refresh = useDebounceFn(async () => {
  loading.value = true;
  error.value = null;
  try {
    const res = await previewPropulsion({
      stages: stages.value.map((s) => ({ ...s })),
    });
    result.value = res;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
    result.value = null;
  } finally {
    loading.value = false;
  }
}, 250);

watch(
  [stages],
  () => {
    // Hide stale preview numbers during the debounce window. The timeline and
    // composer then transition from the same loading state to the same result.
    loading.value = true;
    error.value = null;
    void refresh();
  },
  { deep: true, immediate: true },
);

// ─────────────────────────────────────────────────────────────────────
// Display helpers
// ─────────────────────────────────────────────────────────────────────

function fmt(n: number | null | undefined, digits = 1): string {
  if (n === undefined || n === null || !Number.isFinite(n)) return "—";
  if (Math.abs(n) >= 10_000) return n.toExponential(2);
  return n.toFixed(digits);
}

const totalDvKmps = computed<number | null>(() =>
  result.value ? result.value.total_delta_v_mps / 1000 : null,
);

/**
 * J-R7.11.0 — Burn-time UX trap closure.  Returns the realized (physics-
 * limited) burn for stage `idx` ONLY when the operator's requested
 * burn exceeds it by > 1 % (i.e. propellant exhausts before requested
 * shutoff).  Caller renders an inline warning under the burn input
 * showing the realized value vs requested.  When realized ≈ requested,
 * returns `null` (no warning).
 *
 * @req SR-DSN-BURN-CLIP-001
 */
function realizedBurnWarning(idx: number): {
  realized_s: number;
  requested_s: number;
} | null {
  const cur = stages.value[idx];
  const r = result.value?.stages?.[idx];
  if (!cur || !r) return null;
  // Only solid carries a `burn_time_s` input in this UI; liquid/hybrid
  // derive their burn server-side.  Apply the warning to the operator-
  // facing kind only.
  if (cur.kind !== "solid" || !cur.solid) return null;
  const requested = cur.solid.burn_time_s;
  const realized = r.burn_time_s;
  if (!Number.isFinite(requested) || !Number.isFinite(realized)) return null;
  if (realized >= requested * 0.99) return null; // within tolerance
  return { realized_s: realized, requested_s: requested };
}
</script>

<template>
  <fieldset
    :disabled="isSigned"
    class="min-w-0 max-w-full space-y-4 overflow-x-hidden rounded-lg border border-slate-700 bg-slate-900/40 p-4"
    :class="{ 'ring-1 ring-warning/35 bg-warning/[0.025]': isSigned }"
    data-testid="propulsion-composer-pane"
  >
    <header class="flex min-w-0 flex-wrap items-center justify-between gap-2">
      <h3 class="text-base font-semibold text-slate-100">
        {{ t("propComposer.title") }}
      </h3>
      <!--
        J-R7.11.0 — Stage count is owned exclusively by Page 1.3 cards
        (the "+ Add stage" button above this composer pane).  The
        composer's own "+ Add Stage" button was removed because the
        two surfaces wrote to different lists with broken bidirectional
        sync.  Single source of truth: `vehicle.draft.stages`.
      -->
      <div class="flex items-center gap-2">
        <span
          v-if="isSigned"
          class="inline-flex items-center gap-1.5 rounded border border-warning/40 bg-warning/[0.08] px-2 py-0.5 font-mono text-2xs uppercase text-warning"
          data-testid="propulsion-readonly-badge"
          :title="t('propComposer.readOnlyHint')"
        >
          <Lock :size="11" :stroke-width="1.8" aria-hidden="true" />
          {{ t("propComposer.readOnly") }}
        </span>
        <div
          class="text-xs text-slate-500"
          data-testid="propulsion-stage-count"
        >
          {{
            stages.length === 1
              ? t("propComposer.stageCountOne", { n: stages.length })
              : t("propComposer.stageCount", { n: stages.length })
          }}
        </div>
      </div>
    </header>

    <div class="grid gap-3 sm:grid-cols-2">
      <div
        class="rounded border border-emerald-700 bg-emerald-900/20 px-3 py-2 text-xs"
      >
        <div class="text-emerald-300">{{ t("propComposer.totalDv") }}</div>
        <div
          class="font-mono text-lg text-emerald-100"
          data-testid="propulsion-total-dv"
        >
          {{ fmt(totalDvKmps, 2) }} km/s
        </div>
      </div>
    </div>

    <!-- Stages -->
    <div class="min-w-0 max-w-full space-y-3">
      <article
        v-for="(s, idx) in stages"
        :key="idx"
        class="min-w-0 max-w-full overflow-x-hidden rounded border border-slate-700 bg-slate-900/60 p-3"
        :data-testid="`propulsion-stage-${idx}`"
      >
        <div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <h4 class="text-sm font-semibold text-slate-100">
            <input
              :value="s.name"
              type="text"
              class="rounded border border-transparent bg-transparent px-1 hover:border-slate-600 focus:border-slate-500"
              :data-testid="`propulsion-stage-${idx}-name`"
              @input="patchStageText(idx, 'name', $event)"
            />
          </h4>
          <!--
            J-R7.11.0 — Per-stage trash removed.  Stage removal lives on
            Page 1.3 cards (`removeStage()` in Page13Stages.vue).
          -->
        </div>

        <!-- Propulsion source toggle (catalog curve vs scalar model vs operator table) -->
        <div class="mt-2 flex flex-wrap items-center gap-3">
          <div
            class="flex max-w-full flex-wrap rounded border border-slate-600"
          >
            <button
              v-if="s.thrust_curve_ref"
              type="button"
              class="px-3 py-1 text-xs font-medium"
              :class="
                activeMode(s) === 'curve'
                  ? 'bg-emerald-900/50 text-emerald-300 border-r border-slate-600'
                  : 'text-slate-400 hover:text-slate-200 border-r border-slate-600'
              "
              :data-testid="`propulsion-stage-${idx}-mode-curve`"
              @click="setPropulsionMode(idx, 'curve')"
            >
              {{ t("propComposer.thrustCurve") }}
            </button>
            <button
              type="button"
              class="px-3 py-1 text-xs font-medium"
              :disabled="isCurveBackedSolid(s)"
              :class="
                activeMode(s) === 'manual'
                  ? 'bg-sky-900/50 text-sky-300 border-r border-slate-600'
                  : isCurveBackedSolid(s)
                    ? 'text-slate-500 border-r border-slate-600 cursor-not-allowed opacity-60'
                    : 'text-slate-400 hover:text-slate-200 border-r border-slate-600'
              "
              :data-testid="`propulsion-stage-${idx}-mode-manual`"
              @click="setPropulsionMode(idx, 'manual')"
            >
              {{ t("propComposer.manual") }}
            </button>
            <button
              type="button"
              class="px-3 py-1 text-xs font-medium"
              :class="
                activeMode(s) === 'table'
                  ? 'bg-cyan-900/50 text-cyan-200'
                  : 'text-slate-400 hover:text-slate-200'
              "
              :data-testid="`propulsion-stage-${idx}-mode-table`"
              @click="setPropulsionMode(idx, 'table')"
            >
              {{ t("propComposer.thrustTable") }}
            </button>
          </div>
          <span
            v-if="activeMode(s) === 'curve'"
            class="text-[10px] text-emerald-400/70"
          >
            {{ s.thrust_curve_ref }}
          </span>
          <span
            v-else-if="activeMode(s) === 'table'"
            class="text-[10px] text-cyan-300/80"
            :data-testid="`propulsion-stage-${idx}-table-source`"
          >
            {{
              s.thrust_profile_source === "uploaded_csv" &&
              s.thrust_profile_filename
                ? s.thrust_profile_filename
                : t("propComposer.operatorTableSource")
            }}
          </span>
        </div>

        <ThrustCurveChart
          v-if="activeMode(s) === 'curve' && s.thrust_curve_ref"
          class="mt-3"
          :curve="curveDataFor(s)"
          :loading="curveLoadingFor(s)"
          :error="curveErrorFor(s)"
          :source-ref="s.thrust_curve_ref"
          :stage-name="s.name"
        />

        <!-- Kind picker (manual mode only, or no CSV) -->
        <div
          v-if="activeMode(s) === 'manual'"
          class="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4"
          role="radiogroup"
          :aria-label="t('propComposer.stageN', { n: idx + 1 })"
        >
          <button
            v-for="opt in KIND_OPTIONS"
            :key="opt.value"
            type="button"
            class="group min-w-0 rounded border px-2 py-1.5 text-xs transition-colors duration-200"
            :class="[
              s.kind === opt.value
                ? 'border-accent/70 bg-accent-tint text-sky-100 shadow-[inset_0_1px_0_rgba(122,201,223,0.08)]'
                : 'border-slate-700 bg-graphite-panel/40 text-slate-300 hover:border-slate-600 hover:bg-slate-800/70',
            ]"
            :data-testid="`propulsion-stage-${idx}-kind-${opt.value}`"
            :aria-checked="s.kind === opt.value"
            role="radio"
            @click="setKind(idx, opt.value)"
          >
            <PropulsionKindGlyph
              :kind="opt.value"
              :selected="s.kind === opt.value"
            />
            <span class="mt-0.5 block font-medium">{{ opt.label }}</span>
            <span class="block text-[10px] leading-4 text-slate-400">{{
              opt.hint
            }}</span>
          </button>
        </div>

        <PropulsionSystemSchematic :kind="s.kind" :stage-name="s.name" />

        <!-- Curve mode: read-only info from CSV (mass still editable) -->
        <div v-if="activeMode(s) === 'curve'" class="mt-3 space-y-3">
          <div
            class="rounded border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-300"
          >
            {{ t("propComposer.curveActive") }}
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="inline-flex items-center gap-1 rounded border border-cyan-700 px-2 py-1 text-xs text-cyan-200 hover:bg-cyan-950/40"
              :data-testid="`propulsion-stage-${idx}-convert-curve-to-table`"
              @click="convertCurveToEditableTable(idx)"
            >
              <FileSpreadsheet class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t("propComposer.thrustTable") }}
            </button>
          </div>
          <div class="grid gap-2 sm:grid-cols-2">
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.dryMass")
              }}</span>
              <input
                :value="s.dry_mass_kg"
                type="number"
                min="0.1"
                step="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-dry-mass`"
                @input="patchStageNumber(idx, 'dry_mass_kg', $event)"
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.propellant")
              }}</span>
              <input
                :value="s.propellant_mass_kg"
                type="number"
                min="0"
                step="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-propellant-mass`"
                @input="patchStageNumber(idx, 'propellant_mass_kg', $event)"
              />
            </label>
          </div>
        </div>

        <!-- Table mode: operator-authored time/thrust profile -->
        <div
          v-else-if="activeMode(s) === 'table'"
          class="mt-3 space-y-3"
          :data-testid="`propulsion-stage-${idx}-operator-curve`"
        >
          <div
            class="rounded border border-cyan-800/60 bg-cyan-950/25 px-3 py-2 text-xs text-cyan-200"
          >
            {{ t("propComposer.tableActive") }}
          </div>

          <div class="grid gap-2 sm:grid-cols-2">
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.dryMass")
              }}</span>
              <input
                :value="s.dry_mass_kg"
                type="number"
                min="0.1"
                step="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-dry-mass`"
                @input="patchStageNumber(idx, 'dry_mass_kg', $event)"
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.propellant")
              }}</span>
              <input
                :value="s.propellant_mass_kg"
                type="number"
                min="0"
                step="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-propellant-mass`"
                @input="patchStageNumber(idx, 'propellant_mass_kg', $event)"
              />
            </label>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <label
              class="inline-flex cursor-pointer items-center gap-2 rounded border border-slate-600 px-3 py-1 text-xs text-slate-200 hover:bg-slate-800"
            >
              <Upload class="h-3.5 w-3.5" aria-hidden="true" />
              <span>{{ t("propComposer.uploadThrustCsv") }}</span>
              <input
                type="file"
                accept=".csv,text/csv"
                class="sr-only"
                :data-testid="`propulsion-stage-${idx}-thrust-csv-input`"
                @change="onThrustCsvUpload(idx, $event)"
              />
            </label>
            <button
              type="button"
              class="inline-flex items-center gap-1 rounded border border-cyan-700 px-2 py-1 text-xs text-cyan-200 hover:bg-cyan-950/40"
              :data-testid="`propulsion-stage-${idx}-thrust-row-add`"
              @click="addOperatorCurvePoint(idx)"
            >
              <Plus class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t("propComposer.addThrustRow") }}
            </button>
          </div>
          <p
            v-if="thrustUploadErrorByStage[idx]"
            class="text-xs text-amber-300"
            :data-testid="`propulsion-stage-${idx}-thrust-upload-error`"
          >
            {{ thrustUploadErrorByStage[idx] }}
          </p>

          <section
            class="space-y-2 rounded-md border border-line/70 bg-graphite-deeper/40 p-3"
            :data-testid="`propulsion-stage-${idx}-thrust-table-viewer`"
          >
            <header class="flex flex-wrap items-baseline gap-2 text-2xs">
              <FileSpreadsheet
                :size="13"
                :stroke-width="1.8"
                class="text-text-secondary"
              />
              <span class="font-display font-medium text-text-primary">
                {{ t("propComposer.thrustCurve") }}
              </span>
              <span
                class="font-mono text-3xs uppercase tracking-wider text-text-muted"
              >
                {{ operatorCurveFileLabel(s) }}
              </span>
              <span
                class="ml-auto inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/40 px-1.5 py-0.5 font-mono text-3xs uppercase tracking-wider text-text-secondary"
                :data-testid="`propulsion-stage-${idx}-thrust-table-rows`"
              >
                {{ normalizeOperatorCurve(s.operator_thrust_curve).length }}/{{
                  normalizeOperatorCurve(s.operator_thrust_curve).length
                }}
                rows
              </span>
            </header>

            <div
              class="max-h-80 overflow-auto rounded border border-line/60 bg-graphite-surface/30"
            >
              <table
                class="min-w-full font-mono text-3xs tabular-nums"
                :aria-label="`${s.name} thrust curve values`"
                :data-testid="`propulsion-stage-${idx}-thrust-table`"
              >
                <thead>
                  <tr class="border-b border-line/60 bg-graphite-deeper/60">
                    <th
                      class="px-2 py-1 text-left text-text-secondary"
                      scope="col"
                    >
                      Time [second]
                    </th>
                    <th
                      class="px-2 py-1 text-left text-text-secondary"
                      scope="col"
                    >
                      Thrust [N]
                    </th>
                    <th
                      class="px-2 py-1 text-left text-text-secondary"
                      scope="col"
                    >
                      mdot [kg/s]
                    </th>
                    <th
                      class="px-2 py-1 text-left text-text-muted"
                      scope="col"
                      aria-label="row controls"
                    ></th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(pt, ptIdx) in normalizeOperatorCurve(
                      s.operator_thrust_curve,
                    )"
                    :key="ptIdx"
                    class="border-b border-line/30 last:border-0 odd:bg-graphite-deeper/30"
                    :data-testid="`propulsion-stage-${idx}-thrust-row-${ptIdx}`"
                  >
                    <td class="px-2 py-1 text-right text-text-primary">
                      <input
                        :value="pt.t_s"
                        type="number"
                        min="0"
                        step="0.000001"
                        class="w-24 border-0 border-b border-line bg-transparent px-1 py-0.5 text-right font-mono text-3xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                        :data-testid="`propulsion-stage-${idx}-thrust-pt-${ptIdx}-t`"
                        @input="
                          patchOperatorCurvePoint(idx, ptIdx, 't_s', $event)
                        "
                      />
                    </td>
                    <td class="px-2 py-1 text-right text-text-primary">
                      <input
                        :value="pt.thrust_N"
                        type="number"
                        min="0"
                        step="0.001"
                        class="w-28 border-0 border-b border-line bg-transparent px-1 py-0.5 text-right font-mono text-3xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                        :data-testid="`propulsion-stage-${idx}-thrust-pt-${ptIdx}-thrust`"
                        @input="
                          patchOperatorCurvePoint(
                            idx,
                            ptIdx,
                            'thrust_N',
                            $event,
                          )
                        "
                      />
                    </td>
                    <td class="px-2 py-1 text-right text-text-primary">
                      <input
                        :value="pt.mdot_kg_s ?? ''"
                        type="number"
                        min="0"
                        step="0.001"
                        class="w-24 border-0 border-b border-line bg-transparent px-1 py-0.5 text-right font-mono text-3xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
                        :data-testid="`propulsion-stage-${idx}-thrust-pt-${ptIdx}-mdot`"
                        @input="
                          patchOperatorCurvePoint(
                            idx,
                            ptIdx,
                            'mdot_kg_s',
                            $event,
                          )
                        "
                      />
                    </td>
                    <td class="px-2 py-1 text-right">
                      <button
                        type="button"
                        :disabled="
                          normalizeOperatorCurve(s.operator_thrust_curve)
                            .length <= 2
                        "
                        class="rounded border border-line bg-graphite-surface/40 px-1.5 py-0.5 text-3xs text-text-secondary transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-30"
                        :data-testid="`propulsion-stage-${idx}-thrust-pt-${ptIdx}-remove`"
                        @click="removeOperatorCurvePoint(idx, ptIdx)"
                      >
                        ×
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
          <p
            v-if="operatorCurveError(s)"
            class="text-xs text-amber-300"
            :data-testid="`propulsion-stage-${idx}-thrust-table-error`"
          >
            {{ operatorCurveError(s) }}
          </p>

          <ThrustCurveChart
            class="mt-3"
            :curve="operatorCurveDataFor(s)"
            :loading="false"
            :error="operatorCurveError(s)"
            :source-ref="
              s.thrust_profile_source === 'uploaded_csv'
                ? s.thrust_profile_filename
                : t('propComposer.operatorTableSource')
            "
            :stage-name="s.name"
            :title="t('propComposer.operatorCurveChartTitle')"
          />
        </div>

        <!-- Coast banner (no motor) -->
        <div
          v-else-if="s.kind === 'coast'"
          class="mt-3 rounded border border-slate-600 bg-slate-800/50 px-3 py-2 text-xs text-slate-300"
        >
          {{ t("propComposer.unpoweredStage") }}
          <div class="mt-2 grid gap-2 sm:grid-cols-2">
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.dryMass")
              }}</span>
              <input
                :value="s.dry_mass_kg"
                type="number"
                min="0"
                step="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-dry-mass`"
                @input="patchStageNumber(idx, 'dry_mass_kg', $event)"
              />
            </label>
          </div>
        </div>

        <!-- Mass inputs (manual powered stages) -->
        <div v-else class="mt-3 grid gap-2 sm:grid-cols-2">
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.dryMass") }}</span>
            <input
              :value="s.dry_mass_kg"
              type="number"
              min="0.1"
              step="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-dry-mass`"
              @input="patchStageNumber(idx, 'dry_mass_kg', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.propellant")
            }}</span>
            <input
              :value="s.propellant_mass_kg"
              type="number"
              min="0"
              step="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-propellant-mass`"
              @input="patchStageNumber(idx, 'propellant_mass_kg', $event)"
            />
          </label>
        </div>

        <!-- Per-kind sliders (hidden in curve mode) -->
        <div
          v-if="activeMode(s) === 'manual' && s.kind === 'solid' && s.solid"
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.thrustN") }}</span>
            <input
              :value="s.solid.nominal_thrust_N"
              type="number"
              min="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-solid-thrust`"
              @input="
                patchKindBlobNumber(idx, 'solid', 'nominal_thrust_N', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.ispS") }}</span>
            <input
              :value="s.solid.isp_s"
              type="number"
              min="1"
              max="400"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-solid-isp`"
              @input="patchKindBlobNumber(idx, 'solid', 'isp_s', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.burnTimeS")
            }}</span>
            <input
              :value="s.solid.burn_time_s"
              type="number"
              min="0.1"
              max="600"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-solid-burn`"
              @input="patchKindBlobNumber(idx, 'solid', 'burn_time_s', $event)"
            />
            <!--
              J-R7.11.0 step 5 — Burn-time UX trap closure.  When the
              operator's requested burn exceeds what the propellant can
              physically sustain (thrust × burn > Isp · g₀ · m_prop), the
              preview API + adapter both clip to the realized burn (the
              right-pane badge uses the clipped value, the sim integrator
              uses the clipped value).  Show the realized value inline
              under the input so the operator knows the field they typed
              is no longer the value the wizard simulates.
            -->
            <span
              v-if="realizedBurnWarning(idx)"
              class="mt-1 block text-[10px] text-amber-300"
              :data-testid="`propulsion-stage-${idx}-solid-burn-clip-warning`"
            >
              {{
                t("propComposer.burnClipWarning", {
                  r: fmt(realizedBurnWarning(idx)!.realized_s),
                  req: fmt(realizedBurnWarning(idx)!.requested_s),
                })
              }}
            </span>
          </label>
        </div>

        <!--
          J-PROP.NOZZLE-EXIT — explicit nozzle exit area for thrust
          altitude correction (`F_alt = F_SL + (P_SL - P_amb)·A_exit`).

          Rendered for EVERY solid stage regardless of `propulsion_mode`:
          the exit area is orthogonal to the thrust SOURCE. A thrust
          curve (or scalar trapezoid) supplies F_SL(t); the exit area is
          the separate altitude-correction knob layered on top. Hiding it
          in curve mode (the default for catalog rockets) is exactly what
          left it un-editable. Empty ⇒ inherit the catalog stage's
          on-disk `stages[].solid.nozzle_exit_area_m2`; 0 ⇒ constant
          thrust (no altitude scaling).
        -->
        <div
          v-if="s.kind === 'solid' && s.solid"
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.nozzleExitAreaM2")
            }}</span>
            <input
              :value="s.solid.nozzle_exit_area_m2 ?? ''"
              type="number"
              min="0"
              max="10"
              step="0.0001"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-solid-nozzle-exit-area`"
              @input="
                patchKindBlobNumber(idx, 'solid', 'nozzle_exit_area_m2', $event)
              "
            />
            <span class="mt-1 block text-[10px] text-slate-500">{{
              t("propComposer.nozzleExitAreaHint")
            }}</span>
          </label>
          <label
            class="rounded border border-slate-700 bg-slate-950/35 px-2 py-1.5 text-xs"
            :data-testid="`propulsion-stage-${idx}-solid-nozzle-exit-pressure`"
            :data-source="nozzleExitPressureSource(s, idx)"
            :data-stage-id="propulsionStatusFor(idx)?.stage_id"
          >
            <span class="block text-slate-400">{{
              t("propComposer.nozzleExitPressurePa")
            }}</span>
            <div class="mt-1 flex flex-wrap items-center gap-1.5">
              <input
                :value="nozzleExitPressureValue(s, idx) ?? ''"
                type="number"
                min="1"
                max="20000000"
                step="100"
                class="min-w-0 flex-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-slate-100"
                :data-testid="`propulsion-stage-${idx}-solid-nozzle-exit-pressure-input`"
                @input="
                  patchKindBlobNumber(
                    idx,
                    'solid',
                    'nozzle_exit_pressure_pa',
                    $event,
                  )
                "
              />
              <span class="font-mono text-slate-500">Pa</span>
              <span
                class="rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase"
                :class="
                  nozzleExitPressureSource(s, idx) === 'catalog'
                    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                    : nozzleExitPressureSource(s, idx) === 'custom'
                      ? 'border-sky-500/40 bg-sky-500/10 text-sky-300'
                      : 'border-slate-600 bg-slate-800 text-slate-400'
                "
              >
                {{
                  t(
                    `catalogDataStatus.source.${nozzleExitPressureSource(s, idx)}`,
                  )
                }}
              </span>
            </div>
          </label>
          <label
            class="rounded border border-slate-700 bg-slate-950/35 px-2 py-1.5 text-xs"
            :data-testid="`propulsion-stage-${idx}-solid-nozzle-exit-station`"
            :data-source="nozzleExitStationSource(s, idx)"
            :data-stage-id="propulsionStatusFor(idx)?.stage_id"
          >
            <span class="block text-slate-400">{{
              t("propComposer.nozzleExitStationFromNoseM")
            }}</span>
            <div class="mt-1 flex flex-wrap items-center gap-1.5">
              <input
                :value="nozzleExitStationValue(s, idx) ?? ''"
                type="number"
                min="0"
                max="50"
                step="0.001"
                class="min-w-0 flex-1 rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-slate-100"
                :data-testid="`propulsion-stage-${idx}-solid-nozzle-exit-station-input`"
                @input="
                  patchKindBlobNumber(
                    idx,
                    'solid',
                    'nozzle_exit_station_from_nose_m',
                    $event,
                  )
                "
              />
              <span class="font-mono text-slate-500">m</span>
              <span
                class="rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase"
                :class="
                  nozzleExitStationSource(s, idx) === 'catalog'
                    ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                    : nozzleExitStationSource(s, idx) === 'custom'
                      ? 'border-sky-500/40 bg-sky-500/10 text-sky-300'
                      : 'border-slate-600 bg-slate-800 text-slate-400'
                "
              >
                {{
                  t(
                    `catalogDataStatus.source.${nozzleExitStationSource(s, idx)}`,
                  )
                }}
              </span>
            </div>
          </label>
          <div
            v-if="propulsionStatusFor(idx)"
            class="text-[10px] text-slate-500 sm:col-span-3"
            :data-testid="`propulsion-stage-${idx}-solid-nozzle-stage-identity`"
          >
            {{
              t("propComposer.nozzleCatalogStage", {
                stage: propulsionStatusFor(idx)!.stage_id,
              })
            }}
          </div>
          <div
            v-if="propulsionStatusLoading && propulsionCatalogRocketId"
            class="text-xs text-slate-500 sm:col-span-2"
            :data-testid="`propulsion-stage-${idx}-solid-nozzle-status-loading`"
          >
            {{ t("propComposer.nozzleStatusLoading") }}
          </div>
          <div
            v-else-if="propulsionStatusErrorByStage[idx]"
            class="rounded border border-red-500/35 bg-red-500/10 px-2 py-1.5 text-xs text-red-300 sm:col-span-2"
            :data-testid="`propulsion-stage-${idx}-solid-nozzle-status-error`"
          >
            {{ t("propComposer.nozzleStatusUnavailable") }}
          </div>
        </div>

        <!-- ── J-R7.11.12 Phase F.12 — Dual-thrust SRM authoring ── -->
        <!--
          Closes MOCK_DEBT::dual-thrust-srm-profile. AIM-9 / AIM-120 /
          Sparrow tactical SRMs run a high-thrust boost (~1s) followed
          by a sustain (~5-15s). Pre-Phase-F.12 the operator could only
          express this via catalog CSV. The toggle below activates the
          4 boost/sustain inputs; `_preview_solid` returns the impulse-weighted
          average thrust so the Tsiolkovsky math stays honest.
        -->
        <div
          v-if="activeMode(s) === 'manual' && s.kind === 'solid' && s.solid"
          class="mt-3 rounded border border-slate-700 bg-slate-900/40 p-2"
          :data-testid="`propulsion-stage-${idx}-dual-thrust-block`"
        >
          <label class="flex items-center gap-2 text-xs text-slate-200">
            <input
              type="checkbox"
              :checked="s.solid.dual_thrust ?? false"
              :data-testid="`propulsion-stage-${idx}-dual-thrust-toggle`"
              class="h-3 w-3 accent-sky-500"
              @change="
                onDualThrustToggle(
                  idx,
                  ($event.target as HTMLInputElement).checked,
                )
              "
            />
            <span>{{ t("propComposer.dualThrust") }}</span>
          </label>
          <div
            v-if="s.solid.dual_thrust"
            class="mt-2 grid gap-2 sm:grid-cols-4"
            :data-testid="`propulsion-stage-${idx}-dual-thrust-fields`"
          >
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.boostThrust")
              }}</span>
              <input
                :value="s.solid.boost_thrust_N ?? ''"
                type="number"
                min="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-boost-thrust`"
                @input="
                  patchKindBlobNumber(idx, 'solid', 'boost_thrust_N', $event)
                "
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.boostDur")
              }}</span>
              <input
                :value="s.solid.boost_duration_s ?? ''"
                type="number"
                min="0.1"
                max="10"
                step="0.1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-boost-duration`"
                @input="
                  patchKindBlobNumber(idx, 'solid', 'boost_duration_s', $event)
                "
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.sustainThrust")
              }}</span>
              <input
                :value="s.solid.sustain_thrust_N ?? ''"
                type="number"
                min="1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-sustain-thrust`"
                @input="
                  patchKindBlobNumber(idx, 'solid', 'sustain_thrust_N', $event)
                "
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.sustainDur")
              }}</span>
              <input
                :value="s.solid.sustain_duration_s ?? ''"
                type="number"
                min="0.1"
                max="600"
                step="0.1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-sustain-duration`"
                @input="
                  patchKindBlobNumber(
                    idx,
                    'solid',
                    'sustain_duration_s',
                    $event,
                  )
                "
              />
            </label>
          </div>
          <p
            v-if="s.solid.dual_thrust"
            class="mt-1.5 text-[10px] text-slate-400"
          >
            {{ t("propComposer.dualThrustNotePre")
            }}<code class="font-mono">_preview_solid</code
            >{{ t("propComposer.dualThrustNotePost") }}
          </p>
        </div>

        <div
          v-else-if="s.kind === 'liquid' && s.liquid"
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.thrustVac")
            }}</span>
            <input
              :value="s.liquid.nominal_thrust_vac_N"
              type="number"
              min="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-liquid-thrust`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'liquid',
                  'nominal_thrust_vac_N',
                  $event,
                )
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.ispVacS") }}</span>
            <input
              :value="s.liquid.isp_vac_s"
              type="number"
              min="1"
              max="480"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-liquid-isp-vac`"
              @input="patchKindBlobNumber(idx, 'liquid', 'isp_vac_s', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.throttleBaseline")
            }}</span>
            <input
              :value="s.liquid.throttle"
              type="number"
              min="0.2"
              max="1"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-liquid-throttle`"
              @input="patchKindBlobNumber(idx, 'liquid', 'throttle', $event)"
            />
          </label>
        </div>

        <!--
          J-R3.7.4-THROTTLE — Throttle-policy picker + per-mode editor.
          The picker sits below the scalar inputs so 'Constant' mode
          (the default) is visually a no-op — operators who don't care
          about throttle profiles see the same UX as before.
          @req SR-PROP-THROTTLE-001
        -->
        <div
          v-if="activeMode(s) === 'manual' && s.kind === 'liquid' && s.liquid"
          class="mt-3 rounded border border-slate-700 bg-slate-900/40 p-3"
          :data-testid="`propulsion-stage-${idx}-throttle-policy`"
        >
          <div class="mb-2 flex items-center justify-between">
            <span class="text-xs font-semibold text-slate-300">{{
              t("propComposer.throttlePolicy")
            }}</span>
            <select
              :value="getThrottleMode(s)"
              @change="
                setThrottleMode(
                  idx,
                  ($event.target as HTMLSelectElement).value as ThrottleMode,
                )
              "
              class="rounded border border-slate-600 bg-slate-800 px-2 py-1 text-xs"
              :data-testid="`propulsion-stage-${idx}-throttle-mode`"
            >
              <option
                v-for="opt in THROTTLE_MODE_OPTIONS"
                :key="opt.value"
                :value="opt.value"
                :title="opt.hint"
              >
                {{ opt.label }}
              </option>
            </select>
          </div>

          <!-- Linear ramp editor: start, end, ramp_duration_s -->
          <div
            v-if="s.liquid.throttle_policy?.mode === 'linear-ramp'"
            class="grid gap-2 sm:grid-cols-3"
            :data-testid="`propulsion-stage-${idx}-throttle-ramp`"
          >
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.rampStart")
              }}</span>
              <input
                :value="s.liquid.throttle_policy.start"
                type="number"
                min="0"
                max="1"
                step="0.05"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-throttle-ramp-start`"
                @input="patchRampField(idx, 'start', $event)"
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.rampEnd")
              }}</span>
              <input
                :value="s.liquid.throttle_policy.end"
                type="number"
                min="0"
                max="1"
                step="0.05"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-throttle-ramp-end`"
                @input="patchRampField(idx, 'end', $event)"
              />
            </label>
            <label class="block text-xs">
              <span class="text-slate-400">{{
                t("propComposer.rampDuration")
              }}</span>
              <input
                :value="s.liquid.throttle_policy.ramp_duration_s"
                type="number"
                min="0.1"
                step="0.1"
                class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
                :data-testid="`propulsion-stage-${idx}-throttle-ramp-duration`"
                @input="patchRampField(idx, 'ramp_duration_s', $event)"
              />
            </label>
          </div>

          <!-- Waypoints editor: small table of (t, throttle) rows -->
          <div
            v-else-if="s.liquid.throttle_policy?.mode === 'waypoints'"
            class="min-w-0 max-w-full space-y-1"
            :data-testid="`propulsion-stage-${idx}-throttle-waypoints`"
          >
            <div
              class="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] gap-2 text-xs font-semibold text-slate-400"
            >
              <span>{{ t("propComposer.wpTime") }}</span>
              <span>{{ t("propComposer.wpThrottle") }}</span>
              <span></span>
            </div>
            <div
              v-for="(wp, wpIdx) in s.liquid.throttle_policy.waypoints"
              :key="wpIdx"
              class="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2"
            >
              <input
                :value="wp.t"
                type="number"
                min="0"
                step="0.1"
                :disabled="wpIdx === 0"
                class="w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs disabled:opacity-50"
                :data-testid="`propulsion-stage-${idx}-throttle-wp-${wpIdx}-t`"
                @input="patchWaypoint(idx, wpIdx, 't', $event)"
              />
              <input
                :value="wp.throttle"
                type="number"
                min="0"
                max="1"
                step="0.05"
                class="w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs"
                :data-testid="`propulsion-stage-${idx}-throttle-wp-${wpIdx}-throttle`"
                @input="patchWaypoint(idx, wpIdx, 'throttle', $event)"
              />
              <button
                type="button"
                :disabled="s.liquid.throttle_policy.waypoints.length <= 2"
                class="rounded border border-slate-600 px-2 py-1 text-xs disabled:opacity-30"
                @click="removeWaypoint(idx, wpIdx)"
                :data-testid="`propulsion-stage-${idx}-throttle-wp-${wpIdx}-remove`"
              >
                ×
              </button>
            </div>
            <div class="mt-2 flex items-center justify-between">
              <label class="text-xs">
                <span class="text-slate-400">{{
                  t("propComposer.wpInterp")
                }}</span>
                <select
                  :value="s.liquid.throttle_policy.interp"
                  class="ml-2 rounded border border-slate-600 bg-slate-800 px-2 py-1 text-xs"
                  :data-testid="`propulsion-stage-${idx}-throttle-interp`"
                  @change="patchWaypointInterp(idx, $event)"
                >
                  <option value="zoh">{{ t("propComposer.wpZoh") }}</option>
                  <option value="linear">
                    {{ t("propComposer.wpLinear") }}
                  </option>
                </select>
              </label>
              <button
                type="button"
                :disabled="s.liquid.throttle_policy.waypoints.length >= 16"
                class="rounded border border-slate-600 px-2 py-1 text-xs disabled:opacity-30"
                @click="addWaypoint(idx)"
                :data-testid="`propulsion-stage-${idx}-throttle-wp-add`"
              >
                <Plus class="mr-1 inline h-3 w-3" />{{
                  t("propComposer.wpAdd")
                }}
              </button>
            </div>
          </div>

          <!-- Constant: no extra editor, hint only -->
          <div
            v-else
            class="text-xs text-slate-500"
            :data-testid="`propulsion-stage-${idx}-throttle-constant-hint`"
          >
            {{ t("propComposer.constantHint") }}
          </div>
        </div>

        <div
          v-else-if="
            activeMode(s) === 'manual' && s.kind === 'hybrid' && s.hybrid
          "
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.ispVacS") }}</span>
            <input
              :value="s.hybrid.isp_vac_design_s"
              type="number"
              min="1"
              max="380"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-hybrid-isp`"
              @input="
                patchKindBlobNumber(idx, 'hybrid', 'isp_vac_design_s', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.ofDesign") }}</span>
            <input
              :value="s.hybrid.of_design"
              type="number"
              min="0.1"
              max="10"
              step="0.1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-hybrid-of`"
              @input="patchKindBlobNumber(idx, 'hybrid', 'of_design', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.maxOxFlow")
            }}</span>
            <input
              :value="s.hybrid.max_ox_flow_kg_s"
              type="number"
              min="0.01"
              max="1000"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-hybrid-ox`"
              @input="
                patchKindBlobNumber(idx, 'hybrid', 'max_ox_flow_kg_s', $event)
              "
            />
          </label>
        </div>

        <div
          v-else-if="
            activeMode(s) === 'manual' &&
            (s.kind === 'turbofan' || s.kind === 'turbojet') &&
            (s.turbofan || s.turbojet)
          "
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.maxThrustSL")
            }}</span>
            <input
              :value="
                (s.kind === 'turbofan' ? s.turbofan! : s.turbojet!).max_thrust_n
              "
              type="number"
              min="1"
              max="1000000"
              step="100"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-max-thrust`"
              @input="patchKindBlobNumber(idx, s.kind, 'max_thrust_n', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.fuelMass") }}</span>
            <input
              :value="
                (s.kind === 'turbofan' ? s.turbofan! : s.turbojet!).fuel_mass_kg
              "
              type="number"
              min="0.1"
              max="500000"
              step="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-fuel-mass`"
              @input="patchKindBlobNumber(idx, s.kind, 'fuel_mass_kg', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.idleThrottle")
            }}</span>
            <input
              :value="
                (s.kind === 'turbofan' ? s.turbofan! : s.turbojet!)
                  .idle_throttle
              "
              type="number"
              min="0"
              max="1"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-idle`"
              @input="patchKindBlobNumber(idx, s.kind, 'idle_throttle', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.throttle") }}</span>
            <input
              :value="
                (s.kind === 'turbofan' ? s.turbofan! : s.turbojet!).throttle
              "
              type="number"
              min="0"
              max="1"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-throttle`"
              @input="patchKindBlobNumber(idx, s.kind, 'throttle', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.cruiseMach")
            }}</span>
            <input
              :value="(s.kind === 'turbofan' ? s.turbofan! : s.turbojet!).mach"
              type="number"
              min="0"
              max="10"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-mach`"
              @input="patchKindBlobNumber(idx, s.kind, 'mach', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.cruiseAltitude")
            }}</span>
            <input
              :value="
                (s.kind === 'turbofan' ? s.turbofan! : s.turbojet!).altitude_m
              "
              type="number"
              min="-500"
              max="100000"
              step="500"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-airbreathing-altitude`"
              @input="patchKindBlobNumber(idx, s.kind, 'altitude_m', $event)"
            />
          </label>
          <p class="col-span-full text-[11px] text-amber-300/80">
            {{ t("propComposer.airbreathingNote") }}
          </p>
        </div>

        <div
          v-else-if="
            activeMode(s) === 'manual' && s.kind === 'ramjet' && s.ramjet
          "
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.captureArea")
            }}</span>
            <input
              :value="s.ramjet.capture_area_m2"
              type="number"
              min="0.001"
              max="1"
              step="0.001"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-capture-area`"
              @input="
                patchKindBlobNumber(idx, 'ramjet', 'capture_area_m2', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.fuelMass") }}</span>
            <input
              :value="s.ramjet.fuel_mass_kg"
              type="number"
              min="0.1"
              max="10000"
              step="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-fuel-mass`"
              @input="
                patchKindBlobNumber(idx, 'ramjet', 'fuel_mass_kg', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.designMach")
            }}</span>
            <input
              :value="s.ramjet.design_mach"
              type="number"
              min="1.5"
              max="6"
              step="0.1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-design-mach`"
              @input="patchKindBlobNumber(idx, 'ramjet', 'design_mach', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.throttle") }}</span>
            <input
              :value="s.ramjet.throttle"
              type="number"
              min="0.2"
              max="1"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-throttle`"
              @input="patchKindBlobNumber(idx, 'ramjet', 'throttle', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.inletAngle")
            }}</span>
            <input
              :value="s.ramjet.inlet_half_angle_deg"
              type="number"
              min="1"
              max="30"
              step="0.5"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-inlet-angle`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'ramjet',
                  'inlet_half_angle_deg',
                  $event,
                )
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.fuelHeat") }}</span>
            <input
              :value="s.ramjet.fuel_heat_of_combustion_J_per_kg"
              type="number"
              min="1e6"
              max="200e6"
              step="1e6"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-ramjet-fuel-heat`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'ramjet',
                  'fuel_heat_of_combustion_J_per_kg',
                  $event,
                )
              "
            />
          </label>
        </div>

        <div
          v-else-if="
            activeMode(s) === 'manual' && s.kind === 'scramjet' && s.scramjet
          "
          class="mt-3 grid gap-2 sm:grid-cols-3"
        >
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.captureArea")
            }}</span>
            <input
              :value="s.scramjet.capture_area_m2"
              type="number"
              min="0.001"
              max="1"
              step="0.001"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-capture-area`"
              @input="
                patchKindBlobNumber(idx, 'scramjet', 'capture_area_m2', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.fuelMass") }}</span>
            <input
              :value="s.scramjet.fuel_mass_kg"
              type="number"
              min="0.1"
              max="10000"
              step="1"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-fuel-mass`"
              @input="
                patchKindBlobNumber(idx, 'scramjet', 'fuel_mass_kg', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.designMach")
            }}</span>
            <input
              :value="s.scramjet.design_mach"
              type="number"
              min="4"
              max="20"
              step="0.5"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-design-mach`"
              @input="
                patchKindBlobNumber(idx, 'scramjet', 'design_mach', $event)
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.throttle") }}</span>
            <input
              :value="s.scramjet.throttle"
              type="number"
              min="0.2"
              max="1"
              step="0.05"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-throttle`"
              @input="patchKindBlobNumber(idx, 'scramjet', 'throttle', $event)"
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.inletAngle")
            }}</span>
            <input
              :value="s.scramjet.inlet_half_angle_deg"
              type="number"
              min="1"
              max="30"
              step="0.5"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-inlet-angle`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'scramjet',
                  'inlet_half_angle_deg',
                  $event,
                )
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{ t("propComposer.fuelHeat") }}</span>
            <input
              :value="s.scramjet.fuel_heat_of_combustion_J_per_kg"
              type="number"
              min="1e6"
              max="200e6"
              step="1e6"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-fuel-heat`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'scramjet',
                  'fuel_heat_of_combustion_J_per_kg',
                  $event,
                )
              "
            />
          </label>
          <label class="block text-xs">
            <span class="text-slate-400">{{
              t("propComposer.minLightingMach")
            }}</span>
            <input
              :value="s.scramjet.minimum_lighting_mach"
              type="number"
              min="3"
              max="15"
              step="0.5"
              class="mt-1 w-full rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono"
              :data-testid="`propulsion-stage-${idx}-scramjet-lighting-mach`"
              @input="
                patchKindBlobNumber(
                  idx,
                  'scramjet',
                  'minimum_lighting_mach',
                  $event,
                )
              "
            />
          </label>
        </div>

        <!-- Per-stage live preview -->
        <div
          v-if="result && result.stages[idx]"
          class="mt-3 grid gap-2 rounded border border-slate-700 bg-slate-800/40 p-2 text-xs sm:grid-cols-4"
        >
          <div>
            <div class="text-slate-400">
              {{ t("propComposer.prevAvgThrust") }}
            </div>
            <div
              class="font-mono text-slate-100"
              :data-testid="`propulsion-stage-${idx}-result-thrust`"
            >
              {{ fmt(result.stages[idx].average_thrust_N) }} N
            </div>
          </div>
          <div>
            <div class="text-slate-400">{{ t("propComposer.prevIsp") }}</div>
            <div
              class="font-mono text-slate-100"
              :data-testid="`propulsion-stage-${idx}-result-isp`"
            >
              {{ fmt(result.stages[idx].isp_used_s) }} s
            </div>
          </div>
          <div>
            <div class="text-slate-400">
              {{ t("propComposer.prevBurnTime") }}
            </div>
            <div
              class="font-mono text-slate-100"
              :data-testid="`propulsion-stage-${idx}-result-burn`"
            >
              {{ fmt(result.stages[idx].burn_time_s) }} s
            </div>
          </div>
          <div>
            <div class="text-slate-400">{{ t("propComposer.prevDv") }}</div>
            <div
              class="font-mono text-emerald-200"
              :data-testid="`propulsion-stage-${idx}-result-dv`"
            >
              {{ fmt(result.stages[idx].delta_v_mps) }} m/s
            </div>
          </div>
          <div
            v-if="result.stages[idx].notes.length > 0"
            class="sm:col-span-4 mt-1 rounded border border-amber-700 bg-amber-900/20 px-2 py-1 text-amber-200"
            :data-testid="`propulsion-stage-${idx}-result-notes`"
          >
            <ul class="list-inside list-disc text-[11px]">
              <li v-for="(n, ni) in result.stages[idx].notes" :key="ni">
                {{ n }}
              </li>
            </ul>
          </div>
        </div>
      </article>
    </div>

    <div
      v-if="error"
      class="rounded border border-rose-700 bg-rose-900/20 p-2 text-xs text-rose-200"
      data-testid="propulsion-error"
    >
      {{ t("propComposer.errorPrefix", { e: error }) }}
    </div>
    <div
      v-else-if="result"
      class="grid gap-2 text-xs sm:grid-cols-3"
      data-testid="propulsion-summary"
    >
      <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
        <div class="text-slate-400">{{ t("propComposer.totalBurn") }}</div>
        <div class="font-mono text-slate-100">
          {{ fmt(result.total_burn_time_s) }} s
        </div>
      </div>
      <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
        <div class="text-slate-400">{{ t("propComposer.initialMass") }}</div>
        <div class="font-mono text-slate-100">
          {{ fmt(result.total_initial_mass_kg) }} kg
        </div>
      </div>
      <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
        <div class="text-slate-400">
          {{ t("propComposer.totalPropellant") }}
        </div>
        <div class="font-mono text-slate-100">
          {{ fmt(result.total_propellant_kg) }} kg
        </div>
      </div>
    </div>
    <div
      v-if="loading"
      class="text-xs italic text-slate-400"
      data-testid="propulsion-loading"
    >
      {{ t("propComposer.computing") }}
    </div>
  </fieldset>
</template>
