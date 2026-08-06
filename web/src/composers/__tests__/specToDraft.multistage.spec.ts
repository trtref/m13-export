// SPDX-License-Identifier: Apache-2.0
//
// J-R31-Page12-GAP-A closure (Rule #31 deep inspection, 2026-05-24).
//
// Pre-fix, `vehicleDraftFromSpec::buildStages` ignored every per-stage
// physical attribute the v2 YAML carried for multi-stage rockets (length_m,
// role, separation_mode). Retired timing keys in the adversarial fixture must
// never enter Vehicle Draft; signed GNC owns them.
// Cloning ZO_n from the library landed in the wizard with:
//
//   * Page 1.2 multi-stage block showing equal-split lengths instead of
//     the catalog's authored 7.621 m booster + 2.332 m warhead.
//   * Page 1.3 staging block showing `role` / `separation_mode` as the
//     implicit defaults regardless of what the YAML declared.
//   * Wire payload (`stages_override[].length_m`, `.role`,
//     `.separation_mode`) shipping the wrong values to the simulator,
//     so the post-cold-stage `set_reference_length` in `simulator.cpp`
//     used the wrong L_ref for the surviving stack — aero coefficients
//     wrong from separation onward.
//
// These tests pin the contract end-to-end against a ZO_n-style v2
// YAML fixture so future edits to `buildStages` cannot silently regress
// the catalog→wizard handoff.
//
// @req SR-DSN-MULTISTAGE-LENGTH-001 SR-DSN-MULTISTAGE-ROLE-001
//      SR-DSN-MULTISTAGE-SEPARATION-001
// Separation/ignition timing is intentionally absent from Vehicle import;
// signed GNC owns it under SR-GNC-DISCRETE-001.
//      Rule #16 Page 1.2 GAP A closure (Rule #31 deep inspection)
import { describe, expect, it } from 'vitest'

import { parseRocketYaml } from '@/api/rockets'
import { vehicleDraftFromSpec } from '@/composers/specToDraft'

// ──────────────────────────────────────────────────────────────────────
// Fixture: ZO_n-style two-stage v2 YAML.
//
// Mirrors the on-disk shape of
// `web/public/data/rocket_models/rocket_canard_warhead_ZO_n/`:
//
//   * stage-1 snapshot mass = 3038.81 kg (intact rocket at ignition)
//   * warhead mass ≈ 368.81 kg (265 + 103.81)
//   * rocket-level body length 9.953 m
//
// The two records are mutually exclusive configuration snapshots. The
// first length is therefore the complete intact length; adding the
// post-separation warhead length would count overlapping geometry twice.
// ──────────────────────────────────────────────────────────────────────

const MULTISTAGE_LIKE_YAML = `schema_version:
  major: 2
  minor: 0
meta:
  id: multistage_like
  display_name: ZO_n-Like Multistage
  family: tactical_ballistic_missile
geometry:
  length_m: 9.953
  diameter_m: 0.6
  ref_area_m2: 0.2827433388230814
  fin_config_type: X
  fin_location_kind: canard
mass:
  mass_dry_kg: 926.0
  mass_propellant_kg: 2112.81
stages:
- stage_id: booster
  propellant: solid
  geometry:
    length_m: 9.953
    diameter_m: 0.6
    ref_area_m2: 0.2827433388230814
    fin_count: 4
    fin_config_type: X
    fin_location_kind: canard
    fin_set_id: warhead_control_fins
  mass:
    mass_dry_kg: 926.0
    mass_propellant_kg: 2112.81
  separation_time_s: 12.5
  role: boost
  separation_mode: cold
- stage_id: warhead
  propellant: solid
  geometry:
    length_m: 2.332
    diameter_m: 0.1
    ref_area_m2: 0.1
    fin_count: 4
    fin_config_type: X
    fin_location_kind: tail
    fin_set_id: warhead_control_fins
  mass:
    mass_dry_kg: 265.0
    mass_propellant_kg: 103.81
  role: sustain
  separation_mode: cold
`

