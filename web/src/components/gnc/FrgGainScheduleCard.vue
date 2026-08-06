<script setup lang="ts">
/**
 * FrgGainScheduleCard — J-FRG (Fused Reserve GNC), Rule #113 catalog→UI reach.
 *
 * Combined display + editor for the fused-reserve gain schedule.
 * When a catalog schedule exists → read-only display with sparklines.
 * When no catalog → operator can initialize and author gains inline, which are
 * sent as frg_params in the RunRequest to override/create the gain schedule for
 * ANY vehicle.
 *
 * Also shows an inert notice: fused core owns both loops, guidance/control below
 * are inert for this run.
 *
 * @req Rule #13 Rule #38 Rule #94 Rule #106 Rule #113
 */
import { computed, nextTick, onMounted, ref, watch, type Component } from "vue";
import {
  Loader2,
  RefreshCw,
  AlertTriangle,
  Info,
  SlidersHorizontal,
  Trash2,
  ChevronDown,
  Sparkles,
  Database,
  PenLine,
  Ban,
  LockKeyhole,
  ArrowRight,
} from "lucide-vue-next";

import { fetchRocketProperties } from "@/api/rockets";
import type { FrgGainRational, RocketProperties } from "@/api/rockets";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { resolveLineagePresetId } from "@/composers/lineage";
import { buildFrgCatalogBaseline } from "@/composers/frgCatalogBaseline";
import {
  FRG_PROFILE_GAIN_NAMES,
  FRG_REGIMES_BY_PHASE,
  formatExactNumberArray,
  type FrgProfileGainName,
} from "@/composers/frgSurfaceContract";
import type {
  FrgParamsDraft,
  FrgPhaseGainsDraft,
  FrgTerminalDraft,
  FrgTerminalCommandEnvelopeDraft,
  FrgTerminalEnvelopeBandDraft,
  FrgBoostVelocityTrimDraft,
  FrgStageMachineDraft,
  FrgGamaCorrectionDraft,
  FrgGamaReferenceDraft,
  FrgRateFilterDraft,
  FrgRollLoopDraft,
  FrgAccelFeedbackDraft,
  FrgGlideCruiseDraft,
  FrgSaturationDraft,
  FrgSaturationPageDraft,
  FrgCausalControlProfileDraft,
  FrgControlPhaseProfileDraft,
  FrgControlFrameDraft,
  FrgPressureRegime,
  FrgActuatorModelDraft,
  FrgOutputAllocationDraft,
} from "@/types/gnc";

type FrgSchedule = NonNullable<RocketProperties["frg_gain_schedule"]>;
type FrgPhase = FrgSchedule["phases"][string];

const props = withDefaults(defineProps<{ readOnly?: boolean }>(), {
  readOnly: false,
});

const gnc = useGncStore();

const isFusedReserve = computed(
  () => (gnc.draft.gncMode ?? "separated") === "fused-reserve",
);
const draftActive = computed(() => {
  const params = gnc.draft.frgParams;
  if (params == null) return false;
  return (
    params.phases != null ||
    params.control_profile != null ||
    params.terminal != null ||
    params.boost_velocity_trim != null ||
    params.stage_machine != null ||
    params.gama_correction != null ||
    params.rate_filter != null ||
    params.roll_loop != null ||
    params.accel_feedback != null ||
    params.glide_cruise != null ||
    params.saturation != null
  );
});
const draftPhases = computed(() => gnc.draft.frgParams?.phases ?? null);
const causalProfileActive = computed(
  () => gnc.draft.frgParams?.control_profile?.enabled === true,
);
const legacyPhaseGainsActive = computed(
  () => !causalProfileActive.value && draftPhases.value != null,
);
const draftTerminal = computed(() => gnc.draft.frgParams?.terminal ?? null);
const draftStageMachine = computed(
  () => gnc.draft.frgParams?.stage_machine ?? null,
);
// v4 M_stage() is INACTIVE unless t_boost1_end_s > 0 and
// t_sustain_end_s > t_boost1_end_s (fused_reserve_loader._stage_machine_tuple);
// inactive ⇒ the reserve core falls back to the primary FlightPhase mapping.
const stageMachineActive = computed(() => {
  const sm = draftStageMachine.value;
  if (sm == null) return false;
  return sm.t_boost1_end_s > 0 && sm.t_sustain_end_s > sm.t_boost1_end_s;
});
const draftActuator = computed(
  () => gnc.draft.frgParams?.control_profile?.actuator_model ?? null,
);
const draftOutputAllocation = computed(
  () => gnc.draft.frgParams?.control_profile?.output_allocation ?? null,
);

const expandedPhase = ref<string | null>(null);
const phaseRail = ref<HTMLElement | null>(null);
const globalAdvancedHost = ref<HTMLElement | null>(null);
const globalAdvancedTarget = document.createElement("div");
globalAdvancedTarget.className = "frg-global-advanced-target";
globalAdvancedTarget.dataset.testid = "frg-global-advanced";

async function attachGlobalAdvancedTarget(): Promise<void> {
  await nextTick();
  globalAdvancedHost.value?.append(globalAdvancedTarget);
}

onMounted(() => void attachGlobalAdvancedTarget());
watch(draftActive, (active) => {
  if (active) void attachGlobalAdvancedTarget();
});

async function revealSelectedPhase(key: string | null): Promise<void> {
  if (!key) return;
  await nextTick();
  const stop = phaseRail.value?.querySelector<HTMLElement>(
    `[data-phase="${key}"]`,
  );
  stop?.scrollIntoView?.({
    behavior: "smooth",
    block: "nearest",
    inline: "center",
  });
}

function selectPhase(key: string): void {
  expandedPhase.value = key;
  void revealSelectedPhase(key);
}

const presetId = computed<string | null>(() =>
  resolveLineagePresetId(useVehicleStore().draft),
);

// The FRG carries the v4 six-phase map, but the number of BOOST phases must
// follow the vehicle's actual powered-stage count. The runtime only ever enters
// Boost2 AFTER a stage separation (fused_gnc.cpp `to_six_phase` keys off
// `NavState.stage_index`), so a single-stage vehicle has no Boost2 -- showing it
// would be a phantom phase whose authored gains the core silently ignores.
// Derive the visible phase list from the signed vehicle draft's stage count
// (capped at the two boost buckets the v4 model provides).
const ALL_PHASES = [
  "boost_1",
  "boost_2",
  "midcourse_asc",
  "ballistic",
  "descent_low_q",
  "terminal",
] as const;
const numStages = computed<number>(() => {
  const stages = useVehicleStore().draft.stages;
  return Array.isArray(stages) && stages.length > 0 ? stages.length : 1;
});
const PHASE_ORDER = computed<readonly string[]>(() =>
  numStages.value >= 2
    ? [...ALL_PHASES]
    : ALL_PHASES.filter((p) => p !== "boost_2"),
);
const PHASE_LABEL: Record<string, string> = {
  boost_1: "Boost 1",
  boost_2: "Boost 2",
  midcourse_asc: "Midcourse ↑",
  ballistic: "Ballistic",
  descent_low_q: "Descent (low q̄)",
  terminal: "Terminal",
};
const FORM_OPTIONS: { value: FrgPhaseGainsDraft["form"]; label: string }[] = [
  { value: "none", label: "None (neutral)" },
  { value: "q_rational", label: "Rational K(q̄)" },
  { value: "q_norm_scalar", label: "Scalar / q̄" },
];
const GAIN_NAMES = ["k_att", "k_rate", "k_int", "k_roll"] as const;
// The authorable channel/regime tables are the shared surface contract
// (`@/composers/frgSurfaceContract`), asserted against every shipped catalog by
// `frg_editable_surface_closure.spec.ts`. Do not re-declare them here.
const PROFILE_GAIN_NAMES = FRG_PROFILE_GAIN_NAMES;
type ProfileGainName = FrgProfileGainName;
const MAX_REGIME_Q_BANDS = 8;
const REGIMES_BY_PHASE: Readonly<Record<string, readonly FrgPressureRegime[]>> =
  FRG_REGIMES_BY_PHASE;
const ROLL_PROFILE_FIELDS = [
  ["k_p_qinv", "Fallback roll P·q"],
  ["k_i_qinv", "Fallback roll I·q"],
  ["q_floor_pa", "Roll q̄ floor (Pa)"],
  ["angle_sat_bias_rad", "Angle clamp bias (rad)"],
  ["angle_sat_slope_rad_per_pa", "Angle clamp slope (rad/Pa)"],
  ["angle_sat_knee_qbar_pa", "Angle clamp knee (Pa)"],
  ["angle_sat_cap_rad", "Angle clamp cap (rad)"],
  ["integ_limit_rad", "Roll I limit (rad)"],
  ["integ_limit_lowq_rad", "Low-q̄ roll I limit"],
  ["integ_lowq_qbar_pa", "Low-q̄ threshold (Pa)"],
] as const;

function initializeEmptySchedule(): void {
  const neutralRateFilter = () => ({
    kind: "passthrough" as const,
    initial_state: "first_sample" as const,
    alpha_roll: 1,
    alpha_pitch: 1,
    alpha_yaw: 1,
    lead_state_feedback: 0,
    lead_output_prev: 0,
    lead_output_raw: 1,
  });
  const neutralPhase = (): FrgControlPhaseProfileDraft => ({
    rate_filter: neutralRateFilter(),
    frame: {
      rate_axis_convention: "body_y_pitch_body_z_yaw",
      yaw_command_axis_convention: "canonical_frd_positive_yaw_right",
      angular_rate_reference: "launch_fixed_local",
      roll_attitude_reference: "launch_fixed_local",
      pitch_rate_feedback: "body_rate",
      rotate_rates_by_bank: false,
      rotate_output_by_bank: false,
    },
    inner_rate_integrator: {
      enabled: false,
      pitch_limit_bias_rad: 0,
      pitch_limit_slope_rad_per_pa: 0,
      yaw_limit_bias_rad: 0,
      yaw_limit_slope_rad_per_pa: 0,
    },
    roll_loop: {
      k_p_qinv: 0,
      k_i_qinv: 0,
      q_floor_pa: 10,
      angle_sat_bias_rad: 0,
      angle_sat_slope_rad_per_pa: 0,
      angle_sat_knee_qbar_pa: 0,
      angle_sat_cap_rad: 0,
      integ_limit_rad: 0,
      integ_limit_lowq_rad: 0,
      integ_lowq_qbar_pa: 0,
    },
    accel_feedback: {
      alpha: 1,
      gain: 0,
      normalization_gravity_mps2: 9.80665,
      rotate_by_bank: false,
      pitch_command_sign: -1 as const,
      yaw_command_sign: -1 as const,
      output_semantics: "current_boundary" as const,
    },
  });
  const profilePhases: FrgCausalControlProfileDraft["phases"] = {};
  for (const key of ALL_PHASES) profilePhases[key] = neutralPhase();
  // A causal profile is all-or-nothing: every page reachable from the pressure
  // state machine exists explicitly. A new vehicle therefore starts with
  // neutral zero-gain pages, never a hidden fallback to the legacy 1 Pa table.
  const neutralRegimeBand = (phase: string): FrgPhaseGainsDraft => ({
    form: "q_rational",
    q_floor_pa: phase === "boost_1" ? 300 : 10,
    q_min_pa: 0,
    q_max_pa: 0,
  });
  const profileRegimes: FrgCausalControlProfileDraft["regime_gains"] = {};
  for (const phase of ALL_PHASES) {
    const regimes = REGIMES_BY_PHASE[phase] ?? [];
    profileRegimes[phase] = {};
    for (const regime of regimes) {
      profileRegimes[phase]![regime] = [neutralRegimeBand(phase)];
    }
  }
  const draft: FrgParamsDraft = {
    control_profile: {
      schema_version: 1,
      enabled: true,
      launch_gate: {
        distance_metric: "planar_distance",
        blend_gains_from_neutral_on_release: false,
        max_hold_time_s: 0.5,
        max_hold_downrange_m: 20,
      },
      pressure_tracking: {
        coordinate_semantics: "physical_dynamic_pressure",
        q_floor_pa: 10,
        boost1_q_floor_pa: 300,
        boost_low_q_threshold_pa: 160000,
        boost_falling_confirm_samples: 6,
        terminal_falling_confirm_samples: 4,
      },
      actuator_model: {
        kind: "first_order",
        tau_servo_s: 0.025,
        delta_max_deg: 15,
        delta_min_deg: -15,
        rate_max_dps: 300,
      },
      output_allocation: {
        channel_budget_deg: 30,
        minimum_yaw_deg: 0,
        minimum_pitch_deg: 0,
        minimum_roll_deg: 0,
        fin_limit_deg: 15,
        terminal_fin_limit_deg: 15,
        terminal_fin_limit_qbar_pa: 0,
        zero_pitch_yaw_in_ballistic: false,
        boost_alpha_roll_guard_enabled: false,
        boost_alpha_guard_start_s: 1,
        boost_alpha_guard_qbar_pa: 100000,
        boost_alpha_trip_deg: 7,
        boost_alpha_roll_limit_deg: 4,
      },
      phases: profilePhases,
      regime_gains: profileRegimes,
    },
    terminal: {
      N: 4.5,
      impact_angle_deg: -70,
      tau_pn_s: 2.0,
      accel_limit_g: 35,
      yaw_law: "proportional_navigation",
      yaw_los_rate_gain: 0,
      yaw_command_sign: 1,
      yaw_accel_limit_g: 35,
      vertical_range_floor_m: 1,
      horizontal_range_floor_m: 1,
      pitch_axis: "unsigned_horizontal_magnitude",
      pitch_gate: "none",
      yaw_gate: "none",
      gravity_compensation: "flight_path_cosine",
      engagement_ramp_s: 3.0,
    },
    // v4 velocity-loss boost trim (theta_p/psi_p). Neutral by default
    // (burnout_speed_mps = 0) ⇒ pure table tracking until the operator sets it.
    boost_velocity_trim: {
      burnout_speed_mps: 0,
      kv: 0.7,
      lateral_ref_speed_mps: 0,
      k_lateral: 10.0,
      reference_pitch_deg: 0,
      pitch_ramp_s: 5.5,
      shaping_model: "simple_linear",
      guided_mode: false,
      trajectory_raise_enabled: false,
      hgv_mode: false,
    },
    // v4 M_stage() phase machine (GUIDANCE.cpp:97). Seeded INACTIVE
    // (t_boost1_end_s = 0) ⇒ the reserve core keeps its primary-FlightPhase
    // SixPhase mapping, bit-identical until the operator authors the two burn
    // times. Once active, the s_s==2 sustain window [t_boost1_end_s,
    // t_sustain_end_s] gates theta_p/psi_p + the Boost2 pages on ANY airframe.
    // v4 (raj): boost1 end 23.6 s, sustain end 45 s, terminal q̄ 1e4 Pa (v4
    // q>1), atmospheric floor 10 Pa (v4 q>0.001).
    stage_machine: {
      t_boost1_end_s: 0,
      t_sustain_end_s: 45,
      terminal_qbar_pa: 1.0e4,
      atmos_floor_qbar_pa: 10.0,
      guid_start_s: 0,
      midcourse_entry_command_ramp_s: 0,
      pressure_sample_boundary: "current_scheduler_tick",
      actuator_phase_boundary: "current_controller_tick",
    },
    // v4 midcourse trajectory-shaping correction (Gama_correction). Neutral by
    // default (L_gama = 0) ⇒ Δγ = 0 until the operator authors gains + a
    // reference. HONESTY: v4 defined but never ran this (Rule #36) — a NEW
    // opt-in capability that must be measured, not restored behaviour.
    gama_correction: {
      L_x: 0,
      L_y: 0,
      L_v: 0,
      L_gama: 0,
      clamp_rad: 0.07,
      ramp_s: 3.0,
    },
    // v4 body-rate EMA filter (Wx/Wy/Wz_filter). Seeded PASSTHROUGH (alpha = 1)
    // ⇒ raw rate feedback, bit-identical to no-filter until the operator lowers
    // a coefficient. v4's COAST weights are roll 0.10, pitch/yaw ≈ 0.048.
    rate_filter: {
      alpha_roll: 1.0,
      alpha_pitch: 1.0,
      alpha_yaw: 1.0,
    },
    // v4 accelerometer feedback (Azb/Ayb_filter). Seeded OPEN (gain = 0) ⇒ the
    // terminal PN accel command passes through unchanged, bit-identical until
    // the operator sets gain > 0 (v4 = 1.0). alpha = EMA weight (v4 = 0.25).
    accel_feedback: {
      alpha: 0.25,
      gain: 0.0,
      normalization_gravity_mps2: 9.80665,
      rotate_by_bank: false,
      pitch_command_sign: -1,
      yaw_command_sign: -1,
      output_semantics: "current_boundary",
    },
    // v4 terminal glide-cruise (control_altitude + homing_phase). Seeded
    // INACTIVE (cruise_altitude_m = 0 AND homing_range_m = 0) ⇒ Terminal stays
    // biased-PN, bit-identical until the operator authors BOTH a cruise altitude
    // and a hand-off range. Gains default to v4 (0.05 / 0.075 / 17.5 / 3 s).
    glide_cruise: {
      cruise_altitude_m: 0.0,
      homing_range_m: 0.0,
      k_alt: 0.05,
      k_alt_rate: 0.075,
      accel_limit_g: 17.5,
      blend_s: 3.0,
    },
    // v4 PILOT per-phase saturation + anti-windup + coast hold + departure.
    // Seeded INACTIVE (no phases, zero departure) ⇒ the loop is un-clamped,
    // bit-identical until the operator authors a phase page. v4 (raj) values:
    // cmd 0.12/3.2e-6, roll 0.4188/1.0497e-5 cap 1.9896, integ 0.15/0.0835,
    // departure 1.5708 rad/s + 0.2443 rad. The raj catalog carries the full
    // per-phase divergence; the phase rail authors one page at a time.
    saturation: {
      departure_roll_rate_rad_s: 0.0,
      departure_roll_fin_rad: 0.0,
    },
  };
  gnc.update({ frgParams: draft });
  expandedPhase.value = "terminal";
}

function clearSchedule(): void {
  gnc.update({ frgParams: null });
  expandedPhase.value = null;
}

function updatePhase(key: string, patch: Partial<FrgPhaseGainsDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current?.phases) return;
  const updated: FrgParamsDraft = {
    ...current,
    phases: {
      ...current.phases,
      [key]: { ...current.phases[key], ...patch },
    },
  };
  gnc.update({ frgParams: updated });
}

function updateTerminal(patch: Partial<FrgTerminalDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  gnc.update({
    frgParams: {
      ...current,
      terminal: { ...current.terminal, ...patch },
    },
  });
}

// v4 M_stage() thresholds (GUIDANCE.cpp:97) — these decide WHEN Boost1/Boost2/
// midcourse end, i.e. which per-phase page is live at a given mission time.
// The runtime honours this block from `frg_params.stage_machine`
// (fused_reserve_loader._apply_frg_params), so edits here reach the run.
// `updateStageMachine` itself is declared below with the neutral base.
function updateStageMachineNumber(
  key:
    | "t_boost1_end_s"
    | "t_sustain_end_s"
    | "terminal_qbar_pa"
    | "atmos_floor_qbar_pa"
    | "guid_start_s"
    | "midcourse_entry_command_ramp_s",
  raw: string,
): void {
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) return;
  updateStageMachine({ [key]: value } as Partial<FrgStageMachineDraft>);
}

const fixedTerminalBand = (): FrgTerminalEnvelopeBandDraft => ({
  q_min_pa: 0,
  q_max_pa: 0,
  bias_limit_g: { num: [35], den: [1] },
  pitch_limit_g: { num: [35], den: [1] },
  yaw_limit_g: { num: [35], den: [1] },
});

function enableTerminalEnvelope(): void {
  const envelope: FrgTerminalCommandEnvelopeDraft = {
    q_floor_pa: 1,
    rising_q: [fixedTerminalBand()],
    falling_q: [fixedTerminalBand()],
  };
  updateTerminal({ command_envelope: envelope });
}

function updateTerminalEnvelope(
  patch: Partial<FrgTerminalCommandEnvelopeDraft>,
): void {
  const current = gnc.draft.frgParams?.terminal?.command_envelope;
  if (!current) return;
  updateTerminal({ command_envelope: { ...current, ...patch } });
}

function updateTerminalEnvelopeBand(
  regime: "rising_q" | "falling_q",
  index: number,
  patch: Partial<FrgTerminalEnvelopeBandDraft>,
): void {
  const envelope = gnc.draft.frgParams?.terminal?.command_envelope;
  if (!envelope) return;
  const bands = envelope[regime].map((band, bandIndex) =>
    bandIndex === index ? { ...band, ...patch } : band,
  );
  updateTerminalEnvelope({ [regime]: bands });
}

function updateTerminalEnvelopeCurve(
  regime: "rising_q" | "falling_q",
  index: number,
  curve: "bias_limit_g" | "pitch_limit_g" | "yaw_limit_g",
  part: "num" | "den",
  value: string,
): void {
  const band = gnc.draft.frgParams?.terminal?.command_envelope?.[regime][index];
  if (!band) return;
  updateTerminalEnvelopeBand(regime, index, {
    [curve]: { ...band[curve], [part]: parseNumArray(value) },
  });
}

function addTerminalEnvelopeBand(regime: "rising_q" | "falling_q"): void {
  const envelope = gnc.draft.frgParams?.terminal?.command_envelope;
  if (!envelope) return;
  const bands = envelope[regime].map((band) => ({
    ...band,
    bias_limit_g: { ...band.bias_limit_g },
    pitch_limit_g: { ...band.pitch_limit_g },
    yaw_limit_g: { ...band.yaw_limit_g },
  }));
  const last = bands[bands.length - 1];
  if (!last) return;
  const boundary = Math.max(last.q_min_pa + 100000, 100000);
  last.q_max_pa = boundary;
  bands.push({
    ...last,
    q_min_pa: boundary,
    q_max_pa: 0,
    bias_limit_g: { ...last.bias_limit_g },
    pitch_limit_g: { ...last.pitch_limit_g },
    yaw_limit_g: { ...last.yaw_limit_g },
  });
  updateTerminalEnvelope({ [regime]: bands });
}

function removeTerminalEnvelopeBand(
  regime: "rising_q" | "falling_q",
  index: number,
): void {
  const envelope = gnc.draft.frgParams?.terminal?.command_envelope;
  if (!envelope || envelope[regime].length <= 1) return;
  const bands = envelope[regime]
    .filter((_band, bandIndex) => bandIndex !== index)
    .map((band) => ({
      ...band,
      bias_limit_g: { ...band.bias_limit_g },
      pitch_limit_g: { ...band.pitch_limit_g },
      yaw_limit_g: { ...band.yaw_limit_g },
    }));
  for (let bandIndex = 0; bandIndex < bands.length; bandIndex += 1) {
    bands[bandIndex]!.q_min_pa =
      bandIndex === 0 ? 0 : bands[bandIndex - 1]!.q_max_pa;
  }
  bands[bands.length - 1]!.q_max_pa = 0;
  updateTerminalEnvelope({ [regime]: bands });
}

function updateVelocityTrim(patch: Partial<FrgBoostVelocityTrimDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgBoostVelocityTrimDraft = current.boost_velocity_trim ?? {
    burnout_speed_mps: 0,
    kv: 0.7,
    lateral_ref_speed_mps: 0,
    k_lateral: 10.0,
    reference_pitch_deg: 0,
    pitch_ramp_s: 5.5,
    shaping_model: "simple_linear",
    guided_mode: false,
    trajectory_raise_enabled: false,
    hgv_mode: false,
  };
  gnc.update({
    frgParams: { ...current, boost_velocity_trim: { ...base, ...patch } },
  });
}

function updateStageMachine(patch: Partial<FrgStageMachineDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgStageMachineDraft = current.stage_machine ?? {
    t_boost1_end_s: 0,
    t_sustain_end_s: 45,
    terminal_qbar_pa: 1.0e4,
    atmos_floor_qbar_pa: 10.0,
    guid_start_s: 0,
    midcourse_entry_command_ramp_s: 0,
    pressure_sample_boundary: "current_scheduler_tick",
    actuator_phase_boundary: "current_controller_tick",
  };
  gnc.update({
    frgParams: { ...current, stage_machine: { ...base, ...patch } },
  });
}

// v4 midcourse γ-correction (Gama_correction). Neutral base ⇒ the operator
// toggles it on by setting L_gama > 0 AND authoring a reference trajectory.
const GAMA_NEUTRAL: FrgGamaCorrectionDraft = {
  L_x: 0,
  L_y: 0,
  L_v: 0,
  L_gama: 0,
  clamp_rad: 0.07,
  ramp_s: 3.0,
};

function updateGamaCorrection(patch: Partial<FrgGamaCorrectionDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgGamaCorrectionDraft = current.gama_correction ?? {
    ...GAMA_NEUTRAL,
  };
  gnc.update({
    frgParams: { ...current, gama_correction: { ...base, ...patch } },
  });
}

