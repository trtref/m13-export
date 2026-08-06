<script setup lang="ts">
/**
 * Stage 3 — GNC Allocation Card — `J-GNC-LIVE-LAB.2.B.6`.
 *
 * Fourth real card on the GNC Live Lab dock. The allocator decides
 * HOW the autopilot's moment commands reach physical actuators —
 * aero fins, thrust-vector control, reaction control thrusters, or a
 * q-crossover blend of fins ↔ RCS.
 *
 * Backends (`RUNNABLE_ALLOCATION_BACKENDS` SSOT, Rule #84):
 *   * `ballistic-passthrough` — zero deflections, gravity-only flight
 *     (the glide / dart class, no active control). Operator picks
 *     this for purely passive payloads.
 *   * `fins` — aero fin allocator (the default for tail-controlled
 *     missiles + sounding rockets).
 *   * `tvc` — thrust-vector control (boost-phase only, exo-atmospheric).
 *   * `rcs` — reaction control thrusters (cold-gas / mono-prop;
 *     used by bang-bang guidance, MIRV bus, exo-atmospheric phases).
 *   * `blended` — q-crossover scheduler between fins + RCS. Below
 *     `blenderQLowPa` the RCS owns the moment; above `blenderQHighPa`
 *     the fins own it; in between the C++ runner ramps a weighted
 *     average. Operator-tunable on this card.
 *
 * Essentials:
 *   * `blended` → 2 scalars (`blenderQLowPa` + `blenderQHighPa`).
 *     The mixer descriptor string is auto-derived from these
 *     (`q_crossover:q_low=<lo>,q_high=<hi>`) in the persist layer —
 *     operator never types it (J-GNC.ALLOC-BLENDED-EDITOR pattern).
 *   * Every other backend → placeholder note (single-channel
 *     allocators have no scalar peer here; the actuator MODEL itself
 *     lives in the dedicated Stage 3.5/3.6 actuator subsystems).
 *
 * Wire (slice 2.B.6 extension to GncFlowView.buildCurrentRequest):
 *   * `allocation_backend` already forwarded by 2.A.
 *   * `allocation_params.blender_q_{low,high}_pa` added when the
 *     blended backend is picked AND both values are finite-positive
 *     AND `low < high` (Pydantic validator mirror — Rule #14). Out
 *     of order / null → drop the field, fall through to C++
 *     canonical {100, 1000} Pa (Rule #13 visible-default).
 *
 * Out of scope (intentional, slice 2.B.7+):
 *   * Per-actuator model (servo bandwidth, deflection rate limit,
 *     RCS thrust force, TVC gimbal limits) — those live in
 *     dedicated subsystem cards under Stage 3.5/3.6.
 *
 * @req Rule #1 Rule #14 Rule #18 Rule #23 Rule #34 Rule #36 Rule #38 Rule #84 Rule #94
 */
import { computed, ref, onMounted } from "vue";

import GncStepCard from "./GncStepCard.vue";
import GncAllocationGeometry from "./GncAllocationGeometry.vue";
import { useAlgorithmRegistry } from "@/composables/useAlgorithmRegistry";
import { t } from "@/i18n/useI18n";
import {
  freshFinServoModel,
  type AllocationBackend,
  type AllocationSpec,
  type ActuatorSubsystems,
  type FinServoModelSource,
} from "@/types/gnc";
import { effectiveFinServoSource } from "@/composers/finServoModel";
import { useGncStore } from "@/stores/useGncStore";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
// J-GNC-LIVE-LAB.ALLOC-HARDWARE — hardware authoring helpers.
// `freshRcsConfig` mirrors Page35Allocation seed; `fetchLibrary`
// pre-fills the fin-servo model from the canonical actuator catalog
// (same registry Stage 6.4 hardware-twin test consumes). Rule #23
// reuse — drift would 422 the run on actuator_override schema parity.
import { freshRcsConfig } from "@/types/components";
import * as actApi from "@/api/actuators";
import { useVehicleStore } from "@/stores/useVehicleStore";
// J-ACCELCAP-MIXMATRIX — the mixing-matrix panel echoes the fin control
// effectiveness the LAST run actually consumed (from `sim.draft.verdict.aero`),
// so the operator can audit the inverse-mixer read-only (Rule #36 provenance).
import { useSimStore } from "@/stores/useSimStore";

const gnc = useGncStore();
const live = useGncLiveComparison();
const vehicle = useVehicleStore();
const sim = useSimStore();

const props = withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean;
    /** Catalog/reference mode: allow inspection, block data mutation. */
    readOnly?: boolean;
  }>(),
  { active: false, readOnly: false },
);

const isReadOnly = computed<boolean>(() => props.readOnly);
const readOnlyControlTitle = computed<string | undefined>(() =>
  isReadOnly.value ? t("gncAllocationCard.readOnlyControl") : undefined,
);
const pickerOpen = ref<boolean>(false);

/**
 * Chips computed FROM `useAlgorithmRegistry('allocation')` — same
 * Rule #84 SSOT mirror pattern as the Control + Navigation cards.
 * Adding a new allocator in `gnc_factories.py` surfaces it here the
 * moment the meta lands, zero touch.
 */
const { algorithms } = useAlgorithmRegistry("allocation");

interface AllocationChip {
  id: AllocationBackend;
  label: string;
  requiresRcsModel: boolean;
  unavailableReason: string | null;
}

const chips = computed<ReadonlyArray<AllocationChip>>(
  () =>
    algorithms.value.map((a) => ({
      id: a.id as AllocationBackend,
      label: a.display_name,
      requiresRcsModel: a.allocation_requires_rcs_model === true,
      unavailableReason: a.allocation_unavailable_reason ?? null,
    })),
);

const selectedBackend = computed<AllocationBackend | null>(
  () => gnc.draft.allocation?.backend ?? null,
);

const selectedLabel = computed<string | null>(() => {
  const id = selectedBackend.value;
  if (id === null) return null;
  const chip = chips.value.find((c) => c.id === id);
  return chip ? chip.label : String(id);
});

/**
 * Pick an allocator. Seeds sensible defaults for the blended scalars
 * on first selection so the sliders never render NaN (Rule #94
 * starting-point). Other backends start with `null` scalars — the
 * runner takes the C++ canonical path.
 */
function selectBackend(id: AllocationBackend): void {
  if (isReadOnly.value) return;
  const chip = chips.value.find((candidate) => candidate.id === id);
  if (!chip || allocatorSelectionReason(chip) !== null) return;
  const existing = gnc.draft.allocation;
  const next: AllocationSpec = {
    backend: id,
    mixer: existing?.mixer ?? null,
    blenderQLowPa: existing?.blenderQLowPa ?? null,
    blenderQHighPa: existing?.blenderQHighPa ?? null,
    // J-FINALLOC-UI — carry the fin operator tunables across a backend
    // switch so toggling fins <-> blended never silently drops the
    // operator's q-floor / trim / scale (both backends route through
    // the FinAllocator).
    finQDynFloorPa: existing?.finQDynFloorPa ?? null,
    finDeltaTrimDeg: existing?.finDeltaTrimDeg ?? null,
    finDeltaScale: existing?.finDeltaScale ?? null,
    // Preserve standalone TVC authoring data across selection changes even
    // while the backend is unavailable; a future plant implementation can
    // restore it without silently rewriting the draft.
    tvcLArmM: existing?.tvcLArmM ?? null,
    tvcGimbalMaxDeg: existing?.tvcGimbalMaxDeg ?? null,
    tvcThrustFloorN: existing?.tvcThrustFloorN ?? null,
    // J-RCS-UI — carry the RCS tunables across a backend switch
    // (rcs <-> blended both route through RCSAllocator).
    rcsMomentPerThrusterNm: existing?.rcsMomentPerThrusterNm ?? null,
    rcsDeadbandNm: existing?.rcsDeadbandNm ?? null,
  };
  // Seed the blended scalars when the operator picks blended for
  // the first time. C++ canonical defaults per
  // `AllocationParamsRequest`: 100 Pa lower / 1000 Pa upper.
  if (id === "blended") {
    if (next.blenderQLowPa == null) next.blenderQLowPa = 100;
    if (next.blenderQHighPa == null) next.blenderQHighPa = 1000;
  }
  gnc.update({ allocation: next });
  pickerOpen.value = false;
}

function onChange(): void {
  if (isReadOnly.value) return;
  pickerOpen.value = true;
}

// ── Blended essentials ───────────────────────────────────────────────

const blenderQLow = computed<number>(
  () => gnc.draft.allocation?.blenderQLowPa ?? 100,
);
const blenderQHigh = computed<number>(
  () => gnc.draft.allocation?.blenderQHighPa ?? 1000,
);

function updateBlenderQLow(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, blenderQLowPa: value } });
}

function updateBlenderQHigh(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, blenderQHighPa: value } });
}

const blenderInvalid = computed<boolean>(
  () => blenderQLow.value >= blenderQHigh.value,
);

// ── J-FINALLOC-UI — FinAllocator operator tunables (fins | blended) ───
// The founding "rich backend, thin UI" gap: FinAllocatorParams carries 11
// fields but only the blender q-thresholds reached the operator. These
// surface the genuinely tunable fin knobs — dynamic-pressure floor +
// per-fin trim + per-fin effectiveness scale. The aero effectiveness
// (cm/cn/cl_delta) + layout/location are DERIVED domain facts (Rule
// #37/#103) — displayed read-only below, never authored here.

