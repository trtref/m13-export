/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.CH2.SATURATION-PREVIEW — PN acceleration-saturation advisory API.
 *
 * Thin client over `POST /api/design/pn-saturation-preview` (Python:
 * `py_glue/m13_py/server/design_tools.py::pn_saturation_preview`). The
 * endpoint runs the C++ `jihad::design::compute_pn_saturation` helper
 * (header-only, NaN-safe — `core_cpp/include/jihad/design/pn_saturation.hpp`)
 * which in turn reuses `pn_heading_error_accel` + `pn_maneuver_accel` from
 * `engagement_2d.hpp` (Rule #23 reuse).
 *
 * Field names MUST match the Pydantic request / response models byte-for-byte
 * (Rule #14 — TS ↔ Python schema parity). The wire-level pytest
 * `py_glue/tests/test_design_pn_saturation.py::test_pn_saturation_response
 * _shape_matches_ts_contract` asserts exact key-set equality.
 *
 * Decision class: ADVISORY ONLY (Rule #34 — APPROXIMATION_REGISTRY entry
 * `pn_saturation_preview`). Every consumer surface MUST render an
 * `<EstimateBadge>`; the 6-DOF run is authoritative.
 */
import { api } from './client'

export type PnSaturationMissClass = 'none' | 'low' | 'high' | 'unknown'

export interface PnSaturationRequest {
  /** N' effective navigation ratio (Page 3.3 pn_gain slider, ≥ 2). */
  nav_ratio: number
  /** Airframe acceleration cap (Page 3.3 accelCmdMax ÷ g0_m_s2). */
  accel_cap_g: number
  /** Missile expected average speed (family default from getDefaultMissileSpeedMps). */
  missile_speed_m_s: number
  /** Estimated flight time (≈ slant_range / missile_speed). */
  flight_time_s: number
  /** Initial heading error magnitude; current preview callers pass 0. */
  heading_error_deg: number
  /** Commanded target maneuver magnitude (from Page 2.5 MovingTargetSpec.maneuver_g, 0 if stationary). */
  target_maneuver_g: number
  /** Standard gravity reference (default 9.80665 m/s², SI). */
  g0_m_s2: number
}

export interface PnSaturationResponse {
  /** Zarchan closed-form initial peak: V_M·HE·N'/t_F ÷ g0. */
  predicted_initial_peak_g: number
  /** Zarchan closed-form terminal peak: N'/(N'-2)·n_T. */
  predicted_terminal_peak_g: number
  /** max(initial, terminal). */
  predicted_overall_peak_g: number
  /** Echo of accel_cap_g. */
  accel_cap_g: number
  /** cap − overall (positive = headroom, negative = saturated). */
  saturation_margin_g: number
  /** overall > cap. */
  saturates: boolean
  /** Coarse operator-facing verdict ("none" / "low" / "high" / "unknown"). */
  miss_class: PnSaturationMissClass
  /** Rule #34/#36 markers. */
  advisory: true
  decision_class: 'advisory_only'
  source: string
}

/**
 * Fetch the Zarchan Ch.2 PN saturation advisory for the given parameters.
 *
 * Returns the live server response on 2xx; throws the axios error on
 * 4xx/5xx (Rule #13 fail-loud — the caller sees the explicit 422 detail
 * when the C++ helper rejects the inputs, e.g. nav_ratio < 2).
 */
export async function fetchPnSaturationPreview(
  body: PnSaturationRequest,
): Promise<PnSaturationResponse> {
  const r = await api.post<PnSaturationResponse>(
    '/design/pn-saturation-preview',
    body,
  )
  return r.data
}
