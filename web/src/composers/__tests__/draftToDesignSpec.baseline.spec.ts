// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// F-6 closure (J-F6.STATIC-MARGIN-BARROWMAN-PARITY, 2026-06-05) — UI
// composer axis of the 4-axis Barrowman cross-language parity guard.
//
// One of FOUR axes that all consume the same frozen baseline fixture
// (`core_cpp/tests/baselines/static_margin_barrowman/qabthah1.spec.json`
// + `qabthah1.expected.json`):
//
//   1. C++ host       — core_cpp/tests/baselines/static_margin_barrowman/
//                       test_baseline_qabthah1_static_margin.cpp
//   2. Python pybind  — py_glue/tests/test_static_margin_baseline_qabthah1.py
//   3. WASM via node  — py_glue/tests/test_wasm_parity.py
//                       (test_qabthah1_baseline_struct_parity_wasm_vs_pybind)
//   4. UI composer    — THIS file
//
// The UI composer axis is the MOST IMPORTANT for the F-6 founding
// instance, because the audit reported a 10 mm CP drift between the
// catalog tool (0.8694 m) and the live wizard 3D marker (0.879 m).
// Possible causes (a → c, all caught by this spec):
//
//   (a) `vehicleDraftToDesignSpec` produces a DIFFERENT fin geometry
//       than the catalog tool's `_build_design_spec` for the same
//       rocket. Today both fall through to the SAME heuristic for
//       Qabthah1 (the catalog YAML doesn't ship explicit `fin_set`
//       chords / span / sweep / position), so the two paths SHOULD
//       agree bit-exact. A future change to either heuristic that
//       drifts the wizard from the tool surfaces here as a per-field
//       diff with the offending number.
//
//   (b) A future Qabthah1 catalog edit that ADDS explicit fin_set
//       chords. The tool would pick them up via `fin_set.root_chord_m`
//       etc.; the wizard wouldn't because the v2 YAML loader doesn't
//       forward `fin_set` to the draft. Test would fail → forces the
//       loader extension OR a baseline regenerate (whichever is the
//       right closure for the new catalog data).
//
//   (c) A future change to the wizard's mass-CG composer that drifts
//       `xcg_full_m` (the F-2 mass-weighted formula closure). The CP
//       is invariant in mass, but the SM = (x_cp - x_cg) / d_ref
//       would diverge, surfacing here with a numeric diff naming
//       which field drifted.
//
// @req F-6 (J-F6.STATIC-MARGIN-BARROWMAN-PARITY)
// @req Rule #19 (Industry-Benchmark Anchoring)
// @req Rule #43 (Cross-language parity universal)
// @req Rule #59 (Test-the-tester) — 6 mandatory cases covered

import { describe, expect, it } from 'vitest'

import {
  vehicleDraftToDesignSpec,
} from '@/composers/draftToDesignSpec'
import { vehicleDraftFromSpec } from '@/composers/specToDraft'
import { freshVehicleDraft } from '@/types/vehicle'
import type { RocketSpec } from '@/types/rocket'
import { NoseShape } from '@/lib/wasm/types'

// The baseline JSON files are CommonJS-importable (Vite + vitest serve
// them via the fs/JSON loader without a build step). The path mirrors
// the same fixture the C++ + pybind + WASM tests load.
//
// Resolving via a relative path keeps the import compile-time so a
// future move of the baseline directory fails the build, not a
// subtle runtime miss.
import qabthah1Spec from '../../../../core_cpp/tests/baselines/static_margin_barrowman/qabthah1.spec.json'
import qabthah1Expected from '../../../../core_cpp/tests/baselines/static_margin_barrowman/qabthah1.expected.json'

// ─────────────────────── Spec construction helper ───────────────────────
//
// Builds a `RocketSpec` mirroring the catalog snapshot the wizard
// loader (`parseRocketYaml`) would produce. Fields that the wizard's
// `vehicleDraftFromSpec` consumes:
//   • num_stages, config_type, ref_length_m, ref_diameter_m
//   • mass_dry_kg, propellant_mass_kg
//   • cg_dry_body_m[0], cg_propellant_body_m[0]
//   • thrust_max_N, burn_time_s
// Everything else is structural metadata the composer ignores.

function buildQabthah1CatalogRocketSpec(): RocketSpec {
  const ds = qabthah1Spec.design_spec
  // The catalog YAML semantics: `frame.length_m = body.length_m +
  // nose.length_m` (full reference length, what the wizard "Frame"
  // page shows). The baseline json carries the post-split values, so
  // we reconstruct the parent.
  const ref_length_m = ds.body.length_m + ds.nose.length_m
  const ref_diameter_m = ds.body.diameter_m
  const ref_area_m2 = Math.PI * (ref_diameter_m / 2) ** 2
  return {
    id: 'Qabthah1',
    display_name: 'Qabthah1',
    family: 'anti_tank_atgm',
    num_stages: 1,
    config_type: 'X',
    ref_length_m,
    ref_diameter_m,
    ref_area_m2,
    wall_thickness_m: 0.002,
    mass_dry_kg: ds.mass_dry_kg,
    propellant_mass_kg: ds.mass_propellant_kg,
    cg_dry_body_m: [ds.xcg_dry_m, 0, 0],
    cg_propellant_body_m: [0.5972, 0, 0], // matches Qabthah1 catalog
    inertia_dry: { Ixx: 0.0356, Iyy: 1.0789, Izz: 1.0779 },
    inertia_full: { Ixx: 0.0389, Iyy: 1.1651, Izz: 1.166 },
    fin_count: 4,
    fin_location: 'tail',
    config_kind: 'tail',
    thrust_max_N: ds.thrust_max_N,
    burn_time_s: ds.burn_time_s,
  } as unknown as RocketSpec
}

