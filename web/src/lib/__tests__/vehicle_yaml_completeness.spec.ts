// SPDX-License-Identifier: Apache-2.0
//
// F1 closure (Rule #31 / #16 / #15) — `vehicle-yaml.ts` completeness
// regression for the Page 1.9 review/export surface.
//
// Pre-fix `vehicleDraftToYaml` emitted a LOSSY projection of the draft:
//   * the per-stage map dropped `propulsion` (the motor — there is no
//     rocket-level motor, so the YAML never showed an engine at all, and
//     it is REQUIRED by the multi-stage sign-off gate),
//   * it dropped the per-stage `massProperties/aerodynamics/thermal`
//     (Pages 1.6/1.7/1.8) and the staging-behaviour fields
//     (`role/separationMode` plus physical separation-device data),
//   * the top level dropped `payloadMassKg` and `seekerConfig`.
//
// The operator therefore reviewed + Copy/Download-ed a "truth" YAML
// (the header literally says "vehicle.yaml becomes the truth that every
// downstream stage pins to") that silently omitted the engine + payload
// it forwards to the run pipeline — the review surface diverged from
// what `/api/runs` actually consumes.
//
// This spec locks that every authored field which reaches the simulator
// survives serialisation, so a field added to StageSpec / VehicleDraft
// in the future cannot silently vanish from the review surface again.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #31 + Rule #16 + Rule #15
import { describe, expect, it } from 'vitest'
import yaml from 'js-yaml'

import { vehicleDraftToYaml } from '../vehicle-yaml'
import {
  AERO_PRESETS,
  STAGE_ROLES,
  STAGE_SEPARATION_MODES,
  freshPhysicsLineage,
} from '@/types/vehicle'
import type {
  AerodynamicsSpec,
  MassPropertiesSpec,
  StagePropulsionSpec,
  StageSpec,
  ThermalSpec,
  VehicleDraft,
} from '@/types/vehicle'

// ---------------------------------------------------------------------------
// Fixtures — full-shape authored sub-specs (the things F1 used to drop).
// ---------------------------------------------------------------------------
function solidProp(thrustN: number, burnS: number): StagePropulsionSpec {
  return {
    name: 'Motor',
    kind: 'solid',
    dry_mass_kg: 50,
    propellant_mass_kg: 200,
    solid: { nominal_thrust_N: thrustN, isp_s: 248, burn_time_s: burnS },
  }
}

function massProps(): MassPropertiesSpec {
  return {
    wet: { mass_kg: 12.7, cg_x_m: 0.62, inertia_kgm2: [0.02, 1.1, 1.1] },
    dry: { mass_kg: 11.1, cg_x_m: 0.55, inertia_kgm2: [0.02, 1.0, 1.0] },
  }
}

function aero(): AerodynamicsSpec {
  return {
    preset: AERO_PRESETS[0],
    csvFilename: null,
    csvGrid: null,
    aeroTableOverrides: null,
    caMultiplier: 1.25,
    enableHighMachCorrections: false,
    highMachConeHalfAngleDeg: 12,
    stabilizationMode: 'fin',
    initialSpinRateRadS: 0,
    spinBodyDiameterM: 0.127,
    spinMagnusCoefficient: 0.3,
    spinRollingDampingCoefficient: -0.001,
  }
}

function thermal(): ThermalSpec {
  return {
    enableAblation: true,
    ablationMaterial: 'carbon-carbon',
    tpsThicknessMm: 8,
    noseRadiusM: 0.05,
  }
}

function stage(overrides: Partial<StageSpec> = {}): StageSpec {
  return {
    index: 1,
    name: 'Booster',
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    // A real (non-default) motor — Qabthah1-class ATGM peak/burn.
    propulsion: solidProp(1005, 4.77),
    ...overrides,
  }
}

function draftWith(
  stages: StageSpec[],
  overrides: Partial<VehicleDraft> = {},
): VehicleDraft {
  return {
    name: 'F1 rocket',
    family: 'single_stage_tactical',
    source: 'new',
    cloneSource: null,
    physicsLineage: freshPhysicsLineage(),
    visitedPages: null,
    missionClass: 'single-stage',
    frame: {
      length_m: 1.5,
      diameter_m: 0.155,
      finenessRatio: 9.677,
      wallThicknessMm: 3.0,
    },
    stages,
    components: null,
    pyrotechnics: null,
    seekerConfig: null,
    payloadMassKg: null,
    massProperties: null,
    aerodynamics: null,
    thermal: null,
    createdAt: '2026-05-29T18:00:00Z',
    lastEditedAt: '2026-05-29T18:00:00Z',
    ...overrides,
  }
}