describe('Rule #16 + Rule #31 GAP A — multi-stage catalog → wizard handoff', () => {
  it('forwards per-stage `length_m` from spec.stage_geometries to draft.stages', () => {
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_like_length')

    // Loader-side sanity: the v2 → flat path produced stage_geometries.
    expect(spec.stage_geometries).toBeDefined()
    expect(spec.stage_geometries).toHaveLength(2)

    const draft = vehicleDraftFromSpec(spec)
    expect(draft.stages).toHaveLength(2)

    // Both snapshots carry explicit represented-configuration lengths.
    const boosterLen = draft.stages[0].length_m
    const warheadLen = draft.stages[1].length_m
    expect(boosterLen).not.toBeNull()
    expect(warheadLen).not.toBeNull()

    // Snapshot 0 is the intact rocket. Snapshot 1 preserves the
    // post-separation geometry loaded for the surviving stage.
    expect(boosterLen).toBeCloseTo(9.953, 6)
    expect(warheadLen).toBeCloseTo(2.332, 6)
    expect((boosterLen ?? 0) + (warheadLen ?? 0)).toBeGreaterThan(
      spec.body.length_m,
    )
  })

  it('preserves one physical fin set while its location changes by configuration', () => {
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_like_fins')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0].finLocation).toBe('canard')
    expect(draft.stages[1].finLocation).toBe('tail')
    expect(draft.stages[0].finSetId).toBe('warhead_control_fins')
    expect(draft.stages[1].finSetId).toBe('warhead_control_fins')
  })

  it('forwards per-stage `role` from YAML to draft.stages', () => {
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_like_role')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0].role).toBe('boost')
    expect(draft.stages[1].role).toBe('sustain')
  })

  it('forwards per-stage `separation_mode` from YAML to draft.stages', () => {
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_like_sepmode')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0].separationMode).toBe('cold')
    expect(draft.stages[1].separationMode).toBe('cold')
  })

  it('keeps logical separation timing out of the Vehicle draft', () => {
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_like_septime')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0]).not.toHaveProperty('separationTimeS')
    expect(draft.stages[1]).not.toHaveProperty('separationTimeS')
    expect(draft.stages[1]).not.toHaveProperty('ignitionDelayS')
    expect(draft.stages[1]).not.toHaveProperty('coastDurationS')
  })

  it('coerces unknown role / separation_mode strings to null (defensive)', () => {
    const yaml = MULTISTAGE_LIKE_YAML.replace(
      '  role: sustain\n  separation_mode: cold\n',
      '  role: not_a_real_role\n  separation_mode: weird\n',
    )
    const spec = parseRocketYaml(yaml, 'multistage_like_bad_enum')
    const draft = vehicleDraftFromSpec(spec)

    // Unknown values land as null (implicit-default path), not as the
    // raw string — that would corrupt the strongly-typed wizard draft
    // and silently break downstream consumers that switch on the enum.
    expect(draft.stages[1].role).toBeNull()
    expect(draft.stages[1].separationMode).toBeNull()
  })

  it('single-stage rockets leave per-stage length_m null (bit-exact legacy)', () => {
    // Single-stage rockets carry the full body length on the rocket-
    // level frame; the per-stage `length_m` field is reserved for
    // multi-stage wiring and stays null so the wizard's single-stage
    // path (Page 1.2 does not show the per-stage block when
    // `stages.length < 2`) keeps producing the legacy bit-exact draft.
    const singleStageYaml = `schema_version:
  major: 2
  minor: 0
meta:
  id: single_like
  display_name: Single Stage
  family: anti_tank_atgm
geometry:
  length_m: 1.094
  diameter_m: 0.13
  ref_area_m2: 0.013273228961416878
  fin_config_type: X
  fin_location_kind: tail
mass:
  mass_dry_kg: 11.11
  mass_propellant_kg: 1.63
stages:
- stage_id: main
  propellant: solid
`
    const spec = parseRocketYaml(singleStageYaml, 'single_like')
    const draft = vehicleDraftFromSpec(spec)
    expect(draft.stages).toHaveLength(1)
    expect(draft.stages[0].length_m).toBeNull()
  })
})

// ──────────────────────────────────────────────────────────────────────
// J-STAGE1-CATALOG-PROP-001 — catalog propulsion fidelity on spec→draft
//
// The catalog rocket must arrive in the wizard with a real propulsion
// object so Page 1.3 can render curve mode instead of falling back to
// `DEFAULT_STAGE_INPUT`. A no-evidence scratch-ish stage should still
// remain `null` so the legacy blank-draft path stays bit-exact.
// ──────────────────────────────────────────────────────────────────────

