/**
 * R3.7.5 — Propulsion composer preview API client.
 *
 * Mirrors `py_glue/m13_py/server/propulsion_preview.py`. The composer
 * pane sends the operator's per-stage choices to the server, which
 * runs the real C++ engine bindings and returns per-stage thrust /
 * Isp / burn-time + cumulative ΔV via the Tsiolkovsky stack.
 *
 * @req SR-UX-PROP-COMPOSER-001
 */
import { api } from "./client";
import { formatRunError } from "../lib/runErrorMessage";

// ─────────────────────────────────────────────────────────────────────
// Per-kind input shapes
// ─────────────────────────────────────────────────────────────────────

export interface SolidStageInput {
  nominal_thrust_N: number;
  isp_s: number;
  burn_time_s: number;
  /**
   * J-PROP.NOZZLE-EXIT — explicit nozzle exit area (m²) for thrust
   * altitude correction (`F_alt = F_SL + (P_SL - P_amb)·A_exit`).
   * Authored directly here instead of back-derived from an SL/vac
   * thrust split. `undefined`/`null` ⇒ inherit the catalog stage's
   * value server-side; `0` ⇒ altitude correction disabled (constant
   * thrust — the legacy bit-exact behaviour). Typical tactical-SRM
   * values 0.001–0.05 m².
   */
  nozzle_exit_area_m2?: number | null;
  /**
   * Effective/static nozzle exit pressure Pe (Pa). Undefined/null inherits
   * the catalog value and then the backend's 101325 Pa default.
   */
  nozzle_exit_pressure_pa?: number | null;
  /**
   * Axial nozzle exit-plane station from nose (m). Undefined/null inherits
   * the catalog station and then the runtime geometry-length fallback.
   */
  nozzle_exit_station_from_nose_m?: number | null;
  /**
   * J-R7.11.12 Phase F.12 — Dual-thrust SRM mode.
   *
   * When `true`, the 4 boost-and-sustain fields define a two-phase
   * trapezoidal thrust profile (AIM-9/AIM-120/Sparrow class tactical
   * SRM signature: high-thrust boost ~1s + lower-thrust sustain
   * ~5-15s). The Python `_preview_solid` returns the impulse-weighted
   * average thrust + total duration so the Tsiolkovsky ΔV calculation
   * stays honest.
   *
   * Default `false` keeps every legacy run bit-exact.
   *
   * @req SR-DSN-MULTISTAGE-DUAL-THRUST-001
   */
  dual_thrust?: boolean;
  boost_thrust_N?: number | null;
  boost_duration_s?: number | null;
  sustain_thrust_N?: number | null;
  sustain_duration_s?: number | null;
}

/**
 * J-R3.7.4-THROTTLE — Operator-facing throttle policy for the composer.
 *
 * Three modes the composer's picker offers:
 *  - `constant` — single scalar throttle held flat across the burn
 *    (legacy R3.7.4 behaviour; bit-exact-preserved).
 *  - `linear-ramp` — two-anchor profile, throttle ramps linearly from
 *    `start` at t=0 to `end` at t=`ramp_duration_s`, then holds.
 *  - `waypoints` — explicit `[t, throttle]` table; rendered into a
 *    `LiquidThrottleProfileRequest` 1:1 with `interp='zoh'` by default.
 *
 * The composer never sends the wire-shape (`LiquidThrottleProfileRequest`)
 * directly — it lives here as the operator's mental model. The
 * translator (`composerStageToOverride`) is responsible for synthesising
 * the wire profile from this view.
 *
 * @req SR-PROP-THROTTLE-001
 */
export type LiquidThrottlePolicy =
  | { mode: "constant" }
  | {
      mode: "linear-ramp";
      start: number;
      end: number;
      /** Profile duration after which throttle holds at `end`. */
      ramp_duration_s: number;
    }
  | {
      mode: "waypoints";
      waypoints: Array<{ t: number; throttle: number }>;
      interp?: "zoh" | "linear";
    };

export interface LiquidStageInput {
  nominal_thrust_vac_N: number;
  isp_vac_s: number;
  isp_sl_s: number;
  mixture_ratio: number;
  /**
   * Scalar throttle command used in `constant` mode and as the fallback
   * baseline. `linear-ramp` / `waypoints` modes ignore this field.
   */
  throttle: number;
  /**
   * J-R3.7.4-THROTTLE — operator throttle policy. Defaults to
   * `{ mode: 'constant' }`, which keeps the legacy bit-exact behaviour
   * (the translator emits a wire payload with no `throttle_profile`).
   */
  throttle_policy?: LiquidThrottlePolicy;
}