function parse(yamlStr: string): Record<string, unknown> {
  return yaml.load(yamlStr) as Record<string, unknown>
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Yaml = Record<string, any>

// ---------------------------------------------------------------------------
// 1. The core of F1 — the motor must be visible.
// ---------------------------------------------------------------------------
describe('vehicleDraftToYaml — F1 completeness (Rule #31)', () => {
  it('emits the per-stage motor (propulsion) — single-stage', () => {
    const out = parse(vehicleDraftToYaml(draftWith([stage({ propulsion: solidProp(1005, 4.77) })])))
    const stages = out.stages as Yaml[]
    expect(stages[0].propulsion).not.toBeNull()
    expect(stages[0].propulsion.kind).toBe('solid')
    expect(stages[0].propulsion.solid.nominal_thrust_N).toBe(1005)
    expect(stages[0].propulsion.solid.burn_time_s).toBe(4.77)
  })

  // -------------------------------------------------------------------------
  // 2. Rocket-level payload + seeker (forwarded to the run).
  // -------------------------------------------------------------------------
  it('emits rocket-level payload_mass_kg when authored', () => {
    const out = parse(vehicleDraftToYaml(draftWith([stage()], { payloadMassKg: 158 })))
    expect(out.payload_mass_kg).toBe(158)
  })

  it('keeps payload_mass_kg as an explicit null when unauthored (present, not dropped)', () => {
    const out = parse(vehicleDraftToYaml(draftWith([stage()])))
    expect('payload_mass_kg' in out).toBe(true)
    expect(out.payload_mass_kg).toBeNull()
  })

  it('emits seeker_config when authored', () => {
    const draft = draftWith([stage()], {
      // Spread raw — the serialiser does not inspect the inner shape, so a
      // representative payload is enough to prove it survives.
      seekerConfig: { kind: 'imaging_ir' } as unknown as VehicleDraft['seekerConfig'],
    })
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.seeker_config).toMatchObject({ kind: 'imaging_ir' })
  })

  // -------------------------------------------------------------------------
  // 3. Multi-stage — per-stage authoring + physical topology survive.
  // -------------------------------------------------------------------------
  it('emits per-stage mass/aero/thermal + staging fields for an upper stage', () => {
    const role = STAGE_ROLES[STAGE_ROLES.length - 1]
    const sepMode = STAGE_SEPARATION_MODES[STAGE_SEPARATION_MODES.length - 1]
    const draft = draftWith([
      stage({ index: 1, name: 'Booster', propulsion: solidProp(20000, 6) }),
      stage({
        index: 2,
        name: 'Sustainer',
        propulsion: solidProp(3000, 12),
        role,
        separationMode: sepMode,
        length_m: 0.8,
        massProperties: massProps(),
        aerodynamics: aero(),
        thermal: thermal(),
      }),
    ])
    const stages = parse(vehicleDraftToYaml(draft)).stages as Yaml[]
    expect(stages).toHaveLength(2)
    const sus = stages[1]
    // Vehicle owns physical topology only. Discrete-command timing belongs
    // to the signed GNC design and must not leak into catalog YAML.
    expect(sus.role).toBe(role)
    expect(sus.separation_mode).toBe(sepMode)
    expect(sus).not.toHaveProperty('separation_time_s')
    expect(sus).not.toHaveProperty('ignition_delay_s')
    expect(sus).not.toHaveProperty('coast_duration_s')
    expect(sus.length_m).toBe(0.8)
    // The motor (per-stage, distinct from the booster).
    expect(sus.propulsion.solid.nominal_thrust_N).toBe(3000)
    expect(sus.propulsion.solid.burn_time_s).toBe(12)
    // Authored sub-specs.
    expect(sus.mass_properties.wet.mass_kg).toBe(12.7)
    expect(sus.mass_properties.dry.mass_kg).toBe(11.1)
    expect(sus.aerodynamics.caMultiplier).toBe(1.25)
    expect(sus.thermal.enableAblation).toBe(true)
    expect(sus.thermal.ablationMaterial).toBe('carbon-carbon')
  })

  // -------------------------------------------------------------------------
  // 4. Anti-drift — every runtime-reaching key is PRESENT (even when null)
  //    on a plain stage, so a future regression that drops one is caught.
  // -------------------------------------------------------------------------
  it('keeps all per-stage runtime keys present (null) on a plain stage', () => {
    const s0 = (parse(vehicleDraftToYaml(draftWith([stage()]))).stages as Yaml[])[0]
    for (const k of [
      'role',
      'separation_mode',
      'length_m',
      'propulsion',
      'mass_properties',
      'aerodynamics',
      'thermal',
    ]) {
      expect(k in s0).toBe(true)
    }
    expect(s0).not.toHaveProperty('separation_time_s')
    expect(s0).not.toHaveProperty('ignition_delay_s')
    expect(s0).not.toHaveProperty('coast_duration_s')
  })

  it('keeps rocket-level runtime keys present (seeker_config, payload, provenance)', () => {
    const out = parse(vehicleDraftToYaml(draftWith([stage()])))
    for (const k of ['payload_mass_kg', 'seeker_config', 'source', 'clone_source']) {
      expect(k in out).toBe(true)
    }
  })
})