describe('J-STAGE1-CATALOG-PROP-001 — catalog propulsion fidelity', () => {
  it('populates propulsion mode, thrust curve ref, and catalog masses for a curve-backed catalog rocket', () => {
    const yaml = `schema_version:
  major: 2
  minor: 0
meta:
  id: qabthah1_like
  display_name: Qabthah1 Like
  family: anti_tank_atgm
geometry:
  length_m: 1.094
  diameter_m: 0.13
  ref_area_m2: 0.013273228961416878
  fin_config_type: X
  fin_location_kind: tail
mass:
  mass_dry_kg: 11.11
  mass_propellant_kg: 1.63
stages:
- stage_id: main
  propellant: solid
  solid:
    thrust_curve_csv: thrust_curve.csv
`
    const spec = parseRocketYaml(yaml, 'qabthah1_like')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages).toHaveLength(1)
    const prop = draft.stages[0].propulsion
    expect(prop).not.toBeNull()
    expect(prop!.kind).toBe('solid')
    expect(prop!.propulsion_mode).toBe('curve')
    expect(prop!.thrust_curve_ref).toBe('qabthah1_like/thrust_curve.csv')
    expect(prop!.dry_mass_kg).toBeCloseTo(11.11, 6)
    expect(prop!.propellant_mass_kg).toBeCloseTo(1.63, 6)
  })

  it('keeps propulsion null when a stage carries no propulsion evidence', () => {
    const yaml = `schema_version:
  major: 2
  minor: 0
meta:
  id: blank_stage
  display_name: Blank Stage
  family: anti_tank_atgm
geometry:
  length_m: 1.0
  diameter_m: 0.13
  ref_area_m2: 0.013273228961416878
  fin_config_type: X
  fin_location_kind: tail
stages:
- stage_id: main
  propellant: solid
`
    const spec = parseRocketYaml(yaml, 'blank_stage')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages).toHaveLength(1)
    expect(draft.stages[0].propulsion).toBeNull()
  })
})

// ──────────────────────────────────────────────────────────────────────
// J-STAGE1-CATALOG-V3-PER-STAGE-MASS — per-stage CG/inertia propagation
//
// Closes MOCK_DEBT::catalog-clone-per-stage-cg-inertia-gap. The catalog
// YAML stages now carry `cg_dry_body_m` + `cg_propellant_body_m` +
// `inertia_dry` + `inertia_full` alongside the existing `mass_dry_kg` +
// `mass_propellant_kg`. `buildStages` must propagate these into the
// draft's per-stage `massProperties` so the simulator receives real
// per-stage CG/inertia instead of the slender-cylinder heuristic.
// ──────────────────────────────────────────────────────────────────────

const MULTISTAGE_WITH_CG_YAML = `schema_version:
  major: 2
  minor: 0
meta:
  id: multistage_cg
  display_name: ZO_n With CG
  family: tactical_ballistic_missile
geometry:
  length_m: 9.953
  diameter_m: 0.6
  ref_area_m2: 0.2827433388230814
  fin_config_type: X
  fin_location_kind: canard
mass:
  mass_dry_kg: 926.0
  mass_propellant_kg: 2112.81
  cg_dry_body_m: [3.0, 0.0, 0.0]
  cg_full_body_m: [2.8, 0.0, 0.0]
  inertia_dry: {Ixx: 10.0, Iyy: 100.0, Izz: 100.0}
  inertia_full: {Ixx: 15.0, Iyy: 150.0, Izz: 150.0}
stages:
- stage_id: booster
  propellant: solid
  mass:
    mass_dry_kg: 926.0
    mass_propellant_kg: 2112.81
    cg_dry_body_m: [3.0, 0.0, 0.0]
    cg_full_body_m: [2.8, 0.0, 0.0]
    inertia_dry: {Ixx: 10.0, Iyy: 100.0, Izz: 100.0}
    inertia_full: {Ixx: 15.0, Iyy: 150.0, Izz: 150.0}
  separation_time_s: 12.5
  role: boost
  separation_mode: cold
- stage_id: warhead
  propellant: solid
  mass:
    mass_dry_kg: 265.0
    mass_propellant_kg: 103.81
    cg_dry_body_m: [1.465, 0.0, 0.0]
    cg_full_body_m: [1.4, 0.0, 0.0]
    inertia_dry: {Ixx: 10.017, Iyy: 105.5066, Izz: 105.5006}
    inertia_full: {Ixx: 11.899, Iyy: 113.5266, Izz: 113.5202}
  role: sustain
  separation_mode: cold
`