function updateGamaReference(patch: Partial<FrgGamaReferenceDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgGamaCorrectionDraft = current.gama_correction ?? {
    ...GAMA_NEUTRAL,
  };
  const ref: FrgGamaReferenceDraft = base.reference ?? {
    time_s: [],
    downrange_m: [],
    altitude_m: [],
    speed_mps: [],
  };
  gnc.update({
    frgParams: {
      ...current,
      gama_correction: { ...base, reference: { ...ref, ...patch } },
    },
  });
}

// v4 body-rate EMA filter (Wx/Wy/Wz_filter). Neutral base = PASSTHROUGH
// (alpha = 1 all axes) ⇒ raw feedback, bit-identical until the operator lowers a
// coefficient. alpha ∈ (0,1) smooths (smaller = heavier).
const RATE_FILTER_NEUTRAL: FrgRateFilterDraft = {
  alpha_roll: 1.0,
  alpha_pitch: 1.0,
  alpha_yaw: 1.0,
};

function updateRateFilter(patch: Partial<FrgRateFilterDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgRateFilterDraft = current.rate_filter ?? {
    ...RATE_FILTER_NEUTRAL,
  };
  gnc.update({
    frgParams: { ...current, rate_filter: { ...base, ...patch } },
  });
}

// v4 roll-ANGLE PI loop (PILOT.CPP:898-906) — the wings-level regulator. Neutral
// base = INACTIVE (both PI gains 0) ⇒ rate-only roll, bit-identical until the
// operator authors a gain (Rule #20). The angle-error clamp + anti-windup are
// seeded to the v4 Roll_sat values (bias 0.4188, slope 1.0497e-5/Pa, knee
// 150 kPa, cap 1.9896; ±0.02 / ±0.01 low-q̄) so the clamp is v4-faithful the
// moment the loop turns on — the SEMANTIC CORRECTION (v4 clamps the ANGLE error,
// not the fin, Rule #15).
const ROLL_LOOP_NEUTRAL: FrgRollLoopDraft = {
  k_p_qinv: 0.0,
  k_i_qinv: 0.0,
  q_floor_pa: 1.0,
  angle_sat_bias_rad: 0.4188,
  angle_sat_slope_rad_per_pa: 1.0497e-5,
  angle_sat_knee_qbar_pa: 150000,
  angle_sat_cap_rad: 1.9896,
  integ_limit_rad: 0.02,
  integ_limit_lowq_rad: 0.01,
  integ_lowq_qbar_pa: 100000,
};

function updateRollLoop(patch: Partial<FrgRollLoopDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgRollLoopDraft = current.roll_loop ?? { ...ROLL_LOOP_NEUTRAL };
  gnc.update({
    frgParams: { ...current, roll_loop: { ...base, ...patch } },
  });
}

// v4 accelerometer feedback (Azb/Ayb_filter). Neutral base = OPEN loop
// (gain = 0) ⇒ the terminal PN command passes through, bit-identical until the
// operator sets gain > 0 (v4 = 1.0). alpha is the EMA weight on the load factor.
const ACCEL_FEEDBACK_NEUTRAL: FrgAccelFeedbackDraft = {
  alpha: 0.25,
  gain: 0.0,
  normalization_gravity_mps2: 9.80665,
  rotate_by_bank: false,
  pitch_command_sign: -1,
  yaw_command_sign: -1,
  output_semantics: "current_boundary",
};

/**
 * Units the gain-surface Mach axis is authored in, shown ON the axis editor.
 * Rule #88: the source label must not be separated from the value. The axis
 * numbers {0.5, 3, 4 ... 15} are equally plausible as physical Mach or as
 * Vm/330, so an operator editing them needs the coordinate in the same place,
 * not in a distant panel.
 */
const surfaceMachAxisUnitLabel = computed(() => {
  const coord = gnc.draft.frgParams?.control_profile?.surface_mach_coordinate;
  return coord?.semantics === "recovered_v4_fixed_reference_speed"
    ? `(Vm / ${coord.reference_speed_mps} m·s⁻¹ — NOT physical Mach)`
    : "(physical Mach)";
});

/**
 * Catalog readback for the per-phase inner-rate integrator gates.
 *
 * v4 gates the two axes independently (yaw in boost + terminal,
 * PILOT.CPP:929; pitch terminal-only, PILOT.CPP:1016), so a bare
 * "enabled/open" readback would hide a real per-axis difference.
 */
const catalogInnerRateSummary = computed(() => {
  const inner = selectedCatalogPhaseProfile.value?.inner_rate_integrator;
  if (!inner?.enabled) return "off";
  const pitch = inner.pitch_enabled === false ? "off" : "on";
  const yaw = inner.yaw_enabled === false ? "off" : "on";
  return pitch === "on" && yaw === "on"
    ? "on"
    : `on (pitch ${pitch}, yaw ${yaw})`;
});

function updateCausalProfile(patch: {
  launch_gate?: Partial<FrgCausalControlProfileDraft["launch_gate"]>;
  pressure_tracking?: Partial<
    FrgCausalControlProfileDraft["pressure_tracking"]
  >;
  surface_mach_coordinate?: Partial<
    NonNullable<FrgCausalControlProfileDraft["surface_mach_coordinate"]>
  >;
}): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  if (!current || !profile) return;
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        launch_gate: { ...profile.launch_gate, ...(patch.launch_gate ?? {}) },
        pressure_tracking: {
          ...profile.pressure_tracking,
          ...(patch.pressure_tracking ?? {}),
        },
        // Absent in the draft means physical Mach, so the block is only
        // materialised once the operator actually touches it. The v4
        // reference speed default matches PILOT.CPP:194.
        ...(patch.surface_mach_coordinate
          ? {
              surface_mach_coordinate: {
                semantics:
                  profile.surface_mach_coordinate?.semantics ?? "physical_mach",
                reference_speed_mps:
                  profile.surface_mach_coordinate?.reference_speed_mps ?? 330,
                ...patch.surface_mach_coordinate,
              },
            }
          : {}),
      },
    },
  });
}

function replaceProfileActuator(kind: FrgActuatorModelDraft["kind"]): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  if (!current || !profile) return;
  const actuator_model: FrgActuatorModelDraft =
    kind === "second_order_delay"
      ? {
          kind,
          natural_frequency_rad_s: 70,
          damping_ratio: 0.7,
          rate_max_dps: 75,
          hard_stop_max_deg: 90,
          hard_stop_min_deg: -90,
          hard_stop_enabled: true,
          delay_steps: 0,
          terminal_delay_steps: 0,
          delay_buffer_size: 1,
          rate_limit_mode: "velocity_state",
          integration_mode: "zero_order_hold_per_update",
        }
      : {
          kind,
          tau_servo_s: 0.025,
          delta_max_deg: 15,
          delta_min_deg: -15,
          rate_max_dps: 300,
        };
  gnc.update({
    frgParams: {
      ...current,
      control_profile: { ...profile, actuator_model },
    },
  });
}

function updateProfileActuator(patch: Partial<FrgActuatorModelDraft>): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  const actuator = profile?.actuator_model;
  if (!current || !profile || !actuator) return;
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        actuator_model: {
          ...actuator,
          ...patch,
        } as FrgActuatorModelDraft,
      },
    },
  });
}

function updateOutputAllocation(
  patch: Partial<FrgOutputAllocationDraft>,
): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  const output = profile?.output_allocation;
  if (!current || !profile || !output) return;
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        output_allocation: { ...output, ...patch },
      },
    },
  });
}

function updateProfilePhase(
  phase: string,
  patch: Partial<FrgControlPhaseProfileDraft>,
): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  const page = profile?.phases[phase];
  if (!current || !profile || !page) return;
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        phases: {
          ...profile.phases,
          [phase]: { ...page, ...patch },
        },
      },
    },
  });
}

function updateProfileRateFilter(
  phase: string,
  patch: Partial<FrgControlPhaseProfileDraft["rate_filter"]>,
): void {
  const page = gnc.draft.frgParams?.control_profile?.phases[phase];
  if (!page) return;
  updateProfilePhase(phase, {
    rate_filter: { ...page.rate_filter, ...patch },
  });
}

function updateProfileFrame(
  phase: string,
  patch: Partial<FrgControlPhaseProfileDraft["frame"]>,
): void {
  const page = gnc.draft.frgParams?.control_profile?.phases[phase];
  if (!page) return;
  updateProfilePhase(phase, { frame: { ...page.frame, ...patch } });
}

function updateProfileInnerRate(
  phase: string,
  patch: Partial<FrgControlPhaseProfileDraft["inner_rate_integrator"]>,
): void {
  const page = gnc.draft.frgParams?.control_profile?.phases[phase];
  if (!page) return;
  updateProfilePhase(phase, {
    inner_rate_integrator: { ...page.inner_rate_integrator, ...patch },
  });
}

function updateProfileAccel(
  phase: string,
  patch: Partial<FrgControlPhaseProfileDraft["accel_feedback"]>,
): void {
  const page = gnc.draft.frgParams?.control_profile?.phases[phase];
  if (!page) return;
  updateProfilePhase(phase, {
    accel_feedback: { ...page.accel_feedback, ...patch },
  });
}

function updateProfileRoll(
  phase: string,
  key: keyof FrgControlPhaseProfileDraft["roll_loop"],
  value: number,
): void {
  const page = gnc.draft.frgParams?.control_profile?.phases[phase];
  if (!page) return;
  updateProfilePhase(phase, {
    roll_loop: { ...page.roll_loop, [key]: value },
  });
}

function addRegimeBand(phase: string, regime: FrgPressureRegime): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  if (!current || !profile) return;
  const phaseRegimes = profile.regime_gains[phase] ?? {};
  const bands = phaseRegimes[regime] ?? [];
  if (bands.length >= MAX_REGIME_Q_BANDS) return;
  const band: FrgPhaseGainsDraft = {
    form: "q_rational",
    q_floor_pa: phase === "boost_1" ? 300 : 10,
    q_min_pa: bands.length > 0 ? (bands[bands.length - 1]?.q_max_pa ?? 0) : 0,
    q_max_pa: 0,
  };
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        regime_gains: {
          ...profile.regime_gains,
          [phase]: {
            ...phaseRegimes,
            [regime]: [...bands, band],
          },
        },
      },
    },
  });
}

function updateRegimeBand(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  patch: Partial<FrgPhaseGainsDraft>,
): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  if (!current || !profile) return;
  const phaseRegimes = profile.regime_gains[phase] ?? {};
  const bands = [...(phaseRegimes[regime] ?? [])];
  if (!bands[index]) return;
  bands[index] = { ...bands[index], ...patch };
  gnc.update({
    frgParams: {
      ...current,
      control_profile: {
        ...profile,
        regime_gains: {
          ...profile.regime_gains,
          [phase]: { ...phaseRegimes, [regime]: bands },
        },
      },
    },
  });
}

function updateRegimeGainLimit(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawValue: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const limits = { ...(band.gain_max_abs ?? {}) };
  if (rawValue.trim() === "") {
    delete limits[gainName];
  } else {
    const value = Number(rawValue);
    if (!Number.isFinite(value) || value <= 0) return;
    limits[gainName] = value;
  }
  updateRegimeBand(phase, regime, index, {
    gain_max_abs: Object.keys(limits).length > 0 ? limits : undefined,
  });
}

function updateRegimeTransitionFrom(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawValue: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const transition = { ...(band.transition_from_explicit ?? {}) };
  const latchedScales = { ...(band.regime_entry_latched_scale ?? {}) };
  const crossLatches = { ...(band.regime_entry_latched_from ?? {}) };
  const priorEdgeTransitions = {
    ...(band.transition_from_previous_edge_source ?? {}),
  };
  if (rawValue.trim() === "") {
    delete transition[gainName];
  } else {
    const value = Number(rawValue);
    if (!Number.isFinite(value)) return;
    transition[gainName] = value;
    // A channel has one entry semantic: either ramp from an explicit K or
    // capture the previous K. Authoring one atomically clears the other.
    delete latchedScales[gainName];
    delete crossLatches[gainName];
    delete priorEdgeTransitions[gainName];
  }
  updateRegimeBand(phase, regime, index, {
    transition_from_explicit:
      Object.keys(transition).length > 0 ? transition : undefined,
    regime_entry_latched_scale:
      Object.keys(latchedScales).length > 0 ? latchedScales : undefined,
    regime_entry_latched_from:
      Object.keys(crossLatches).length > 0 ? crossLatches : undefined,
    transition_from_previous_edge_source:
      Object.keys(priorEdgeTransitions).length > 0
        ? priorEdgeTransitions
        : undefined,
  });
}

function updateRegimeEntryLatchedScale(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawValue: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const scales = { ...(band.regime_entry_latched_scale ?? {}) };
  const transition = { ...(band.transition_from_explicit ?? {}) };
  const blendFractions = {
    ...(band.transition_blend_max_fraction ?? {}),
  };
  const crossLatches = { ...(band.regime_entry_latched_from ?? {}) };
  const priorEdgeTransitions = {
    ...(band.transition_from_previous_edge_source ?? {}),
  };
  if (rawValue.trim() === "") {
    delete scales[gainName];
  } else {
    const value = Number(rawValue);
    if (!Number.isFinite(value)) return;
    scales[gainName] = value;
    delete transition[gainName];
    delete blendFractions[gainName];
    delete crossLatches[gainName];
    delete priorEdgeTransitions[gainName];
  }
  updateRegimeBand(phase, regime, index, {
    regime_entry_latched_scale:
      Object.keys(scales).length > 0 ? scales : undefined,
    transition_from_explicit:
      Object.keys(transition).length > 0 ? transition : undefined,
    transition_blend_max_fraction:
      Object.keys(blendFractions).length > 0 ? blendFractions : undefined,
    regime_entry_latched_from:
      Object.keys(crossLatches).length > 0 ? crossLatches : undefined,
    transition_from_previous_edge_source:
      Object.keys(priorEdgeTransitions).length > 0
        ? priorEdgeTransitions
        : undefined,
  });
}

function updateRegimeTransitionBlendMaxFraction(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawValue: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const fractions = { ...(band.transition_blend_max_fraction ?? {}) };
  const latchedScales = { ...(band.regime_entry_latched_scale ?? {}) };
  const crossLatches = { ...(band.regime_entry_latched_from ?? {}) };
  if (rawValue.trim() === "") {
    delete fractions[gainName];
  } else {
    const value = Number(rawValue);
    if (!Number.isFinite(value) || value <= 0 || value > 1) return;
    fractions[gainName] = value;
    delete latchedScales[gainName];
    delete crossLatches[gainName];
  }
  updateRegimeBand(phase, regime, index, {
    transition_blend_max_fraction:
      Object.keys(fractions).length > 0 ? fractions : undefined,
    regime_entry_latched_scale:
      Object.keys(latchedScales).length > 0 ? latchedScales : undefined,
    regime_entry_latched_from:
      Object.keys(crossLatches).length > 0 ? crossLatches : undefined,
  });
}

function updateRegimeTransitionPreviousEdgeSource(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawSource: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const contracts = {
    ...(band.transition_from_previous_edge_source ?? {}),
  };
  const explicitTransitions = { ...(band.transition_from_explicit ?? {}) };
  const simpleLatches = { ...(band.regime_entry_latched_scale ?? {}) };
  const crossLatches = { ...(band.regime_entry_latched_from ?? {}) };
  if (rawSource === "") {
    delete contracts[gainName];
  } else if (PROFILE_GAIN_NAMES.includes(rawSource as ProfileGainName)) {
    contracts[gainName] = {
      source_channel: rawSource as ProfileGainName,
      scale: contracts[gainName]?.scale ?? 1,
    };
    delete explicitTransitions[gainName];
    delete simpleLatches[gainName];
    delete crossLatches[gainName];
  } else {
    return;
  }
  updateRegimeBand(phase, regime, index, {
    transition_from_previous_edge_source:
      Object.keys(contracts).length > 0 ? contracts : undefined,
    transition_from_explicit:
      Object.keys(explicitTransitions).length > 0
        ? explicitTransitions
        : undefined,
    regime_entry_latched_scale:
      Object.keys(simpleLatches).length > 0 ? simpleLatches : undefined,
    regime_entry_latched_from:
      Object.keys(crossLatches).length > 0 ? crossLatches : undefined,
  });
}

function updateRegimeTransitionPreviousEdgeScale(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawScale: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  const existing = band?.transition_from_previous_edge_source?.[gainName];
  if (!band || !existing || rawScale.trim() === "") return;
  const scale = Number(rawScale);
  if (!Number.isFinite(scale)) return;
  const contracts = {
    ...(band.transition_from_previous_edge_source ?? {}),
  };
  contracts[gainName] = { ...existing, scale };
  updateRegimeBand(phase, regime, index, {
    transition_from_previous_edge_source: contracts,
  });
}

function updateRegimeEntryLatchedSource(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawSource: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  if (!band) return;
  const contracts = { ...(band.regime_entry_latched_from ?? {}) };
  const simpleLatches = { ...(band.regime_entry_latched_scale ?? {}) };
  const transitions = { ...(band.transition_from_explicit ?? {}) };
  const fractions = { ...(band.transition_blend_max_fraction ?? {}) };
  const priorEdgeTransitions = {
    ...(band.transition_from_previous_edge_source ?? {}),
  };
  if (rawSource === "") {
    delete contracts[gainName];
  } else if (PROFILE_GAIN_NAMES.includes(rawSource as ProfileGainName)) {
    contracts[gainName] = {
      source_channel: rawSource as ProfileGainName,
      scale: contracts[gainName]?.scale ?? 1,
    };
    delete simpleLatches[gainName];
    delete transitions[gainName];
    delete fractions[gainName];
    delete priorEdgeTransitions[gainName];
  } else {
    return;
  }
  updateRegimeBand(phase, regime, index, {
    regime_entry_latched_from:
      Object.keys(contracts).length > 0 ? contracts : undefined,
    regime_entry_latched_scale:
      Object.keys(simpleLatches).length > 0 ? simpleLatches : undefined,
    transition_from_explicit:
      Object.keys(transitions).length > 0 ? transitions : undefined,
    transition_blend_max_fraction:
      Object.keys(fractions).length > 0 ? fractions : undefined,
    transition_from_previous_edge_source:
      Object.keys(priorEdgeTransitions).length > 0
        ? priorEdgeTransitions
        : undefined,
  });
}

function updateRegimeEntryLatchedSourceScale(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  rawScale: string,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  const existing = band?.regime_entry_latched_from?.[gainName];
  if (!band || !existing || rawScale.trim() === "") return;
  const scale = Number(rawScale);
  if (!Number.isFinite(scale)) return;
  const contracts = { ...(band.regime_entry_latched_from ?? {}) };
  contracts[gainName] = { ...existing, scale };
  updateRegimeBand(phase, regime, index, {
    regime_entry_latched_from: contracts,
  });
}

/**
 * Keep an earlier snapshot instead of re-capturing at this edge.
 *
 * Some source laws freeze one value and re-scale it across several later
 * pages: Raj captures `K_p_integ_acc11` in Boost-1 pre-peak (PILOT.CPP:317),
 * then applies ×0.5 in Boost-1 post-peak and ×1.205 / ×2.905 across Boost-2
 * (PILOT.CPP:345, :470-472). Re-capturing at the Boost-2 edge would square the
 * ×0.5, and the only alternative is freezing a trajectory-specific literal
 * into the catalog — which is what this control exists to avoid (Rule #37).
 */
function updateRegimeEntryLatchedRetain(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
  gainName: ProfileGainName,
  retain: boolean,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      index
    ];
  const existing = band?.regime_entry_latched_from?.[gainName];
  if (!band || !existing) return;
  const contracts = { ...(band.regime_entry_latched_from ?? {}) };
  contracts[gainName] = { ...existing, retain_previous_snapshot: retain };
  updateRegimeBand(phase, regime, index, {
    regime_entry_latched_from: contracts,
  });
}

function removeRegimeBand(
  phase: string,
  regime: FrgPressureRegime,
  index: number,
): void {
  const current = gnc.draft.frgParams;
  const profile = current?.control_profile;
  if (!current || !profile) return;
  const phaseRegimes = profile.regime_gains[phase] ?? {};
  const bands = [...(phaseRegimes[regime] ?? [])];
  // Every reachable pressure state keeps at least one explicit page. Removing
  // the last page would make the runtime fall back to the old phase schedule.
  if (bands.length <= 1) return;
  bands.splice(index, 1);
  const nextPhaseRegimes = { ...phaseRegimes };
  if (bands.length > 0) nextPhaseRegimes[regime] = bands;
  else delete nextPhaseRegimes[regime];
  const nextRegimes = { ...profile.regime_gains };
  if (Object.keys(nextPhaseRegimes).length > 0)
    nextRegimes[phase] = nextPhaseRegimes;
  else delete nextRegimes[phase];
  gnc.update({
    frgParams: {
      ...current,
      control_profile: { ...profile, regime_gains: nextRegimes },
    },
  });
}

function addGainSurface(
  phase: string,
  regime: FrgPressureRegime,
  bandIndex: number,
  gainName: (typeof PROFILE_GAIN_NAMES)[number],
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      bandIndex
    ];
  if (!band) return;
  updateRegimeBand(phase, regime, bandIndex, {
    gain_surfaces: {
      ...(band.gain_surfaces ?? {}),
      [gainName]: {
        mach_axis: [0, 1],
        altitude_axis_m: [0, 1000],
        values: [0, 0, 0, 0],
        output_scale: 1,
      },
    },
  });
}

function updateGainSurface(
  phase: string,
  regime: FrgPressureRegime,
  bandIndex: number,
  gainName: (typeof PROFILE_GAIN_NAMES)[number],
  field: "mach_axis" | "altitude_axis_m" | "values" | "output_scale",
  value: number[] | number,
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      bandIndex
    ];
  const surface = band?.gain_surfaces?.[gainName];
  if (!band || !surface) return;
  updateRegimeBand(phase, regime, bandIndex, {
    gain_surfaces: {
      ...(band.gain_surfaces ?? {}),
      [gainName]: { ...surface, [field]: value },
    },
  });
}

function removeGainSurface(
  phase: string,
  regime: FrgPressureRegime,
  bandIndex: number,
  gainName: (typeof PROFILE_GAIN_NAMES)[number],
): void {
  const band =
    gnc.draft.frgParams?.control_profile?.regime_gains[phase]?.[regime]?.[
      bandIndex
    ];
  if (!band?.gain_surfaces) return;
  const next = { ...band.gain_surfaces };
  delete next[gainName];
  updateRegimeBand(phase, regime, bandIndex, {
    gain_surfaces: Object.keys(next).length > 0 ? next : undefined,
  });
}

function surfaceGainNames(
  band: FrgPhaseGainsDraft,
): Array<(typeof PROFILE_GAIN_NAMES)[number]> {
  return PROFILE_GAIN_NAMES.filter(
    (name) => band.gain_surfaces?.[name] != null,
  );
}

function updateAccelFeedback(patch: Partial<FrgAccelFeedbackDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgAccelFeedbackDraft = current.accel_feedback ?? {
    ...ACCEL_FEEDBACK_NEUTRAL,
  };
  gnc.update({
    frgParams: { ...current, accel_feedback: { ...base, ...patch } },
  });
}

// v4 terminal glide-cruise (control_altitude + homing_phase). Neutral base =
// INACTIVE (cruise_altitude_m = 0 AND homing_range_m = 0) ⇒ Terminal = biased-PN,
// bit-identical until the operator authors BOTH an altitude and a hand-off range.
const GLIDE_CRUISE_NEUTRAL: FrgGlideCruiseDraft = {
  cruise_altitude_m: 0,
  homing_range_m: 0,
  k_alt: 0.05,
  k_alt_rate: 0.075,
  accel_limit_g: 17.5,
  blend_s: 3.0,
};

function updateGlideCruise(patch: Partial<FrgGlideCruiseDraft>): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgGlideCruiseDraft = current.glide_cruise ?? {
    ...GLIDE_CRUISE_NEUTRAL,
  };
  gnc.update({
    frgParams: { ...current, glide_cruise: { ...base, ...patch } },
  });
}

// v4 PILOT per-phase saturation. Each phase retains its own page; editing a
// catalog-derived page must never flatten the verified per-phase divergence.
// The q̄-slopes are in Pa (v4's q is a scaled pressure).

const SATURATION_PAGE_NEUTRAL: FrgSaturationPageDraft = {
  cmd_pitch_bias_rad: 0,
  cmd_pitch_slope_rad_per_pa: 0,
  cmd_yaw_bias_rad: 0,
  cmd_yaw_slope_rad_per_pa: 0,
  cmd_lowq_qbar_pa: 0,
  cmd_lowq_pitch_mult: 1,
  integ_pitch_lowq_limit: 0,
  roll_sat_bias_rad: 0,
  roll_sat_slope_rad_per_pa: 0,
  roll_sat_cap_rad: 0,
  integ_pitch_limit: 0,
  integ_yaw_limit: 0,
  integ_reset: "free",
};

