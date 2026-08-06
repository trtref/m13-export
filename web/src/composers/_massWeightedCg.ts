// SPDX-License-Identifier: Apache-2.0
//
// _massWeightedCg.ts — shared helper for the wizard's wet-CG mapping.
//
// Founding instance (F-2 / J-F2.WIZARD-CG-FULL-SEMANTIC, 2026-06-05):
//
// The catalog `rocket_properties.yaml::mass` block carries TWO axial CGs:
//
//   * `cg_dry_body_m`        — the vehicle's CG with the tank empty.
//   * `cg_propellant_body_m` — the centroid of the PROPELLANT alone
//                              (i.e. where the fuel mass concentrates).
//
// The wizard's `MassPropertiesSpec.wet.cg_x_m` is a *different* quantity:
// the VEHICLE's CG at the fully-fueled (t = 0) instant, which is the
// mass-weighted average of the dry vehicle CG and the propellant
// centroid:
//
//      cg_full_vehicle = (m_dry * cg_dry + m_prop * cg_propellant)
//                        / (m_dry + m_prop)
//
// Pre-fix, the wizard's catalog-to-draft paths piped
// `cg_propellant` directly into `wet.cg_x_m`. That value then flowed:
//
//   * to `draftToDesignSpec.ts` → `DesignSpec.xcg_full_m` → the WASM
//     `compute_static_margin(spec, 1.0)`, which interpolates between
//     `xcg_dry` and `xcg_full` on fuel fraction. Feeding the propellant
//     centroid in as the full-tank vehicle CG made the live Stage 1.2
//     overlay report SM_wet ≈ 2.17 cal for Qabthah1, while the catalog's
//     own cached `stability.static_margin_calibers: 2.287` (derived by
//     `tools/compute_rocket_stability.py` using the mass-weighted
//     formula) said otherwise. Drift 0.117 cal — > Rule #18 ±0.05 cal
//     parity threshold — but the existing Rule #18 gate only compared
//     cached YAML vs the Python tool; it never noticed the wizard was
//     a third corner of the triangle with its own math.
//
//   * to `useSimStore.ts::startMockRun` → `mass_properties.wet.cg_x_m`
//     in the run request → `presets.py::_apply_stage_overrides`. The
//     server treats the field as the vehicle wet CG too, so the
//     mismatch propagated into the simulator's initial mass tensor.
//
// The fix shipped in J-F2.WIZARD-CG-FULL-SEMANTIC ports the same
// mass-weighted formula `tools/compute_rocket_stability.py:111-112`
// uses, and centralises it here for the active catalog conversion path
// (Rule #23). The Python parity test
// `py_glue/tests/test_wizard_static_margin_parity.py` re-derives the
// wizard's WASM SM call from the catalog YAML and asserts the drift
// against the cached value stays within ±0.05 cal across every rocket
// in the fleet. The lexical CI gate
// `tools/check_wizard_cg_full_formula.py` keeps a future refactor from
// silently reverting this site back to the propellant centroid.
//
// @req SR-DSN-CG-FULL-VEHICLE-001
// @req Rule #15 (root cause) + Rule #18 (physics-architecture parity)
//      + Rule #23 (single source of truth) + Rule #74 (cross-field
//      semantic consistency between dry and wet CG fields).

const G_EPSILON = 1e-12

/**
 * Mass-weighted full-tank vehicle CG (axial, body frame).
 *
 * Inputs match the catalog YAML's flat scalars exactly:
 *   - `massDry`        = `mass.mass_dry_kg`        (kg, > 0)
 *   - `massPropellant` = `mass.mass_propellant_kg` (kg, ≥ 0)
 *   - `cgDry`          = `mass.cg_dry_body_m[0]`        (m, axial)
 *   - `cgPropellant`   = `mass.cg_propellant_body_m[0]` (m, axial)
 *
 * Returns the dry CG verbatim when `m_dry + m_prop ≈ 0` so a draft
 * with both masses zeroed doesn't divide by zero — but the calling
 * site (`specToDraft`) already guards on
 * `dryMass + propellantMass > 0` before invoking the helper, so this
 * fallback is defensive only (Rule #13 fail-loud: any caller that
 * does feed zero gets a sensible answer rather than NaN).
 */
export function massWeightedCgFullVehicle(
  massDry: number,
  massPropellant: number,
  cgDry: number,
  cgPropellant: number,
): number {
  const total = massDry + massPropellant
  if (total <= G_EPSILON) return cgDry
  return (massDry * cgDry + massPropellant * cgPropellant) / total
}

/** Resolve the authored full-configuration CG before deriving a fallback. */
export function resolveFullConfigurationCg(
  massDry: number,
  massPropellant: number,
  cgDry: number,
  cgPropellant: number,
  cgFullAuthored?: number,
): number {
  if (typeof cgFullAuthored === 'number' && Number.isFinite(cgFullAuthored)) {
    return cgFullAuthored
  }
  return massWeightedCgFullVehicle(massDry, massPropellant, cgDry, cgPropellant)
}