describe('J-STAGE1-CATALOG-V3-PER-STAGE-MASS — per-stage CG/inertia propagation', () => {
  it('builds massProperties when the YAML stage carries CG + inertia', () => {
    const spec = parseRocketYaml(MULTISTAGE_WITH_CG_YAML, 'multistage_cg')
    const draft = vehicleDraftFromSpec(spec)

    // Snapshot 1: complete intact rocket, not a booster component.
    const booster = draft.stages[0]
    expect(booster.massProperties).not.toBeNull()
    expect(booster.massProperties!.dry.mass_kg).toBeCloseTo(926.0, 4)
    expect(booster.massProperties!.wet.mass_kg).toBeCloseTo(3038.81, 4)
    expect(booster.massProperties!.dry.cg_x_m).toBeCloseTo(3.0, 6)
    expect(booster.massProperties!.wet.cg_x_m).toBeCloseTo(2.8, 6)
    expect(booster.massProperties!.dry.inertia_kgm2).toEqual([10, 100, 100])
    expect(booster.massProperties!.wet.inertia_kgm2).toEqual([15, 150, 150])

    // Warhead
    const warhead = draft.stages[1]
    expect(warhead.massProperties).not.toBeNull()
    expect(warhead.massProperties!.dry.mass_kg).toBeCloseTo(265.0, 4)
    expect(warhead.massProperties!.wet.mass_kg).toBeCloseTo(368.81, 4)
    expect(warhead.massProperties!.dry.cg_x_m).toBeCloseTo(1.465, 6)
    expect(warhead.massProperties!.wet.cg_x_m).toBeCloseTo(1.4, 6)
    expect(warhead.massProperties!.dry.inertia_kgm2).toEqual([10.017, 105.5066, 105.5006])
    expect(warhead.massProperties!.wet.inertia_kgm2).toEqual([11.899, 113.5266, 113.5202])
  })

  it('seeds snapshot 1 from the root when inline CG/inertia are absent', () => {
    // The original MULTISTAGE_LIKE_YAML has no per-stage CG/inertia
    const spec = parseRocketYaml(MULTISTAGE_LIKE_YAML, 'multistage_no_cg')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0].massProperties).toEqual(draft.massProperties)
    expect(draft.stages[1].massProperties).toBeNull()
  })

  it('leaves massProperties null for single-stage rockets', () => {
    const singleStageYaml = `schema_version:
  major: 2
  minor: 0
meta:
  id: single_no_cg
  display_name: Single No CG
  family: anti_tank_atgm
geometry:
  length_m: 1.094
  diameter_m: 0.13
  ref_area_m2: 0.013273228961416878
  fin_config_type: X
  fin_location_kind: tail
mass:
  mass_dry_kg: 11.11
  mass_propellant_kg: 1.63
stages:
- stage_id: main
  propellant: solid
`
    const spec = parseRocketYaml(singleStageYaml, 'single_no_cg')
    const draft = vehicleDraftFromSpec(spec)
    expect(draft.stages).toHaveLength(1)
    expect(draft.stages[0].massProperties).toBeNull()
  })

  it('accepts an authored full-state CG on either side of the dry CG', () => {
    const spec = parseRocketYaml(MULTISTAGE_WITH_CG_YAML, 'multistage_cg_formula')
    const draft = vehicleDraftFromSpec(spec)

    expect(draft.stages[0].massProperties!.wet.cg_x_m).toBeCloseTo(2.8, 10)
    expect(draft.stages[0].massProperties!.dry.cg_x_m).toBeCloseTo(3.0, 10)
    expect(draft.stages[0].massProperties!.wet.cg_x_m).toBeLessThan(
      draft.stages[0].massProperties!.dry.cg_x_m,
    )
  })
})