// C++ FinAllocatorParams defaults (allocation.hpp) — the visible starting
// point so the inputs never render NaN (Rule #94). allow-hardcoded-physics:
// UI starting points mirroring the C++ struct defaults, not physics constants.
const FIN_ALLOC_DEFAULTS = {
  qDynFloorPa: 50,
  trim: [0, 0, 0, 0] as const,
  scale: [1, 1, 1, 1] as const,
};

// True when the picked backend routes through the FinAllocator (directly
// as `fins`, or as the fin leg of `blended`).
const usesFinAllocator = computed<boolean>(
  () => selectedBackend.value === "fins" || selectedBackend.value === "blended",
);

const finQDynFloor = computed<number>(
  () => gnc.draft.allocation?.finQDynFloorPa ?? FIN_ALLOC_DEFAULTS.qDynFloorPa,
);
const finDeltaTrim = computed<number[]>(
  () => gnc.draft.allocation?.finDeltaTrimDeg ?? [...FIN_ALLOC_DEFAULTS.trim],
);
const finDeltaScale = computed<number[]>(
  () => gnc.draft.allocation?.finDeltaScale ?? [...FIN_ALLOC_DEFAULTS.scale],
);

function updateFinQDynFloor(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, finQDynFloorPa: value } });
}

function updateFinDeltaTrim(index: number, value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  const base = existing.finDeltaTrimDeg ?? [...FIN_ALLOC_DEFAULTS.trim];
  const next = base.map((v, i) => (i === index ? value : v));
  gnc.update({ allocation: { ...existing, finDeltaTrimDeg: next } });
}

function updateFinDeltaScale(index: number, value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  const base = existing.finDeltaScale ?? [...FIN_ALLOC_DEFAULTS.scale];
  const next = base.map((v, i) => (i === index ? value : v));
  gnc.update({ allocation: { ...existing, finDeltaScale: next } });
}

// ── J-TVC-UI (2026-07-10) ─— TVCAllocator operator tunables ─────────────
// Second half of the founding "rich backend, thin UI" allocator gap:
// TVCAllocatorParams carries 3 fields (L_tvc, gimbal_max_rad, thrust_floor)
// but the card previously showed only a placeholder note. These are
// per-airframe: L_tvc is the CG-to-gimbal moment arm, gimbal_max_deg is the
// mechanical hardware stop, thrust_floor gates when TVC has authority.
// Values shown in DEGREES for UX; factory converts to rad. allow-hardcoded-
// physics: UI starting points mirroring the C++ struct defaults.
const TVC_ALLOC_DEFAULTS = {
  lArmM: 0.5,
  gimbalMaxDeg: 8.0,
  thrustFloorN: 50.0,
};

// Blended is fins + RCS. TVC remains standalone and unavailable until the
// simulator thrust plant consumes its gimbal command.
const usesTvcAllocator = computed<boolean>(
  () => selectedBackend.value === "tvc",
);

const tvcLArm = computed<number>(
  () => gnc.draft.allocation?.tvcLArmM ?? TVC_ALLOC_DEFAULTS.lArmM,
);
const tvcGimbalMax = computed<number>(
  () =>
    gnc.draft.allocation?.tvcGimbalMaxDeg ?? TVC_ALLOC_DEFAULTS.gimbalMaxDeg,
);
const tvcThrustFloor = computed<number>(
  () =>
    gnc.draft.allocation?.tvcThrustFloorN ?? TVC_ALLOC_DEFAULTS.thrustFloorN,
);

function updateTvcLArm(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, tvcLArmM: value } });
}
function updateTvcGimbalMax(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, tvcGimbalMaxDeg: value } });
}
function updateTvcThrustFloor(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, tvcThrustFloorN: value } });
}

// ── J-RCS-UI (2026-07-10) ─— RCSAllocator operator tunables ─────────────
// Third leg of the founding allocator gap. RCSAllocatorParams has 3 fields,
// but ``n_thrusters`` is a HARD-CONSTRAINED domain fact (C++ throws on ≠ 6,
// allocation.cpp:214) — the card displays it read-only via RCS_N_THRUSTERS.
// The 2 genuine tunables are shown as editable inputs. allow-hardcoded-
// physics: UI starting points mirror the C++ struct defaults.
const RCS_ALLOC_DEFAULTS = {
  nThrusters: 6,
  momentPerThrusterNm: 5.0,
  deadbandNm: 0.05,
};

// True when the picked backend routes through the RCSAllocator (directly as
// `rcs`, or as the RCS leg of `blended`).
const usesRcsAllocator = computed<boolean>(
  () => selectedBackend.value === "rcs" || selectedBackend.value === "blended",
);

const rcsMomentPerThruster = computed<number>(
  () =>
    gnc.draft.allocation?.rcsMomentPerThrusterNm ??
    RCS_ALLOC_DEFAULTS.momentPerThrusterNm,
);
const rcsDeadband = computed<number>(
  () => gnc.draft.allocation?.rcsDeadbandNm ?? RCS_ALLOC_DEFAULTS.deadbandNm,
);

function updateRcsMomentPerThruster(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, rcsMomentPerThrusterNm: value } });
}
function updateRcsDeadband(value: number): void {
  if (isReadOnly.value) return;
  const existing = gnc.draft.allocation;
  if (!existing) return;
  gnc.update({ allocation: { ...existing, rcsDeadbandNm: value } });
}

// Rule #103 domain-fact display: allocator's n_thrusters constant AND the
// vehicle-authored rcsConfig thruster count. When they disagree the operator
// sees the mismatch inline (audit's F-warning: the allocator's hard-coded 6
// can silently disagree with an 8-thruster ColdGasRcsModel).
const rcsConfigThrusterCount = computed<number | null>(() => {
  const cfg = gnc.draft.actuators?.rcsConfig;
  return cfg?.thrusters ? cfg.thrusters.length : null;
});
const rcsThrusterMismatch = computed<boolean>(
  () =>
    rcsConfigThrusterCount.value != null &&
    rcsConfigThrusterCount.value !== RCS_ALLOC_DEFAULTS.nThrusters,
);

// ── Mixing-matrix display (Rule #36 / #103 — read-only domain facts) ──
// Layout is the canonical cruciform X (roll-aligned) — the FinAllocator
// default every catalog rocket uses. Location is the real per-vehicle fin
// placement authored on Page 1.2 (tail / canard / both), read from the
// vehicle draft (the same finLocation the run's aero + allocator resolve
// against). Both are DOMAIN FACTS: displayed, never editable here.
const finLocationFact = computed<string>(() => {
  const loc = vehicle.draft?.stages?.[0]?.finLocation ?? null;
  if (loc === "canard") return t("gncAllocationCard.finLocationCanard");
  if (loc === "both") return t("gncAllocationCard.finLocationBoth");
  return t("gncAllocationCard.finLocationTail");
});

// J-ACCELCAP-MIXMATRIX — the fin layout is a DOMAIN FACT authored on Page 1.2
// (`stages[0].finConfig`: 'X' = ±45° roll-diagonal cruciform, '+' = axis-
// aligned cardinal). Pre-fix the card hardcoded 'X' (Rule #37 violation — the
// displayed mixing pattern ignored the authored layout). Read-only echo of the
// same finConfig the run's aero + allocator resolve against.
const finLayoutFact = computed<string>(() => {
  const cfg = vehicle.draft?.stages?.[0]?.finConfig ?? "X";
  return cfg === "+"
    ? t("gncAllocationCard.layoutPlus")
    : t("gncAllocationCard.layoutX");
});

// J-ACCELCAP-MIXMATRIX — fin control effectiveness the LAST run consumed. Read
// from `sim.draft.verdict.aero` (the AeroReport the C++ Simulator echoed). Null
// until a run completes OR when the run used synthetic / 3-D / missing fin
// tables (fins were inert). The panel renders an honest note in that case
// rather than a fabricated number (Rule #36 output provenance).
const finEffectiveness = computed(() => {
  const aero = sim.draft?.verdict?.aero ?? null;
  if (!aero || !aero.fin_control_live) return null;
  return {
    cmDelta: aero.fin_cm_delta_per_rad ?? null,
    cnDelta: aero.fin_cn_delta_per_rad ?? null,
    yawMomentDelta: aero.fin_yaw_moment_delta_per_rad ?? null,
    clDelta: aero.fin_cl_delta_per_rad ?? null,
    sRef: aero.s_ref_m2 ?? null,
    dRef: aero.d_ref_m ?? null,
  };
});

// Formatter — fixed significant figures, honest em-dash for missing legs.
function fmtEff(v: number | null | undefined, digits: number): string {
  return v === null || v === undefined || !Number.isFinite(v)
    ? "—"
    : v.toFixed(digits);
}

// ── Fin-servo advanced (J-GNC-LIVE-LAB.ALLOC-ADV) ────────────────────
// Edits `gnc.draft.actuators.finServoModel` — the simulator actuator
// model (NOT the procurement hardware servo, that's Stage 6 components).
// Forwarded as `RunRequest.actuator_override` (NON-null only). Each
// undefined ⇒ C++ generic default ⇒ bit-exact pre-J-ACT-MODEL.