// The rail-selected phase is the exact page being authored.
const satUniform = computed<FrgSaturationPageDraft>(() => ({
  ...SATURATION_PAGE_NEUTRAL,
  ...(expandedPhase.value
    ? gnc.draft.frgParams?.saturation?.phases?.[expandedPhase.value]
    : {}),
}));

function updateSaturation(patch: Partial<FrgSaturationPageDraft>): void {
  const current = gnc.draft.frgParams;
  const phase = expandedPhase.value;
  if (!current || !phase) return;
  const base: FrgSaturationDraft = current.saturation ?? {
    departure_roll_rate_rad_s: 0,
    departure_roll_fin_rad: 0,
  };
  const page: FrgSaturationPageDraft = {
    ...SATURATION_PAGE_NEUTRAL,
    ...(base.phases?.[phase] ?? {}),
    ...patch,
  };
  gnc.update({
    frgParams: {
      ...current,
      saturation: {
        ...base,
        phases: { ...(base.phases ?? {}), [phase]: page },
      },
    },
  });
}

function updateDeparture(
  patch: Partial<
    Pick<
      FrgSaturationDraft,
      "departure_roll_rate_rad_s" | "departure_roll_fin_rad"
    >
  >,
): void {
  const current = gnc.draft.frgParams;
  if (!current) return;
  const base: FrgSaturationDraft = current.saturation ?? {
    departure_roll_rate_rad_s: 0,
    departure_roll_fin_rad: 0,
  };
  gnc.update({
    frgParams: { ...current, saturation: { ...base, ...patch } },
  });
}

function parseNumArray(s: string): number[] {
  return s
    .split(",")
    .map((v) => parseFloat(v.trim()))
    .filter((v) => !isNaN(v));
}

function fmtArr(arr: number[] | undefined): string {
  return formatExactNumberArray(arr);
}

// ── Catalog fetch ──
const schedule = ref<FrgSchedule | null>(null);
const catalogControlProfile = ref<FrgCausalControlProfileDraft | null>(null);
const catalogTerminal = ref<FrgTerminalDraft | null>(null);
const catalogSaturation = ref<FrgSaturationDraft | null>(null);
const baselineError = ref<string | null>(null);
const loading = ref(false);
const error = ref<Error | null>(null);
let _epoch = 0;

async function load(): Promise<void> {
  const id = presetId.value;
  const epoch = ++_epoch;
  if (id === null || !isFusedReserve.value) {
    schedule.value = null;
    catalogControlProfile.value = null;
    catalogTerminal.value = null;
    catalogSaturation.value = null;
    loading.value = false;
    error.value = null;
    return;
  }
  loading.value = true;
  error.value = null;
  try {
    const props = await fetchRocketProperties(id);
    if (epoch !== _epoch) return;
    schedule.value = props.frg_gain_schedule ?? null;
    catalogControlProfile.value = props.frg_control_profile ?? null;
    catalogTerminal.value = props.frg_terminal_guidance ?? null;
    catalogSaturation.value = props.frg_saturation ?? null;
    if (
      expandedPhase.value === null ||
      !PHASE_ORDER.value.includes(expandedPhase.value)
    ) {
      expandedPhase.value = PHASE_ORDER.value.includes("terminal")
        ? "terminal"
        : PHASE_ORDER.value[0]!;
    }
  } catch (err) {
    if (epoch !== _epoch) return;
    error.value = err instanceof Error ? err : new Error(String(err));
    schedule.value = null;
    catalogControlProfile.value = null;
    catalogTerminal.value = null;
    catalogSaturation.value = null;
  } finally {
    if (epoch === _epoch) loading.value = false;
  }
}

watch([presetId, isFusedReserve], () => void load(), { immediate: true });
watch([expandedPhase, loading], ([key, isLoading]) => {
  if (!isLoading) void revealSelectedPhase(key);
});

const catalogBaselineAvailable = computed(
  () =>
    catalogControlProfile.value !== null &&
    catalogTerminal.value !== null &&
    catalogSaturation.value !== null &&
    (catalogControlProfile.value.enabled || schedule.value !== null),
);

function useCatalogBaseline(): void {
  baselineError.value = null;
  try {
    const baseline = buildFrgCatalogBaseline(
      {
        frg_gain_schedule: schedule.value,
        frg_control_profile: catalogControlProfile.value,
        frg_terminal_guidance: catalogTerminal.value,
        frg_saturation: catalogSaturation.value,
      },
      gnc.draft.frgParams,
    );
    gnc.update({ frgParams: baseline });
    selectPhase(
      PHASE_ORDER.value.includes("terminal")
        ? "terminal"
        : PHASE_ORDER.value[0]!,
    );
  } catch (err) {
    baselineError.value =
      err instanceof Error
        ? err.message
        : `Catalog baseline failed: ${String(err)}`;
  }
}

// ── Catalog display ──
interface PhaseRow {
  key: string;
  label: string;
  form: string;
  gains: { name: string; g: FrgGainRational | null }[];
}

const rows = computed<PhaseRow[]>(() => {
  const s = schedule.value;
  if (!s) return [];
  const out: PhaseRow[] = [];
  for (const key of PHASE_ORDER.value) {
    const page: FrgPhase | undefined = s.phases[key];
    if (!page) continue;
    out.push({
      key,
      label: PHASE_LABEL[key] ?? key,
      form: page.form,
      gains: [
        { name: "k_att", g: page.k_att },
        { name: "k_rate", g: page.k_rate },
        { name: "k_int", g: page.k_int },
        { name: "k_roll", g: page.k_roll },
      ],
    });
  }
  return out;
});

const selectedCatalogRow = computed<PhaseRow | null>(() => {
  const key = expandedPhase.value;
  if (!key) return null;
  const row = rows.value.find((candidate) => candidate.key === key);
  if (row) return row;
  if (
    catalogControlProfile.value ||
    catalogTerminal.value ||
    catalogSaturation.value
  ) {
    return {
      key,
      label: PHASE_LABEL[key] ?? key,
      form: "none",
      gains: GAIN_NAMES.map((name) => ({ name, g: null })),
    };
  }
  return null;
});
const selectedCatalogPhaseProfile = computed(() => {
  const key = expandedPhase.value;
  return key ? (catalogControlProfile.value?.phases[key] ?? null) : null;
});
const selectedCatalogRegimes = computed(() => {
  const key = expandedPhase.value;
  if (!key) return [];
  const regimes = catalogControlProfile.value?.regime_gains[key];
  if (!regimes) return [];
  return Object.entries(regimes)
    .filter((entry): entry is [string, FrgPhaseGainsDraft[]] =>
      Array.isArray(entry[1]),
    )
    .map(([name, bands]) => ({ name, bands }));
});
const selectedCatalogSaturation = computed(() => {
  const key = expandedPhase.value;
  return key ? (catalogSaturation.value?.phases?.[key] ?? null) : null;
});

function transitionFactCount(page: FrgPhaseGainsDraft): number {
  return (
    Object.keys(page.gain_max_abs ?? {}).length +
    Object.keys(page.regime_entry_latched_scale ?? {}).length +
    Object.keys(page.transition_blend_max_fraction ?? {}).length +
    Object.keys(page.transition_from_previous_edge_source ?? {}).length +
    Object.keys(page.regime_entry_latched_from ?? {}).length +
    (page.transition_time_origin === "previous_sample_boundary" ? 1 : 0)
  );
}

function bandPolicyFacts(page: FrgPhaseGainsDraft): string[] {
  const facts: string[] = [];
  for (const [channel, maximum] of Object.entries(page.gain_max_abs ?? {})) {
    facts.push(`|${channel}| ≤ ${fmt(maximum)}`);
  }
  for (const [channel, scale] of Object.entries(
    page.regime_entry_latched_scale ?? {},
  )) {
    facts.push(`${channel} ← previous K × ${fmt(scale)}`);
  }
  for (const [channel, fraction] of Object.entries(
    page.transition_blend_max_fraction ?? {},
  )) {
    facts.push(
      `${channel} → ${fmt(fraction * 100)}% / ${fmt(page.transition_blend_s ?? 0)} s`,
    );
  }
  for (const [channel, contract] of Object.entries(
    page.transition_from_previous_edge_source ?? {},
  )) {
    facts.push(
      `${channel} ← edge ${contract.source_channel} × ${fmt(contract.scale)}`,
    );
  }
  for (const [channel, contract] of Object.entries(
    page.regime_entry_latched_from ?? {},
  )) {
    facts.push(
      `${channel} ← previous ${contract.source_channel} × ${fmt(contract.scale)}`,
    );
  }
  if (page.transition_time_origin === "previous_sample_boundary") {
    facts.push("clock ← previous sample");
  }
  return facts;
}

function bandPressureLabel(page: FrgPhaseGainsDraft): string {
  const minimum = page.q_min_pa ?? 0;
  const maximum = page.q_max_pa ?? 0;
  return `${fmt(minimum)}–${maximum > 0 ? fmt(maximum) : "∞"} Pa`;
}

// ── Generation-status indicator (Rule #36/#38 honest source disclosure) ──
// Control gains remain vehicle/operator policy. Mission reference tables are
// different: Page 2.9 generates and atomically adopts attitude + lateral data,
// and the server accepts them only when they match that signed package exactly.
// This card therefore reports their activation independently and never offers a
// second hand-authored table path.
type FrgTableSource = "generated" | "catalog" | "operator" | "empty" | "none";

const gainsSource = computed<FrgTableSource>(() => {
  if (draftActive.value) return "operator";
  if (schedule.value && rows.value.length > 0) return "catalog";
  return "empty";
});
const causalProfileSource = computed<FrgTableSource>(() => {
  if (gnc.draft.frgParams?.control_profile) return "operator";
  if (catalogControlProfile.value?.enabled) return "catalog";
  return "empty";
});
const terminalSource = computed<FrgTableSource>(() => {
  if (draftTerminal.value) return "operator";
  if (catalogTerminal.value) return "catalog";
  return "empty";
});

function referenceComponentSource(
  component: "attitude_schedule" | "lateral_reference",
): FrgTableSource {
  const binding = gnc.draft.guidanceReferencePackage;
  return binding?.readyForGuidanceReplay === true &&
    binding.appliedComponents.includes(component)
    ? "generated"
    : "none";
}

const attitudeReferenceSource = computed<FrgTableSource>(() =>
  referenceComponentSource("attitude_schedule"),
);
const lateralReferenceSource = computed<FrgTableSource>(() =>
  referenceComponentSource("lateral_reference"),
);
const missionBurnoutReferenceActive = computed(
  () =>
    gnc.draft.guidanceReferencePackage?.appliedComponents.includes(
      "burnout_reference",
    ) === true &&
    gnc.draft.frgParams?.boost_burnout_reference_speed_mps != null,
);

const SOURCE_META: Record<FrgTableSource, { label: string; icon: Component }> =
  {
    generated: { label: "Active in GNC", icon: Sparkles },
    catalog: { label: "Catalog", icon: Database },
    operator: { label: "Operator", icon: PenLine },
    empty: { label: "Empty", icon: Ban },
    none: { label: "None", icon: Ban },
  };

function polyStr(c: number[]): string {
  const terms: string[] = [];
  c.forEach((ci, i) => {
    if (ci === 0) return;
    const p = i === 0 ? "" : i === 1 ? "·q̄" : `·q̄^${i}`;
    terms.push(`${fmt(ci)}${p}`);
  });
  return terms.length ? terms.join(" + ").replace(/\+ -/g, "− ") : "0";
}

function describeGain(g: FrgGainRational | null): {
  label: string;
  formula: string;
} {
  if (!g || g.num.length === 0 || g.num.every((x) => x === 0))
    return { label: "—", formula: "0" };
  const num = g.num;
  const den = g.den && g.den.length ? g.den : [1];
  const isQ = den.length === 2 && den[0] === 0 && den[1] === 1;
  if (isQ)
    return {
      label: "÷ q̄",
      formula:
        num.length === 1 ? `${fmt(num[0])} / q̄` : `(${polyStr(num)}) / q̄`,
    };
  if (den.length === 1) return { label: "constant", formula: polyStr(num) };
  if (den.length === 2 && den[1] === 1)
    return {
      label: `÷ (q̄${den[0] >= 0 ? "+" : "−"}${fmt(Math.abs(den[0]))})`,
      formula: `(${polyStr(num)}) / (${polyStr(den)})`,
    };
  return {
    label: "rational",
    formula: `(${polyStr(num)}) / (${polyStr(den)})`,
  };
}

function fmt(x: number): string {
  if (!Number.isFinite(x)) return "∞";
  if (x === 0) return "0";
  const a = Math.abs(x);
  if (a >= 1000 || a < 0.001) return x.toExponential(2);
  return String(Number(x.toFixed(4)));
}

function evalRational(g: FrgGainRational | null, q: number): number {
  if (!g || g.num.length === 0) return 0;
  const horner = (c: number[], x: number) =>
    c.reduceRight((acc, ci) => acc * x + ci, 0);
  const n = horner(g.num, q);
  const d = horner(g.den && g.den.length ? g.den : [1], q);
  return Math.abs(d) > 1e-12 ? n / d : 0;
}

const Q_SWEEP: number[] = Array.from(
  { length: 24 },
  (_, i) => 10 * Math.pow(10, (4 * i) / 23),
);

function sparkline(g: FrgGainRational | null): string {
  if (!g || g.num.length === 0) return "";
  const ys = Q_SWEEP.map((q) => Math.abs(evalRational(g, q)));
  const max = Math.max(...ys, 1e-12);
  const W = 96;
  const H = 22;
  const pts = ys.map((y, i) => {
    const x = (i / (ys.length - 1)) * W;
    const yy = H - (y / max) * (H - 2) - 1;
    return `${x.toFixed(1)},${yy.toFixed(1)}`;
  });
  return pts.join(" ");
}
</script>