export interface HybridStageInput {
  isp_vac_design_s: number;
  isp_sl_design_s: number;
  of_design: number;
  regression_a_m_s: number;
  regression_n: number;
  initial_port_radius_m: number;
  grain_outer_radius_m: number;
  grain_length_m: number;
  max_ox_flow_kg_s: number;
}

export interface RamjetStageInput {
  capture_area_m2: number;
  design_mach: number;
  design_altitude_m: number;
  throttle: number;
  mach: number;
  altitude_m: number;
  /** Total on-board fuel (kg) — mapped to ``fuel_mass_total_kg`` server-side. */
  fuel_mass_kg: number;
  /** Two-shock cone inlet half-angle (deg) — mapped to ``cone_half_angle_deg``. */
  inlet_half_angle_deg: number;
  /** Lower heating value of the fuel (J/kg) — mapped to ``fuel_heating_value_J_per_kg``. */
  fuel_heat_of_combustion_J_per_kg: number;
}

export interface ScramjetStageInput {
  capture_area_m2: number;
  design_mach: number;
  design_altitude_m: number;
  throttle: number;
  mach: number;
  altitude_m: number;
  minimum_lighting_mach: number;
  /** Total on-board fuel (kg) — mapped to ``fuel_mass_total_kg`` server-side. */
  fuel_mass_kg: number;
  /** 2-D ramp inlet half-angle (deg) — mapped to ``ramp_angle_rad`` (deg→rad). */
  inlet_half_angle_deg: number;
  /** Lower heating value of the fuel (J/kg) — H₂ ≈ 120e6, kerosene ≈ 43e6. */
  fuel_heat_of_combustion_J_per_kg: number;
}

/**
 * Stage propulsion kind.
 *
 * J-R7.11.1 — Added `'coast'` for unpowered stages (boost-glide HGV,
 * Pershing RV-style midcourse coast, MIRV bus deployment between
 * boost and terminal). A coast stage carries dry mass + structural
 * mass but zero propellant. Any dwell before the next discrete command is
 * authored in GNC; the propulsion preview
 * endpoint handles `coast` as a zero-thrust passthrough (Tsiolkovsky
 * collapses to 0 ΔV for the coast stage; ΔV from neighboring powered
 * stages is unaffected because the stack mass is preserved).
 *
 * @req SR-DSN-MULTISTAGE-COAST-001
 */
/**
 * J-PROP C-UI — air-breathing performance-deck (turbofan / turbojet) preview
 * input. Mirrors `propulsion_preview.py::AirBreathingDeckStageInput`. ΔV is N/A
 * for an air-breather; the preview reports static thrust + endurance instead.
 */
export interface AirBreathingDeckStageInput {
  max_thrust_n: number;
  idle_throttle: number;
  throttle: number;
  fuel_mass_kg: number;
  /** Cruise condition the preview evaluates the deck at. */
  mach: number;
  altitude_m: number;
}

export type StageKind =
  | "solid"
  | "liquid"
  | "hybrid"
  | "turbofan"
  | "turbojet"
  | "ramjet"
  | "scramjet"
  | "coast";

export type PropulsionMode = "curve" | "manual" | "table";
export type ThrustProfileSource = "operator_table" | "uploaded_csv";

export interface OperatorThrustCurvePoint {
  t_s: number;
  thrust_N: number;
  mdot_kg_s?: number | null;
}

export interface StagePreviewInput {
  name: string;
  kind: StageKind;
  dry_mass_kg: number;
  propellant_mass_kg: number;
  solid?: SolidStageInput;
  liquid?: LiquidStageInput;
  hybrid?: HybridStageInput;
  turbofan?: AirBreathingDeckStageInput;
  turbojet?: AirBreathingDeckStageInput;
  ramjet?: RamjetStageInput;
  scramjet?: ScramjetStageInput;
  propulsion_mode?: PropulsionMode;
  thrust_curve_ref?: string | null;
  operator_thrust_curve?: OperatorThrustCurvePoint[] | null;
  thrust_profile_source?: ThrustProfileSource | null;
  thrust_profile_filename?: string | null;
}

export interface PropulsionPreviewRequest {
  stages: StagePreviewInput[];
}

// ─────────────────────────────────────────────────────────────────────
// Response shapes
// ─────────────────────────────────────────────────────────────────────

export interface StagePreviewResult {
  name: string;
  kind: StageKind;
  dry_mass_kg: number;
  propellant_mass_kg: number;
  average_thrust_N: number;
  isp_used_s: number;
  burn_time_s: number;
  total_impulse_Ns: number;
  mass_flow_rate_kg_s: number;
  delta_v_mps: number;
  stack_mass_initial_kg: number;
  stack_mass_final_kg: number;
  notes: string[];
}