// allow-hardcoded-physics: UI defaults for fin-servo model — operator can override each value; C++ uses generic defaults when undefined. Not a physics constant, a UX starting point.
const FIN_SERVO_DEFAULTS = freshFinServoModel();

const finServoSource = computed<FinServoModelSource>(() => {
  const model = gnc.draft.actuators?.finServoModel;
  // Pre-migration locked catalog records did not persist provenance. The
  // read-only catalog surface itself is authoritative evidence that these
  // numbers came from the retained catalog; editable legacy drafts remain
  // custom so we never fabricate catalog identity for operator data.
  if (isReadOnly.value && model != null && model.source == null)
    return "catalog";
  return effectiveFinServoSource(model);
});
const finServoCatalogLocked = computed<boolean>(
  () => isReadOnly.value || finServoSource.value === "catalog",
);
const finServoDynamicsLocked = computed<boolean>(
  () => finServoCatalogLocked.value || finServoSource.value === "ideal",
);
const finServoCatalogRef = computed<string | null>(() => {
  const authored = gnc.draft.actuators?.finServoModel?.catalogRef;
  if (authored) return authored;
  return isReadOnly.value && finServoSource.value === "catalog"
    ? "recommended_gnc.actuator_model"
    : null;
});

const finServoTau = computed<number>(
  () =>
    gnc.draft.actuators?.finServoModel?.tauServoS ??
    FIN_SERVO_DEFAULTS.tauServoS,
);
const finServoDeltaMax = computed<number>(
  () =>
    gnc.draft.actuators?.finServoModel?.deltaMaxDeg ??
    FIN_SERVO_DEFAULTS.deltaMaxDeg,
);
const finServoDeltaMin = computed<number>(
  () =>
    gnc.draft.actuators?.finServoModel?.deltaMinDeg ??
    FIN_SERVO_DEFAULTS.deltaMinDeg,
);
const finServoRateMax = computed<number>(
  () =>
    gnc.draft.actuators?.finServoModel?.rateMaxDps ??
    FIN_SERVO_DEFAULTS.rateMaxDps,
);
const actuatorSourceNotice = computed<string>(() => {
  const model = gnc.draft.actuators?.finServoModel;
  if (model == null) return t("gncAllocationCard.actuatorSourceDefault");
  if (finServoSource.value === "catalog") {
    return t("gncAllocationCard.actuatorSourceCatalog", {
      ref: finServoCatalogRef.value ?? "catalog",
    });
  }
  if (finServoSource.value === "ideal") {
    return t("gncAllocationCard.actuatorSourceIdeal");
  }
  return t("gncAllocationCard.actuatorSourceCustom");
});

function simulate_fin_servo_source(
  source: Exclude<FinServoModelSource, "catalog">,
): void {
  if (isReadOnly.value) return;
  const existing = ensureActuators();
  const current = existing.finServoModel ?? freshFinServoModel();
  gnc.update({
    actuators: {
      ...existing,
      finServoModel: {
        ...current,
        source,
        catalogRef: null,
      },
    },
  });
}

function updateFinServo(
  key: "tauServoS" | "deltaMaxDeg" | "deltaMinDeg" | "rateMaxDps",
  value: number,
): void {
  if (isReadOnly.value || finServoSource.value === "catalog") return;
  if (
    finServoSource.value === "ideal" &&
    (key === "tauServoS" || key === "rateMaxDps")
  )
    return;
  // Seed the surrounding actuators tree on first interaction so the
  // wire payload carries every required peer (hasTVC, hasRCS, etc).
  const existing = gnc.draft.actuators ?? {
    hasTVC: false,
    hasRCS: false,
    rcsConfig: null,
    finServoModel: { ...FIN_SERVO_DEFAULTS },
  };
  const nextModel = {
    ...(existing.finServoModel ?? FIN_SERVO_DEFAULTS),
    source: finServoSource.value,
    catalogRef: null,
    [key]: value,
  };
  gnc.update({ actuators: { ...existing, finServoModel: nextModel } });
}

// ── J-GNC-LIVE-LAB.ALLOC-ADV-MORE — TVC + RCS hardware status ────────
// Read-only flags from the actuator subsystems tree (authored on
// Stage 1.4 Vehicle Hardware page). The Live Lab surface here just
// CONFIRMS the picked allocator chip has the matching hardware —
// shipping a `tvc` allocator with `hasTVC=false` is a Rule #13
// honest mismatch (runner will 422 on dispatch or silently fall
// back to fins). The warning makes that visible BEFORE the run.

const hasTVCFlag = computed<boolean>(
  () => gnc.draft.actuators?.hasTVC ?? false,
);
const hasRCSFlag = computed<boolean>(
  () => gnc.draft.actuators?.hasRCS ?? false,
);
const rcsThrusterCount = computed<number>(
  () => gnc.draft.actuators?.rcsConfig?.thrusters.length ?? 0,
);

/**
 * Allocator ↔ hardware presence cross-check. `tvc` allocator needs
 * `hasTVC`; `rcs` allocator needs `hasRCS`; `blended` needs both
 * (the blended allocator blends fin + RCS for low-q regimes — see
 * `gnc_factories.build_allocator_backend` `blended` branch). `fins`
 * + `passthrough` need neither.
 */
function allocatorSelectionReason(chip: AllocationChip): string | null {
  if (chip.id === "tvc") {
    return t("gncAllocationCard.tvcUnavailable");
  }
  if (chip.unavailableReason) return chip.unavailableReason;
  // Fail closed when the legacy registry fallback lacks the new metadata.
  if (chip.requiresRcsModel || chip.id === "rcs" || chip.id === "blended") {
    if (!hasRCSFlag.value) return t("gncAllocationCard.rcsEnableFirst");
    if (rcsThrusterCount.value !== 6) {
      return t("gncAllocationCard.rcsCountRequired", {
        allocator: chip.id,
        count: rcsThrusterCount.value,
      });
    }
  }
  if (chip.id === "ballistic-passthrough") {
    const control = gnc.draft.control?.backend;
    const activeGuidance = Boolean(
      gnc.draft.guidance?.program?.some(
        (segment) => !["passthrough", "lambert"].includes(segment.lawId),
      ),
    );
    if ((control && control !== "passthrough") || activeGuidance) {
      return t("gncAllocationCard.ballisticDiscards");
    }
  }
  return null;
}

const selectedAllocatorReason = computed<string | null>(() => {
  const chip = chips.value.find((candidate) => candidate.id === selectedBackend.value);
  return chip ? allocatorSelectionReason(chip) : null;
});

const allocatorHardwareMismatch = computed<boolean>(
  () => selectedAllocatorReason.value !== null,
);

const allocatorHardwareMismatchDetail = computed<string>(
  () => selectedAllocatorReason.value ?? "",
);

const hardwareSummaryLabel = computed<string>(() => {
  if (hasTVCFlag.value && hasRCSFlag.value)
    return t("gncAllocationCard.overviewHardwareBoth");
  if (hasTVCFlag.value) return t("gncAllocationCard.overviewHardwareTvc");
  if (hasRCSFlag.value) {
    return t("gncAllocationCard.overviewHardwareRcs", {
      count: rcsThrusterCount.value,
    });
  }
  return t("gncAllocationCard.overviewHardwareNone");
});

const servoSummaryLabel = computed<string>(() =>
  t("gncAllocationCard.overviewServoValue", {
    tau: finServoTau.value.toFixed(3),
    max: finServoDeltaMax.value.toFixed(0),
    rate: finServoRateMax.value.toFixed(0),
  }),
);

const allocationOverviewItems = computed<
  ReadonlyArray<{ label: string; value: string }>
>(() => [
  {
    label: t("gncAllocationCard.overviewHardware"),
    value: hardwareSummaryLabel.value,
  },
  {
    label: t("gncAllocationCard.overviewServo"),
    value: servoSummaryLabel.value,
  },
]);

const allocationRouteLabel = computed<string>(() => {
  const backend = selectedBackend.value;
  if (backend === "fins") return t("gncAllocationCard.routeFins");
  if (backend === "tvc") return t("gncAllocationCard.routeTvc");
  if (backend === "rcs") return t("gncAllocationCard.routeRcs");
  if (backend === "blended") return t("gncAllocationCard.routeBlended");
  if (backend === "ballistic-passthrough")
    return t("gncAllocationCard.routeBallistic");
  return t("gncAllocationCard.routeUnset");
});

// ── J-GNC-LIVE-LAB.ALLOC-HARDWARE — TVC/RCS toggles + RCS config ─────
//
// The legacy Page 3.5 owns the hasTVC / hasRCS toggles + the rcsConfig
// authoring (thruster list + tank gas state). The Live Lab card was
// READ-ONLY on those flags (just confirmed mismatch with the picked
// allocator). This block moves the authoring INTO the card so the
// operator can build a TVC- or RCS-capable vehicle in one place
// without bouncing to the legacy wizard (Rule #94 single surface).