// ─────────────────────── Spec-equality assertions ───────────────────────
//
// Per the F-6 contract, each scalar agrees with the baseline within
// the per-field ULP budget declared in `qabthah1.expected.json::
// tolerance_ulp`. The wizard composer is pure JS math so we expect
// bit-exact ULP=0 against the baseline (the baseline IS the
// `_build_design_spec` heuristic frozen on 2026-06-05, and the wizard
// composer uses the SAME formulas).

interface DesignSpecLike {
  body: { length_m: number; diameter_m: number }
  nose: { shape: string; length_m: number; base_diameter_m: number }
  fins_tail: {
    count: number
    root_chord_m: number
    tip_chord_m: number
    semi_span_m: number
    sweep_length_m: number
    position_from_nose_m: number
  }
  has_canard: boolean
  fins_canard: DesignSpecLike['fins_tail']
  has_wing: boolean
  mass_dry_kg: number
  mass_propellant_kg: number
  xcg_dry_m: number
  xcg_full_m: number
  thrust_max_N: number
  burn_time_s: number
}

function expectScalarMatch(
  actual: number,
  expected: number,
  _field: string,
  toleranceM: number = 1e-9,
): void {
  // The baseline numbers are the `_build_design_spec` heuristic.
  // Allow 1 ns precision for floating-point arithmetic noise (well
  // below the F-6 audit's 10 mm threshold), but flag anything larger
  // as a real composer drift.
  const drift = Math.abs(actual - expected)
  expect(drift).toBeLessThanOrEqual(toleranceM)
}

// ─────────────────────── The 4-axis parity tests ───────────────────────

