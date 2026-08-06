import type { FrgPressureRegime } from "@/types/gnc";

/**
 * The authoring surface contract for the fused-reserve causal control profile.
 *
 * These two tables decide which gain channels and which pressure regimes the
 * operator can actually author. They live here — not inside the card — so the
 * contract can be asserted against the shipped catalogs by a test instead of
 * being re-derived by scraping the component source (Rule #23, Rule #59).
 *
 * Adding a channel or a regime to a catalog WITHOUT adding it here produces an
 * unauthorable field: the value ships, influences the run, and the operator has
 * no control and no disclosure for it (Rule #47 / #49 / #113). The closure test
 * `frg_editable_surface_closure.spec.ts` fails loudly in that case.
 */
export const FRG_PROFILE_GAIN_NAMES = [
  "k_att",
  "k_rate",
  "k_int",
  "k_roll",
  "k_att_yaw",
  "k_rate_yaw",
  "k_int_yaw",
  "k_inner_pitch",
  "k_inner_yaw",
  "k_roll_att",
  "k_roll_int",
] as const;

export type FrgProfileGainName = (typeof FRG_PROFILE_GAIN_NAMES)[number];

/**
 * Pressure regimes authorable per phase.
 *
 * Mirrors the recovered v4 band structure: the boost phases split around the
 * peak-q latch (`pik_q`) and then on the q̄ threshold, the mid/ballistic/descent
 * phases carry a single band, and terminal splits on the rising/falling-q̄
 * latch.
 */
export const FRG_REGIMES_BY_PHASE: Readonly<
  Record<string, readonly FrgPressureRegime[]>
> = Object.freeze({
  boost_1: ["pre_peak_low_q", "pre_peak_high_q", "post_peak"],
  boost_2: ["pre_peak_low_q", "pre_peak_high_q", "post_peak"],
  midcourse_asc: ["nominal"],
  ballistic: ["nominal"],
  descent_low_q: ["nominal"],
  terminal: ["terminal_rising_q", "terminal_falling_q"],
});

/**
 * Fields of the v4 M_stage() phase-machine block.
 *
 * These decide WHEN each phase ends, so they gate which per-phase gain page is
 * live. They travel on `frg_params.stage_machine` and the runtime honours them
 * in `fused_reserve_loader._apply_frg_params`; the closure test asserts every
 * catalog-shipped key here has an authoring control.
 */
export const FRG_STAGE_MACHINE_KEYS = [
  "t_boost1_end_s",
  "t_sustain_end_s",
  "terminal_qbar_pa",
  "atmos_floor_qbar_pa",
  "guid_start_s",
  "midcourse_entry_command_ramp_s",
  "pressure_sample_boundary",
  "actuator_phase_boundary",
] as const;

/**
 * Draft keys that an enabled causal profile replaces.
 *
 * `frgCatalogBaseline` refuses to publish them alongside an enabled profile and
 * `buildFrgRuntimeParams` strips them again at the wire. Listing them once here
 * keeps the two removal sites and the closure test from drifting apart.
 */
export const FRG_PROFILE_SUPERSEDED_DRAFT_KEYS = [
  "phases",
  "rate_filter",
  "roll_loop",
  "accel_feedback",
] as const;

/**
 * Regime-band keys that are NOT `<channel>_num` / `<channel>_den` pairs.
 *
 * Each one is authored by its own dedicated control in the card rather than by
 * the generic channel table. The list is exhaustive against
 * `FrgPhaseGainsDraft`: a catalog band key that is neither an authorable
 * channel nor listed here has no operator control, and the closure test fails.
 * Adding a key to a catalog therefore forces adding both the control and the
 * entry here — the surface cannot silently grow (Rule #47 / #49 / #113).
 */
export const FRG_BAND_META_KEYS = [
  "form",
  "q_floor_pa",
  "q_min_pa",
  "q_max_pa",
  "gain_surfaces",
  "gain_max_abs",
  "transition_blend_s",
  "transition_time_origin",
  "transition_blend_max_fraction",
  "transition_from_explicit",
  "transition_from_previous_edge_source",
  "regime_entry_latched_scale",
  "regime_entry_latched_from",
  // q-normalised scalar shorthand accepted by `form: "q_norm_scalar"` bands.
  "k_att",
  "k_rate",
  "k_int",
  "k_roll",
] as const;

/**
 * Top-level `frg_control_profile` keys, exhaustive against the wire model.
 *
 * `FRG_BAND_META_KEYS` closes the REGIME-BAND surface, but nothing closed the
 * PROFILE surface: `launch_gate`, `pressure_tracking`, `actuator_model` and
 * `output_allocation` appear in no contract list, so a profile-level catalog
 * key could ship with no operator control and no test would fail. That gap is
 * how `surface_mach_coordinate` — a key that silently changes which gain-table
 * cell the terminal inner rate loop reads — would have slipped through.
 *
 * Same rule as the band list: a profile key that is neither structural nor
 * listed here has no authoring control, and the closure test fails. Adding a
 * key to a catalog therefore forces adding both the control and the entry
 * here (Rule #47 / #49 / #113).
 */
export const FRG_PROFILE_META_KEYS = [
  // Structural: carried by the draft, not authored as a control.
  "schema_version",
  "enabled",
  // Each of these is authored by its own dedicated control in the card.
  "launch_gate",
  "pressure_tracking",
  "surface_mach_coordinate",
  "actuator_model",
  "output_allocation",
  "phases",
  "regime_gains",
] as const;

/**
 * Per-phase page keys, exhaustive against `FrgControlPhaseProfileWire`.
 *
 * The third and last unclosed FRG surface. `FRG_BAND_META_KEYS` closes the
 * regime bands and `FRG_PROFILE_META_KEYS` the profile, but a key added under
 * `phases.<phase>` was still ungated — which is exactly how the per-axis
 * `inner_rate_integrator` gates could have shipped with no operator control.
 * Those gates decide whether a control loop runs at all, so "ungated" here is
 * not cosmetic.
 *
 * Same rule as the other two lists (Rule #47 / #49 / #113).
 */
export const FRG_PHASE_META_KEYS = [
  "rate_filter",
  "frame",
  "inner_rate_integrator",
  "roll_loop",
  "accel_feedback",
] as const;

/**
 * Render one authored coefficient without losing a single bit.
 *
 * Rule #36: what the operator reads must BE the authored value, because the
 * same string is parsed straight back into the draft when the field changes.
 * The previous `toPrecision(6)` proxy silently rewrote v4-exact coefficients
 * on any edit — e.g. the terminal rate numerator 1.6883382831148435 became
 * 1.68834, a 1.0e-6 relative shift, three orders above the parity band the
 * legacy comparison is scored in.
 *
 * `String(v)` and `v.toExponential()` are both specified to emit exactly the
 * digits needed to identify the double, so both satisfy `Number(s) === v`.
 * Taking the shorter keeps the field readable without trading away exactness.
 */
export function formatExactNumber(value: number): string {
  const plain = String(value);
  if (!Number.isFinite(value)) return plain;
  const exponential = value.toExponential();
  return exponential.length < plain.length ? exponential : plain;
}

/** Comma-joined {@link formatExactNumber}; empty string for an empty array. */
export function formatExactNumberArray(
  values: readonly number[] | undefined,
): string {
  if (!values || values.length === 0) return "";
  return values.map(formatExactNumber).join(", ");
}