const DEFAULT_ACTUATORS: ActuatorSubsystems = {
  hasTVC: false,
  hasRCS: false,
  rcsConfig: null,
  finServoModel: { ...FIN_SERVO_DEFAULTS },
};

function ensureActuators(): ActuatorSubsystems {
  // Seed-on-first-touch (Rule #94) — every wire-required peer
  // (`hasTVC`, `hasRCS`, `finServoModel`) is non-null when the
  // payload reaches the runner.
  if (gnc.draft.actuators === null || gnc.draft.actuators === undefined) {
    gnc.update({ actuators: { ...DEFAULT_ACTUATORS } });
  }
  return gnc.draft.actuators as ActuatorSubsystems;
}

function patchActuators(p: Partial<ActuatorSubsystems>): void {
  if (isReadOnly.value) return;
  const existing = ensureActuators();
  gnc.update({ actuators: { ...existing, ...p } });
}

function toggleTVC(enabled: boolean): void {
  if (isReadOnly.value) return;
  // Existing drafts may turn the unrealized claim off. New drafts cannot turn
  // it on until a TVC thrust-plant consumer exists.
  if (enabled) return;
  patchActuators({ hasTVC: false });
}

function toggleRCS(enabled: boolean): void {
  if (isReadOnly.value) return;
  if (enabled) {
    // Seed the canonical 6-thruster array on first enable so the
    // wire payload is never `hasRCS: true + rcsConfig: null` (the
    // C++ rcs allocator factory would silently fall back to a
    // generic preset — Rule #13 visible-default).
    const rcs = ensureActuators().rcsConfig ?? freshRcsConfig();
    patchActuators({ hasRCS: true, rcsConfig: rcs });
  } else {
    // Disabling preserves the rcsConfig in case the operator toggles
    // back ON (no re-authoring needed). The wire layer drops
    // rcsConfig when hasRCS is false (same shape Page35Allocation
    // emits — Rule #14 parity).
    patchActuators({ hasRCS: false });
  }
}

// ── rcsConfig editor (thrusters + tank) ──────────────────────────────

const rcsConfigOpen = ref<boolean>(false);
const rcsConfig = computed(() => gnc.draft.actuators?.rcsConfig ?? null);

function updateRcsTankField(
  key:
    | "tank_volume_m3"
    | "regulator_pressure_Pa"
    | "shutoff_pressure_Pa"
    | "tank_temperature_K"
    | "gamma_adiabatic"
    | "initial_propellant_mass_kg",
  value: number,
): void {
  if (isReadOnly.value) return;
  if (!rcsConfig.value) return;
  patchActuators({
    rcsConfig: { ...rcsConfig.value, [key]: value },
  });
}

function updateRcsThrusterField(
  index: number,
  key: "nominal_thrust_N" | "specific_impulse_s" | "min_pulse_width_s",
  value: number,
): void {
  if (isReadOnly.value) return;
  if (!rcsConfig.value) return;
  const thrusters = rcsConfig.value.thrusters.map((tr, i) =>
    i === index ? { ...tr, [key]: value } : tr,
  );
  patchActuators({
    rcsConfig: { ...rcsConfig.value, thrusters },
  });
}

function resetRcsConfig(): void {
  if (isReadOnly.value) return;
  // Seed back to the canonical 6-thruster default — operator may
  // have edited it; reset gets them a clean baseline without
  // re-toggling hasRCS twice.
  patchActuators({ rcsConfig: freshRcsConfig() });
}

// ── J-ACT-MODEL — actuator library prefill ───────────────────────────
//
// Same `fetchLibrary` Page35Allocation uses. The dropdown pre-fills
// the 4 fin-servo scalars from a canonical part (HS-422, Volz DA,
// EPOS4, etc.) — bit-exact mirror of `applyLibraryServo` on Page 3.5,
// Rule #23 single source.

const servoLibrary = ref<actApi.ActuatorSpec[]>([]);
const libraryLoaded = ref<boolean>(false);

onMounted(async () => {
  try {
    const res = await actApi.fetchLibrary();
    servoLibrary.value = res.actuators;
  } catch {
    // Library endpoint offline → dropdown stays hidden; manual entry
    // through the 4 number fields still works (Rule #94 graceful
    // degradation, no toast — the dropdown disappearing is the
    // honest signal).
    servoLibrary.value = [];
  } finally {
    libraryLoaded.value = true;
  }
});

function applyLibraryServo(id: string): void {
  if (isReadOnly.value) return;
  if (!id) return;
  const spec = servoLibrary.value.find((s) => s.id === id);
  if (!spec) return;
  // Each library hit overrides ALL 4 fin-servo scalars in a single
  // `gnc.update` so the per-field watch only fires once (Rule #20
  // deterministic write ordering).
  const existing = ensureActuators();
  const nextModel = {
    source: "catalog" as const,
    catalogRef: `actuator_library:${spec.id}`,
    tauServoS: spec.tau_servo_s,
    deltaMaxDeg: spec.delta_max_deg,
    deltaMinDeg: spec.delta_min_deg,
    rateMaxDps: spec.rate_max_dps,
  };
  gnc.update({ actuators: { ...existing, finServoModel: nextModel } });
}
</script>