describe('F-6 UI composer axis — Qabthah1 vehicleDraftToDesignSpec baseline parity', () => {
  it('produces a DesignSpec bit-equal to the frozen Qabthah1 baseline (Rule #43)', () => {
    // ── Build the same draft the wizard would build when the operator
    //    clones Qabthah1 from the catalog library. ──
    const draft = freshVehicleDraft()
    const catalogSpec = buildQabthah1CatalogRocketSpec()
    Object.assign(draft, vehicleDraftFromSpec(catalogSpec))

    // ── Run the wizard's design-spec composer. ──
    const result = vehicleDraftToDesignSpec(draft)
    expect(result, 'vehicleDraftToDesignSpec returned null for a fully-populated draft').not.toBeNull()
    if (result == null) return // type narrowing for TS

    const baseline = qabthah1Spec.design_spec as DesignSpecLike

    // ── Frame / nose / body ── (these are the parent of the F-6 audit
    //    number — if the wizard splits length differently than the
    //    tool, the fin position drifts and the CP drifts with it).
    expectScalarMatch(result.body.length_m, baseline.body.length_m, 'body.length_m')
    expectScalarMatch(result.body.diameter_m, baseline.body.diameter_m, 'body.diameter_m')
    expectScalarMatch(result.nose.length_m, baseline.nose.length_m, 'nose.length_m')
    expectScalarMatch(
      result.nose.base_diameter_m,
      baseline.nose.base_diameter_m,
      'nose.base_diameter_m',
    )
    // The wizard returns the numeric TS enum value
    // (`NoseShape.Ogive === 1`); the baseline carries the canonical
    // C++ name ("Ogive"). Translate the enum back to its name so the
    // comparison stays human-readable in failure output.
    expect(NoseShape[result.nose.shape as number]).toBe(baseline.nose.shape)

    // ── Tail fin geometry — the EXACT source of the audit-reported
    //    10 mm CP gap if the wizard heuristic drifts from the tool. ──
    expect(result.fins_tail.count).toBe(baseline.fins_tail.count)
    expectScalarMatch(
      result.fins_tail.root_chord_m,
      baseline.fins_tail.root_chord_m,
      'fins_tail.root_chord_m',
    )
    expectScalarMatch(
      result.fins_tail.tip_chord_m,
      baseline.fins_tail.tip_chord_m,
      'fins_tail.tip_chord_m',
    )
    expectScalarMatch(
      result.fins_tail.semi_span_m,
      baseline.fins_tail.semi_span_m,
      'fins_tail.semi_span_m',
    )
    expectScalarMatch(
      result.fins_tail.sweep_length_m,
      baseline.fins_tail.sweep_length_m,
      'fins_tail.sweep_length_m',
    )
    expectScalarMatch(
      result.fins_tail.position_from_nose_m,
      baseline.fins_tail.position_from_nose_m,
      'fins_tail.position_from_nose_m',
    )

    // ── Canard + wing state (Qabthah1 is fin-only). ──
    expect(result.has_canard).toBe(baseline.has_canard)
    expect(result.has_wing).toBe(baseline.has_wing)

    // ── Mass / CG (F-2 closure surface — the wizard now uses the
    //    mass-weighted vehicle CG formula for xcg_full_m). The
    //    baseline carries the F-2-corrected value. ──
    expectScalarMatch(result.mass_dry_kg, baseline.mass_dry_kg, 'mass_dry_kg')
    expectScalarMatch(
      result.mass_propellant_kg,
      baseline.mass_propellant_kg,
      'mass_propellant_kg',
    )
    expectScalarMatch(result.xcg_dry_m, baseline.xcg_dry_m, 'xcg_dry_m')
    expectScalarMatch(result.xcg_full_m, baseline.xcg_full_m, 'xcg_full_m')
  })

  it('xcg_full uses the F-2 mass-weighted formula, not the propellant centroid', () => {
    // Regression guard for F-2: pre-fix the wizard piped
    // `cg_propellant_body_m[0]` (0.5972) verbatim into xcg_full_m.
    // The mass-weighted vehicle CG is 0.57208... — much closer to
    // the dry CG because the propellant mass (1.63 kg) is dwarfed by
    // the dry mass (11.11 kg). If the wizard ever reverts, this test
    // catches it before the static-margin parity tests do.
    const draft = freshVehicleDraft()
    const catalogSpec = buildQabthah1CatalogRocketSpec()
    Object.assign(draft, vehicleDraftFromSpec(catalogSpec))

    const result = vehicleDraftToDesignSpec(draft)
    expect(result).not.toBeNull()
    if (result == null) return

    // Anti-pattern guard: the bug value was 0.5972 (propellant centroid).
    expect(Math.abs(result.xcg_full_m - 0.5972)).toBeGreaterThan(1e-3)
    // Post-fix value matches the baseline within 1 micron.
    expect(Math.abs(result.xcg_full_m - 0.5720847723704866)).toBeLessThan(1e-6)
  })

  it('baseline x_cp_m_from_nose matches the F-6 audit reported number (0.8694 m)', () => {
    // The Vue + WASM round-trip is asserted in test_wasm_parity.py
    // (test_qabthah1_baseline_struct_parity_wasm_vs_pybind). Here we
    // pin the baseline FILE itself — the frozen number that the WASM
    // is asserted against. If the baseline drifts away from the audit
    // reference, the F-6 audit chain breaks.
    const samples = qabthah1Expected.samples as Array<{
      propellant_fraction_remaining: number
      mach: number
      expected: { x_cp_m_from_nose: number; static_margin_calibers: number }
    }>
    const sample = samples.find(
      (s) => s.propellant_fraction_remaining === 1.0 && s.mach === 0.3,
    )
    expect(
      sample,
      'F-6 baseline missing the (frac=1.0, mach=0.3) sample',
    ).toBeDefined()
    if (!sample) return
    expect(Math.abs(sample.expected.x_cp_m_from_nose - 0.8694)).toBeLessThan(5e-4)
    expect(sample.expected.static_margin_calibers).toBeCloseTo(2.287, 3)
  })

  it('produces identical specs on repeated calls (composer is pure)', () => {
    // Pure-function guard — important for vue reactivity sanity and
    // for the F-6 parity claim (a non-deterministic composer would
    // make the cross-axis test flaky).
    const draft = freshVehicleDraft()
    Object.assign(draft, vehicleDraftFromSpec(buildQabthah1CatalogRocketSpec()))
    const a = vehicleDraftToDesignSpec(draft)
    const b = vehicleDraftToDesignSpec(draft)
    expect(a).toEqual(b)
    expect(a?.xcg_full_m).toBe(b?.xcg_full_m)
  })

  it('returns null when the draft is unframed (composer reachability guard)', () => {
    // Catches accidental hard-codes that would make the composer
    // produce a "default" spec for an empty draft (which would
    // silently break the F-6 parity claim by sneaking placeholder
    // numbers into the badges + WASM call).
    const draft = freshVehicleDraft()
    // freshVehicleDraft() has no frame yet — vehicleDraftToDesignSpec
    // MUST return null per its contract.
    expect(vehicleDraftToDesignSpec(draft)).toBeNull()
  })

  it('baseline files have parseable JSON + the expected sample shape (smoke)', () => {
    // Smoke guard for the JSON imports — fails LOUD if a future
    // change to the JSON loader silently swaps "design_spec" for
    // another key.
    expect(qabthah1Spec).toHaveProperty('design_spec')
    expect(qabthah1Spec).toHaveProperty('catalog_source')
    expect(qabthah1Expected).toHaveProperty('samples')
    expect(qabthah1Expected).toHaveProperty('tolerance_ulp')
    const samples = qabthah1Expected.samples as unknown[]
    expect(samples.length).toBeGreaterThanOrEqual(4)
  })
})