export interface PropulsionPreviewResponse {
  stages: StagePreviewResult[];
  total_delta_v_mps: number;
  total_burn_time_s: number;
  total_propellant_kg: number;
  total_initial_mass_kg: number;
  bindings_ok: boolean;
}

/** Reactive authoring-preview state shared by the composer and Page 1.3 timeline. */
export type PropulsionPreviewState =
  | { status: "missing"; result: null; error: null }
  | { status: "loading"; result: null; error: null }
  | { status: "ready"; result: PropulsionPreviewResponse; error: null }
  | { status: "error"; result: null; error: string };

export interface PropulsionPreviewIndex {
  stage_kinds: Array<{ id: StageKind; endpoint: string }>;
  max_stages: number;
  bindings_ok: boolean;
}

// ─────────────────────────────────────────────────────────────────────
// Defaults — sensible, validated by the backend
// ─────────────────────────────────────────────────────────────────────

export const SOLID_DEFAULTS: SolidStageInput = {
  nominal_thrust_N: 5_000,
  isp_s: 240,
  burn_time_s: 30,
};

export const LIQUID_DEFAULTS: LiquidStageInput = {
  nominal_thrust_vac_N: 50_000,
  isp_vac_s: 320,
  isp_sl_s: 290,
  mixture_ratio: 2.5,
  throttle: 1.0,
  throttle_policy: { mode: "constant" },
};

export const HYBRID_DEFAULTS: HybridStageInput = {
  isp_vac_design_s: 280,
  isp_sl_design_s: 240,
  of_design: 2.0,
  regression_a_m_s: 1.5e-4,
  regression_n: 0.5,
  initial_port_radius_m: 0.05,
  grain_outer_radius_m: 0.15,
  grain_length_m: 1.0,
  max_ox_flow_kg_s: 5.0,
};

export const TURBOFAN_DEFAULTS: AirBreathingDeckStageInput = {
  max_thrust_n: 6_220, // Williams F107-class (Tomahawk/ALCM cruise sustainer)
  idle_throttle: 0.15,
  throttle: 1.0,
  fuel_mass_kg: 130.0,
  mach: 0.8,
  altitude_m: 8_000,
};

export const TURBOJET_DEFAULTS: AirBreathingDeckStageInput = {
  max_thrust_n: 3_500, // Microturbo TRI 60-class (Storm Shadow/Otomat sustainer)
  idle_throttle: 0.15,
  throttle: 1.0,
  fuel_mass_kg: 90.0,
  mach: 0.85,
  altitude_m: 6_000,
};

export const RAMJET_DEFAULTS: RamjetStageInput = {
  capture_area_m2: 0.015,
  design_mach: 3.0,
  design_altitude_m: 15_000,
  throttle: 0.85,
  mach: 3.0,
  altitude_m: 15_000,
  fuel_mass_kg: 80.0,
  inlet_half_angle_deg: 12.0,
  fuel_heat_of_combustion_J_per_kg: 43.0e6,
};

export const SCRAMJET_DEFAULTS: ScramjetStageInput = {
  capture_area_m2: 0.05,
  design_mach: 7.0,
  design_altitude_m: 30_000,
  throttle: 0.9,
  mach: 7.0,
  altitude_m: 30_000,
  minimum_lighting_mach: 4.5,
  fuel_mass_kg: 250.0,
  inlet_half_angle_deg: 15.0,
  fuel_heat_of_combustion_J_per_kg: 120.0e6,
};

export const DEFAULT_STAGE_INPUT: StagePreviewInput = {
  name: "Booster",
  kind: "solid",
  dry_mass_kg: 50,
  propellant_mass_kg: 200,
  solid: { ...SOLID_DEFAULTS },
};

// ─────────────────────────────────────────────────────────────────────
// Endpoints
// ─────────────────────────────────────────────────────────────────────

export async function previewPropulsion(
  req: PropulsionPreviewRequest,
): Promise<PropulsionPreviewResponse> {
  try {
    const r = await api.post<PropulsionPreviewResponse>(
      "/propulsion/preview",
      req,
    );
    return r.data;
  } catch (e: unknown) {
    throw formatRunError(e);
  }
}

export async function fetchPropulsionPreviewIndex(): Promise<PropulsionPreviewIndex> {
  const r = await api.get<PropulsionPreviewIndex>("/propulsion/preview");
  return r.data;
}