<template>
  <section
    v-if="isFusedReserve"
    class="frg-sched"
    data-testid="frg-gain-schedule-card"
    data-rule94-surface="frg-gain-schedule-card"
    aria-label="Fused Reserve gain schedule"
  >
    <header class="frg-sched__head">
      <SlidersHorizontal
        class="frg-sched__icon"
        :size="15"
        aria-hidden="true"
      />
      <h4 class="frg-sched__title">Fused Reserve — gain schedule</h4>
      <button
        v-if="draftActive && !props.readOnly"
        type="button"
        class="frg-sched__clear-btn"
        title="Clear operator gains"
        @click="clearSchedule"
      >
        <Trash2 :size="12" aria-hidden="true" /> Clear
      </button>
    </header>

    <!-- ═══ Generation-status indicator (source provenance) ═══ -->
    <div class="frg-sched__status" data-testid="frg-sched-status">
      <span class="frg-status">
        <span class="frg-status__key">Control gains</span>
        <span
          class="frg-status__badge"
          :data-source="gainsSource"
          :data-testid="`frg-status-gains-${gainsSource}`"
        >
          <component
            :is="SOURCE_META[gainsSource].icon"
            :size="11"
            aria-hidden="true"
          />
          {{ SOURCE_META[gainsSource].label }}
        </span>
      </span>
      <span class="frg-status">
        <span class="frg-status__key">Launch / q-history / frames</span>
        <span
          class="frg-status__badge"
          :data-source="causalProfileSource"
          :data-testid="`frg-status-causal-${causalProfileSource}`"
        >
          <component
            :is="SOURCE_META[causalProfileSource].icon"
            :size="11"
            aria-hidden="true"
          />
          {{ SOURCE_META[causalProfileSource].label }}
        </span>
      </span>
      <span class="frg-status">
        <span class="frg-status__key">Terminal law / q̄ envelope</span>
        <span
          class="frg-status__badge"
          :data-source="terminalSource"
          :data-testid="`frg-status-terminal-${terminalSource}`"
        >
          <component
            :is="SOURCE_META[terminalSource].icon"
            :size="11"
            aria-hidden="true"
          />
          {{ SOURCE_META[terminalSource].label }}
        </span>
      </span>
      <span class="frg-status">
        <span class="frg-status__key">Attitude reference (tetac/psic)</span>
        <span
          class="frg-status__badge"
          :data-source="attitudeReferenceSource"
          :data-testid="`frg-status-attitude-${attitudeReferenceSource}`"
        >
          <component
            :is="SOURCE_META[attitudeReferenceSource].icon"
            :size="11"
            aria-hidden="true"
          />
          {{ SOURCE_META[attitudeReferenceSource].label }}
        </span>
      </span>
      <span class="frg-status">
        <span class="frg-status__key">Lateral reference (zm)</span>
        <span
          class="frg-status__badge"
          :data-source="lateralReferenceSource"
          :data-testid="`frg-status-lateral-${lateralReferenceSource}`"
        >
          <component
            :is="SOURCE_META[lateralReferenceSource].icon"
            :size="11"
            aria-hidden="true"
          />
          {{ SOURCE_META[lateralReferenceSource].label }}
        </span>
      </span>
    </div>

    <div
      v-if="(schedule || catalogControlProfile) && !draftActive"
      class="frg-baseline"
      :data-state="props.readOnly ? 'locked' : 'fork'"
      data-testid="frg-catalog-baseline"
    >
      <div class="frg-baseline__copy">
        <LockKeyhole v-if="props.readOnly" :size="13" aria-hidden="true" />
        <PenLine v-else :size="13" aria-hidden="true" />
        <span>
          <strong>{{
            props.readOnly
              ? "Locked catalog reference"
              : "Editable catalog-backed fork"
          }}</strong>
          {{
            props.readOnly
              ? "— inspect the effective policy by phase."
              : "— copy the complete vehicle policy before tuning."
          }}
        </span>
      </div>
      <button
        v-if="!props.readOnly"
        type="button"
        class="frg-sched__init-btn frg-sched__init-btn--baseline"
        data-testid="frg-use-catalog-baseline"
        :disabled="!catalogBaselineAvailable"
        @click="useCatalogBaseline"
      >
        Use catalog as editable baseline
        <ArrowRight :size="12" aria-hidden="true" />
      </button>
      <p
        v-if="!props.readOnly && !catalogBaselineAvailable"
        class="frg-baseline__blocked"
        data-testid="frg-catalog-baseline-incomplete"
      >
        Baseline unavailable: the catalog must provide an active causal gain
        profile (or a legacy gain schedule when causal control is disabled),
        terminal guidance, and saturation as one atomic policy.
      </p>
    </div>
    <p
      v-if="baselineError"
      class="frg-sched__error"
      role="alert"
      data-testid="frg-catalog-baseline-error"
    >
      <AlertTriangle :size="13" aria-hidden="true" /> {{ baselineError }}
    </p>

    <nav
      v-if="
        (draftActive ||
          rows.length > 0 ||
          catalogControlProfile ||
          catalogTerminal ||
          catalogSaturation) &&
        !loading
      "
      class="frg-phase-rail"
      aria-label="Fused Reserve flight phases"
      data-testid="frg-phase-rail"
    >
      <div class="frg-phase-rail__current" aria-live="polite">
        <span>Selected phase</span>
        <strong data-testid="frg-phase-rail-current">{{
          expandedPhase ? PHASE_LABEL[expandedPhase] : "—"
        }}</strong>
      </div>
      <div
        ref="phaseRail"
        class="frg-phase-rail__track"
        data-testid="frg-phase-rail-track"
      >
        <button
          v-for="(phaseKey, phaseIndex) in PHASE_ORDER"
          :key="phaseKey"
          type="button"
          class="frg-phase-rail__stop"
          :class="{ 'is-active': expandedPhase === phaseKey }"
          :aria-current="expandedPhase === phaseKey ? 'step' : undefined"
          :data-phase="phaseKey"
          @click="selectPhase(phaseKey)"
        >
          <span class="frg-phase-rail__index">{{
            String(phaseIndex + 1).padStart(2, "0")
          }}</span>
          <span class="frg-phase-rail__label">{{ PHASE_LABEL[phaseKey] }}</span>
        </button>
      </div>
    </nav>

    <article
      v-if="!draftActive && selectedCatalogRow"
      class="frg-phase-panel"
      :data-phase="selectedCatalogRow.key"
      data-testid="frg-catalog-phase-panel"
    >
      <header class="frg-phase-panel__head">
        <div>
          <span class="frg-phase-panel__eyebrow">Effective phase policy</span>
          <h5>{{ selectedCatalogRow.label }}</h5>
        </div>
        <span class="frg-status__badge" data-source="catalog">Catalog</span>
      </header>

      <section class="frg-phase-panel__section" data-section="guidance">
        <h6>Guidance</h6>
        <div
          v-if="selectedCatalogRow.key === 'terminal' && catalogTerminal"
          data-testid="frg-terminal-catalog"
        >
          <p>
            {{
              catalogTerminal.yaw_law === "los_rate"
                ? "Independent LOS-rate yaw"
                : "Proportional-navigation yaw"
            }}
            · impact {{ catalogTerminal.impact_angle_deg }}° · pitch
            {{ catalogTerminal.accel_limit_g }}g · yaw
            {{ catalogTerminal.yaw_accel_limit_g }}g
          </p>
          <p class="frg-phase-panel__meta">
            Pitch axis
            {{ catalogTerminal.pitch_axis ?? "unsigned_horizontal_magnitude" }}
            · pitch gate {{ catalogTerminal.pitch_gate ?? "none" }} · yaw gate
            {{ catalogTerminal.yaw_gate ?? "none" }} · gravity
            {{ catalogTerminal.gravity_compensation ?? "flight_path_cosine" }}
            <template v-if="catalogTerminal.yaw_law === 'los_rate'">
              · gain {{ catalogTerminal.yaw_los_rate_gain }} · sign
              {{ catalogTerminal.yaw_command_sign }}
            </template>
          </p>
          <p
            v-if="catalogTerminal.command_envelope"
            class="frg-phase-panel__meta"
          >
            q̄ envelope:
            {{ catalogTerminal.command_envelope.rising_q.length }} rising /
            {{ catalogTerminal.command_envelope.falling_q.length }} falling
            bands · floor {{ catalogTerminal.command_envelope.q_floor_pa }} Pa
          </p>
        </div>
        <p v-else>
          Mission tetac/psic/zm remain supplied by the adopted mission package;
          the vehicle catalog supplies control policy only.
        </p>
      </section>

      <section class="frg-phase-panel__section" data-section="control">
        <div class="frg-phase-panel__section-head">
          <h6>Control gains</h6>
          <span class="frg-sched__form-badge">{{
            selectedCatalogRow.form
          }}</span>
        </div>

        <div
          v-if="selectedCatalogRow.form === 'none'"
          class="frg-sched__neutral"
        >
          Neutral control command
        </div>
        <ul v-else class="frg-sched__gains">
          <li
            v-for="gain in selectedCatalogRow.gains"
            :key="gain.name"
            class="frg-sched__gain"
          >
            <span class="frg-sched__gain-name">{{ gain.name }}</span>
            <span class="frg-sched__gain-form">{{
              describeGain(gain.g).label
            }}</span>
            <code class="frg-sched__gain-formula">{{
              describeGain(gain.g).formula
            }}</code>
            <svg
              v-if="gain.g && gain.g.num.length"
              class="frg-sched__spark"
              viewBox="0 0 96 22"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <polyline
                :points="sparkline(gain.g)"
                fill="none"
                stroke="currentColor"
                stroke-width="1.2"
              />
            </svg>
          </li>
        </ul>
        <p v-if="selectedCatalogPhaseProfile" class="frg-phase-panel__meta">
          {{ selectedCatalogPhaseProfile.rate_filter.kind }} rate filter ·
          {{ selectedCatalogPhaseProfile.frame.rate_axis_convention }} ·
          inner-rate integrator
          {{ catalogInnerRateSummary }}
        </p>
      </section>

      <section
        class="frg-phase-panel__section"
        data-section="transitions"
        data-testid="frg-catalog-phase-transitions"
      >
        <div class="frg-phase-panel__section-head">
          <h6>Pressure regimes & transitions</h6>
          <span>{{ selectedCatalogRegimes.length }} regimes</span>
        </div>
        <div v-if="selectedCatalogRegimes.length" class="frg-regime-strip">
          <span
            v-for="regime in selectedCatalogRegimes"
            :key="regime.name"
            class="frg-regime-strip__item"
          >
            {{ regime.name }} · {{ regime.bands.length }}
            {{ regime.bands.length === 1 ? "band" : "bands" }}
          </span>
        </div>
        <p v-else class="frg-phase-panel__meta">No q̄ regime pages.</p>
        <details
          v-if="selectedCatalogRegimes.length"
          class="frg-policy-details"
        >
          <summary>Inspect band boundaries and causal policies</summary>
          <section
            v-for="regime in selectedCatalogRegimes"
            :key="regime.name"
            class="frg-policy-regime"
          >
            <h6>{{ regime.name }}</h6>
            <div
              v-for="(band, bandIndex) in regime.bands"
              :key="bandIndex"
              class="frg-policy-band"
              :data-band="bandIndex"
            >
              <span>Band {{ bandIndex + 1 }}</span>
              <code>{{ bandPressureLabel(band) }}</code>
              <span>{{ band.form }}</span>
              <span>{{ transitionFactCount(band) }} causal policies</span>
              <div
                v-if="bandPolicyFacts(band).length"
                class="frg-policy-band__facts"
              >
                <code
                  v-for="fact in bandPolicyFacts(band)"
                  :key="fact"
                  class="frg-policy-band__fact"
                >
                  {{ fact }}
                </code>
              </div>
            </div>
          </section>
        </details>
      </section>

      <section
        class="frg-phase-panel__section"
        data-section="limits"
        data-testid="frg-saturation-catalog"
      >
        <h6>Limits & anti-windup · {{ selectedCatalogRow.label }}</h6>
        <p v-if="selectedCatalogSaturation">
          Pitch {{ selectedCatalogSaturation.cmd_pitch_bias_rad }} +
          {{ selectedCatalogSaturation.cmd_pitch_slope_rad_per_pa }}·q̄ rad · yaw
          {{ selectedCatalogSaturation.cmd_yaw_bias_rad }} +
          {{ selectedCatalogSaturation.cmd_yaw_slope_rad_per_pa }}·q̄ rad
        </p>
        <p v-else class="frg-phase-panel__meta">
          No phase-specific clamp page.
        </p>
      </section>
    </article>

    <details
      v-if="!draftActive && (catalogControlProfile || catalogSaturation)"
      class="frg-global-context"
      data-testid="frg-causal-profile-catalog"
    >
      <summary>Global control context</summary>
      <div class="frg-global-context__grid">
        <template v-if="catalogControlProfile">
          <span>
            Launch hold
            {{ catalogControlProfile.launch_gate.max_hold_time_s }} s /
            {{ catalogControlProfile.launch_gate.max_hold_downrange_m }} m
          </span>
          <span>
            Pressure coordinate
            {{ catalogControlProfile.pressure_tracking.coordinate_semantics }}
          </span>
          <span
            v-if="catalogControlProfile.surface_mach_coordinate"
            data-testid="frg-surface-mach-coordinate-catalog"
          >
            Gain-surface Mach axis
            {{ catalogControlProfile.surface_mach_coordinate.semantics }}
            ({{
              catalogControlProfile.surface_mach_coordinate.reference_speed_mps
            }}
            m/s)
          </span>
          <span v-if="catalogControlProfile.actuator_model">
            Actuator {{ catalogControlProfile.actuator_model.kind }}
          </span>
          <span
            v-if="catalogControlProfile.output_allocation"
            data-testid="frg-output-allocation-catalog"
          >
            Output budget
            {{ catalogControlProfile.output_allocation.channel_budget_deg }}° ·
            fin cap {{ catalogControlProfile.output_allocation.fin_limit_deg }}°
          </span>
        </template>
        <div
          v-if="catalogSaturation"
          class="frg-global-context__departure"
          data-testid="frg-departure-guard-catalog"
        >
          <div class="frg-global-context__departure-head">
            <strong>Departure guard</strong>
            <span
              class="frg-status__badge"
              data-source="catalog"
              data-testid="frg-departure-guard-catalog-source"
            >
              Catalog
            </span>
          </div>
          <span>
            Roll rate {{ catalogSaturation.departure_roll_rate_rad_s }} rad/s ·
            roll fin {{ catalogSaturation.departure_roll_fin_rad }} rad
          </span>
        </div>
      </div>
    </details>

    <!-- ═══ EDITOR MODE (draft active — operator-authored gains) ═══ -->
    <fieldset
      v-if="draftActive"
      class="frg-editor-lock"
      :disabled="props.readOnly"
      data-testid="frg-draft-editor-fieldset"
    >
      <p
        v-if="props.readOnly"
        class="frg-sched__locked-notice"
        data-testid="frg-draft-signed-lock"
      >
        <LockKeyhole :size="13" aria-hidden="true" />
        Signed GNC values are active for simulation and immutable. Fork the GNC
        artifact before editing.
      </p>
      <p class="frg-sched__draft-notice">
        ✓ Operator-authored policy active — only the controls shown as active
        below are sent to the runtime.
      </p>

      <details
        class="frg-global-context frg-sched__editor"
        data-testid="frg-causal-profile-editor"
      >
        <summary>Global control context</summary>
        <p class="frg-field__hint">
          Vehicle-wide phase transition and upset-protection controls. These
          values do not belong to a single phase page.
        </p>
        <p
          v-if="causalProfileActive"
          class="frg-sched__authority-note"
          data-testid="frg-profile-control-authority"
        >
          The selected phase page owns body-rate filtering, roll control, and
          acceleration feedback. Legacy global fallbacks are hidden and are not
          sent to the runtime while this causal profile is enabled.
        </p>
        <div
          ref="globalAdvancedHost"
          class="frg-global-context__advanced"
        ></div>

        <template v-if="gnc.draft.frgParams?.control_profile">
          <h5>Causal control state machine</h5>
          <p class="frg-field__hint">
            Uses navigation-derived time/downrange, then selects gains by q̄
            history. It does not read simulator truth or mission reference
            tables.
          </p>
          <div class="frg-edit-grid">
            <label class="frg-field">
              <span class="frg-field__label">Launch distance metric</span>
              <select
                class="frg-field__input"
                :value="
                  gnc.draft.frgParams.control_profile.launch_gate
                    .distance_metric
                "
                @change="
                  updateCausalProfile({
                    launch_gate: {
                      distance_metric: ($event.target as HTMLSelectElement)
                        .value as FrgCausalControlProfileDraft['launch_gate']['distance_metric'],
                    },
                  })
                "
              >
                <option value="planar_distance">
                  Horizontal planar distance
                </option>
                <option value="firing_frame_longitudinal">
                  Fixed firing-frame longitudinal
                </option>
              </select>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Launch hold (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="0.01"
                :value="
                  gnc.draft.frgParams.control_profile.launch_gate
                    .max_hold_time_s
                "
                @change="
                  updateCausalProfile({
                    launch_gate: {
                      max_hold_time_s: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Release downrange (m)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="1"
                :value="
                  gnc.draft.frgParams.control_profile.launch_gate
                    .max_hold_downrange_m
                "
                @change="
                  updateCausalProfile({
                    launch_gate: {
                      max_hold_downrange_m: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label"
                >Blend gains after launch release</span
              >
              <input
                class="frg-field__input"
                data-testid="frg-launch-release-blend"
                type="checkbox"
                :checked="
                  gnc.draft.frgParams.control_profile.launch_gate
                    .blend_gains_from_neutral_on_release
                "
                @change="
                  updateCausalProfile({
                    launch_gate: {
                      blend_gains_from_neutral_on_release: (
                        $event.target as HTMLInputElement
                      ).checked,
                    },
                  })
                "
              />
              <span class="frg-field__hint">
                Off applies the selected low-q page immediately; on blends from
                neutral using the page transition time.
              </span>
            </label>
            <label class="frg-field">
              <span class="frg-field__label"
                >Controller pressure coordinate</span
              >
              <select
                class="frg-field__select"
                data-testid="frg-pressure-coordinate"
                :value="
                  gnc.draft.frgParams.control_profile.pressure_tracking
                    .coordinate_semantics
                "
                @change="
                  updateCausalProfile({
                    pressure_tracking: {
                      coordinate_semantics: ($event.target as HTMLSelectElement)
                        .value as FrgCausalControlProfileDraft['pressure_tracking']['coordinate_semantics'],
                    },
                  })
                "
              >
                <option value="physical_dynamic_pressure">
                  Physical dynamic pressure (plant air data)
                </option>
                <option value="recovered_v4_controller_coordinate">
                  Recovered Raj v4 controller coordinate
                </option>
              </select>
              <span class="frg-field__hint">
                Physical q̄ is the normal default. The recovered coordinate
                reproduces PILOT.CPP::DynPress only inside fused-reserve mode
                and does not change the primary GNC.
              </span>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Gain-surface Mach coordinate</span>
              <select
                class="frg-field__select"
                data-testid="frg-surface-mach-coordinate"
                :value="
                  gnc.draft.frgParams.control_profile.surface_mach_coordinate
                    ?.semantics ?? 'physical_mach'
                "
                @change="
                  updateCausalProfile({
                    surface_mach_coordinate: {
                      semantics: ($event.target as HTMLSelectElement)
                        .value as NonNullable<
                        FrgCausalControlProfileDraft['surface_mach_coordinate']
                      >['semantics'],
                    },
                  })
                "
              >
                <option value="physical_mach">Physical Mach (air data)</option>
                <option value="recovered_v4_fixed_reference_speed">
                  Recovered Raj v4 fixed reference speed (Vm / 330)
                </option>
              </select>
              <span class="frg-field__hint">
                Which coordinate the gain-surface Mach axes are authored in. Raj
                v4 does not model Mach: PILOT.CPP:194 indexes by Vm/330 and its
                Mach_table is copied verbatim into those axes, so the two
                readings pick different cells from identical numbers. Measured
                cost of reading it wrong on BL5T1: 92.7% error on the terminal
                inner rate gain.
              </span>
            </label>
            <label
              v-if="
                gnc.draft.frgParams.control_profile.surface_mach_coordinate
                  ?.semantics === 'recovered_v4_fixed_reference_speed'
              "
              class="frg-field"
            >
              <span class="frg-field__label">Mach reference speed (m/s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                data-testid="frg-surface-mach-reference-speed"
                :value="
                  gnc.draft.frgParams.control_profile.surface_mach_coordinate
                    ?.reference_speed_mps ?? 330
                "
                @change="
                  updateCausalProfile({
                    surface_mach_coordinate: {
                      reference_speed_mps: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
              <span class="frg-field__hint">
                PILOT.CPP:194 uses a fixed 330 m/s. This is a source constant,
                not a tuning parameter.
              </span>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">General q̄ floor (Pa)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                :value="
                  gnc.draft.frgParams.control_profile.pressure_tracking
                    .q_floor_pa
                "
                @change="
                  updateCausalProfile({
                    pressure_tracking: {
                      q_floor_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Boost-1 q̄ floor (Pa)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                :value="
                  gnc.draft.frgParams.control_profile.pressure_tracking
                    .boost1_q_floor_pa
                "
                @change="
                  updateCausalProfile({
                    pressure_tracking: {
                      boost1_q_floor_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Low/high-q̄ split (Pa)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                :value="
                  gnc.draft.frgParams.control_profile.pressure_tracking
                    .boost_low_q_threshold_pa
                "
                @change="
                  updateCausalProfile({
                    pressure_tracking: {
                      boost_low_q_threshold_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    },
                  })
                "
              />
            </label>
          </div>

          <h5>Phase-machine thresholds (v4 M_stage)</h5>
          <p class="frg-field__hint">
            These decide <em>when</em> each phase ends, i.e. which per-phase
            gain page is live at a given mission time. Inactive unless
            <code>Boost-1 end &gt; 0</code> and
            <code>Sustain end &gt; Boost-1 end</code>; inactive falls back to
            the primary flight-phase estimator.
          </p>
          <p
            v-if="draftStageMachine && !stageMachineActive"
            class="frg-field__hint"
            data-testid="frg-stage-machine-inactive"
          >
            ⚠ Inactive — the reserve core is mapping the primary flight-phase
            estimator, not its own v4 M_stage clone.
          </p>
          <div v-if="draftStageMachine" class="frg-field-grid">
            <label class="frg-field">
              <span class="frg-field__label">Boost-1 end (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="0.1"
                data-testid="frg-stage-machine-t-boost1-end"
                :disabled="props.readOnly"
                :value="draftStageMachine.t_boost1_end_s"
                @change="
                  updateStageMachineNumber(
                    't_boost1_end_s',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Sustain (Boost-2) end (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="0.1"
                data-testid="frg-stage-machine-t-sustain-end"
                :disabled="props.readOnly"
                :value="draftStageMachine.t_sustain_end_s"
                @change="
                  updateStageMachineNumber(
                    't_sustain_end_s',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Terminal entry q̄ (Pa)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                data-testid="frg-stage-machine-terminal-qbar"
                :disabled="props.readOnly"
                :value="draftStageMachine.terminal_qbar_pa"
                @change="
                  updateStageMachineNumber(
                    'terminal_qbar_pa',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">In-atmosphere q̄ floor (Pa)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                :disabled="props.readOnly"
                :value="draftStageMachine.atmos_floor_qbar_pa"
                @change="
                  updateStageMachineNumber(
                    'atmos_floor_qbar_pa',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Guidance start gate (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="0.1"
                :disabled="props.readOnly"
                :value="draftStageMachine.guid_start_s"
                @change="
                  updateStageMachineNumber(
                    'guid_start_s',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Midcourse entry ramp (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                step="0.1"
                :disabled="props.readOnly"
                :value="draftStageMachine.midcourse_entry_command_ramp_s"
                @change="
                  updateStageMachineNumber(
                    'midcourse_entry_command_ramp_s',
                    ($event.target as HTMLInputElement).value,
                  )
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Pressure sample boundary</span>
              <select
                class="frg-field__select"
                data-testid="frg-stage-machine-pressure-boundary"
                :disabled="props.readOnly"
                :value="draftStageMachine.pressure_sample_boundary"
                @change="
                  updateStageMachine({
                    pressure_sample_boundary: (
                      $event.target as HTMLSelectElement
                    ).value as FrgStageMachineDraft['pressure_sample_boundary'],
                  })
                "
              >
                <option value="current_scheduler_tick">
                  current scheduler tick
                </option>
                <option value="previous_scheduler_tick">
                  previous scheduler tick (v4)
                </option>
              </select>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Actuator phase boundary</span>
              <select
                class="frg-field__select"
                data-testid="frg-stage-machine-actuator-boundary"
                :disabled="props.readOnly"
                :value="draftStageMachine.actuator_phase_boundary"
                @change="
                  updateStageMachine({
                    actuator_phase_boundary: (
                      $event.target as HTMLSelectElement
                    ).value as FrgStageMachineDraft['actuator_phase_boundary'],
                  })
                "
              >
                <option value="current_controller_tick">
                  current controller tick
                </option>
                <option value="previous_controller_tick">
                  previous controller tick (v4)
                </option>
              </select>
            </label>
          </div>

          <h5>Fused-reserve actuator plant</h5>
          <p class="frg-field__hint">
            This plant is applied only in fused-reserve mode. The primary
            separated GNC actuator remains unchanged.
          </p>
          <label class="frg-field">
            <span class="frg-field__label">Actuator model</span>
            <select
              class="frg-field__select"
              data-testid="frg-actuator-kind"
              :value="draftActuator?.kind ?? 'first_order'"
              @change="
                replaceProfileActuator(
                  ($event.target as HTMLSelectElement)
                    .value as FrgActuatorModelDraft['kind'],
                )
              "
            >
              <option value="first_order">First-order lag</option>
              <option value="second_order_delay">
                Second-order + FIFO delay
              </option>
            </select>
          </label>

          <div
            v-if="draftActuator?.kind === 'first_order'"
            class="frg-edit-grid"
            data-testid="frg-actuator-first-order"
          >
            <label class="frg-field">
              <span class="frg-field__label">τ servo (s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.000001"
                step="0.001"
                :value="draftActuator.tau_servo_s"
                @change="
                  updateProfileActuator({
                    tau_servo_s: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Rate limit (°/s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                step="1"
                :value="draftActuator.rate_max_dps"
                @change="
                  updateProfileActuator({
                    rate_max_dps: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Positive stop (°)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                max="90"
                step="1"
                :value="draftActuator.delta_max_deg"
                @change="
                  updateProfileActuator({
                    delta_max_deg: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Negative stop (°)</span>
              <input
                class="frg-field__input"
                type="number"
                min="-90"
                max="-0.001"
                step="1"
                :value="draftActuator.delta_min_deg"
                @change="
                  updateProfileActuator({
                    delta_min_deg: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
          </div>

          <div
            v-else-if="draftActuator?.kind === 'second_order_delay'"
            class="frg-edit-grid"
            data-testid="frg-actuator-second-order"
          >
            <label class="frg-field">
              <span class="frg-field__label">Natural frequency ωn (rad/s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                step="1"
                :value="draftActuator.natural_frequency_rad_s"
                @change="
                  updateProfileActuator({
                    natural_frequency_rad_s: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Damping ratio ζ</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                max="5"
                step="0.001"
                :value="draftActuator.damping_ratio"
                @change="
                  updateProfileActuator({
                    damping_ratio: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Rate limit (°/s)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                step="1"
                :value="draftActuator.rate_max_dps"
                @change="
                  updateProfileActuator({
                    rate_max_dps: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Normal FIFO tap</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                max="255"
                step="1"
                :value="draftActuator.delay_steps"
                @change="
                  updateProfileActuator({
                    delay_steps: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Terminal FIFO tap</span>
              <input
                class="frg-field__input"
                type="number"
                min="0"
                max="255"
                step="1"
                :value="draftActuator.terminal_delay_steps"
                @change="
                  updateProfileActuator({
                    terminal_delay_steps: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">FIFO size</span>
              <input
                class="frg-field__input"
                type="number"
                min="1"
                max="256"
                step="1"
                :value="draftActuator.delay_buffer_size"
                @change="
                  updateProfileActuator({
                    delay_buffer_size: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Rate-limit equation</span>
              <select
                class="frg-field__select"
                :value="draftActuator.rate_limit_mode"
                @change="
                  updateProfileActuator({
                    rate_limit_mode: ($event.target as HTMLSelectElement)
                      .value as 'velocity_state' | 'position_derivative',
                  })
                "
              >
                <option value="velocity_state">Clip velocity state</option>
                <option value="position_derivative">
                  Clip position derivative
                </option>
              </select>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Servo/FIFO integration</span>
              <select
                class="frg-field__select"
                :value="draftActuator.integration_mode"
                @change="
                  updateProfileActuator({
                    integration_mode: ($event.target as HTMLSelectElement)
                      .value as
                      | 'zero_order_hold_per_update'
                      | 'legacy_gill_output_phase_fifo',
                  })
                "
              >
                <option value="zero_order_hold_per_update">
                  One FIFO shift per update
                </option>
                <option value="legacy_gill_output_phase_fifo">
                  Source output-boundary FIFO + Gill stages
                </option>
              </select>
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Positive safety envelope (°)</span>
              <input
                class="frg-field__input"
                type="number"
                min="0.001"
                max="180"
                step="1"
                :value="draftActuator.hard_stop_max_deg"
                @change="
                  updateProfileActuator({
                    hard_stop_max_deg: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field">
              <span class="frg-field__label">Negative safety envelope (°)</span>
              <input
                class="frg-field__input"
                type="number"
                min="-180"
                max="-0.001"
                step="1"
                :value="draftActuator.hard_stop_min_deg"
                @change="
                  updateProfileActuator({
                    hard_stop_min_deg: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--checkbox">
              <input
                type="checkbox"
                :checked="draftActuator.hard_stop_enabled"
                @change="
                  updateProfileActuator({
                    hard_stop_enabled: ($event.target as HTMLInputElement)
                      .checked,
                  })
                "
              />
              <span class="frg-field__label">Apply actuator hard stop</span>
            </label>
          </div>

          <template v-if="draftOutputAllocation">
            <h5>Fused-reserve output allocation</h5>
            <p class="frg-field__hint">
              Virtual-channel priority is applied before inverse mixing; the fin
              cap is applied after mixing. These limits do not modify the
              primary separated allocator or the actuator state hard stop.
            </p>
            <div
              class="frg-edit-grid"
              data-testid="frg-output-allocation-editor"
            >
              <label class="frg-field">
                <span class="frg-field__label">Channel budget (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0.001"
                  max="180"
                  data-testid="frg-output-channel-budget"
                  :value="draftOutputAllocation.channel_budget_deg"
                  @change="
                    updateOutputAllocation({
                      channel_budget_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Minimum yaw authority (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  max="180"
                  :value="draftOutputAllocation.minimum_yaw_deg"
                  @change="
                    updateOutputAllocation({
                      minimum_yaw_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label"
                  >Minimum pitch authority (°)</span
                >
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  max="180"
                  :value="draftOutputAllocation.minimum_pitch_deg"
                  @change="
                    updateOutputAllocation({
                      minimum_pitch_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Minimum roll authority (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  max="180"
                  :value="draftOutputAllocation.minimum_roll_deg"
                  @change="
                    updateOutputAllocation({
                      minimum_roll_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Physical-fin cap (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0.001"
                  max="180"
                  data-testid="frg-output-fin-limit"
                  :value="draftOutputAllocation.fin_limit_deg"
                  @change="
                    updateOutputAllocation({
                      fin_limit_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Terminal fin cap (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0.001"
                  max="180"
                  :value="draftOutputAllocation.terminal_fin_limit_deg"
                  @change="
                    updateOutputAllocation({
                      terminal_fin_limit_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label"
                  >Terminal-cap q̄ threshold (Pa)</span
                >
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  :value="draftOutputAllocation.terminal_fin_limit_qbar_pa"
                  @change="
                    updateOutputAllocation({
                      terminal_fin_limit_qbar_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--checkbox">
                <input
                  type="checkbox"
                  :checked="draftOutputAllocation.zero_pitch_yaw_in_ballistic"
                  @change="
                    updateOutputAllocation({
                      zero_pitch_yaw_in_ballistic: (
                        $event.target as HTMLInputElement
                      ).checked,
                    })
                  "
                />
                <span class="frg-field__label"
                  >Neutral pitch/yaw in ballistic</span
                >
              </label>
              <label class="frg-field frg-field--checkbox">
                <input
                  type="checkbox"
                  :checked="
                    draftOutputAllocation.boost_alpha_roll_guard_enabled
                  "
                  @change="
                    updateOutputAllocation({
                      boost_alpha_roll_guard_enabled: (
                        $event.target as HTMLInputElement
                      ).checked,
                    })
                  "
                />
                <span class="frg-field__label"
                  >Boost low-q̄ alpha roll guard</span
                >
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Guard start (s)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  :value="draftOutputAllocation.boost_alpha_guard_start_s"
                  @change="
                    updateOutputAllocation({
                      boost_alpha_guard_start_s: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Guard q̄ ceiling (Pa)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  :value="draftOutputAllocation.boost_alpha_guard_qbar_pa"
                  @change="
                    updateOutputAllocation({
                      boost_alpha_guard_qbar_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Alpha trip (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  max="90"
                  :value="draftOutputAllocation.boost_alpha_trip_deg"
                  @change="
                    updateOutputAllocation({
                      boost_alpha_trip_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <label class="frg-field">
                <span class="frg-field__label">Guarded roll cap (°)</span>
                <input
                  class="frg-field__input"
                  type="number"
                  min="0"
                  max="180"
                  :value="draftOutputAllocation.boost_alpha_roll_limit_deg"
                  @change="
                    updateOutputAllocation({
                      boost_alpha_roll_limit_deg: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
            </div>
          </template>
        </template>
      </details>

      <section
        class="frg-sched__editor frg-operator-phase-context"
        :data-phase="expandedPhase ?? undefined"
        data-testid="frg-sched-editor"
      >
        <article
          v-for="phaseKey in PHASE_ORDER"
          v-show="expandedPhase === phaseKey"
          :key="phaseKey"
          class="frg-edit-phase"
          :data-phase="phaseKey"
          data-testid="frg-operator-phase-panel"
        >
          <button
            type="button"
            class="frg-edit-phase__head"
            :aria-current="expandedPhase === phaseKey ? 'step' : undefined"
            @click="selectPhase(phaseKey)"
          >
            <component :is="ChevronDown" :size="13" aria-hidden="true" />
            <span class="frg-edit-phase__name">{{
              PHASE_LABEL[phaseKey]
            }}</span>
            <span
              class="frg-status__badge"
              data-source="operator"
              data-testid="frg-operator-phase-source"
            >
              Operator
            </span>
            <span class="frg-edit-phase__badge">{{
              causalProfileActive
                ? "q̄ regime gains"
                : (draftPhases?.[phaseKey]?.form ?? "none")
            }}</span>
          </button>

          <div
            v-if="
              expandedPhase === phaseKey &&
              (causalProfileActive || draftPhases?.[phaseKey])
            "
            class="frg-edit-phase__body"
          >
            <div class="frg-operator-phase-summary">
              <div>
                <span>Guidance</span>
                <strong v-if="phaseKey === 'terminal'">
                  Terminal PN / glide
                </strong>
                <strong v-else-if="phaseKey === 'boost_2'">
                  Boost reference + velocity trim
                </strong>
                <strong
                  v-else-if="
                    phaseKey === 'midcourse_asc' ||
                    phaseKey === 'ballistic' ||
                    phaseKey === 'descent_low_q'
                  "
                >
                  Mission reference + γ-correction
                </strong>
                <strong v-else>Boost mission reference</strong>
              </div>
              <div>
                <span>Control</span>
                <strong>{{
                  causalProfileActive
                    ? "Active q̄ regime pages"
                    : draftPhases?.[phaseKey]?.form
                }}</strong>
              </div>
              <div>
                <span>Limits</span>
                <strong>
                  {{
                    gnc.draft.frgParams?.saturation?.phases?.[phaseKey]
                      ? "Phase page"
                      : "Neutral"
                  }}
                </strong>
              </div>
              <small v-if="schedule" class="frg-operator-phase-summary__origin">
                Catalog-origin baseline · values now operator editable
              </small>
              <small v-else class="frg-operator-phase-summary__origin">
                Operator-created policy
              </small>
            </div>
            <template v-if="legacyPhaseGainsActive && draftPhases?.[phaseKey]">
              <label class="frg-field">
                <span class="frg-field__label">Form</span>
                <select
                  class="frg-field__select"
                  :value="draftPhases[phaseKey]!.form"
                  @change="
                    updatePhase(phaseKey, {
                      form: ($event.target as HTMLSelectElement)
                        .value as FrgPhaseGainsDraft['form'],
                    })
                  "
                >
                  <option
                    v-for="opt in FORM_OPTIONS"
                    :key="opt.value"
                    :value="opt.value"
                  >
                    {{ opt.label }}
                  </option>
                </select>
              </label>

              <!-- Rational gains (num/den per loop) -->
              <template v-if="draftPhases[phaseKey]!.form === 'q_rational'">
                <div v-for="gn in GAIN_NAMES" :key="gn" class="frg-gain-row">
                  <span class="frg-gain-row__name">{{ gn }}</span>
                  <label class="frg-field frg-field--inline">
                    <span class="frg-field__label">num</span>
                    <input
                      type="text"
                      class="frg-field__input"
                      :value="
                        fmtArr((draftPhases[phaseKey] as any)[gn + '_num'])
                      "
                      @change="
                        updatePhase(phaseKey, {
                          [gn + '_num']: parseNumArray(
                            ($event.target as HTMLInputElement).value,
                          ),
                        })
                      "
                      placeholder="e.g. 1.688, -0.025"
                    />
                  </label>
                  <label class="frg-field frg-field--inline">
                    <span class="frg-field__label">den</span>
                    <input
                      type="text"
                      class="frg-field__input"
                      :value="
                        fmtArr((draftPhases[phaseKey] as any)[gn + '_den'])
                      "
                      @change="
                        updatePhase(phaseKey, {
                          [gn + '_den']: parseNumArray(
                            ($event.target as HTMLInputElement).value,
                          ),
                        })
                      "
                      placeholder="e.g. 2.03, 1.0"
                    />
                  </label>
                </div>
                <label class="frg-field frg-field--inline">
                  <span class="frg-field__label">q̄ floor (Pa)</span>
                  <input
                    type="number"
                    class="frg-field__input frg-field__input--narrow"
                    step="0.1"
                    :value="draftPhases[phaseKey]!.q_floor_pa"
                    @change="
                      updatePhase(phaseKey, {
                        q_floor_pa:
                          parseFloat(
                            ($event.target as HTMLInputElement).value,
                          ) || 1.0,
                      })
                    "
                  />
                </label>
              </template>

              <!-- Scalar gains -->
              <template
                v-else-if="draftPhases[phaseKey]!.form === 'q_norm_scalar'"
              >
                <div v-for="gn in GAIN_NAMES" :key="gn" class="frg-gain-row">
                  <span class="frg-gain-row__name">{{ gn }}</span>
                  <label class="frg-field frg-field--inline">
                    <span class="frg-field__label">K</span>
                    <input
                      type="number"
                      class="frg-field__input frg-field__input--narrow"
                      step="0.001"
                      :value="(draftPhases[phaseKey] as any)[gn] ?? 0"
                      @change="
                        updatePhase(phaseKey, {
                          [gn]:
                            parseFloat(
                              ($event.target as HTMLInputElement).value,
                            ) || 0,
                        })
                      "
                    />
                  </label>
                </div>
                <label class="frg-field frg-field--inline">
                  <span class="frg-field__label">q̄ floor (Pa)</span>
                  <input
                    type="number"
                    class="frg-field__input frg-field__input--narrow"
                    step="0.1"
                    :value="draftPhases[phaseKey]!.q_floor_pa"
                    @change="
                      updatePhase(phaseKey, {
                        q_floor_pa:
                          parseFloat(
                            ($event.target as HTMLInputElement).value,
                          ) || 1.0,
                      })
                    "
                  />
                </label>
              </template>

              <p v-else class="frg-edit-phase__neutral-note">
                Neutral — no control command this phase.
              </p>
            </template>
            <p
              v-else-if="causalProfileActive"
              class="frg-edit-phase__active-note"
              data-testid="frg-causal-gains-authority"
            >
              Active runtime authority: edit the phase’s pressure-regime gain
              pages below. The legacy four-gain phase table is not used while
              the causal profile is enabled.
            </p>

            <details
              v-if="gnc.draft.frgParams?.control_profile?.phases[phaseKey]"
              open
              class="frg-terminal frg-profile-phase"
              data-testid="frg-causal-phase-editor"
            >
              <summary class="frg-terminal__summary">
                <span class="frg-concern frg-concern--control">Control</span>
                Active control — filters, frames, inner loops and q̄ regimes
              </summary>

              <div class="frg-edit-grid">
                <label class="frg-field">
                  <span class="frg-field__label">Rate filter</span>
                  <select
                    class="frg-field__select"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .rate_filter.kind
                    "
                    @change="
                      updateProfileRateFilter(phaseKey, {
                        kind: ($event.target as HTMLSelectElement)
                          .value as FrgControlPhaseProfileDraft['rate_filter']['kind'],
                      })
                    "
                  >
                    <option value="passthrough">Passthrough</option>
                    <option value="ema">EMA</option>
                    <option value="lead_second_order">2nd-order lead</option>
                  </select>
                </label>
                <label class="frg-field">
                  <span class="frg-field__label">Initial filter memory</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-rate-filter-initial-state"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .rate_filter.initial_state
                    "
                    @change="
                      updateProfileRateFilter(phaseKey, {
                        initial_state: ($event.target as HTMLSelectElement)
                          .value as FrgControlPhaseProfileDraft['rate_filter']['initial_state'],
                      })
                    "
                  >
                    <option value="first_sample">First measured sample</option>
                    <option value="zero_state">
                      Zero state (launch-gated legacy law)
                    </option>
                  </select>
                </label>
                <label
                  v-for="axis in ['roll', 'pitch', 'yaw'] as const"
                  :key="`alpha-${axis}`"
                  class="frg-field"
                >
                  <span class="frg-field__label">α {{ axis }}</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.001"
                    class="frg-field__input"
                    :data-testid="`frg-rate-filter-alpha-${axis}`"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .rate_filter[`alpha_${axis}`]
                    "
                    @change="
                      updateProfileRateFilter(phaseKey, {
                        [`alpha_${axis}`]: Number(
                          ($event.target as HTMLInputElement).value,
                        ),
                      })
                    "
                  />
                </label>
                <template
                  v-if="
                    gnc.draft.frgParams.control_profile.phases[phaseKey]!
                      .rate_filter.kind === 'lead_second_order'
                  "
                >
                  <label
                    v-for="field in [
                      'lead_state_feedback',
                      'lead_output_prev',
                      'lead_output_raw',
                    ] as const"
                    :key="field"
                    class="frg-field"
                  >
                    <span class="frg-field__label">{{ field }}</span>
                    <input
                      type="number"
                      step="0.00001"
                      class="frg-field__input"
                      :data-testid="`frg-rate-filter-${field}`"
                      :data-phase="phaseKey"
                      :value="
                        gnc.draft.frgParams.control_profile.phases[phaseKey]!
                          .rate_filter[field]
                      "
                      @change="
                        updateProfileRateFilter(phaseKey, {
                          [field]: Number(
                            ($event.target as HTMLInputElement).value,
                          ),
                        })
                      "
                    />
                  </label>
                </template>
              </div>

              <div class="frg-profile-checks">
                <label class="frg-field frg-field--axis-contract">
                  <span class="frg-field__label">Rate-axis convention</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-rate-axis-convention"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.rate_axis_convention
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        rate_axis_convention: (
                          $event.target as HTMLSelectElement
                        ).value as FrgControlFrameDraft['rate_axis_convention'],
                      })
                    "
                  >
                    <option value="body_y_pitch_body_z_yaw">
                      Canonical body axes — pitch Y / yaw Z
                    </option>
                    <option value="legacy_wz_pitch_wy_yaw">
                      Legacy array replay — pitch Wz / yaw Wy
                    </option>
                  </select>
                  <small class="frg-field__hint">
                    Canonical is the physical system contract. Legacy is for
                    explicit historical replay only.
                  </small>
                </label>
                <label class="frg-field frg-field--axis-contract">
                  <span class="frg-field__label">Angular-rate reference</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-angular-rate-reference"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.angular_rate_reference
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        angular_rate_reference: (
                          $event.target as HTMLSelectElement
                        )
                          .value as FrgControlFrameDraft['angular_rate_reference'],
                      })
                    "
                  >
                    <option value="launch_fixed_local">
                      Launch-fixed local — modern body rate
                    </option>
                    <option value="body_relative_inertial">
                      Body relative to inertial — Raj Wb
                    </option>
                  </select>
                  <small class="frg-field__hint">
                    Inertial mode adds the launch-frame Earth rotation projected
                    into body axes before the rate filter. It affects only this
                    fused-reserve phase; the primary controller is unchanged.
                  </small>
                </label>
                <label class="frg-field frg-field--axis-contract">
                  <span class="frg-field__label">Roll-angle reference</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-roll-attitude-reference"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.roll_attitude_reference ?? 'launch_fixed_local'
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        roll_attitude_reference: (
                          $event.target as HTMLSelectElement
                        )
                          .value as FrgControlFrameDraft['roll_attitude_reference'],
                      })
                    "
                  >
                    <option value="launch_fixed_local">
                      Launch-fixed local
                    </option>
                    <option value="launch_inertial">Launch inertial</option>
                  </select>
                  <small class="frg-field__hint">
                    Launch inertial includes Earth-frame rotation before bank
                    extraction, keeping roll angle in the same inertial basis as
                    an inertial body-rate contract. It affects only this
                    fused-reserve phase; the primary controller is unchanged.
                  </small>
                </label>
                <label class="frg-field frg-field--axis-contract">
                  <span class="frg-field__label">Pitch-rate feedback</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-pitch-rate-feedback"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.pitch_rate_feedback
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        pitch_rate_feedback: (
                          $event.target as HTMLSelectElement
                        ).value as FrgControlFrameDraft['pitch_rate_feedback'],
                      })
                    "
                  >
                    <option value="body_rate">Raw body pitch rate</option>
                    <option value="alpha_dot_gravity_compensated">
                      α-dot — body rate + gravity path turn
                    </option>
                  </select>
                  <small class="frg-field__hint">
                    α-dot reproduces Raj coast feedback using navigation
                    attitude, speed, latitude, and altitude.
                  </small>
                </label>
                <label class="frg-field frg-field--axis-contract">
                  <span class="frg-field__label">Yaw command frame</span>
                  <select
                    data-testid="frg-yaw-command-axis-convention"
                    class="frg-field__select"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.yaw_command_axis_convention
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        yaw_command_axis_convention: (
                          $event.target as HTMLSelectElement
                        )
                          .value as FrgControlFrameDraft['yaw_command_axis_convention'],
                      })
                    "
                  >
                    <option value="canonical_frd_positive_yaw_right">
                      Modern FRD — +yaw turns right
                    </option>
                    <option value="legacy_fur_positive_yaw_left">
                      Legacy FUR — +yaw turns left (converted)
                    </option>
                  </select>
                  <small class="frg-field__hint">
                    Converts the complete legacy-law yaw command once at the
                    frame boundary; fin mixing remains canonical.
                  </small>
                </label>
                <label class="frg-check">
                  <input
                    type="checkbox"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.rotate_rates_by_bank
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        rotate_rates_by_bank: (
                          $event.target as HTMLInputElement
                        ).checked,
                      })
                    "
                  />
                  Bank-rotate rate feedback
                </label>
                <label class="frg-check">
                  <input
                    type="checkbox"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .frame.rotate_output_by_bank
                    "
                    @change="
                      updateProfileFrame(phaseKey, {
                        rotate_output_by_bank: (
                          $event.target as HTMLInputElement
                        ).checked,
                      })
                    "
                  />
                  Bank-rotate pitch/yaw output
                </label>
                <label class="frg-check">
                  <input
                    type="checkbox"
                    data-testid="frg-inner-rate-enabled"
                    :data-phase="phaseKey"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .inner_rate_integrator.enabled
                    "
                    @change="
                      updateProfileInnerRate(phaseKey, {
                        enabled: ($event.target as HTMLInputElement).checked,
                      })
                    "
                  />
                  Enable inner rate integrators
                </label>
                <!--
                  v4 gates the two inner-rate loops SEPARATELY, so the single
                  flag above cannot express it: the yaw loop runs in boost
                  (PILOT.CPP:929) while the pitch loop is terminal-only
                  (PILOT.CPP:1016). These two expose that per-axis gate.
                -->
                <label
                  v-if="
                    gnc.draft.frgParams.control_profile.phases[phaseKey]!
                      .inner_rate_integrator.enabled
                  "
                  class="frg-check"
                >
                  <input
                    type="checkbox"
                    data-testid="frg-inner-rate-pitch-enabled"
                    :data-phase="phaseKey"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .inner_rate_integrator.pitch_enabled !== false
                    "
                    @change="
                      updateProfileInnerRate(phaseKey, {
                        pitch_enabled: ($event.target as HTMLInputElement)
                          .checked,
                      })
                    "
                  />
                  &nbsp;&nbsp;· pitch axis (v4: terminal only)
                </label>
                <label
                  v-if="
                    gnc.draft.frgParams.control_profile.phases[phaseKey]!
                      .inner_rate_integrator.enabled
                  "
                  class="frg-check"
                >
                  <input
                    type="checkbox"
                    data-testid="frg-inner-rate-yaw-enabled"
                    :data-phase="phaseKey"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .inner_rate_integrator.yaw_enabled !== false
                    "
                    @change="
                      updateProfileInnerRate(phaseKey, {
                        yaw_enabled: ($event.target as HTMLInputElement)
                          .checked,
                      })
                    "
                  />
                  &nbsp;&nbsp;· yaw axis (v4: boost + terminal)
                </label>
                <label class="frg-check">
                  <input
                    type="checkbox"
                    :checked="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.rotate_by_bank
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        rotate_by_bank: ($event.target as HTMLInputElement)
                          .checked,
                      })
                    "
                  />
                  Bank-rotate acceleration feedback
                </label>
              </div>

              <div class="frg-edit-grid">
                <label
                  v-for="field in [
                    'pitch_limit_bias_rad',
                    'pitch_limit_slope_rad_per_pa',
                    'yaw_limit_bias_rad',
                    'yaw_limit_slope_rad_per_pa',
                  ] as const"
                  :key="field"
                  class="frg-field"
                >
                  <span class="frg-field__label">{{ field }}</span>
                  <input
                    type="number"
                    min="0"
                    step="any"
                    class="frg-field__input"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .inner_rate_integrator[field]
                    "
                    @change="
                      updateProfileInnerRate(phaseKey, {
                        [field]: Number(
                          ($event.target as HTMLInputElement).value,
                        ),
                      })
                    "
                  />
                </label>
                <label class="frg-field">
                  <span class="frg-field__label">Acceleration EMA α</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.01"
                    class="frg-field__input"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.alpha
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        alpha: Number(
                          ($event.target as HTMLInputElement).value,
                        ),
                      })
                    "
                  />
                </label>
                <label class="frg-field">
                  <span class="frg-field__label"
                    >Acceleration feedback gain</span
                  >
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    class="frg-field__input"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.gain
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        gain: Number(($event.target as HTMLInputElement).value),
                      })
                    "
                  />
                </label>
                <label class="frg-field">
                  <span class="frg-field__label"
                    >Specific-force gravity divisor (m/s²)</span
                  >
                  <input
                    type="number"
                    min="0.000001"
                    step="0.00001"
                    class="frg-field__input"
                    data-testid="frg-accel-normalization-gravity"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.normalization_gravity_mps2
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        normalization_gravity_mps2: Number(
                          ($event.target as HTMLInputElement).value,
                        ),
                      })
                    "
                  />
                  <small class="frg-field__hint">
                    Converts measured specific force to g. Standard physics uses
                    9.80665; source-compatibility profiles may preserve their
                    explicitly documented constant.
                  </small>
                </label>
                <label class="frg-field">
                  <span class="frg-field__label">Feedback boundary timing</span>
                  <select
                    class="frg-field__select"
                    data-testid="frg-accel-feedback-output-semantics"
                    :data-phase="phaseKey"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.output_semantics
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        output_semantics: ($event.target as HTMLSelectElement)
                          .value as FrgAccelFeedbackDraft['output_semantics'],
                      })
                    "
                  >
                    <option value="current_boundary">
                      Current sensor boundary
                    </option>
                    <option value="recovered_previous_boundary">
                      Previous filtered boundary
                    </option>
                    <option value="latched_previous_plant_boundary">
                      Previous plant sample (latched)
                    </option>
                  </select>
                  <small class="frg-field__hint">
                    {{
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback.output_semantics ===
                      "recovered_previous_boundary"
                        ? "EMA[n−1] → command[n] · sensor[n] → EMA[n] for the next boundary"
                        : gnc.draft.frgParams.control_profile.phases[phaseKey]!
                              .accel_feedback.output_semantics ===
                            "latched_previous_plant_boundary"
                          ? "plant[n−1] → latched sensor[n] → EMA update → command[n] · release boundary discards the pre-release sample"
                          : "sensor[n] → EMA[n] → command[n]"
                    }}
                  </small>
                </label>
                <label
                  v-for="axis in ['pitch', 'yaw'] as const"
                  :key="`acc-sign-${axis}`"
                  class="frg-field"
                >
                  <span class="frg-field__label"
                    >{{ axis }} acceleration sign</span
                  >
                  <select
                    class="frg-field__select"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .accel_feedback[`${axis}_command_sign`]
                    "
                    @change="
                      updateProfileAccel(phaseKey, {
                        [`${axis}_command_sign`]: Number(
                          ($event.target as HTMLSelectElement).value,
                        ) as -1 | 1,
                      })
                    "
                  >
                    <option :value="-1">−1</option>
                    <option :value="1">+1</option>
                  </select>
                </label>
              </div>

              <h6>Roll-angle PI fallback and limits</h6>
              <div class="frg-edit-grid">
                <label
                  v-for="[field, label] in ROLL_PROFILE_FIELDS"
                  :key="field"
                  class="frg-field"
                >
                  <span class="frg-field__label">{{ label }}</span>
                  <input
                    type="number"
                    min="0"
                    step="any"
                    class="frg-field__input"
                    :value="
                      gnc.draft.frgParams.control_profile.phases[phaseKey]!
                        .roll_loop[field]
                    "
                    @change="
                      updateProfileRoll(
                        phaseKey,
                        field,
                        Number(($event.target as HTMLInputElement).value),
                      )
                    "
                  />
                </label>
              </div>

              <section
                v-for="regime in REGIMES_BY_PHASE[phaseKey]"
                :key="regime"
                class="frg-regime"
                :data-regime="regime"
              >
                <header class="frg-regime__head">
                  <strong>{{ regime }}</strong>
                  <button
                    type="button"
                    class="frg-sched__action"
                    :disabled="
                      (gnc.draft.frgParams.control_profile.regime_gains[
                        phaseKey
                      ]?.[regime]?.length ?? 0) >= MAX_REGIME_Q_BANDS
                    "
                    @click="addRegimeBand(phaseKey, regime)"
                  >
                    Add q̄ band
                  </button>
                </header>
                <article
                  v-for="(band, bandIndex) in gnc.draft.frgParams
                    .control_profile.regime_gains[phaseKey]?.[regime] ?? []"
                  :key="`${regime}-${bandIndex}`"
                  class="frg-regime-band"
                >
                  <div class="frg-edit-grid">
                    <label class="frg-field">
                      <span class="frg-field__label">q̄ min (Pa)</span>
                      <input
                        type="number"
                        min="0"
                        class="frg-field__input"
                        :value="band.q_min_pa ?? 0"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            q_min_pa: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label">q̄ max (Pa; 0=∞)</span>
                      <input
                        type="number"
                        min="0"
                        class="frg-field__input"
                        :value="band.q_max_pa ?? 0"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            q_max_pa: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label"
                        >Evaluation floor (Pa)</span
                      >
                      <input
                        type="number"
                        min="0.001"
                        class="frg-field__input"
                        :value="band.q_floor_pa"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            q_floor_pa: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label">Transition blend (s)</span>
                      <input
                        type="number"
                        min="0"
                        step="0.1"
                        class="frg-field__input"
                        :value="band.transition_blend_s ?? 0"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            transition_blend_s: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label">Transition clock</span>
                      <select
                        class="frg-field__input"
                        :data-testid="`frg-transition-time-origin-${phaseKey}-${regime}-${bandIndex}`"
                        :value="band.transition_time_origin ?? 'regime_entry'"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            transition_time_origin: (
                              $event.target as HTMLSelectElement
                            )
                              .value as FrgPhaseGainsDraft['transition_time_origin'],
                          })
                        "
                      >
                        <option value="regime_entry">
                          Regime-entry sample (0% on first sample)
                        </option>
                        <option value="previous_sample_boundary">
                          Previous sample boundary (one dt on first sample)
                        </option>
                      </select>
                    </label>
                  </div>
                  <div
                    v-for="gainName in PROFILE_GAIN_NAMES"
                    :key="gainName"
                    class="frg-gain-row"
                  >
                    <span class="frg-gain-row__name">{{ gainName }}</span>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">num</span>
                      <input
                        type="text"
                        class="frg-field__input"
                        :data-testid="`frg-gain-rational-num-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :disabled="band.gain_surfaces?.[gainName] != null"
                        :value="fmtArr((band as any)[gainName + '_num'])"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            [gainName + '_num']: parseNumArray(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">den</span>
                      <input
                        type="text"
                        class="frg-field__input"
                        :data-testid="`frg-gain-rational-den-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :disabled="band.gain_surfaces?.[gainName] != null"
                        :value="fmtArr((band as any)[gainName + '_den'])"
                        @change="
                          updateRegimeBand(phaseKey, regime, bandIndex, {
                            [gainName + '_den']: parseNumArray(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">max |K|</span>
                      <input
                        type="number"
                        min="0.000001"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-gain-limit-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="band.gain_max_abs?.[gainName] ?? ''"
                        placeholder="unbounded"
                        @change="
                          updateRegimeGainLimit(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">transition from K</span>
                      <input
                        type="number"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-transition-from-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="band.transition_from_explicit?.[gainName] ?? ''"
                        placeholder="previous page"
                        @change="
                          updateRegimeTransitionFrom(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">hold previous K ×</span>
                      <input
                        type="number"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-entry-latched-scale-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.regime_entry_latched_scale?.[gainName] ?? ''
                        "
                        placeholder="not latched"
                        title="At entry to this pressure regime, capture the previously resolved gain, multiply by this scale, and hold it until the next regime."
                        @change="
                          updateRegimeEntryLatchedScale(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">max ramp fraction</span>
                      <input
                        type="number"
                        min="0.000001"
                        max="1"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-transition-max-fraction-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.transition_blend_max_fraction?.[gainName] ?? ''
                        "
                        placeholder="full ramp"
                        title="Select this channel for a partial ramp. 1 means the full destination difference; 0.08 means only 8%, held after the blend duration."
                        @change="
                          updateRegimeTransitionBlendMaxFraction(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label"
                        >ramp from prior-edge channel</span
                      >
                      <select
                        class="frg-field__input"
                        :data-testid="`frg-transition-prior-edge-source-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.transition_from_previous_edge_source?.[gainName]
                            ?.source_channel ?? ''
                        "
                        title="Use a gain that seeded the preceding causal edge as this ramp's starting endpoint. The current page remains the destination."
                        @change="
                          updateRegimeTransitionPreviousEdgeSource(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLSelectElement).value,
                          )
                        "
                      >
                        <option value="">current previous page</option>
                        <option
                          v-for="sourceName in PROFILE_GAIN_NAMES"
                          :key="sourceName"
                          :value="sourceName"
                        >
                          {{ sourceName }}
                        </option>
                      </select>
                    </label>
                    <label
                      v-if="
                        band.transition_from_previous_edge_source?.[gainName]
                      "
                      class="frg-field frg-field--inline"
                    >
                      <span class="frg-field__label">prior-edge source ×</span>
                      <input
                        type="number"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-transition-prior-edge-scale-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.transition_from_previous_edge_source?.[gainName]
                            ?.scale
                        "
                        @change="
                          updateRegimeTransitionPreviousEdgeScale(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label class="frg-field frg-field--inline">
                      <span class="frg-field__label">hold from channel</span>
                      <select
                        class="frg-field__input"
                        :data-testid="`frg-entry-latched-source-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.regime_entry_latched_from?.[gainName]
                            ?.source_channel ?? ''
                        "
                        title="At entry, capture this channel from the previous resolved page and hold it as the current row's gain."
                        @change="
                          updateRegimeEntryLatchedSource(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLSelectElement).value,
                          )
                        "
                      >
                        <option value="">not cross-latched</option>
                        <option
                          v-for="sourceName in PROFILE_GAIN_NAMES"
                          :key="sourceName"
                          :value="sourceName"
                        >
                          {{ sourceName }}
                        </option>
                      </select>
                    </label>
                    <label
                      v-if="band.regime_entry_latched_from?.[gainName]"
                      class="frg-field frg-field--inline"
                    >
                      <span class="frg-field__label">source ×</span>
                      <input
                        type="number"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-entry-latched-source-scale-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.regime_entry_latched_from?.[gainName]?.scale
                        "
                        @change="
                          updateRegimeEntryLatchedSourceScale(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).value,
                          )
                        "
                      />
                    </label>
                    <label
                      v-if="band.regime_entry_latched_from?.[gainName]"
                      class="frg-field frg-field--inline"
                      title="Keep the snapshot taken at an EARLIER causal edge instead of re-capturing here. Needed when one frozen value is re-scaled across several later pages — re-capturing would square the earlier scale."
                    >
                      <span class="frg-field__label">retain snapshot</span>
                      <input
                        type="checkbox"
                        class="frg-field__check"
                        :data-testid="`frg-entry-latched-retain-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :checked="
                          band.regime_entry_latched_from?.[gainName]
                            ?.retain_previous_snapshot === true
                        "
                        @change="
                          updateRegimeEntryLatchedRetain(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            ($event.target as HTMLInputElement).checked,
                          )
                        "
                      />
                    </label>
                    <button
                      v-if="!band.gain_surfaces?.[gainName]"
                      type="button"
                      class="frg-sched__action"
                      title="Override this gain with a bounded Mach × altitude table"
                      @click="
                        addGainSurface(phaseKey, regime, bandIndex, gainName)
                      "
                    >
                      + 2D table
                    </button>
                    <small
                      v-else
                      class="frg-field__hint"
                      :data-testid="`frg-gain-surface-authority-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                    >
                      2D table is the runtime source; remove it to edit the
                      rational expression.
                    </small>
                  </div>
                  <article
                    v-for="gainName in surfaceGainNames(band)"
                    :key="`surface-${gainName}`"
                    class="frg-gain-surface"
                  >
                    <header class="frg-regime__head">
                      <strong>{{ gainName }} Mach × altitude table</strong>
                      <button
                        type="button"
                        class="frg-sched__clear-btn"
                        @click="
                          removeGainSurface(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                          )
                        "
                      >
                        Remove table
                      </button>
                    </header>
                    <label
                      v-for="field in [
                        'mach_axis',
                        'altitude_axis_m',
                        'values',
                      ] as const"
                      :key="field"
                      class="frg-field"
                    >
                      <span class="frg-field__label"
                        >{{ field
                        }}<span
                          v-if="field === 'mach_axis'"
                          class="frg-field__hint"
                          data-testid="frg-mach-axis-unit"
                        >
                          {{ surfaceMachAxisUnitLabel }}</span
                        ></span
                      >
                      <input
                        type="text"
                        class="frg-field__input"
                        :value="fmtArr(band.gain_surfaces?.[gainName]?.[field])"
                        @change="
                          updateGainSurface(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            field,
                            parseNumArray(
                              ($event.target as HTMLInputElement).value,
                            ),
                          )
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label">output_scale</span>
                      <input
                        type="number"
                        step="any"
                        class="frg-field__input"
                        :data-testid="`frg-gain-surface-scale-${phaseKey}-${regime}-${bandIndex}-${gainName}`"
                        :value="
                          band.gain_surfaces?.[gainName]?.output_scale ?? 1
                        "
                        @change="
                          updateGainSurface(
                            phaseKey,
                            regime,
                            bandIndex,
                            gainName,
                            'output_scale',
                            Number(($event.target as HTMLInputElement).value),
                          )
                        "
                      />
                    </label>
                    <p class="frg-field__hint">
                      values must contain Mach-axis × altitude-axis entries,
                      row-major by Mach. output_scale is applied after
                      interpolation and must be finite and non-zero.
                    </p>
                  </article>
                  <button
                    type="button"
                    class="frg-sched__clear-btn"
                    :disabled="
                      (gnc.draft.frgParams.control_profile.regime_gains[
                        phaseKey
                      ]?.[regime]?.length ?? 0) <= 1
                    "
                    @click="removeRegimeBand(phaseKey, regime, bandIndex)"
                  >
                    Remove band
                  </button>
                </article>
                <p
                  v-if="
                    (gnc.draft.frgParams.control_profile.regime_gains[
                      phaseKey
                    ]?.[regime]?.length ?? 0) === 0
                  "
                  class="frg-edit-phase__neutral-note"
                >
                  Invalid incomplete profile: add an explicit neutral or active
                  page.
                </p>
              </section>
            </details>
          </div>
        </article>
        <div class="frg-operator-phase-context__modules">
          <span class="frg-phase-panel__eyebrow">Selected phase modules</span>
          <p class="frg-field__hint">
            Guidance, transition shaping, and limits below belong to
            {{
              expandedPhase ? PHASE_LABEL[expandedPhase] : "the selected phase"
            }}. Global state-machine and compatibility controls remain in
            <strong>Global control context</strong> above.
          </p>
        </div>

        <!-- Terminal guidance params -->
        <details
          v-show="expandedPhase === 'terminal'"
          class="frg-terminal"
          data-testid="frg-terminal-guidance-editor"
        >
          <summary class="frg-terminal__summary">
            <span class="frg-concern frg-concern--guidance">Guidance</span
            >Terminal Guidance
          </summary>
          <div class="frg-terminal__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">N (PN gain)</span>
              <input
                type="number"
                class="frg-field__input frg-field__input--narrow"
                step="0.1"
                :value="draftTerminal?.N ?? 4.5"
                @change="
                  updateTerminal({
                    N:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      4.5,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Impact angle (°)</span>
              <input
                type="number"
                class="frg-field__input frg-field__input--narrow"
                step="1"
                :value="draftTerminal?.impact_angle_deg ?? -70"
                @change="
                  updateTerminal({
                    impact_angle_deg:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      -70,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">τ PN (s)</span>
              <input
                type="number"
                class="frg-field__input frg-field__input--narrow"
                step="0.1"
                :value="draftTerminal?.tau_pn_s ?? 2.0"
                @change="
                  updateTerminal({
                    tau_pn_s:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      2.0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Accel limit (g)</span>
              <input
                type="number"
                class="frg-field__input frg-field__input--narrow"
                step="1"
                :value="draftTerminal?.accel_limit_g ?? 35"
                @change="
                  updateTerminal({
                    accel_limit_g:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      35,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Yaw law</span>
              <select
                class="frg-field__select"
                data-testid="frg-terminal-yaw-law"
                :value="draftTerminal?.yaw_law ?? 'proportional_navigation'"
                @change="
                  updateTerminal({
                    yaw_law: ($event.target as HTMLSelectElement)
                      .value as NonNullable<FrgTerminalDraft['yaw_law']>,
                  })
                "
              >
                <option value="proportional_navigation">
                  Proportional navigation
                </option>
                <option value="los_rate">Independent LOS-rate</option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Yaw LOS-rate gain</span>
              <input
                type="number"
                min="0"
                class="frg-field__input frg-field__input--narrow"
                step="any"
                data-testid="frg-terminal-yaw-gain"
                :value="draftTerminal?.yaw_los_rate_gain ?? 0"
                @change="
                  updateTerminal({
                    yaw_los_rate_gain: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Yaw command sign</span>
              <select
                class="frg-field__select"
                :value="draftTerminal?.yaw_command_sign ?? 1"
                @change="
                  updateTerminal({
                    yaw_command_sign: Number(
                      ($event.target as HTMLSelectElement).value,
                    ) as -1 | 1,
                  })
                "
              >
                <option :value="-1">−1</option>
                <option :value="1">+1</option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Yaw hard limit (g)</span>
              <input
                type="number"
                min="0.001"
                class="frg-field__input frg-field__input--narrow"
                step="0.1"
                :value="draftTerminal?.yaw_accel_limit_g ?? 35"
                @change="
                  updateTerminal({
                    yaw_accel_limit_g: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Vertical range floor (m)</span>
              <input
                type="number"
                min="0.001"
                class="frg-field__input frg-field__input--narrow"
                step="1"
                :value="draftTerminal?.vertical_range_floor_m ?? 1"
                @change="
                  updateTerminal({
                    vertical_range_floor_m: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Horizontal range floor (m)</span>
              <input
                type="number"
                min="0.001"
                class="frg-field__input frg-field__input--narrow"
                step="1"
                :value="draftTerminal?.horizontal_range_floor_m ?? 1"
                @change="
                  updateTerminal({
                    horizontal_range_floor_m: Number(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Pitch longitudinal axis</span>
              <select
                class="frg-field__select"
                data-testid="frg-terminal-pitch-axis"
                :value="
                  draftTerminal?.pitch_axis ?? 'unsigned_horizontal_magnitude'
                "
                @change="
                  updateTerminal({
                    pitch_axis: ($event.target as HTMLSelectElement)
                      .value as NonNullable<FrgTerminalDraft['pitch_axis']>,
                  })
                "
              >
                <option value="unsigned_horizontal_magnitude">
                  Unsigned horizontal magnitude
                </option>
                <option value="launch_to_target_axis">
                  Fixed launch-to-target axis
                </option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Pitch geometry gate</span>
              <select
                class="frg-field__select"
                data-testid="frg-terminal-pitch-gate"
                :value="draftTerminal?.pitch_gate ?? 'none'"
                @change="
                  updateTerminal({
                    pitch_gate: ($event.target as HTMLSelectElement)
                      .value as NonNullable<FrgTerminalDraft['pitch_gate']>,
                  })
                "
              >
                <option value="none">No geometry gate</option>
                <option value="target_ahead_and_not_above">
                  Target ahead and not above
                </option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Yaw forward gate</span>
              <select
                class="frg-field__select"
                data-testid="frg-terminal-yaw-gate"
                :value="draftTerminal?.yaw_gate ?? 'none'"
                @change="
                  updateTerminal({
                    yaw_gate: ($event.target as HTMLSelectElement)
                      .value as NonNullable<FrgTerminalDraft['yaw_gate']>,
                  })
                "
              >
                <option value="none">No forward gate</option>
                <option value="positive_target_axis_velocity">
                  Positive target-axis velocity
                </option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Terminal gravity source</span>
              <select
                class="frg-field__select"
                data-testid="frg-terminal-gravity-compensation"
                :value="
                  draftTerminal?.gravity_compensation ?? 'flight_path_cosine'
                "
                @change="
                  updateTerminal({
                    gravity_compensation: ($event.target as HTMLSelectElement)
                      .value as NonNullable<
                      FrgTerminalDraft['gravity_compensation']
                    >,
                  })
                "
              >
                <option value="flight_path_cosine">
                  Velocity flight-path cosine
                </option>
                <option value="body_attitude_projection">
                  Body-attitude gravity projection
                </option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Engagement ramp (s)</span>
              <input
                type="number"
                class="frg-field__input frg-field__input--narrow"
                step="0.5"
                :value="draftTerminal?.engagement_ramp_s ?? 3.0"
                @change="
                  updateTerminal({
                    engagement_ramp_s:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      3.0,
                  })
                "
              />
            </label>
          </div>
          <section
            class="frg-regime"
            data-testid="frg-terminal-command-envelope"
          >
            <header class="frg-regime__head">
              <strong>Pressure-history command envelope</strong>
              <button
                v-if="!draftTerminal?.command_envelope"
                type="button"
                class="frg-sched__action"
                @click="enableTerminalEnvelope"
              >
                Enable typed q̄ envelope
              </button>
              <button
                v-else
                type="button"
                class="frg-sched__action"
                @click="updateTerminal({ command_envelope: undefined })"
              >
                Use fixed hard limits
              </button>
            </header>
            <template v-if="draftTerminal?.command_envelope">
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">q̄ floor (Pa)</span>
                <input
                  type="number"
                  min="0.001"
                  step="1"
                  class="frg-field__input frg-field__input--narrow"
                  :value="draftTerminal.command_envelope.q_floor_pa"
                  @change="
                    updateTerminalEnvelope({
                      q_floor_pa: Number(
                        ($event.target as HTMLInputElement).value,
                      ),
                    })
                  "
                />
              </label>
              <section
                v-for="regime in ['rising_q', 'falling_q'] as const"
                :key="regime"
                class="frg-regime"
                :data-terminal-regime="regime"
              >
                <header class="frg-regime__head">
                  <strong>{{
                    regime === "rising_q" ? "Rising q̄" : "Falling q̄"
                  }}</strong>
                  <button
                    type="button"
                    class="frg-sched__action"
                    @click="addTerminalEnvelopeBand(regime)"
                  >
                    Add q̄ band
                  </button>
                </header>
                <article
                  v-for="(band, bandIndex) in draftTerminal.command_envelope[
                    regime
                  ]"
                  :key="`${regime}-${bandIndex}`"
                  class="frg-regime-band"
                >
                  <div class="frg-edit-grid">
                    <label class="frg-field">
                      <span class="frg-field__label">q̄ min (Pa)</span>
                      <input
                        type="number"
                        min="0"
                        step="1"
                        class="frg-field__input"
                        :value="band.q_min_pa"
                        @change="
                          updateTerminalEnvelopeBand(regime, bandIndex, {
                            q_min_pa: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <label class="frg-field">
                      <span class="frg-field__label">q̄ max (Pa; 0 = ∞)</span>
                      <input
                        type="number"
                        min="0"
                        step="1"
                        class="frg-field__input"
                        :value="band.q_max_pa"
                        @change="
                          updateTerminalEnvelopeBand(regime, bandIndex, {
                            q_max_pa: Number(
                              ($event.target as HTMLInputElement).value,
                            ),
                          })
                        "
                      />
                    </label>
                    <template
                      v-for="curve in [
                        'bias_limit_g',
                        'pitch_limit_g',
                        'yaw_limit_g',
                      ] as const"
                      :key="curve"
                    >
                      <label class="frg-field">
                        <span class="frg-field__label">{{ curve }} num</span>
                        <input
                          type="text"
                          class="frg-field__input"
                          :value="fmtArr(band[curve].num)"
                          @change="
                            updateTerminalEnvelopeCurve(
                              regime,
                              bandIndex,
                              curve,
                              'num',
                              ($event.target as HTMLInputElement).value,
                            )
                          "
                        />
                      </label>
                      <label class="frg-field">
                        <span class="frg-field__label">{{ curve }} den</span>
                        <input
                          type="text"
                          class="frg-field__input"
                          :value="fmtArr(band[curve].den)"
                          @change="
                            updateTerminalEnvelopeCurve(
                              regime,
                              bandIndex,
                              curve,
                              'den',
                              ($event.target as HTMLInputElement).value,
                            )
                          "
                        />
                      </label>
                    </template>
                  </div>
                  <button
                    type="button"
                    class="frg-sched__action"
                    :disabled="
                      draftTerminal.command_envelope[regime].length <= 1
                    "
                    @click="removeTerminalEnvelopeBand(regime, bandIndex)"
                  >
                    Remove band
                  </button>
                </article>
              </section>
            </template>
            <p v-else class="frg-field__hint">
              Fixed pitch/yaw hard limits are active. Enable the envelope to
              make terminal authority depend on measured q̄ and its
              rising/falling history.
            </p>
          </section>
        </details>

        <!-- v4 velocity-loss boost trim (theta_p / psi_p — energy management) -->
        <details
          v-show="expandedPhase === 'boost_2'"
          class="frg-terminal frg-boost"
          data-testid="frg-velocity-trim-editor"
        >
          <summary class="frg-terminal__summary">
            <span class="frg-concern frg-concern--guidance">Guidance</span>
            Boost velocity-loss trim (v4 θ_p / ψ_p)
          </summary>
          <p class="frg-boost__note">
            <Info :size="12" aria-hidden="true" />
            <span>
              Guidance-level loft/bearing trim latched at Boost&nbsp;2 entry:
              corrects the climb from the speed deficit vs the burnout-speed
              reference so the target range is met despite motor/mass
              dispersions. Leave <strong>VburnOut = 0</strong> for pure table
              tracking (inert).
            </span>
          </p>
          <div class="frg-terminal__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">VburnOut (m/s)</span>
              <input
                type="number"
                step="10"
                class="frg-field__input"
                data-testid="frg-vtrim-vburnout"
                :disabled="missionBurnoutReferenceActive"
                :value="
                  gnc.draft.frgParams?.boost_burnout_reference_speed_mps ??
                  gnc.draft.frgParams?.boost_velocity_trim?.burnout_speed_mps ??
                  0
                "
                @change="
                  updateVelocityTrim({
                    burnout_speed_mps:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
              <span
                v-if="missionBurnoutReferenceActive"
                class="frg-field__hint"
                data-testid="frg-vtrim-vburnout-mission-source"
              >
                Active Mission artifact · read-only
              </span>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Pitch gain k_v</span>
              <input
                type="number"
                step="0.05"
                class="frg-field__input"
                data-testid="frg-vtrim-kv"
                :value="gnc.draft.frgParams?.boost_velocity_trim?.kv ?? 0.7"
                @change="
                  updateVelocityTrim({
                    kv:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0.7,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Lateral ref (m/s)</span>
              <input
                type="number"
                step="1"
                class="frg-field__input"
                data-testid="frg-vtrim-lateral"
                :value="
                  gnc.draft.frgParams?.boost_velocity_trim
                    ?.lateral_ref_speed_mps ?? 0
                "
                @change="
                  updateVelocityTrim({
                    lateral_ref_speed_mps:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Lateral gain</span>
              <input
                type="number"
                step="1"
                class="frg-field__input"
                data-testid="frg-vtrim-klateral"
                :value="
                  gnc.draft.frgParams?.boost_velocity_trim?.k_lateral ?? 10
                "
                @change="
                  updateVelocityTrim({
                    k_lateral:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      10,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Guidance Teta0 (°)</span>
              <input
                type="number"
                step="1"
                class="frg-field__input"
                data-testid="frg-vtrim-reference-pitch"
                :value="
                  gnc.draft.frgParams?.boost_velocity_trim
                    ?.reference_pitch_deg ?? 0
                "
                @change="
                  updateVelocityTrim({
                    reference_pitch_deg:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Pitch trim ramp (s)</span>
              <input
                type="number"
                min="0.01"
                step="0.1"
                class="frg-field__input"
                data-testid="frg-vtrim-ramp"
                :value="
                  gnc.draft.frgParams?.boost_velocity_trim?.pitch_ramp_s ?? 5.5
                "
                @change="
                  updateVelocityTrim({
                    pitch_ramp_s:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      5.5,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Pitch shaping</span>
              <select
                class="frg-field__input"
                data-testid="frg-vtrim-shaping"
                :value="
                  gnc.draft.frgParams?.boost_velocity_trim?.shaping_model ??
                  'simple_linear'
                "
                @change="
                  updateVelocityTrim({
                    shaping_model: ($event.target as HTMLSelectElement)
                      .value as FrgBoostVelocityTrimDraft['shaping_model'],
                  })
                "
              >
                <option value="simple_linear">Simple linear</option>
                <option value="legacy_raj_v4">Legacy Raj v4</option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Guided mission branch</span>
              <input
                type="checkbox"
                class="frg-field__input"
                data-testid="frg-vtrim-guided"
                :checked="
                  gnc.draft.frgParams?.boost_velocity_trim?.guided_mode ?? false
                "
                @change="
                  updateVelocityTrim({
                    guided_mode: ($event.target as HTMLInputElement).checked,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Raise-trajectory branch</span>
              <input
                type="checkbox"
                class="frg-field__input"
                data-testid="frg-vtrim-raise"
                :checked="
                  gnc.draft.frgParams?.boost_velocity_trim
                    ?.trajectory_raise_enabled ?? false
                "
                @change="
                  updateVelocityTrim({
                    trajectory_raise_enabled: (
                      $event.target as HTMLInputElement
                    ).checked,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">HGV shaping branch</span>
              <input
                type="checkbox"
                class="frg-field__input"
                data-testid="frg-vtrim-hgv"
                :checked="
                  gnc.draft.frgParams?.boost_velocity_trim?.hgv_mode ?? false
                "
                @change="
                  updateVelocityTrim({
                    hgv_mode: ($event.target as HTMLInputElement).checked,
                  })
                "
              />
            </label>
          </div>
        </details>

        <!-- v4 M_stage() phase machine (GUIDANCE.cpp:97 — s_s state machine) -->
        <Teleport :to="globalAdvancedTarget">
          <details
            class="frg-terminal frg-boost"
            data-testid="frg-stage-machine-editor"
          >
            <summary class="frg-terminal__summary">
              <span class="frg-concern frg-concern--setup">Setup</span>
              Phase machine (v4 M_stage / s_s)
            </summary>
            <p class="frg-boost__note">
              <Info :size="12" aria-hidden="true" />
              <span>
                v4-faithful phase machine: derives the reserve SixPhase from
                time + plant q̄ + vertical velocity instead of the primary
                flight-phase estimator, so the <strong>s_s == 2</strong> sustain
                window [t_boost1_end, t_sustain_end] — which gates θ_p/ψ_p and
                the Boost&nbsp;2 pages — is reachable on any airframe. Leave
                <strong>Boost-1 end = 0</strong>
                to keep the primary FlightPhase mapping (inert, bit-identical).
              </span>
            </p>
            <div class="frg-terminal__grid">
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Boost-1 end (s)</span>
                <input
                  type="number"
                  step="0.1"
                  class="frg-field__input"
                  data-testid="frg-stage-boost1-end"
                  :value="
                    gnc.draft.frgParams?.stage_machine?.t_boost1_end_s ?? 0
                  "
                  @change="
                    updateStageMachine({
                      t_boost1_end_s:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Sustain end (s)</span>
                <input
                  type="number"
                  step="0.5"
                  class="frg-field__input"
                  data-testid="frg-stage-sustain-end"
                  :value="
                    gnc.draft.frgParams?.stage_machine?.t_sustain_end_s ?? 45
                  "
                  @change="
                    updateStageMachine({
                      t_sustain_end_s:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        45,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Terminal q̄ (Pa)</span>
                <input
                  type="number"
                  step="1000"
                  class="frg-field__input"
                  data-testid="frg-stage-terminal-qbar"
                  :value="
                    gnc.draft.frgParams?.stage_machine?.terminal_qbar_pa ??
                    10000
                  "
                  @change="
                    updateStageMachine({
                      terminal_qbar_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        10000,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Atmos floor q̄ (Pa)</span>
                <input
                  type="number"
                  step="1"
                  class="frg-field__input"
                  data-testid="frg-stage-atmos-floor"
                  :value="
                    gnc.draft.frgParams?.stage_machine?.atmos_floor_qbar_pa ??
                    10
                  "
                  @change="
                    updateStageMachine({
                      atmos_floor_qbar_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        10,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Guidance start (s)</span>
                <input
                  type="number"
                  step="0.1"
                  class="frg-field__input"
                  data-testid="frg-stage-guid-start"
                  :value="gnc.draft.frgParams?.stage_machine?.guid_start_s ?? 0"
                  @change="
                    updateStageMachine({
                      guid_start_s:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Midcourse command ramp (s)</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-stage-midcourse-command-ramp"
                  :value="
                    gnc.draft.frgParams?.stage_machine
                      ?.midcourse_entry_command_ramp_s ?? 0
                  "
                  @change="
                    updateStageMachine({
                      midcourse_entry_command_ramp_s:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
                <small class="frg-field__hint">
                  Scales Phase&nbsp;3 gravity-turn pitch/yaw commands from 0 to
                  full command after the Boost-2 → Midcourse edge. 0 disables
                  it.
                </small>
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Pressure sample boundary</span>
                <select
                  class="frg-field__input"
                  data-testid="frg-stage-pressure-boundary"
                  :value="
                    gnc.draft.frgParams?.stage_machine
                      ?.pressure_sample_boundary ?? 'current_scheduler_tick'
                  "
                  @change="
                    updateStageMachine({
                      pressure_sample_boundary: (
                        $event.target as HTMLSelectElement
                      )
                        .value as FrgStageMachineDraft['pressure_sample_boundary'],
                    })
                  "
                >
                  <option value="current_scheduler_tick">
                    Current scheduler tick
                  </option>
                  <option value="previous_scheduler_tick">
                    Previous scheduler tick (Raj v4)
                  </option>
                </select>
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Actuator phase boundary</span>
                <select
                  class="frg-field__input"
                  data-testid="frg-stage-actuator-boundary"
                  :value="
                    gnc.draft.frgParams?.stage_machine
                      ?.actuator_phase_boundary ?? 'current_controller_tick'
                  "
                  @change="
                    updateStageMachine({
                      actuator_phase_boundary: (
                        $event.target as HTMLSelectElement
                      )
                        .value as FrgStageMachineDraft['actuator_phase_boundary'],
                    })
                  "
                >
                  <option value="current_controller_tick">
                    Current controller tick
                  </option>
                  <option value="previous_controller_tick">
                    Previous controller tick (Raj v4)
                  </option>
                </select>
              </label>
            </div>
          </details>
        </Teleport>

        <!-- v4 midcourse trajectory-shaping correction (Gama_correction) -->
        <details
          v-show="
            expandedPhase === 'midcourse_asc' ||
            expandedPhase === 'ballistic' ||
            expandedPhase === 'descent_low_q'
          "
          class="frg-terminal frg-boost"
          data-testid="frg-gama-editor"
        >
          <summary class="frg-terminal__summary">
            <span class="frg-concern frg-concern--guidance">Guidance</span>
            Midcourse γ-correction (v4 Gama_correction)
          </summary>
          <p class="frg-boost__note">
            <Info :size="12" aria-hidden="true" />
            <span>
              LQR-style trajectory tracking in the coast (midcourse / ballistic
              / descent): adds Δγ = −(L_v·δv + L_x·δx + L_y·δy)/L_gama to the
              pitch command to steer back onto a nominal reference, clamped to
              ±γ_max, ramped in, active only while decelerating. Leave
              <strong>L_gama = 0</strong> or the reference empty for inert.
              <strong>v4 defined but never ran this</strong> — a NEW capability
              that must be measured, not restored behaviour.
            </span>
          </p>
          <div class="frg-terminal__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">L_x (downrange)</span>
              <input
                type="number"
                step="0.0001"
                class="frg-field__input"
                data-testid="frg-gama-lx"
                :value="gnc.draft.frgParams?.gama_correction?.L_x ?? 0"
                @change="
                  updateGamaCorrection({
                    L_x:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">L_y (altitude)</span>
              <input
                type="number"
                step="0.0001"
                class="frg-field__input"
                data-testid="frg-gama-ly"
                :value="gnc.draft.frgParams?.gama_correction?.L_y ?? 0"
                @change="
                  updateGamaCorrection({
                    L_y:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">L_v (speed)</span>
              <input
                type="number"
                step="0.0001"
                class="frg-field__input"
                data-testid="frg-gama-lv"
                :value="gnc.draft.frgParams?.gama_correction?.L_v ?? 0"
                @change="
                  updateGamaCorrection({
                    L_v:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">L_gama (normaliser)</span>
              <input
                type="number"
                step="0.1"
                class="frg-field__input"
                data-testid="frg-gama-lgama"
                :value="gnc.draft.frgParams?.gama_correction?.L_gama ?? 0"
                @change="
                  updateGamaCorrection({
                    L_gama:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Clamp γ_max (rad)</span>
              <input
                type="number"
                step="0.01"
                class="frg-field__input"
                data-testid="frg-gama-clamp"
                :value="gnc.draft.frgParams?.gama_correction?.clamp_rad ?? 0.07"
                @change="
                  updateGamaCorrection({
                    clamp_rad:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0.07,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Ramp (s)</span>
              <input
                type="number"
                step="0.5"
                class="frg-field__input"
                data-testid="frg-gama-ramp"
                :value="gnc.draft.frgParams?.gama_correction?.ramp_s ?? 3.0"
                @change="
                  updateGamaCorrection({
                    ramp_s:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
          </div>
          <div class="frg-boost__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Ref time (s)</span>
              <input
                type="text"
                class="frg-field__input"
                data-testid="frg-gama-ref-time"
                :value="
                  fmtArr(
                    gnc.draft.frgParams?.gama_correction?.reference?.time_s,
                  )
                "
                @change="
                  updateGamaReference({
                    time_s: parseNumArray(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
                placeholder="e.g. 0, 20, 40, 60"
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Ref downrange (m)</span>
              <input
                type="text"
                class="frg-field__input"
                data-testid="frg-gama-ref-downrange"
                :value="
                  fmtArr(
                    gnc.draft.frgParams?.gama_correction?.reference
                      ?.downrange_m,
                  )
                "
                @change="
                  updateGamaReference({
                    downrange_m: parseNumArray(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
                placeholder="e.g. 0, 5000, 20000, 45000"
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Ref altitude (m)</span>
              <input
                type="text"
                class="frg-field__input"
                data-testid="frg-gama-ref-altitude"
                :value="
                  fmtArr(
                    gnc.draft.frgParams?.gama_correction?.reference?.altitude_m,
                  )
                "
                @change="
                  updateGamaReference({
                    altitude_m: parseNumArray(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
                placeholder="e.g. 0, 8000, 20000, 15000"
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Ref speed (m/s)</span>
              <input
                type="text"
                class="frg-field__input"
                data-testid="frg-gama-ref-speed"
                :value="
                  fmtArr(
                    gnc.draft.frgParams?.gama_correction?.reference?.speed_mps,
                  )
                "
                @change="
                  updateGamaReference({
                    speed_mps: parseNumArray(
                      ($event.target as HTMLInputElement).value,
                    ),
                  })
                "
                placeholder="e.g. 600, 900, 700, 500"
              />
            </label>
          </div>
        </details>

        <!-- v4 body-rate EMA filter (Wx/Wy/Wz_filter) — CONTROL, not guidance -->
        <Teleport v-if="!causalProfileActive" :to="globalAdvancedTarget">
          <details
            class="frg-terminal frg-boost"
            data-testid="frg-rate-filter-editor"
          >
            <summary class="frg-terminal__summary">
              <span class="frg-concern frg-concern--control">Control</span>
              Body-rate filter (v4 Wx/Wy/Wz_filter)
            </summary>
            <p class="frg-boost__note">
              <Info :size="12" aria-hidden="true" />
              <span>
                First-order low-pass on the MEASURED body rates before the
                three-loop rate feedback (control, not guidance): filtered =
                α·raw + (1−α)·prev.
                <strong>α = 1 ⇒ passthrough</strong> (raw feedback,
                bit-identical); α ∈ (0,1) smooths (smaller = heavier). v4's
                coast weights are roll 0.10, pitch/yaw ≈ 0.048.
                <strong
                  >v4 phase-schedules these + adds a 2nd-order terminal
                  lead</strong
                >
                — this single per-axis EMA is a simplification whose effect must
                be measured.
              </span>
            </p>
            <div class="frg-terminal__grid">
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">α roll</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  class="frg-field__input"
                  data-testid="frg-rate-filter-roll"
                  :value="gnc.draft.frgParams?.rate_filter?.alpha_roll ?? 1"
                  @change="
                    updateRateFilter({
                      alpha_roll:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">α pitch</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  class="frg-field__input"
                  data-testid="frg-rate-filter-pitch"
                  :value="gnc.draft.frgParams?.rate_filter?.alpha_pitch ?? 1"
                  @change="
                    updateRateFilter({
                      alpha_pitch:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">α yaw</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  class="frg-field__input"
                  data-testid="frg-rate-filter-yaw"
                  :value="gnc.draft.frgParams?.rate_filter?.alpha_yaw ?? 1"
                  @change="
                    updateRateFilter({
                      alpha_yaw:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    })
                  "
                />
              </label>
            </div>
          </details>
        </Teleport>

        <!-- v4 roll-ANGLE PI loop (PILOT.CPP:898-906) — CONTROL, the wings-level regulator -->
        <Teleport v-if="!causalProfileActive" :to="globalAdvancedTarget">
          <details
            class="frg-terminal frg-boost"
            data-testid="frg-roll-loop-editor"
          >
            <summary class="frg-terminal__summary">
              <span class="frg-concern frg-concern--control">Control</span>
              Roll-angle PI loop (v4 wings-level)
            </summary>
            <p class="frg-boost__note">
              <Info :size="12" aria-hidden="true" />
              <span>
                Drives the bank angle φ back to zero:
                <strong>δroll += −(∫Ki·φ + Kp·φ_clamped)</strong>
                on top of the rate damping (control, not guidance). PI gains are
                <strong>Q-INVARIANT</strong> (k = K·q_design); the loop divides
                by max(q̄, q floor).
                <strong>Both gains 0 ⇒ INACTIVE</strong> (rate-only roll,
                bit-identical). The angle-error clamp is the v4 Roll_sat (clamps
                the ANGLE, not the fin).
                <strong>v4 q-schedules Kp/Ki by phase</strong> — this single
                q-normalised pair is a simplification whose effect must be
                measured.
              </span>
            </p>
            <div class="frg-terminal__grid">
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Kp·q (roll-angle P)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-kp"
                  :value="gnc.draft.frgParams?.roll_loop?.k_p_qinv ?? 0"
                  @change="
                    updateRollLoop({
                      k_p_qinv:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">Ki·q (roll-angle I)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-ki"
                  :value="gnc.draft.frgParams?.roll_loop?.k_i_qinv ?? 0"
                  @change="
                    updateRollLoop({
                      k_i_qinv:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">q̄ floor (Pa)</span>
                <input
                  type="number"
                  step="1"
                  min="1"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-qfloor"
                  :value="gnc.draft.frgParams?.roll_loop?.q_floor_pa ?? 1"
                  @change="
                    updateRollLoop({
                      q_floor_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">φ clamp bias (rad)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-sat-bias"
                  :value="
                    gnc.draft.frgParams?.roll_loop?.angle_sat_bias_rad ?? 0
                  "
                  @change="
                    updateRollLoop({
                      angle_sat_bias_rad:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">φ clamp slope (rad/Pa)</span>
                <input
                  type="number"
                  step="1e-6"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-sat-slope"
                  :value="
                    gnc.draft.frgParams?.roll_loop
                      ?.angle_sat_slope_rad_per_pa ?? 0
                  "
                  @change="
                    updateRollLoop({
                      angle_sat_slope_rad_per_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">φ clamp knee (Pa)</span>
                <input
                  type="number"
                  step="1000"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-sat-knee"
                  :value="
                    gnc.draft.frgParams?.roll_loop?.angle_sat_knee_qbar_pa ?? 0
                  "
                  @change="
                    updateRollLoop({
                      angle_sat_knee_qbar_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">φ clamp cap (rad)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-sat-cap"
                  :value="
                    gnc.draft.frgParams?.roll_loop?.angle_sat_cap_rad ?? 0
                  "
                  @change="
                    updateRollLoop({
                      angle_sat_cap_rad:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">∫ limit (rad)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-integ-limit"
                  :value="gnc.draft.frgParams?.roll_loop?.integ_limit_rad ?? 0"
                  @change="
                    updateRollLoop({
                      integ_limit_rad:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">∫ limit low-q̄ (rad)</span>
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-integ-limit-lowq"
                  :value="
                    gnc.draft.frgParams?.roll_loop?.integ_limit_lowq_rad ?? 0
                  "
                  @change="
                    updateRollLoop({
                      integ_limit_lowq_rad:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">∫ low-q̄ knee (Pa)</span>
                <input
                  type="number"
                  step="1000"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-roll-loop-integ-lowq-knee"
                  :value="
                    gnc.draft.frgParams?.roll_loop?.integ_lowq_qbar_pa ?? 0
                  "
                  @change="
                    updateRollLoop({
                      integ_lowq_qbar_pa:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
            </div>
          </details>
        </Teleport>

        <!-- v4 accelerometer feedback (Azb/Ayb_filter) — CONTROL (acceleration outer loop) -->
        <Teleport v-if="!causalProfileActive" :to="globalAdvancedTarget">
          <details
            class="frg-terminal frg-boost"
            data-testid="frg-accel-feedback-editor"
          >
            <summary class="frg-terminal__summary">
              <span class="frg-concern frg-concern--control">Control</span>
              Accel feedback (v4 Azb/Ayb_filter)
            </summary>
            <p class="frg-boost__note">
              <Info :size="12" aria-hidden="true" />
              <span>
                Closes the acceleration (outer) loop in the TERMINAL phase: the
                MEASURED body load factor is low-pass filtered then subtracted
                from the PN accel command —
                <strong>du_pitch = ac_pitch − gain·n_filtered</strong> (control,
                not guidance). <strong>gain = 0 ⇒ OPEN loop</strong> (command
                passes through, bit-identical); gain &gt; 0 closes it (v4 =
                1.0). α is the EMA weight on the load factor (v4 = 0.25). Needs
                a real accelerometer — opens automatically when absent. This
                global block is the backward-compatible fallback; the causal
                phase editor above owns boost/terminal activation, bank
                rotation, and explicit pitch/yaw signs. Rotation uses modern
                semantic channels: pitch = −body-Z/g and yaw = body-Y/g.
              </span>
            </p>
            <div class="frg-terminal__grid">
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">α (EMA)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  class="frg-field__input"
                  data-testid="frg-accel-feedback-alpha"
                  :value="gnc.draft.frgParams?.accel_feedback?.alpha ?? 0.25"
                  @change="
                    updateAccelFeedback({
                      alpha:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        1,
                    })
                  "
                />
              </label>
              <label class="frg-field frg-field--inline">
                <span class="frg-field__label">gain (0 = off)</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  class="frg-field__input"
                  data-testid="frg-accel-feedback-gain"
                  :value="gnc.draft.frgParams?.accel_feedback?.gain ?? 0"
                  @change="
                    updateAccelFeedback({
                      gain:
                        parseFloat(($event.target as HTMLInputElement).value) ||
                        0,
                    })
                  "
                />
              </label>
            </div>
          </details>
        </Teleport>

        <!-- v4 terminal glide-cruise (control_altitude + homing_phase) — GUIDANCE -->
        <details
          v-show="expandedPhase === 'terminal'"
          class="frg-terminal frg-boost"
          data-testid="frg-glide-cruise-editor"
        >
          <summary class="frg-terminal__summary">
            <span class="frg-concern frg-concern--guidance">Guidance</span>
            Terminal glide-cruise (v4 control_altitude)
          </summary>
          <p class="frg-boost__note">
            <Info :size="12" aria-hidden="true" />
            <span>
              Makes the TERMINAL phase GLIDING: hold a cruise altitude
              (altitude-hold) until the slant range to the target &lt; hand-off
              range, then blend to biased-PN over the blend time.
              <strong
                >INACTIVE unless BOTH cruise altitude &amp; hand-off range &gt;
                0</strong
              >
              (else Terminal = biased-PN immediately, bit-identical). k_alt /
              k_alt_rate are v4's gainalt / gainaltrate.
              <strong
                >v4 glides HGV/glide vehicles (currently unactivated)</strong
              >; the range-only gate + cos(γ) feed-forward are simplifications
              that must be measured.
            </span>
          </p>
          <div class="frg-terminal__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Cruise alt (m)</span>
              <input
                type="number"
                step="100"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-alt"
                :value="
                  gnc.draft.frgParams?.glide_cruise?.cruise_altitude_m ?? 0
                "
                @change="
                  updateGlideCruise({
                    cruise_altitude_m:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Hand-off range (m)</span>
              <input
                type="number"
                step="100"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-range"
                :value="gnc.draft.frgParams?.glide_cruise?.homing_range_m ?? 0"
                @change="
                  updateGlideCruise({
                    homing_range_m:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">k_alt</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-kalt"
                :value="gnc.draft.frgParams?.glide_cruise?.k_alt ?? 0.05"
                @change="
                  updateGlideCruise({
                    k_alt:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0.05,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">k_alt_rate</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-kaltrate"
                :value="gnc.draft.frgParams?.glide_cruise?.k_alt_rate ?? 0.075"
                @change="
                  updateGlideCruise({
                    k_alt_rate:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0.075,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Accel limit (g)</span>
              <input
                type="number"
                step="0.5"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-limit"
                :value="
                  gnc.draft.frgParams?.glide_cruise?.accel_limit_g ?? 17.5
                "
                @change="
                  updateGlideCruise({
                    accel_limit_g:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      17.5,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Blend (s)</span>
              <input
                type="number"
                step="0.5"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-blend"
                :value="gnc.draft.frgParams?.glide_cruise?.blend_s ?? 3"
                @change="
                  updateGlideCruise({
                    blend_s:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Outer scale</span>
              <input
                type="number"
                step="0.001"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-outer-scale"
                :value="gnc.draft.frgParams?.glide_cruise?.outer_scale ?? 1"
                @change="
                  updateGlideCruise({
                    outer_scale:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      1,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Low-q̄ outer scale</span>
              <input
                type="number"
                step="0.001"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-low-q-scale"
                :value="
                  gnc.draft.frgParams?.glide_cruise?.low_q_outer_scale ?? 0
                "
                @change="
                  updateGlideCruise({
                    low_q_outer_scale:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Low-q̄ threshold (Pa)</span>
              <input
                type="number"
                step="100"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-low-q-qbar"
                :value="gnc.draft.frgParams?.glide_cruise?.low_q_qbar_pa ?? 0"
                @change="
                  updateGlideCruise({
                    low_q_qbar_pa:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Gravity reference</span>
              <select
                class="frg-field__input"
                data-testid="frg-glide-cruise-gravity-reference"
                :value="
                  gnc.draft.frgParams?.glide_cruise?.gravity_reference ??
                  'flight_path_cosine'
                "
                @change="
                  updateGlideCruise({
                    gravity_reference: ($event.target as HTMLSelectElement)
                      .value as
                      | 'flight_path_cosine'
                      | 'body_attitude_projection',
                  })
                "
              >
                <option value="flight_path_cosine">cos(flight path)</option>
                <option value="body_attitude_projection">
                  cos(body pitch)
                </option>
              </select>
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Normalise gravity by g</span>
              <input
                type="checkbox"
                class="frg-field__input"
                data-testid="frg-glide-cruise-gravity-normalized"
                :checked="
                  gnc.draft.frgParams?.glide_cruise
                    ?.gravity_normalized_by_g ?? false
                "
                @change="
                  updateGlideCruise({
                    gravity_normalized_by_g: ($event.target as HTMLInputElement)
                      .checked,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Post-clamp scale</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-glide-cruise-post-clamp-scale"
                :value="
                  gnc.draft.frgParams?.glide_cruise?.post_clamp_scale ?? 1
                "
                @change="
                  updateGlideCruise({
                    post_clamp_scale:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      1,
                  })
                "
              />
            </label>
          </div>
        </details>

        <!-- v4 PILOT per-phase saturation + anti-windup + coast hold + departure — CONTROL -->
        <details
          class="frg-terminal frg-boost"
          data-testid="frg-saturation-editor"
        >
          <summary class="frg-terminal__summary">
            <span class="frg-concern frg-concern--control">Control</span>
            Saturation + anti-windup (v4 per-phase Teta_sat/Roll_sat)
          </summary>
          <p class="frg-boost__note">
            <Info :size="12" aria-hidden="true" />
            <span>
              Control-loop hygiene: clamps the pitch/yaw commands (|du| ≤ bias +
              slope·q̄, shrunk below the low-q̄ threshold), the roll fin (capped),
              and the integrators (anti-windup).
              <strong>All limits 0 ⇒ un-clamped (bit-identical)</strong>. The
              q̄-slopes are in <strong>rad/Pa</strong> (v4's q is a non-ISA
              scaled pressure, so the raj values are ISA-converted — cmd
              0.12/3.2e-6, roll 0.4188/1.0497e-5 cap 1.9896, integ 0.15/0.0835,
              departure 1.5708 rad/s + 0.2443 rad). The phase rail authors
              <strong>only the selected phase page</strong>, preserving the
              catalog's verified divergence in every other phase (tracked
              against TRUE q̄, an intentional + measured divergence from v4 at
              altitude — Rule #108/#109).
            </span>
          </p>
          <div class="frg-terminal__grid">
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Cmd pitch bias (rad)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-cmd-pitch-bias"
                :value="satUniform.cmd_pitch_bias_rad"
                @change="
                  updateSaturation({
                    cmd_pitch_bias_rad:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Cmd pitch slope (rad/Pa)</span>
              <input
                type="number"
                step="1e-7"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-cmd-pitch-slope"
                :value="satUniform.cmd_pitch_slope_rad_per_pa"
                @change="
                  updateSaturation({
                    cmd_pitch_slope_rad_per_pa:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Cmd yaw bias (rad)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-cmd-yaw-bias"
                :value="satUniform.cmd_yaw_bias_rad"
                @change="
                  updateSaturation({
                    cmd_yaw_bias_rad:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Cmd yaw slope (rad/Pa)</span>
              <input
                type="number"
                step="1e-7"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-cmd-yaw-slope"
                :value="satUniform.cmd_yaw_slope_rad_per_pa"
                @change="
                  updateSaturation({
                    cmd_yaw_slope_rad_per_pa:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Low-q̄ threshold (Pa)</span>
              <input
                type="number"
                step="1000"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-lowq-qbar"
                :value="satUniform.cmd_lowq_qbar_pa"
                @change="
                  updateSaturation({
                    cmd_lowq_qbar_pa:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Low-q̄ pitch mult</span>
              <input
                type="number"
                step="0.05"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-lowq-mult"
                :value="satUniform.cmd_lowq_pitch_mult"
                @change="
                  updateSaturation({
                    cmd_lowq_pitch_mult:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Low-q̄ integ pitch limit</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-lowq-integ-pitch"
                :value="satUniform.integ_pitch_lowq_limit"
                @change="
                  updateSaturation({
                    integ_pitch_lowq_limit:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Roll bias (rad)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-roll-bias"
                :value="satUniform.roll_sat_bias_rad"
                @change="
                  updateSaturation({
                    roll_sat_bias_rad:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Roll slope (rad/Pa)</span>
              <input
                type="number"
                step="1e-6"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-roll-slope"
                :value="satUniform.roll_sat_slope_rad_per_pa"
                @change="
                  updateSaturation({
                    roll_sat_slope_rad_per_pa:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Roll cap (rad)</span>
              <input
                type="number"
                step="0.1"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-roll-cap"
                :value="satUniform.roll_sat_cap_rad"
                @change="
                  updateSaturation({
                    roll_sat_cap_rad:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Integ pitch limit</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-integ-pitch"
                :value="satUniform.integ_pitch_limit"
                @change="
                  updateSaturation({
                    integ_pitch_limit:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Integ yaw limit</span>
              <input
                type="number"
                step="0.01"
                min="0"
                class="frg-field__input"
                data-testid="frg-sat-integ-yaw"
                :value="satUniform.integ_yaw_limit"
                @change="
                  updateSaturation({
                    integ_yaw_limit:
                      parseFloat(($event.target as HTMLInputElement).value) ||
                      0,
                  })
                "
              />
            </label>
            <label class="frg-field frg-field--inline">
              <span class="frg-field__label">Integ reset (coast)</span>
              <select
                class="frg-field__input"
                data-testid="frg-sat-reset-mode"
                :value="satUniform.integ_reset"
                @change="
                  updateSaturation({
                    integ_reset: ($event.target as HTMLSelectElement).value,
                  })
                "
              >
                <option value="free">free (integrate)</option>
                <option value="hold_zero">hold_zero (v4 coast)</option>
              </select>
            </label>
            <Teleport :to="globalAdvancedTarget">
              <details
                class="frg-terminal frg-boost"
                data-testid="frg-departure-guard-editor"
              >
                <summary class="frg-terminal__summary">
                  <span class="frg-concern frg-concern--setup">Setup</span>
                  Global departure guard
                </summary>
                <p class="frg-field__hint">
                  Vehicle-wide upset protection. It neutralises the fins when
                  the roll-rate and roll-fin thresholds are crossed, independent
                  of the selected phase page.
                </p>
                <div class="frg-terminal__grid">
                  <label class="frg-field frg-field--inline">
                    <span class="frg-field__label"
                      >Departure roll rate (rad/s)</span
                    >
                    <input
                      type="number"
                      step="0.1"
                      min="0"
                      class="frg-field__input"
                      data-testid="frg-sat-departure-rate"
                      :value="
                        gnc.draft.frgParams?.saturation
                          ?.departure_roll_rate_rad_s ?? 0
                      "
                      @change="
                        updateDeparture({
                          departure_roll_rate_rad_s:
                            parseFloat(
                              ($event.target as HTMLInputElement).value,
                            ) || 0,
                        })
                      "
                    />
                  </label>
                  <label class="frg-field frg-field--inline">
                    <span class="frg-field__label"
                      >Departure roll fin (rad)</span
                    >
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      class="frg-field__input"
                      data-testid="frg-sat-departure-fin"
                      :value="
                        gnc.draft.frgParams?.saturation
                          ?.departure_roll_fin_rad ?? 0
                      "
                      @change="
                        updateDeparture({
                          departure_roll_fin_rad:
                            parseFloat(
                              ($event.target as HTMLInputElement).value,
                            ) || 0,
                        })
                      "
                    />
                  </label>
                </div>
              </details>
            </Teleport>
          </div>
        </details>
      </section>
    </fieldset>

    <!-- ═══ NO DRAFT — show catalog or empty state ═══ -->
    <template v-else>
      <div
        v-if="loading"
        class="frg-sched__muted"
        data-testid="frg-sched-loading"
      >
        <Loader2 class="frg-sched__spin" :size="14" aria-hidden="true" />
        Loading catalog schedule…
      </div>

      <div
        v-else-if="error"
        class="frg-sched__error"
        data-testid="frg-sched-error"
      >
        <AlertTriangle :size="14" aria-hidden="true" />
        <span>Couldn't load the schedule.</span>
        <button type="button" class="frg-sched__retry" @click="load">
          <RefreshCw :size="12" aria-hidden="true" /> Retry
        </button>
      </div>

      <div
        v-else-if="
          (!schedule || rows.length === 0) &&
          !catalogControlProfile &&
          !catalogTerminal &&
          !catalogSaturation
        "
        class="frg-sched__empty"
        data-testid="frg-sched-empty"
      >
        <div class="frg-sched__empty-info">
          <Info :size="14" aria-hidden="true" />
          <span
            >No catalog gain schedule — author gains or run with neutral
            fins.</span
          >
        </div>
        <button
          v-if="!props.readOnly"
          type="button"
          class="frg-sched__init-btn"
          data-testid="frg-sched-init"
          @click="initializeEmptySchedule"
        >
          Initialize gain schedule (v4 defaults)
        </button>
      </div>
    </template>

    <!-- Inert notice -->
    <div class="frg-sched__inert-notice" data-testid="frg-inert-notice">
      <Info :size="13" aria-hidden="true" />
      <span
        >Fused Reserve owns both loops — the guidance/control pickers below are
        inert for this run.</span
      >
    </div>
  </section>
</template>

<style scoped>
.frg-sched {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.6rem 0.25rem;
  border-top: 1px solid rgb(51 65 85 / 0.6);
}
.frg-editor-lock {
  display: contents;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
.frg-editor-lock:disabled :is(input, select, textarea, button) {
  cursor: not-allowed;
}
.frg-sched__locked-notice,
.frg-sched__authority-note {
  display: flex;
  align-items: flex-start;
  gap: 0.4rem;
  margin: 0;
  border: 1px solid rgb(251 191 36 / 0.45);
  border-radius: 0.35rem;
  padding: 0.45rem 0.55rem;
  color: rgb(254 243 199);
  background: rgb(251 191 36 / 0.08);
  font-size: 0.68rem;
  line-height: 1.45;
}
.frg-sched__authority-note {
  border-color: rgb(34 211 238 / 0.35);
  color: rgb(165 243 252);
  background: rgb(34 211 238 / 0.06);
}
.frg-sched__head {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}
.frg-sched__icon {
  color: rgb(34 211 238);
}
.frg-sched__title {
  font-size: 0.78rem;
  font-weight: 600;
  color: rgb(226 232 240);
  margin: 0;
}
.frg-sched__clear-btn {
  margin-inline-start: auto;
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  font-size: 0.64rem;
  color: rgb(248 113 113);
  border: 1px solid rgb(248 113 113 / 0.3);
  border-radius: 0.25rem;
  padding: 0.1rem 0.35rem;
  background: none;
  cursor: pointer;
}
.frg-sched__clear-btn:hover {
  background: rgb(248 113 113 / 0.1);
}

/* ── Generation-status indicator ── */
.frg-sched__status {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 0.9rem;
  padding: 0.1rem 0.15rem 0.15rem;
}
.frg-status {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.66rem;
}
.frg-status__key {
  color: rgb(148 163 184);
}
.frg-status__badge {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-weight: 600;
  padding: 0.08rem 0.4rem;
  border-radius: 0.25rem;
  border: 1px solid transparent;
}
/* generated ⇒ emerald, catalog ⇒ cyan, operator ⇒ amber, empty/none ⇒ slate */
.frg-status__badge[data-source="generated"] {
  color: rgb(52 211 153);
  border-color: rgb(52 211 153 / 0.35);
  background: rgb(52 211 153 / 0.1);
}
.frg-status__badge[data-source="catalog"] {
  color: rgb(34 211 238);
  border-color: rgb(34 211 238 / 0.35);
  background: rgb(34 211 238 / 0.1);
}
.frg-status__badge[data-source="operator"] {
  color: rgb(251 191 36);
  border-color: rgb(251 191 36 / 0.35);
  background: rgb(251 191 36 / 0.1);
}
.frg-status__badge[data-source="empty"],
.frg-status__badge[data-source="none"] {
  color: rgb(148 163 184);
  border-color: rgb(148 163 184 / 0.3);
  background: rgb(148 163 184 / 0.08);
}

/* ── Boost guidance reference override ── */
.frg-boost__note {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin: 0.35rem 0 0.5rem;
  font-size: 0.66rem;
  line-height: 1.35;
  color: rgb(148 163 184);
}
.frg-boost__note svg {
  flex: none;
  margin-top: 0.1rem;
}
.frg-boost__grid {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.frg-sched__muted,
.frg-sched__error {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.72rem;
  color: rgb(148 163 184);
}
.frg-sched__empty {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.frg-sched__empty-info {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.72rem;
  color: rgb(148 163 184);
}
.frg-sched__init-btn {
  align-self: flex-start;
  padding: 0.3rem 0.7rem;
  font-size: 0.72rem;
  border: 1px solid rgb(56 189 248 / 0.4);
  border-radius: 4px;
  background: rgb(56 189 248 / 0.08);
  color: rgb(56 189 248);
  cursor: pointer;
  transition: background 0.15s;
}
.frg-sched__init-btn:hover {
  background: rgb(56 189 248 / 0.18);
}
.frg-sched__init-btn:disabled {
  cursor: not-allowed;
  color: rgb(100 116 139);
  border-color: rgb(71 85 105 / 0.55);
  background: rgb(30 41 59 / 0.35);
}
.frg-sched__init-btn--baseline {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  width: 100%;
}
.frg-baseline {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  padding: 0.5rem;
  border: 1px solid rgb(251 191 36 / 0.28);
  border-inline-start-width: 3px;
  border-radius: 0.35rem;
  background: rgb(251 191 36 / 0.055);
}
.frg-baseline[data-state="locked"] {
  border-color: rgb(100 116 139 / 0.45);
  background: rgb(30 41 59 / 0.42);
}
.frg-baseline__copy {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  color: rgb(203 213 225);
  font-size: 0.68rem;
  line-height: 1.4;
}
.frg-baseline__copy svg {
  flex: none;
  margin-top: 0.1rem;
  color: rgb(251 191 36);
}
.frg-baseline[data-state="locked"] .frg-baseline__copy svg {
  color: rgb(148 163 184);
}
.frg-baseline__blocked {
  margin: 0;
  color: rgb(248 113 113);
  font-size: 0.64rem;
  line-height: 1.35;
}
.frg-phase-rail {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  min-width: 0;
  padding: 0.2rem 0.05rem 0.35rem;
}
.frg-phase-rail::after {
  position: absolute;
  z-index: 2;
  inset-inline-end: 0.05rem;
  bottom: 0.55rem;
  display: grid;
  width: 1.15rem;
  height: 1.8rem;
  place-items: center;
  border-radius: 999px;
  background: rgb(15 23 42 / 0.88);
  color: rgb(34 211 238);
  content: "›";
  font-size: 0.9rem;
  pointer-events: none;
}
.frg-phase-rail__current {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  color: rgb(148 163 184);
  font-size: 0.62rem;
}
.frg-phase-rail__current strong {
  overflow: hidden;
  color: rgb(226 232 240);
  font-size: 0.72rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.frg-phase-rail__track {
  display: flex;
  align-items: stretch;
  gap: 0;
  overflow-x: auto;
  padding: 0.15rem 1.1rem 0.35rem 0;
  scroll-padding-inline: 1rem;
  scroll-snap-type: inline proximity;
  scrollbar-width: thin;
}
.frg-phase-rail__stop {
  position: relative;
  display: flex;
  flex: 0 0 5.4rem;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.1rem;
  padding: 0.35rem 0.4rem 0.3rem;
  border: 0;
  border-top: 2px solid rgb(71 85 105);
  background: rgb(15 23 42 / 0.24);
  color: rgb(148 163 184);
  text-align: start;
  cursor: pointer;
  scroll-snap-align: center;
}
.frg-phase-rail__stop::before {
  position: absolute;
  top: -0.27rem;
  inset-inline-start: 0.35rem;
  width: 0.42rem;
  height: 0.42rem;
  border: 1px solid rgb(100 116 139);
  border-radius: 50%;
  background: rgb(15 23 42);
  content: "";
}
.frg-phase-rail__stop:hover,
.frg-phase-rail__stop:focus-visible {
  background: rgb(34 211 238 / 0.06);
  color: rgb(226 232 240);
}
.frg-phase-rail__stop:focus-visible {
  outline: 1px solid rgb(34 211 238);
  outline-offset: -1px;
}
.frg-phase-rail__stop.is-active {
  border-top-color: rgb(34 211 238);
  background: rgb(34 211 238 / 0.09);
  color: rgb(226 232 240);
}
.frg-phase-rail__stop.is-active::before {
  border-color: rgb(34 211 238);
  background: rgb(34 211 238);
  box-shadow: 0 0 0 3px rgb(34 211 238 / 0.12);
}
.frg-phase-rail__index {
  font:
    600 0.52rem/1 ui-monospace,
    monospace;
  color: rgb(100 116 139);
}
.frg-phase-rail__stop.is-active .frg-phase-rail__index {
  color: rgb(34 211 238);
}
.frg-phase-rail__label {
  overflow: hidden;
  max-width: 100%;
  font-size: 0.67rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.frg-phase-panel {
  overflow: hidden;
  border: 1px solid rgb(51 65 85 / 0.75);
  border-radius: 0.4rem;
  background: rgb(15 23 42 / 0.42);
}
.frg-phase-panel__head,
.frg-phase-panel__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}
.frg-phase-panel__head {
  padding: 0.5rem;
  border-bottom: 1px solid rgb(51 65 85 / 0.55);
  background: rgb(30 41 59 / 0.42);
}
.frg-phase-panel__head h5,
.frg-phase-panel__section h6,
.frg-policy-regime h6 {
  margin: 0;
}
.frg-phase-panel__head h5 {
  color: rgb(226 232 240);
  font-size: 0.76rem;
}
.frg-phase-panel__eyebrow {
  display: block;
  margin-bottom: 0.1rem;
  color: rgb(100 116 139);
  font:
    600 0.52rem/1.2 ui-monospace,
    monospace;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.frg-phase-panel__section {
  padding: 0.48rem 0.55rem;
  border-bottom: 1px solid rgb(51 65 85 / 0.4);
}
.frg-phase-panel__section:last-child {
  border-bottom: 0;
}
.frg-phase-panel__section h6 {
  color: rgb(203 213 225);
  font-size: 0.66rem;
  letter-spacing: 0.02em;
}
.frg-phase-panel__section p {
  margin: 0.28rem 0 0;
  color: rgb(203 213 225);
  font-size: 0.64rem;
  line-height: 1.45;
}
.frg-phase-panel__section .frg-phase-panel__meta {
  color: rgb(148 163 184);
}
.frg-phase-panel__section-head > span {
  color: rgb(100 116 139);
  font:
    0.58rem/1.2 ui-monospace,
    monospace;
}
.frg-regime-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
  margin-top: 0.35rem;
}
.frg-regime-strip__item {
  padding: 0.16rem 0.3rem;
  border: 1px solid rgb(34 211 238 / 0.22);
  border-radius: 0.2rem;
  color: rgb(125 211 252);
  background: rgb(34 211 238 / 0.055);
  font:
    0.56rem/1.25 ui-monospace,
    monospace;
}
.frg-policy-details,
.frg-global-context {
  margin-top: 0.4rem;
  color: rgb(148 163 184);
  font-size: 0.62rem;
}
.frg-policy-details > summary,
.frg-global-context > summary {
  color: rgb(125 211 252);
  cursor: pointer;
}
.frg-policy-regime {
  margin-top: 0.45rem;
}
.frg-policy-regime h6 {
  margin-bottom: 0.2rem;
  color: rgb(148 163 184);
  font:
    600 0.58rem/1.3 ui-monospace,
    monospace;
}
.frg-policy-band {
  display: grid;
  grid-template-columns: 3.2rem minmax(5.6rem, 1fr);
  gap: 0.15rem 0.45rem;
  padding: 0.25rem 0;
  border-top: 1px solid rgb(51 65 85 / 0.35);
  color: rgb(148 163 184);
}
.frg-policy-band code {
  color: rgb(203 213 225);
  font-size: 0.58rem;
}
.frg-policy-band__facts {
  display: flex;
  grid-column: 1 / -1;
  flex-wrap: wrap;
  gap: 0.2rem;
  margin-top: 0.1rem;
}
.frg-policy-band .frg-policy-band__fact {
  padding: 0.12rem 0.25rem;
  border: 1px solid rgb(100 116 139 / 0.38);
  border-radius: 0.18rem;
  color: rgb(148 163 184);
  background: rgb(30 41 59 / 0.36);
  font-size: 0.54rem;
}
.frg-global-context {
  margin-top: 0;
  padding: 0.4rem 0.5rem;
  border: 1px solid rgb(51 65 85 / 0.55);
  border-radius: 0.35rem;
  background: rgb(15 23 42 / 0.3);
}
.frg-global-context__grid {
  display: grid;
  gap: 0.25rem;
  margin-top: 0.4rem;
  color: rgb(148 163 184);
  font-size: 0.62rem;
}
.frg-global-context__departure {
  display: grid;
  gap: 0.2rem;
  padding-top: 0.3rem;
  border-top: 1px solid rgb(51 65 85 / 0.45);
}
.frg-global-context__departure-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
}
.frg-global-context__departure-head strong {
  color: rgb(226 232 240);
}
.frg-sched__draft-notice {
  font-size: 0.7rem;
  color: rgb(74 222 128);
  margin: 0;
}
.frg-sched__inert-notice {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  font-size: 0.68rem;
  color: rgb(251 191 36);
  background: rgb(251 191 36 / 0.06);
  border: 1px solid rgb(251 191 36 / 0.2);
  border-radius: 0.35rem;
  padding: 0.35rem 0.5rem;
  margin-top: 0.3rem;
  line-height: 1.4;
}
.frg-sched__error {
  color: rgb(248 113 113);
}
.frg-sched__retry {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  margin-inline-start: auto;
  font-size: 0.68rem;
  color: rgb(226 232 240);
  border: 1px solid rgb(71 85 105);
  border-radius: 0.3rem;
  padding: 0.1rem 0.35rem;
  cursor: pointer;
}
.frg-sched__spin {
  animation: frg-spin 1s linear infinite;
}
@keyframes frg-spin {
  to {
    transform: rotate(360deg);
  }
}
.frg-sched__note {
  font-size: 0.66rem;
  line-height: 1.35;
  color: rgb(148 163 184);
  margin: 0 0 0.15rem;
}
.frg-sched__phases {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.frg-sched__phase {
  border: 1px solid rgb(51 65 85 / 0.5);
  border-radius: 0.45rem;
  padding: 0.4rem 0.5rem;
  background: rgb(15 23 42 / 0.35);
}
.frg-sched__phase-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 0.25rem;
}
.frg-sched__phase-name {
  font-size: 0.72rem;
  font-weight: 600;
  color: rgb(226 232 240);
}
.frg-sched__form-badge {
  font-size: 0.6rem;
  font-family: ui-monospace, monospace;
  color: rgb(34 211 238);
  border: 1px solid rgb(34 211 238 / 0.35);
  border-radius: 0.25rem;
  padding: 0.02rem 0.28rem;
}
.frg-sched__form-badge[data-none="true"] {
  color: rgb(148 163 184);
  border-color: rgb(71 85 105);
}
.frg-sched__neutral {
  font-size: 0.68rem;
  color: rgb(148 163 184);
  font-style: italic;
}
.frg-sched__gains {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}
.frg-sched__gain {
  display: grid;
  grid-template-columns: 3rem 4.2rem 1fr 96px;
  align-items: center;
  gap: 0.4rem;
}
.frg-sched__gain-name {
  font-size: 0.66rem;
  font-family: ui-monospace, monospace;
  color: rgb(203 213 225);
}
.frg-sched__gain-form {
  font-size: 0.62rem;
  color: rgb(34 211 238);
}
.frg-sched__gain-formula {
  font-size: 0.62rem;
  color: rgb(148 163 184);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.frg-sched__spark {
  width: 96px;
  height: 22px;
  color: rgb(34 211 238);
}

/* ── Editor styles ── */
.frg-sched__editor {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.frg-operator-phase-context {
  padding: 0.35rem;
  border: 1px solid rgb(34 211 238 / 0.2);
  border-radius: 0.45rem;
  background: rgb(8 47 73 / 0.12);
}
.frg-operator-phase-context__modules {
  margin-top: 0.2rem;
  padding: 0.45rem 0.2rem 0.05rem;
  border-top: 1px solid rgb(51 65 85 / 0.55);
}
.frg-operator-phase-context__modules p {
  margin: 0.2rem 0 0;
}
.frg-edit-phase {
  border: 1px solid rgb(51 65 85 / 0.5);
  border-radius: 0.4rem;
  background: rgb(15 23 42 / 0.35);
  overflow: hidden;
}
.frg-edit-phase__head {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.3rem 0.45rem;
  width: 100%;
  background: none;
  border: none;
  color: rgb(226 232 240);
  font-size: 0.72rem;
  cursor: pointer;
  text-align: left;
}
.frg-edit-phase__head:hover {
  background: rgb(51 65 85 / 0.3);
}
.frg-edit-phase__name {
  font-weight: 600;
  flex: 1;
}
.frg-edit-phase__badge {
  font-size: 0.6rem;
  font-family: ui-monospace, monospace;
  color: rgb(34 211 238);
  border: 1px solid rgb(34 211 238 / 0.3);
  border-radius: 0.2rem;
  padding: 0 0.25rem;
}
.frg-edit-phase__body {
  padding: 0.35rem 0.5rem 0.5rem;
  border-top: 1px solid rgb(51 65 85 / 0.4);
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}
.frg-operator-phase-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(7rem, 1fr));
  gap: 0.3rem;
  padding: 0.4rem;
  border: 1px solid rgb(51 65 85 / 0.5);
  border-radius: 0.3rem;
  background: rgb(15 23 42 / 0.45);
}
.frg-operator-phase-summary > div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 0.08rem;
}
.frg-operator-phase-summary span,
.frg-operator-phase-summary__origin {
  color: rgb(148 163 184);
  font-size: 0.58rem;
}
.frg-operator-phase-summary strong {
  color: rgb(226 232 240);
  font-size: 0.66rem;
  line-height: 1.3;
}
.frg-operator-phase-summary__origin {
  grid-column: 1 / -1;
  padding-top: 0.25rem;
  border-top: 1px solid rgb(51 65 85 / 0.45);
  color: rgb(251 191 36);
}
.frg-global-context__advanced {
  margin-top: 0.4rem;
}
.frg-global-context__advanced :deep(.frg-global-advanced-target) {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.frg-edit-phase__neutral-note {
  font-size: 0.68rem;
  color: rgb(148 163 184);
  font-style: italic;
  margin: 0;
}
/* Each gain (k_att …) is a self-contained card: the channel name is a
   full-width heading and every sub-control is a stacked (label-over-input)
   field placed on a responsive grid, so nothing is ever crushed to a sliver
   or overlapped — the inspector column is only ~320 px wide. */
.frg-gain-row {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(6.5rem, 1fr));
  align-items: end;
  gap: 0.35rem 0.4rem;
  margin-top: 0.3rem;
  padding: 0.4rem 0.45rem;
  border: 1px solid rgb(51 65 85 / 0.45);
  border-radius: 0.35rem;
  background: rgb(15 23 42 / 0.3);
}
.frg-gain-row__name {
  grid-column: 1 / -1;
  padding-bottom: 0.15rem;
  border-bottom: 1px solid rgb(51 65 85 / 0.5);
  font:
    600 0.68rem/1.2 ui-monospace,
    monospace;
  color: rgb(125 211 252);
}
/* Action button + provenance hint each take their own full-width line. */
.frg-gain-row > .frg-sched__action,
.frg-gain-row > .frg-field__hint {
  grid-column: 1 / -1;
  justify-self: start;
  margin: 0;
}
.frg-field {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
}
.frg-field--inline {
  display: flex;
  flex: initial;
  flex-direction: column;
  align-items: stretch;
  gap: 0.12rem;
  min-width: 0;
}
/* Long channel labels wrap instead of overflowing their track. */
.frg-field--inline > .frg-field__label {
  white-space: normal;
  line-height: 1.2;
}
.frg-field--inline > .frg-field__input,
.frg-field--inline > .frg-field__select {
  flex: initial;
  width: 100%;
}
.frg-field__label {
  font-size: 0.62rem;
  color: rgb(148 163 184);
  white-space: nowrap;
}
.frg-field__select,
.frg-field__input {
  font-size: 0.68rem;
  font-family: ui-monospace, monospace;
  background: rgb(15 23 42 / 0.8);
  border: 1px solid rgb(71 85 105);
  border-radius: 0.25rem;
  color: rgb(226 232 240);
  padding: 0.2rem 0.35rem;
  min-width: 0;
  flex: 1;
}
.frg-field__input--narrow {
  max-width: 5rem;
  flex: unset;
}
.frg-field__select:focus,
.frg-field__input:focus {
  outline: none;
  border-color: rgb(34 211 238 / 0.6);
}
.frg-terminal {
  border: 1px solid rgb(51 65 85 / 0.5);
  border-radius: 0.4rem;
  background: rgb(15 23 42 / 0.35);
  padding: 0.35rem 0.5rem;
}
.frg-terminal__summary {
  font-size: 0.72rem;
  font-weight: 600;
  color: rgb(226 232 240);
  cursor: pointer;
}
/* Concern taxonomy chips (J-FRG-UI-CONCERN): colour-code each editor block as
   Guidance / Control / Setup so the operator can distinguish subsystem at a
   glance within a phase. Purely visual — no field, wire, or testid change. */
.frg-concern {
  display: inline-block;
  font-size: 0.6rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.02em;
  padding: 0.05rem 0.35rem;
  border-radius: 0.6rem;
  margin-right: 0.4rem;
  vertical-align: middle;
  border: 1px solid transparent;
}
.frg-concern--guidance {
  color: rgb(251 191 36);
  background: rgb(120 53 15 / 0.35);
  border-color: rgb(180 83 9 / 0.5);
}
.frg-concern--control {
  color: rgb(125 211 252);
  background: rgb(12 74 110 / 0.35);
  border-color: rgb(3 105 161 / 0.5);
}
.frg-concern--setup {
  color: rgb(203 213 225);
  background: rgb(30 41 59 / 0.5);
  border-color: rgb(71 85 105 / 0.5);
}
.frg-terminal__grid {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.35rem;
}

/* ── Field group + pressure-regime structure ──
   These classes previously had no scoped rules, so field groups collapsed to
   raw inline flow and the action buttons rendered as unstyled native buttons.
   A single-column stack keeps every labelled field full-width and legible in
   the narrow inspector; the regime/band/table wrappers give the causal editor
   visible structure. */
.frg-edit-grid {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
/* One labelled control per line: label + input share row 1, any hint drops to
   its own line. Long labels wrap instead of crushing the input, and checkboxes
   keep their intrinsic size rather than stretching. */
.frg-edit-grid > .frg-field {
  align-items: center;
  flex-wrap: wrap;
  gap: 0.15rem 0.5rem;
}
.frg-edit-grid > .frg-field > .frg-field__label {
  white-space: normal;
  line-height: 1.2;
}
.frg-edit-grid > .frg-field > .frg-field__hint {
  flex-basis: 100%;
}
.frg-edit-grid > .frg-field > input[type="checkbox"] {
  flex: 0 0 auto;
  width: auto;
  margin-inline-start: auto;
}

.frg-sched__action {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0.14rem 0.45rem;
  font-size: 0.64rem;
  color: rgb(125 211 252);
  border: 1px solid rgb(34 211 238 / 0.35);
  border-radius: 0.25rem;
  background: rgb(34 211 238 / 0.07);
  cursor: pointer;
  transition: background 0.15s;
}
.frg-sched__action:hover:not(:disabled) {
  background: rgb(34 211 238 / 0.16);
}
.frg-sched__action:disabled {
  color: rgb(100 116 139);
  border-color: rgb(71 85 105 / 0.5);
  background: rgb(30 41 59 / 0.35);
  cursor: not-allowed;
}

.frg-regime {
  margin-top: 0.5rem;
  padding: 0.4rem 0.45rem;
  border: 1px solid rgb(51 65 85 / 0.5);
  border-radius: 0.4rem;
  background: rgb(15 23 42 / 0.24);
}
.frg-regime__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.35rem;
}
.frg-regime__head > strong {
  font:
    600 0.7rem/1.2 ui-monospace,
    monospace;
  color: rgb(226 232 240);
  word-break: break-word;
}
.frg-regime-band {
  margin-top: 0.4rem;
  padding-top: 0.4rem;
  border-top: 1px dashed rgb(51 65 85 / 0.55);
}
.frg-regime-band:first-of-type {
  margin-top: 0;
  padding-top: 0;
  border-top: 0;
}
.frg-regime-band > .frg-sched__clear-btn {
  margin-top: 0.4rem;
}
.frg-gain-surface {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  margin-top: 0.4rem;
  padding: 0.4rem 0.45rem;
  border: 1px solid rgb(34 211 238 / 0.25);
  border-radius: 0.35rem;
  background: rgb(8 47 73 / 0.18);
}
.frg-field__hint {
  font-size: 0.58rem;
  line-height: 1.35;
  color: rgb(148 163 184);
}
</style>
