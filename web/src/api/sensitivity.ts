// SPDX-License-Identifier: Apache-2.0
//
// Phase 19 — Sensitivity Analysis API client (J-FAULT.19.x).
//
// Mirrors `SensitivityRequest` + `SensitivityReport` from
// `py_glue/m13_py/server/schemas.py`. Schema parity (Rule #14) is
// enforced by `tools/check_ts_python_schema_parity.py` — adding a
// field here REQUIRES the matching `audience("operator")` field on the
// Pydantic side in the same commit.
//
// @req SR-SIM-SENSITIVITY-001 Rule #14 Rule #23

import { api, LONG_RUN_TIMEOUT_MS } from './client'
import type { RunRequest } from './sim'

/**
 * Per-trial MC dispersions (matches `MCDispersions` Pydantic).
 *
 * NOTE: we use the existing `MCDispersionsRequest` shape from
 * `./sim.ts`. This file re-exports it as `SensitivityDispersions`
 * for documentation clarity at the consumer site.
 */
export type { MCDispersionsRequest as SensitivityDispersions } from './sim'
import type { MCDispersionsRequest } from './sim'

export interface SensitivityRequest {
  /** Identical to a POST /api/runs body. */
  run: RunRequest
  /** Which dispersions to rank (sigmas > 0 are active). */
  dispersions: MCDispersionsRequest
  /** Trials per isolated dim. Default 30. ge=5, le=100. */
  n_runs_per_dim?: number
  /** Per-dim trial seed = base_seed + i + (dim_idx*10000). */
  base_seed?: number
  /** Hard cap on total trials (default 2000). */
  max_total_trials?: number
}

export interface SensitivityEntry {
  /** Canonical MCDispersions field name (e.g. 'wind_sigma_mps'). */
  dimension_name: string
  /** σ value the operator requested (echoed). */
  sigma_value: number
  /** Median radial miss when only this dim's σ is active. null when no valid trial. */
  cep_isolated_m: number | null
  /** cep_isolated_m - baseline_miss_m. null when either is null. */
  cep_delta_m: number | null
  /** Share of total first-order variance, %. Sums to 100 across active dims. */
  contribution_pct: number
  /** Trials with finite miss (denominator). */
  n_valid: number
  /** 1=highest contributor. */
  rank: number
}

export interface SensitivityReport {
  /** Single deterministic run with all sigmas=0. null when no intercept geometry. */
  baseline_miss_m: number | null
  /** Number of MCDispersions fields with σ > 0 in request. */
  n_dims_tested: number
  /** Echo of request n_runs_per_dim. */
  n_runs_per_dim: number
  /** Actual total trials = 1 + n_dims_tested × n_runs_per_dim. */
  total_trials: number
  /** Per-dim ranking, sorted by rank (1=highest). */
  dimensions: SensitivityEntry[]
  /** Rule #36 honest disclosure (no active dims / all open-loop / skipped). */
  note: string | null
  /** Echo of request base_seed. */
  base_seed: number
}

/**
 * Run sensitivity analysis on the MC dispersion dimensions.
 *
 * Returns a ranking of which σ contributes most to miss-distance
 * variance — the "Tornado chart" payload. Synchronous (~5-15 min
 * for a typical 38-dim run with n_runs_per_dim=30).
 */
export async function runSensitivity(
  req: SensitivityRequest,
): Promise<SensitivityReport> {
  // Synchronous ~5-15 min tornado sweep (see docstring) — the 10 s instance
  // default would abort it, so use the long-run timeout budget.
  const r = await api.post<SensitivityReport>('/runs/sensitivity', req, {
    timeout: LONG_RUN_TIMEOUT_MS,
  })
  return r.data
}

/**
 * Human-readable display label for a dimension name.
 *
 * Maps canonical Pydantic field names to short operator-friendly
 * labels. The fallback is to humanize the snake_case name itself.
 */
const _DIM_LABELS: Record<string, string> = {
  wind_sigma_mps: 'Wind speed',
  launch_pitch_sigma_deg: 'Launch pitch',
  launch_heading_sigma_deg: 'Launch heading',
  mass_sigma_pct: 'Mass',
  cg_sigma_m: 'Center of gravity',
  aero_drag_pct: 'Aerodynamic drag (Ca)',
  inertia_sigma_pct: 'Moment of inertia',
  propellant_mass_sigma_pct: 'Propellant mass',
  launch_altitude_sigma_m: 'Launch altitude',
  initial_velocity_sigma_mps: 'Initial velocity',
  thrust_magnitude_sigma_pct: 'Thrust magnitude',
  isp_sigma_pct: 'Specific impulse (ISP)',
  burn_duration_sigma_pct: 'Burn duration',
  surface_temperature_sigma_c: 'Surface temperature',
  surface_pressure_sigma_hpa: 'Surface pressure',
  cg_offset_lateral_sigma_m: 'CG lateral offset',
  cg_offset_vertical_sigma_m: 'CG vertical offset',
  thrust_misalignment_pitch_sigma_deg: 'Thrust misalignment (pitch)',
  thrust_misalignment_yaw_sigma_deg: 'Thrust misalignment (yaw)',
  cn_alpha_sigma_pct: 'Normal-force coefficient (CN_α)',
  cm_q_sigma_pct: 'Pitch-moment coefficient (CM_q)',
  cy_beta_sigma_pct: 'Side-force derivative (CY_β)',
  cl_p_sigma_pct: 'Roll-damping derivative (Cl_p)',
  cn_r_sigma_pct: 'Yaw-damping derivative (Cn_r)',
  cn_delta_sigma_pct: 'Fin normal-force authority (CN_δ)',
  cm_delta_sigma_pct: 'Fin pitch-moment authority (CM_δ)',
  cp_shift_sigma_m: 'Center-of-pressure shift',
  magnus_sigma_pct: 'Magnus force',
  base_drag_sigma_pct: 'Base drag',
  compressibility_sigma_pct: 'Compressibility correction',
  fin_effectiveness_sigma_pct: 'Fin effectiveness',
  wind_direction_sigma_deg: 'Wind direction',
  wind_vertical_sigma_mps: 'Vertical wind component',
  headwind_bias_sigma_mps: 'Headwind bias',
  wind_profile_magnitude_sigma_pct: 'Wind profile magnitude',
  wind_profile_direction_sigma_deg: 'Wind profile direction',
  wind_shear_sigma_pct: 'Wind shear',
  launch_latitude_sigma_deg: 'Launch latitude',
}

export function dimensionLabel(name: string): string {
  if (_DIM_LABELS[name]) return _DIM_LABELS[name]
  // Fallback: humanize snake_case (strip _sigma_* suffix, replace _ with space)
  return name
    .replace(/_sigma_[a-z]+$/, '')
    .replace(/_pct$/, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
}

/**
 * Format the σ value with its unit (best-effort from the field name).
 */
export function formatSigmaWithUnit(fieldName: string, value: number): string {
  const num = value.toFixed(value < 1 ? 2 : 1)
  if (fieldName.endsWith('_sigma_pct') || fieldName === 'aero_drag_pct') return `±${num}%`
  if (fieldName.endsWith('_sigma_m')) return `±${num} m`
  if (fieldName.endsWith('_sigma_mps')) return `±${num} m/s`
  if (fieldName.endsWith('_sigma_deg')) return `±${num}°`
  if (fieldName.endsWith('_sigma_c')) return `±${num} °C`
  if (fieldName.endsWith('_sigma_hpa')) return `±${num} hPa`
  return `±${num}`
}
