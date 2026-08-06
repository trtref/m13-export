// SPDX-License-Identifier: Apache-2.0
//
// J-GNC-STAGES-OVERRIDE-EXTRACT (2026-07-11) — GAP 22 regression guard
// for the GNC Live-Lab / Stage-2.10 server-run shared context.
//
// Pre-fix `buildSharedRunContext` projected `RunRequest.stages_override`
// with a forced cast:
//
//   vehicleDraft.stages as unknown as StageOverrideRequest[]   // gated on len>=2
//
// The cast lied to the type checker: the wizard `StageSpec` shape
// (camelCase, nested `propulsion` blob) is NOT the wire
// `StageOverrideRequest` shape (snake_case, flat `mass_dry_kg` /
// `mass_propellant_kg` / `burn_time_s`), so every 2+ stage vehicle sent
// from the GNC Live-Lab was rejected by the server with a Pydantic 422
// (`mass_dry_kg: Field required +5`) — Rule #14 shape divergence hidden
// behind the cast.
//
// Post-fix the context reuses the same `buildStagesOverride` composer
// Stage 4 Verify uses (Rule #23 SSOT), so the GNC path projects the
// operator's Page 1.3 authoring into the SAME snake_case wire shape.
//
// @req SR-DSN-MULTISTAGE-WIRE-002 Rule #14 Rule #23
import { describe, expect, it } from 'vitest'

import { buildSharedRunContext } from '../buildSharedRunContext'
import { freshVehicleDraft, type StageSpec } from '@/types/vehicle'
import { freshSimulationScenarioDraft } from '@/types/simulationScenario'
import { SOLID_DEFAULTS, type StagePreviewInput } from '@/api/propulsionPreview'

function solidInput(
  name: string,
  dry: number,
  prop: number,
  thrustN: number,
  burnS: number,
  isp: number,
): StagePreviewInput {
  return {
    name,
    kind: 'solid',
    dry_mass_kg: dry,
    propellant_mass_kg: prop,
    solid: {
      ...SOLID_DEFAULTS,
      nominal_thrust_N: thrustN,
      burn_time_s: burnS,
      isp_s: isp,
    },
  }
}

function makeStage(
  index: number,
  name: string,
  propulsion: StagePreviewInput | null,
): StageSpec {
  return {
    index,
    name,
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    propulsion,
  }
}

function ctxFor(
  stages: StageSpec[],
  semantics: 'component_stack' | 'configuration_snapshots' = 'component_stack',
) {
  const draft = freshVehicleDraft()
  draft.stages = stages
  draft.stageMassSemantics = semantics
  return buildSharedRunContext({
    vehicleDraft: draft,
    signedVehicleId: null,
    missionDraft: freshSimulationScenarioDraft(),
  })
}

describe('buildSharedRunContext — stages_override (GAP 22)', () => {
  it('projects a 2-stage stack into the snake_case wire shape', () => {
    const ctx = ctxFor([
      makeStage(1, 'Booster', solidInput('Booster', 80, 220, 35000, 12, 240)),
      makeStage(2, 'Sustainer', solidInput('Sustainer', 30, 90, 12000, 8, 250)),
    ])
    expect(Array.isArray(ctx.stages_override)).toBe(true)
    expect(ctx.stages_override).toHaveLength(2)
    const first = ctx.stages_override![0] as unknown as Record<string, unknown>
    // Wire field names the Python StageOverrideSpec expects — NOT the
    // camelCase wizard StageSpec shape the old cast forwarded.
    expect(first.mass_dry_kg).toBe(80)
    expect(first.mass_propellant_kg).toBe(220)
    expect(first.burn_time_s).toBe(12)
    expect(first.nominal_thrust_n).toBe(35000)
    expect(first.isp_s).toBe(240)
    expect(ctx.stage_mass_semantics).toBe('component_stack')
  })

  it('carries explicit snapshot meaning with the stage records', () => {
    const ctx = ctxFor(
      [
        makeStage(1, 'Intact', solidInput('Intact', 200, 300, 35000, 12, 240)),
        makeStage(
          2,
          'Remainder',
          solidInput('Remainder', 80, 40, 12000, 8, 250),
        ),
      ],
      'configuration_snapshots',
    )
    expect(ctx.stages_override).toHaveLength(2)
    expect(ctx.stage_mass_semantics).toBe('configuration_snapshots')
  })

  it('bails to null when any stage is unpowered (all-or-catalog)', () => {
    const ctx = ctxFor([
      makeStage(1, 'Booster', solidInput('Booster', 80, 220, 35000, 12, 240)),
      makeStage(2, 'Dart', null),
    ])
    expect(ctx.stages_override).toBeNull()
    expect(ctx.stage_mass_semantics).toBe('component_stack')
  })

  it('emits null for a single-stage blank draft (catalog path stays bit-exact)', () => {
    const ctx = ctxFor([
      makeStage(1, 'Booster', solidInput('Booster', 50, 200, 5000, 30, 240)),
    ])
    expect(ctx.stages_override).toBeNull()
  })

  it('sends signed identity without duplicating edited vehicle physics', () => {
    const draft = freshVehicleDraft()
    draft.cloneSource = 'rocket_canard_warhead_raj'
    draft.stageMassSemantics = 'configuration_snapshots'
    draft.stages = [
      makeStage(
        1,
        'Intact',
        solidInput('Intact', 234.64245, 416.748, 35_000, 12, 240),
      ),
      makeStage(2, 'Warhead', solidInput('Warhead', 137.745184, 0, 0, 0, 0)),
    ]
    draft.aerodynamics = {
      preset: 'tactical-canard',
      csvFilename: null,
      caMultiplier: 1.4,
      enableHighMachCorrections: true,
      stabilizationMode: 'spin',
      initialSpinRateRadS: 20,
      spinBodyDiameterM: 0.397,
      spinMagnusCoefficient: 0.4,
      spinRollingDampingCoefficient: -0.002,
    } as never

    const ctx = buildSharedRunContext({
      vehicleDraft: draft,
      signedVehicleId: 'signed-raj-plus-30kg',
      missionDraft: freshSimulationScenarioDraft(),
    })

    expect(ctx.vehicle_id).toBe('signed-raj-plus-30kg')
    expect(ctx.geometry_override).toBeNull()
    expect(ctx.mass_override).toBeNull()
    expect(ctx.stages_override).toBeNull()
    expect(ctx.stage_mass_semantics).toBe('component_stack')
    expect(ctx.aero_override).toBeNull()
    expect(ctx.aero_table_overrides).toBeNull()
    expect(ctx.propulsion_override).toBeNull()
    expect(ctx.enable_high_mach_corrections).toBe(true)
    expect(ctx.stabilization_mode).toBe('fin')
    expect(ctx.ca_multiplier).toBe(1)
    expect(ctx.preset).toBeUndefined()
    expect(ctx.preset_source).toBeUndefined()
  })
})