<template>
  <GncStepCard
    :title="t('gncAllocationCard.title')"
    :selected-label="selectedLabel"
    :active="props.active"
    :picker-open="pickerOpen"
    :change-disabled="isReadOnly"
    :change-disabled-title="t('gncAllocationCard.readOnlySelection')"
    @change="onChange"
  >
    <!-- ── Picker (Rule #84 SSOT — chips from registry) ─────────── -->
    <template #picker>
      <div class="space-y-2">
        <p class="text-3xs text-text-tertiary">
          {{ t("gncAllocationCard.pickerHelp") }}
        </p>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="chip in chips"
            :key="chip.id"
            type="button"
            class="rounded-md border border-line bg-graphite-panel px-3 py-1.5 text-xs text-text-secondary transition-colors disabled:cursor-not-allowed disabled:opacity-100"
            :class="[
              isReadOnly
                ? 'disabled:border-warning-foreground/30 disabled:bg-warning-foreground/[0.04] disabled:text-text-secondary'
                : 'hover:border-accent hover:text-accent',
              { 'border-accent text-accent': selectedBackend === chip.id },
            ]"
            :data-chip="chip.id"
            :disabled="isReadOnly || allocatorSelectionReason(chip) !== null"
            :title="
              isReadOnly
                ? t('gncAllocationCard.readOnlySelection')
                : allocatorSelectionReason(chip) ?? undefined
            "
            @click="selectBackend(chip.id)"
          >
            {{ chip.label }}
          </button>
        </div>
        <p
          v-if="chips.length === 0"
          class="allocation-empty-state"
          data-state="allocation-registry-empty"
        >
          {{ t("gncAllocationCard.registryUnavailable") }}
        </p>
      </div>
    </template>

    <!-- ── Essentials per backend ────────────────────────────────── -->
    <template #essentials>
      <div class="allocation-console">
        <p
          v-if="isReadOnly"
          class="allocation-source-line"
          data-rule88-source="allocation-selection"
        >
          <span>{{ t("gncAllocationCard.advancedSource") }}</span>
          <strong>{{ t("gncAllocationCard.selectionSourceCatalog") }}</strong>
        </p>

        <GncAllocationGeometry
          data-state="allocation-overview"
          :dataset="live.currentTrajectory"
          :backend="selectedBackend"
          :selected-label="selectedLabel"
          :route-label="allocationRouteLabel"
          :overview-items="allocationOverviewItems"
          :fin-max-deg="finServoDeltaMax"
          :fin-q-floor-pa="finQDynFloor"
          :tvc-max-deg="tvcGimbalMax"
          :rcs-moment-per-thruster-nm="rcsMomentPerThruster"
          :q-low-pa="blenderQLow"
          :q-high-pa="blenderQHigh"
          :fin-layout="finLayoutFact"
          :fin-location="finLocationFact"
        />

        <!-- Blended — 2 scalars (q crossover schedule) -->
        <div
          v-if="selectedBackend === 'blended'"
          class="allocation-section allocation-section-compact"
          data-essentials="blended"
        >
          <div class="allocation-q-grid">
            <label class="allocation-field-row">
              <span>{{ t("gncAllocationCard.qLow") }}</span>
              <input
                type="number"
                step="10"
                min="0"
                :value="blenderQLow"
                data-field="blender-q-low"
                :aria-invalid="blenderInvalid ? true : undefined"
                :aria-errormessage="
                  blenderInvalid ? 'blender-invalid-msg' : undefined
                "
                class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                :class="
                  isReadOnly
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateBlenderQLow(
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label class="allocation-field-row">
              <span>{{ t("gncAllocationCard.qHigh") }}</span>
              <input
                type="number"
                step="50"
                min="0"
                :value="blenderQHigh"
                data-field="blender-q-high"
                :aria-invalid="blenderInvalid ? true : undefined"
                :aria-errormessage="
                  blenderInvalid ? 'blender-invalid-msg' : undefined
                "
                class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                :class="
                  isReadOnly
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateBlenderQHigh(
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
          <p
            v-if="blenderInvalid"
            class="allocation-warning"
            data-state="blender-invalid"
            id="blender-invalid-msg"
          >
            {{ t("gncAllocationCard.qInvalid") }}
          </p>
          <p v-else class="allocation-copy">
            {{ t("gncAllocationCard.qNote") }}
          </p>
        </div>

        <!-- J-FINALLOC-UI — FinAllocator tunables + read-only mixing matrix
             (shown for `fins` directly + the fin leg of `blended`). -->
        <div
          v-if="usesFinAllocator"
          class="allocation-section allocation-section-compact"
          data-essentials="fin-tunables"
        >
          <!-- Read-only mixing matrix (Rule #36 provenance / Rule #103 domain facts) -->
          <div class="allocation-mixing-matrix" data-state="mixing-matrix">
            <span class="allocation-eyebrow">{{
              t("gncAllocationCard.mixingMatrixTitle")
            }}</span>
            <dl class="allocation-overview">
              <div>
                <dt>{{ t("gncAllocationCard.mixLayout") }}</dt>
                <dd data-fact="layout">{{ finLayoutFact }}</dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixLocation") }}</dt>
                <dd data-fact="location">{{ finLocationFact }}</dd>
              </div>
            </dl>
            <!-- J-ACCELCAP-MIXMATRIX — run-consumed control effectiveness. When a
                 run has resolved a live fin table, show the actual per-radian
                 slopes + reference dims the inverse-mixer was matched to
                 (Rule #36). Otherwise an honest "no live fin table" note. -->
            <dl
              v-if="finEffectiveness"
              class="allocation-overview allocation-effectiveness"
              data-state="mixing-effectiveness"
            >
              <div>
                <dt>{{ t("gncAllocationCard.mixCmDelta") }}</dt>
                <dd data-fact="cm-delta">
                  {{ fmtEff(finEffectiveness.cmDelta, 3) }}
                </dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixCnDelta") }}</dt>
                <dd data-fact="cn-delta">
                  {{ fmtEff(finEffectiveness.cnDelta, 3) }}
                </dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixYawMomentDelta") }}</dt>
                <dd data-fact="yaw-moment-delta">
                  {{ fmtEff(finEffectiveness.yawMomentDelta, 3) }}
                </dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixClDelta") }}</dt>
                <dd data-fact="cl-delta">
                  {{ fmtEff(finEffectiveness.clDelta, 3) }}
                </dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixSRef") }}</dt>
                <dd data-fact="s-ref">
                  {{ fmtEff(finEffectiveness.sRef, 5) }}
                </dd>
              </div>
              <div>
                <dt>{{ t("gncAllocationCard.mixDRef") }}</dt>
                <dd data-fact="d-ref">
                  {{ fmtEff(finEffectiveness.dRef, 3) }}
                </dd>
              </div>
            </dl>
            <p
              v-else
              class="allocation-copy"
              data-state="mixing-effectiveness-empty"
            >
              {{ t("gncAllocationCard.mixEffectivenessEmpty") }}
            </p>
            <p class="allocation-copy">
              {{ t("gncAllocationCard.mixingMatrixNote") }}
            </p>
          </div>
          <!-- q-dynamic floor knob (operator tunable) -->
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.finQFloor") }}</span>
            <input
              type="number"
              step="10"
              min="0"
              :value="finQDynFloor"
              data-field="fin-q-dyn-floor"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateFinQDynFloor(
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.finQFloorNote") }}
          </p>
        </div>

        <!-- Standalone TVC tunables remain inspectable for legacy drafts. New
             TVC selections are blocked until the thrust plant consumes the
             allocator's gimbal command. -->
        <div
          v-if="usesTvcAllocator"
          class="allocation-section allocation-section-compact"
          data-essentials="tvc"
        >
          <p class="allocation-route-note">
            {{ t("gncAllocationCard.tvcNote") }}
          </p>
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.tvcLArm") }}</span>
            <input
              type="number"
              step="0.05"
              min="0"
              :value="tvcLArm"
              data-field="tvc-l-arm"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateTvcLArm(Number((ev.target as HTMLInputElement).value))
              "
            />
          </label>
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.tvcGimbalMax") }}</span>
            <input
              type="number"
              step="0.5"
              min="0"
              :value="tvcGimbalMax"
              data-field="tvc-gimbal-max"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateTvcGimbalMax(
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.tvcThrustFloor") }}</span>
            <input
              type="number"
              step="5"
              min="0"
              :value="tvcThrustFloor"
              data-field="tvc-thrust-floor"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateTvcThrustFloor(
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.tvcTuningNote") }}
          </p>
        </div>

        <!-- J-RCS-UI — RCSAllocator operator tunables (shown for `rcs`
             directly + the RCS leg of `blended`). n_thrusters is a
             structural domain fact (C++ hardcodes 6) shown read-only
             with an inline mismatch warning if the vehicle rcsConfig
             carries a different thruster count. -->
        <div
          v-if="usesRcsAllocator"
          class="allocation-section allocation-section-compact"
          data-essentials="rcs"
        >
          <p class="allocation-route-note">
            {{ t("gncAllocationCard.rcsNote") }}
          </p>
          <div class="allocation-overview" data-state="rcs-domain-facts">
            <div>
              <dt>{{ t("gncAllocationCard.rcsNThrusters") }}</dt>
              <dd data-fact="rcs-n-thrusters">6 (fixed)</dd>
            </div>
          </div>
          <p
            v-if="rcsThrusterMismatch"
            class="allocation-warning"
            data-state="rcs-thruster-mismatch"
          >
            {{
              t("gncAllocationCard.rcsMismatch", {
                count: rcsConfigThrusterCount ?? 0,
              })
            }}
          </p>
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.rcsMomentPerThruster") }}</span>
            <input
              type="number"
              step="0.5"
              min="0"
              :value="rcsMomentPerThruster"
              data-field="rcs-moment-per-thruster"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateRcsMomentPerThruster(
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <label class="allocation-field-row">
            <span>{{ t("gncAllocationCard.rcsDeadband") }}</span>
            <input
              type="number"
              step="0.01"
              min="0"
              :value="rcsDeadband"
              data-field="rcs-deadband"
              class="allocation-input w-24 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
              :class="
                isReadOnly
                  ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                  : ''
              "
              :readonly="isReadOnly"
              :title="readOnlyControlTitle"
              @input="
                (ev) =>
                  updateRcsDeadband(
                    Number((ev.target as HTMLInputElement).value),
                  )
              "
            />
          </label>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.rcsTuningNote") }}
          </p>
        </div>

        <!-- Remaining allocators — placeholder note -->
        <p
          v-else-if="selectedBackend === 'ballistic-passthrough'"
          class="allocation-route-note"
          data-essentials="ballistic-passthrough"
        >
          {{ t("gncAllocationCard.ballisticNote") }}
        </p>
      </div>
    </template>

    <!-- ── Advanced — fin-servo actuator model (J-GNC-LIVE-LAB.ALLOC-ADV)
         + TVC + RCS status (J-GNC-LIVE-LAB.ALLOC-ADV-MORE) -->
    <template #advanced>
      <div class="allocation-console allocation-advanced-console">
        <p
          class="allocation-source-line"
          data-rule88-source="allocation-actuators"
        >
          <span>{{ t("gncAllocationCard.advancedSource") }}</span>
          <strong>{{ actuatorSourceNotice }}</strong>
        </p>

        <!-- J-FINALLOC-UI — per-fin trim + effectiveness scale (fins | blended).
             Models a rigged / degraded fin set for what-if studies; each
             field defaults to the C++ FinAllocatorParams value (Rule #20). -->
        <section
          v-if="usesFinAllocator"
          class="allocation-section allocation-section-compact text-3xs"
          data-advanced="fin-trim-scale"
        >
          <header class="allocation-section-header">
            <span>{{ t("gncAllocationCard.finTrimScaleTitle") }}</span>
          </header>
          <div class="allocation-fin-grid">
            <label
              v-for="i in 4"
              :key="`fin-trim-${i}`"
              class="allocation-field-row"
            >
              <span>{{ t("gncAllocationCard.finTrim", { n: i }) }}</span>
              <input
                type="number"
                step="0.5"
                :value="finDeltaTrim[i - 1]"
                :data-field="`fin-trim-${i - 1}`"
                class="allocation-input w-20 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                :class="
                  isReadOnly
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateFinDeltaTrim(
                      i - 1,
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
            <label
              v-for="i in 4"
              :key="`fin-scale-${i}`"
              class="allocation-field-row"
            >
              <span>{{ t("gncAllocationCard.finScale", { n: i }) }}</span>
              <input
                type="number"
                step="0.05"
                min="0"
                :value="finDeltaScale[i - 1]"
                :data-field="`fin-scale-${i - 1}`"
                class="allocation-input w-20 rounded-md border border-line bg-graphite-panel px-2 py-1 text-right font-mono text-xs text-text-primary"
                :class="
                  isReadOnly
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                @input="
                  (ev) =>
                    updateFinDeltaScale(
                      i - 1,
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
              />
            </label>
          </div>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.finTrimScaleNote") }}
          </p>
        </section>

        <!--
          J-GNC-LIVE-LAB.ALLOC-ADV-MORE — TVC + RCS hardware status.
          The hardware itself (TVC gimbal envelope, RCS thruster
          geometry + gas tank) is authored on Page 1.4 (Vehicle
          actuator subsystems) — this card READS the hasTVC / hasRCS
          flags from `gnc.draft.actuators` so the operator sees
          whether the allocator chip they picked has the matching
          hardware backing. A picked `tvc` allocator chip + hasTVC=false
          is a Rule #13 honest signal: the runner will fall back to
          fins / 422 on dispatch.
        -->
        <section
          class="allocation-section allocation-section-status text-3xs"
          data-advanced="actuator-status"
        >
          <header class="allocation-section-header">
            <span>{{ t("gncAllocationCard.advancedHardwareTitle") }}</span>
            <div class="allocation-status-strip">
              <span
                class="allocation-status-chip"
                :class="
                  hasTVCFlag
                  ? 'allocation-status-chip-live'
                    : 'allocation-status-chip-muted'
                "
                data-status="tvc"
              >
                TVC:
                {{
                  hasTVCFlag
                    ? t("gncAllocationCard.enabled")
                    : t("gncAllocationCard.disabled")
                }}
              </span>
              <span
                class="allocation-status-chip"
                :class="
                  hasRCSFlag
                  ? 'allocation-status-chip-live'
                    : 'allocation-status-chip-muted'
                "
                data-status="rcs"
              >
                RCS:
                {{
                  hasRCSFlag
                    ? `${rcsThrusterCount} thrusters`
                    : t("gncAllocationCard.disabled")
                }}
              </span>
            </div>
          </header>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.actuatorStatusHelp") }}
          </p>
          <p
            v-if="allocatorHardwareMismatch"
            class="allocation-warning"
            data-state="actuator-mismatch"
          >
            {{ allocatorHardwareMismatchDetail }}
          </p>
          <p class="allocation-secondary-copy">
            {{ t("gncAllocationCard.actuatorStatusNote") }}
          </p>
        </section>

        <!-- fin-servo model: 4 scalars (Rule #94 — in-card, no Page 3.5 redirect) -->
        <section
          class="allocation-section allocation-section-servo"
          data-advanced="fin-servo"
        >
          <header class="allocation-section-header">
            <span>{{ t("gncAllocationCard.advancedServoTitle") }}</span>
            <strong>{{ servoSummaryLabel }}</strong>
          </header>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.finServoHelp") }}
          </p>
          <div
            class="allocation-servo-source-grid"
            role="group"
            :aria-label="t('gncAllocationCard.servoSourceTitle')"
            data-field="fin-servo-source"
          >
            <div
              class="allocation-servo-source-button allocation-servo-source-button-static"
              :class="{
                'allocation-servo-source-button-active':
                  finServoSource === 'catalog',
              }"
              data-source="catalog"
              :aria-current="finServoSource === 'catalog' ? 'true' : undefined"
              :title="
                finServoSource === 'catalog'
                ? actuatorSourceNotice
                  : t('gncAllocationCard.servoSourceCatalogViaPicker')
              "
            >
              <strong>{{ t("gncAllocationCard.servoSourceCatalog") }}</strong>
              <span>{{ t("gncAllocationCard.servoSourceCatalogHelp") }}</span>
            </div>
            <button
              type="button"
              class="allocation-servo-source-button"
              :class="{
                'allocation-servo-source-button-active':
                  finServoSource === 'custom',
              }"
              data-source="custom"
              :aria-pressed="finServoSource === 'custom'"
              :disabled="isReadOnly"
              @click="simulate_fin_servo_source('custom')"
            >
              <strong>{{ t("gncAllocationCard.servoSourceCustom") }}</strong>
              <span>{{ t("gncAllocationCard.servoSourceCustomHelp") }}</span>
            </button>
            <button
              type="button"
              class="allocation-servo-source-button"
              :class="{
                'allocation-servo-source-button-active':
                  finServoSource === 'ideal',
              }"
              data-source="ideal"
              :aria-pressed="finServoSource === 'ideal'"
              :disabled="isReadOnly"
              @click="simulate_fin_servo_source('ideal')"
            >
              <strong>{{ t("gncAllocationCard.servoSourceIdeal") }}</strong>
              <span>{{ t("gncAllocationCard.servoSourceIdealHelp") }}</span>
            </button>
          </div>
          <p
            v-if="finServoSource === 'catalog'"
            class="allocation-servo-mode-note"
            data-state="fin-servo-catalog-locked"
          >
            {{ t("gncAllocationCard.servoCatalogLocked") }}
          </p>
          <p
            v-else-if="finServoSource === 'ideal'"
            class="allocation-servo-mode-note allocation-servo-mode-note-ideal"
            data-state="fin-servo-ideal"
          >
            {{ t("gncAllocationCard.servoIdealNotice") }}
          </p>
          <div class="allocation-servo-grid text-3xs">
            <label class="allocation-field-row">
              <span>τ_servo (s)</span>
            <input
                type="number"
                step="0.005"
                min="0.001"
                max="1"
              :value="finServoTau"
              data-field="fin-servo-tau-s"
              class="allocation-input w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                :class="
                  finServoDynamicsLocked
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
              :readonly="finServoDynamicsLocked"
                :title="
                  finServoSource === 'ideal'
                ? t('gncAllocationCard.servoIdealDynamicsBypassed')
                    : finServoCatalogLocked
                      ? actuatorSourceNotice
                      : undefined
                "
                @input="
                  (ev) =>
                    updateFinServo(
                      'tauServoS',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
            />
          </label>
            <label class="allocation-field-row">
              <span>δ_max (deg)</span>
            <input
                type="number"
                step="1"
                min="0"
                max="90"
              :value="finServoDeltaMax"
              data-field="fin-servo-delta-max-deg"
              class="allocation-input w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                :class="
                  finServoCatalogLocked
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
              :readonly="finServoCatalogLocked"
                :title="
                  finServoCatalogLocked ? actuatorSourceNotice : undefined
                "
                @input="
                  (ev) =>
                    updateFinServo(
                      'deltaMaxDeg',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
            />
          </label>
            <label class="allocation-field-row">
              <span>δ_min (deg)</span>
            <input
                type="number"
                step="1"
                min="-90"
                max="0"
              :value="finServoDeltaMin"
              data-field="fin-servo-delta-min-deg"
              class="allocation-input w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                :class="
                  finServoCatalogLocked
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
              :readonly="finServoCatalogLocked"
                :title="
                  finServoCatalogLocked ? actuatorSourceNotice : undefined
                "
                @input="
                  (ev) =>
                    updateFinServo(
                      'deltaMinDeg',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
            />
          </label>
            <label class="allocation-field-row">
              <span>rate_max (°/s)</span>
            <input
                type="number"
                step="10"
                min="0"
              :value="finServoRateMax"
              data-field="fin-servo-rate-max-dps"
              class="allocation-input w-16 rounded border border-line bg-graphite-panel px-1.5 py-0.5 text-right font-mono text-text-primary"
                :class="
                  finServoDynamicsLocked
                    ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                    : ''
                "
              :readonly="finServoDynamicsLocked"
                :title="
                  finServoSource === 'ideal'
                ? t('gncAllocationCard.servoIdealDynamicsBypassed')
                    : finServoCatalogLocked
                      ? actuatorSourceNotice
                      : undefined
                "
                @input="
                  (ev) =>
                    updateFinServo(
                      'rateMaxDps',
                      Number((ev.target as HTMLInputElement).value),
                    )
                "
            />
          </label>
          </div>
          <p class="allocation-secondary-copy">
            {{ t("gncAllocationCard.finServoNote") }}
          </p>
        </section>
        <!--
          J-GNC-LIVE-LAB.ALLOC-HARDWARE — TVC/RCS toggles + RCS config.
          Moved from Page 3.5 (Rule #23 reuse — wire shape identical).
          Operator authors the actuator subsystems IN this card instead
          of bouncing to the legacy wizard. The 2 toggles gate the
          rcsConfig editor below + drive the allocator-vs-hardware
          mismatch banner above.
        -->
        <section
          class="allocation-section allocation-section-hardware"
          data-section="hardware-toggles"
          data-rule94-surface="allocation-hardware-toggles"
        >
          <header class="allocation-section-header">
            <span>{{
              t("gncAllocationCard.advancedVehicleHardwareTitle")
            }}</span>
          </header>
          <p class="allocation-copy">
            {{ t("gncAllocationCard.hardwareTogglesHelp") }}
          </p>
          <div class="allocation-toggle-grid">
            <label class="allocation-toggle-card">
            <input
              type="checkbox"
              :checked="hasTVCFlag"
              data-field="toggle-hasTVC"
              class="mt-0.5 h-3 w-3 cursor-pointer accent-accent"
              :disabled="isReadOnly || !hasTVCFlag"
              :title="
                isReadOnly
                  ? readOnlyControlTitle
                  : t('gncAllocationCard.tvcCannotEnable')
              "
                @change="
                  (ev) => toggleTVC((ev.target as HTMLInputElement).checked)
                "
            />
              <span class="allocation-toggle-copy">
                <span>TVC</span>
                <small>
                  {{ t("gncAllocationCard.tvcDesc") }}
                </small>
            </span>
          </label>
            <label class="allocation-toggle-card">
            <input
              type="checkbox"
              :checked="hasRCSFlag"
              data-field="toggle-hasRCS"
              class="mt-0.5 h-3 w-3 cursor-pointer accent-accent"
              :disabled="isReadOnly"
              :title="readOnlyControlTitle"
                @change="
                  (ev) => toggleRCS((ev.target as HTMLInputElement).checked)
                "
            />
              <span class="allocation-toggle-copy">
                <span>RCS</span>
                <small>
                  {{ t("gncAllocationCard.rcsDesc") }}
                </small>
            </span>
          </label>
        </div>
        </section>

      <!--
        rcsConfig editor — appears ONLY when hasRCS is true (Rule #16
        no UI theatre — editing thrusters for a vehicle without RCS
        would be silently dropped by the wire layer). Collapsed by
        default — operator gets the 4 canonical thrusters seeded
        on first toggle, can edit if they need a custom layout
        (Rule #94 progressive disclosure).
      -->
        <section
        v-if="hasRCSFlag && rcsConfig"
          class="allocation-section allocation-section-rcs"
        data-section="rcs-config"
      >
          <header class="allocation-section-header">
          <button
            type="button"
              class="allocation-disclosure-button"
            :aria-expanded="rcsConfigOpen"
            data-action="toggle-rcs-config"
            @click="rcsConfigOpen = !rcsConfigOpen"
          >
              <span>{{ rcsConfigOpen ? "▾" : "▸" }}</span>
              <span>{{
                t("gncAllocationCard.rcsConfigToggle", {
                  count: rcsThrusterCount,
                })
              }}</span>
          </button>
          <button
            v-if="rcsConfigOpen"
            type="button"
              class="allocation-reset-button"
            data-action="reset-rcs-config"
            :disabled="isReadOnly"
            :title="readOnlyControlTitle"
            @click="resetRcsConfig"
          >
              {{ t("gncAllocationCard.rcsConfigReset") }}
          </button>
          </header>
        <div
          v-if="rcsConfigOpen"
            class="allocation-rcs-editor space-y-2"
          data-state="rcs-config-open"
        >
          <!-- Tank scalars — operator-authorable, all 6 fields wire to RcsOverrideRequest. -->
          <div class="grid grid-cols-3 gap-1.5 text-3xs">
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary"
                  >{{ t("gncAllocationCard.tankVolume") }} (m³)</span
                >
              <input
                  type="number"
                  step="0.001"
                  min="0.001"
                :value="rcsConfig.tank_volume_m3"
                data-field="rcs-tank-volume-m3"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'tank_volume_m3',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary"
                  >{{ t("gncAllocationCard.regulatorPa") }} (Pa)</span
                >
              <input
                  type="number"
                  step="100000"
                  min="0"
                :value="rcsConfig.regulator_pressure_Pa"
                data-field="rcs-regulator-pa"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'regulator_pressure_Pa',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary"
                  >{{ t("gncAllocationCard.shutoffPa") }} (Pa)</span
                >
              <input
                  type="number"
                  step="100000"
                  min="0"
                :value="rcsConfig.shutoff_pressure_Pa"
                data-field="rcs-shutoff-pa"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'shutoff_pressure_Pa',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary"
                  >{{ t("gncAllocationCard.tankK") }} (K)</span
                >
              <input
                  type="number"
                  step="1"
                  min="100"
                  max="400"
                :value="rcsConfig.tank_temperature_K"
                data-field="rcs-tank-k"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'tank_temperature_K',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary">{{
                  t("gncAllocationCard.gamma")
                }}</span>
              <input
                  type="number"
                  step="0.05"
                  min="1.0"
                  max="1.67"
                :value="rcsConfig.gamma_adiabatic"
                data-field="rcs-gamma"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'gamma_adiabatic',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
            <label class="flex flex-col gap-0.5">
                <span class="text-text-tertiary"
                  >{{ t("gncAllocationCard.propMassKg") }} (kg)</span
                >
              <input
                  type="number"
                  step="0.01"
                  min="0"
                :value="rcsConfig.initial_propellant_mass_kg"
                data-field="rcs-prop-mass-kg"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                :title="readOnlyControlTitle"
                  @input="
                    (ev) =>
                      updateRcsTankField(
                        'initial_propellant_mass_kg',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </label>
          </div>
          <!-- Per-thruster scalars — name + thrust + Isp + min pulse. Position/direction
               left at the canonical 4-thruster default; the operator can edit them via
               the legacy page if they need a non-cross layout (those are the heavier
               edits + rare). The 3 scalars here are the ones operators tune most. -->
          <div class="space-y-1">
              <p class="allocation-copy text-3xs">
                {{ t("gncAllocationCard.rcsThrustersHelp") }}
              </p>
            <div
              v-for="(thr, i) in rcsConfig.thrusters"
              :key="thr.name"
              class="grid grid-cols-4 items-center gap-1.5 text-3xs"
              :data-thruster-row="thr.name"
            >
                <span class="truncate font-mono text-text-tertiary">{{
                  thr.name
                }}</span>
              <input
                  type="number"
                  step="1"
                  min="0"
                :value="thr.nominal_thrust_N"
                :data-field="`rcs-thrust-${thr.name}`"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                  :title="
                    isReadOnly
                      ? readOnlyControlTitle
                      : t('gncAllocationCard.thrustNominalN')
                  "
                  @input="
                    (ev) =>
                      updateRcsThrusterField(
                        i,
                        'nominal_thrust_N',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
              <input
                  type="number"
                  step="1"
                  min="20"
                :value="thr.specific_impulse_s"
                :data-field="`rcs-isp-${thr.name}`"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                  :title="
                    isReadOnly
                      ? readOnlyControlTitle
                      : t('gncAllocationCard.thrustIspS')
                  "
                  @input="
                    (ev) =>
                      updateRcsThrusterField(
                        i,
                        'specific_impulse_s',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
              <input
                  type="number"
                  step="0.001"
                  min="0.001"
                :value="thr.min_pulse_width_s"
                :data-field="`rcs-pulse-${thr.name}`"
                class="allocation-input rounded border border-line bg-graphite-surface px-1.5 py-0.5 font-mono text-text-primary"
                  :class="
                    isReadOnly
                      ? 'border-warning-foreground/30 bg-warning-foreground/[0.04]'
                      : ''
                  "
                :readonly="isReadOnly"
                  :title="
                    isReadOnly
                      ? readOnlyControlTitle
                      : t('gncAllocationCard.thrustMinPulseS')
                  "
                  @input="
                    (ev) =>
                      updateRcsThrusterField(
                        i,
                        'min_pulse_width_s',
                        Number((ev.target as HTMLInputElement).value),
                      )
                  "
              />
            </div>
          </div>
        </div>
        </section>

      <!--
        Actuator library pre-fill — same canonical registry Page 3.5
        uses (Rule #23). Hidden if the endpoint is offline or empty
        (Rule #94 honest — no zombie dropdown). Operator picks a part
        + the 4 fin-servo scalars above get overwritten in a single
        gnc.update (Rule #20 deterministic).
      -->
        <section
        v-if="libraryLoaded && servoLibrary.length > 0"
          class="allocation-section allocation-section-library"
        data-section="servo-library"
      >
          <label for="gnc-card-servo-library" class="text-3xs text-text-muted">
            {{ t("gncAllocationCard.libraryPrefill") }}
        </label>
        <select
          id="gnc-card-servo-library"
          data-field="servo-library-picker"
          class="allocation-input w-full rounded-md border border-line bg-graphite-panel px-2 py-1 font-mono text-3xs text-text-secondary"
          :disabled="isReadOnly"
          :title="readOnlyControlTitle"
            @change="
              applyLibraryServo(($event.target as HTMLSelectElement).value)
            "
          >
            <option value="">
              {{ t("gncAllocationCard.libraryPickPart") }}
            </option>
            <option v-for="s in servoLibrary" :key="s.id" :value="s.id">
            {{ s.name }} · {{ s.torque_max_Nm }} N·m · {{ s.rate_max_dps }}°/s
          </option>
        </select>
        </section>

        <p class="allocation-final-copy">
          {{ t("gncAllocationCard.advancedLink") }}
        </p>
      </div>
    </template>
  </GncStepCard>
</template>

<style scoped>
.allocation-console {
  container-type: inline-size;
  width: min(100%, 42rem);
  margin-inline: auto;
}

.allocation-advanced-console {
  display: grid;
  gap: 0.85rem;
}

.allocation-source-line {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 0.65rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.08);
  padding: 0 0 0.55rem;
  color: #aeb6c0;
  font-size: 0.6875rem;
  line-height: 1.05rem;
}

.allocation-source-line span {
  color: #7d8794;
  text-transform: uppercase;
}

.allocation-source-line strong {
  min-width: 0;
  color: #f3f5f6;
  font-weight: 500;
}

.allocation-empty-state {
  margin: 0;
  border-left: 2px solid rgb(79 184 214 / 0.85);
  border-radius: 0 7px 7px 0;
  background: rgb(79 184 214 / 0.07);
  color: #aeb6c0;
  padding: 0.62rem 0.72rem;
  font-size: 0.7rem;
  line-height: 1.48;
  letter-spacing: 0;
}

.allocation-hero {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(13rem, 0.95fr);
  gap: 0.75rem;
  align-items: stretch;
  border-top: 1px solid rgb(79 184 214 / 0.2);
  border-bottom: 1px solid rgb(255 255 255 / 0.08);
  background:
    linear-gradient(90deg, rgb(79 184 214 / 0.12), transparent 38%),
    linear-gradient(180deg, rgb(255 255 255 / 0.025), transparent);
  padding: 0.85rem 0.05rem 0.85rem 0.8rem;
}

.allocation-hero-primary {
  display: grid;
  min-width: 0;
  align-content: center;
  gap: 0.18rem;
}

.allocation-eyebrow,
.allocation-overview dt,
.allocation-section-header {
  letter-spacing: 0;
  text-transform: uppercase;
}

.allocation-eyebrow {
  color: #7d8794;
  font-size: 0.625rem;
  line-height: 0.8rem;
}

.allocation-hero-primary strong {
  overflow: hidden;
  color: #f8fafb;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 1.05rem;
  font-weight: 600;
  line-height: 1.35rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation-hero-primary span:last-child {
  overflow: hidden;
  color: #aeb6c0;
  font-size: 0.75rem;
  line-height: 1.05rem;
  text-overflow: ellipsis;
  white-space: normal;
}

.allocation-overview {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1px;
  margin: 0;
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.075);
}

.allocation-overview div {
  min-width: 0;
  overflow: hidden;
  background: rgb(6 7 8 / 0.78);
  padding: 0.52rem 0.6rem;
}

.allocation-overview dt {
  color: #7d8794;
  font-size: 0.625rem;
  line-height: 0.75rem;
}

.allocation-overview dd {
  margin: 0.16rem 0 0;
  overflow: hidden;
  color: #f2f4f5;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
  line-height: 1rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation-route-note,
.allocation-copy,
.allocation-secondary-copy,
.allocation-final-copy {
  color: #aeb6c0;
  font-size: 0.72rem;
  line-height: 1.25rem;
}

.allocation-route-note {
  margin: 0.65rem 0 0;
  border-left: 2px solid rgb(79 184 214 / 0.55);
  padding: 0.05rem 0 0.05rem 0.7rem;
}

.allocation-section {
  position: relative;
  border-top: 1px solid rgb(255 255 255 / 0.1);
  padding-top: 0.78rem;
}

.allocation-section::before {
  position: absolute;
  top: 0;
  left: 0;
  width: 4.5rem;
  height: 1px;
  background: rgb(79 184 214 / 0.72);
  content: "";
}

.allocation-section-header {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  color: #d9dee2;
  font-size: 0.68rem;
  font-weight: 600;
  line-height: 1rem;
}

.allocation-section-header strong {
  min-width: 0;
  overflow: hidden;
  color: #f4f6f7;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.7rem;
  font-weight: 500;
  text-align: right;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation-status-strip {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0.35rem;
}

.allocation-status-chip {
  display: inline-flex;
  min-height: 1.45rem;
  align-items: center;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 999px;
  padding: 0 0.55rem;
  font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.66rem;
  font-variant-numeric: tabular-nums;
  line-height: 1rem;
}

.allocation-status-chip-live {
  border-color: rgb(79 184 214 / 0.45);
  background: rgb(79 184 214 / 0.09);
  color: #70d6ee;
}

.allocation-status-chip-muted {
  background: rgb(255 255 255 / 0.025);
  color: #97a0aa;
}

.allocation-copy {
  margin: 0.5rem 0 0;
}

.allocation-secondary-copy {
  margin: 0.55rem 0 0;
  color: #9099a5;
}

.allocation-warning {
  margin: 0.55rem 0 0;
  border-left: 2px solid rgb(234 179 8 / 0.85);
  background: rgb(234 179 8 / 0.08);
  padding: 0.45rem 0.6rem;
  color: #f4d37b;
  font-size: 0.72rem;
  line-height: 1.2rem;
}

.allocation-servo-source-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.45rem;
  margin-top: 0.65rem;
}

.allocation-servo-source-button {
  display: grid;
  min-width: 0;
  gap: 0.18rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
  padding: 0.55rem 0.6rem;
  color: #9ca6b0;
  text-align: start;
  transition:
    border-color 0.15s ease,
    background 0.15s ease;
}

.allocation-servo-source-button:not(.allocation-servo-source-button-static):not(
    :disabled
  ):hover {
  border-color: rgb(79 184 214 / 0.42);
  background: rgb(79 184 214 / 0.06);
}

.allocation-servo-source-button-active {
  border-color: rgb(79 184 214 / 0.7);
  background: rgb(79 184 214 / 0.11);
}

.allocation-servo-source-button strong {
  overflow: hidden;
  color: #edf2f4;
  font-size: 0.7rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation-servo-source-button span {
  color: #8f9aa5;
  font-size: 0.64rem;
  line-height: 0.95rem;
}

.allocation-servo-source-button:disabled:not(
    .allocation-servo-source-button-active
  ) {
  cursor: not-allowed;
  opacity: 0.48;
}

.allocation-servo-source-button-static {
  cursor: default;
}

.allocation-servo-mode-note {
  margin: 0.55rem 0 0;
  border-left: 2px solid rgb(79 184 214 / 0.65);
  background: rgb(79 184 214 / 0.055);
  padding: 0.42rem 0.55rem;
  color: #aeb8c2;
  font-size: 0.68rem;
  line-height: 1.05rem;
}

.allocation-servo-mode-note-ideal {
  border-left-color: rgb(234 179 8 / 0.8);
  background: rgb(234 179 8 / 0.07);
  color: #e3c976;
}

.allocation-q-grid,
.allocation-servo-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.48rem 0.75rem;
  margin-top: 0.65rem;
}

.allocation-field-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 0.55rem;
  align-items: center;
  color: #9aa4af;
  font-size: 0.7rem;
  line-height: 1rem;
}

.allocation-field-row > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.allocation-toggle-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.5rem;
  margin-top: 0.6rem;
}

.allocation-toggle-card {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 0.55rem;
  align-items: start;
  border: 1px solid rgb(255 255 255 / 0.09);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
  padding: 0.6rem;
  transition:
    background 0.15s ease,
    border-color 0.15s ease;
}

.allocation-toggle-card:hover {
  border-color: rgb(79 184 214 / 0.38);
  background: rgb(79 184 214 / 0.055);
}

.allocation-toggle-copy {
  display: grid;
  gap: 0.2rem;
  min-width: 0;
}

.allocation-toggle-copy > span {
  color: #e8ecef;
  font-size: 0.72rem;
  font-weight: 600;
  line-height: 0.95rem;
}

.allocation-toggle-copy small {
  color: #98a2ad;
  font-size: 0.68rem;
  line-height: 1.1rem;
}

.allocation-input,
[data-advanced] input[type="number"],
[data-essentials] input[type="number"],
select.allocation-input {
  min-height: 1.85rem;
  border-color: rgb(255 255 255 / 0.12);
  border-radius: 6px;
  background: rgb(2 3 4 / 0.58);
  font-variant-numeric: tabular-nums;
}

.allocation-input:focus,
[data-advanced] input[type="number"]:focus,
[data-essentials] input[type="number"]:focus,
select.allocation-input:focus {
  border-color: rgb(79 184 214 / 0.72);
  box-shadow: 0 0 0 2px rgb(79 184 214 / 0.12);
  outline: none;
}

.allocation-disclosure-button,
.allocation-reset-button {
  color: #aeb6c0;
  font-size: 0.7rem;
  line-height: 1rem;
  transition: color 0.15s ease;
}

.allocation-disclosure-button {
  display: inline-flex;
  min-width: 0;
  align-items: center;
  gap: 0.35rem;
}

.allocation-disclosure-button:hover,
.allocation-reset-button:hover {
  color: #70d6ee;
}

.allocation-rcs-editor {
  margin-top: 0.65rem;
  border: 1px solid rgb(79 184 214 / 0.14);
  border-radius: 7px;
  background: rgb(0 0 0 / 0.18);
  padding: 0.65rem;
}

[data-thruster-row] {
  border: 1px solid rgb(255 255 255 / 0.06);
  border-radius: 7px;
  background: rgb(15 16 17 / 0.36);
  padding: 0.35rem 0.45rem;
}

.allocation-section-library label {
  display: block;
  margin-bottom: 0.4rem;
}

.allocation-final-copy {
  margin: 0;
  border-top: 1px solid rgb(255 255 255 / 0.08);
  padding-top: 0.65rem;
  color: #89939f;
}

@media (max-width: 760px) {
  .allocation-console {
    width: 100%;
  }
}

@container (max-width: 38rem) {
  .allocation-hero {
    grid-template-columns: minmax(0, 1fr);
    padding-right: 0;
  }
}

@media (max-width: 620px) {
  .allocation-q-grid,
  .allocation-servo-grid,
  .allocation-servo-source-grid,
  .allocation-toggle-grid,
  .allocation-overview,
  .allocation-rcs-editor .grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .allocation-section-header {
    align-items: flex-start;
    flex-direction: column;
    gap: 0.4rem;
  }

  .allocation-status-strip {
    justify-content: flex-start;
  }
}
</style>
