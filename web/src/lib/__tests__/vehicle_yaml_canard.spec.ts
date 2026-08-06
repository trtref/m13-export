// SPDX-License-Identifier: Apache-2.0
//
// J-R7.7.5.23 — `vehicle-yaml.ts` canard honesty regression.
//
// Pre-J-R7.7.5.23 the signed YAML serialiser:
//   * Hardcoded `fin_location: 'tail'` at the rocket level even when
//     Page 1.3 had the operator pick canard / both on the topmost stage.
//   * Dropped `canardGeom` entirely — the 6 numeric fields the wizard's
//     canard panel authored never reached the signed catalog YAML.
//   * Per-stage entries only emitted `index/name/motor/fin_config/
//     fin_count` — `finLocation` + canardGeom were
//     missing on the stages[] entries too.
//
// Both gaps violated Rule #16 (Runtime Reachability — the wizard's
// canard authoring never reached the downstream consumers) and Rule
// #15 (Root-Cause — the hardcoded 'tail' was a band-aid that hid the
// real bug instead of fixing the upstream wiring).
//
// This spec locks the four invariants for the fixed serialiser:
//
//   1. Rocket-level `fin_location` comes from the topmost stage's
//      `finLocation` (matches the layout the airframe actually flies
//      in — control surfaces are mounted on the upper stage).
//   2. Rocket-level `canard` block is emitted iff the topmost stage's
//      finLocation is 'canard' or 'both' AND it carries `canardGeom`.
//   3. Per-stage `fin_location` AND `canard` block survive the
//      serialisation for every stage (multi-stage rockets may mix
//      tail-only booster + canard sustainer).
//   4. Tail-only drafts produce no `canard` block (null at both
//      levels) — no phantom fields polluting the catalog.
//
// @req SR-DSN-CANARD-WIRE-002 Rule #16 + Rule #15
import { describe, expect, it } from 'vitest'
import yaml from 'js-yaml'

import { vehicleDraftToYaml } from '../vehicle-yaml'
import { freshPhysicsLineage } from '@/types/vehicle'
import type { CanardGeomSpec, StageSpec, VehicleDraft } from '@/types/vehicle'

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function canard(overrides: Partial<CanardGeomSpec> = {}): CanardGeomSpec {
  return {
    root_chord_m: 0.10,
    tip_chord_m: 0.06,
    span_m: 0.08,
    sweep_deg: 25,
    thickness_m: 0.004,
    position_from_tail_m: 1.4,
    ...overrides,
  }
}

function stage(overrides: Partial<StageSpec> = {}): StageSpec {
  return {
    index: 1,
    name: 'Booster',
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    ...overrides,
  }
}

function draftWith(stages: StageSpec[]): VehicleDraft {
  return {
    name: 'Test rocket',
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
    createdAt: '2026-05-21T18:00:00Z',
    lastEditedAt: '2026-05-21T18:00:00Z',
  }
}

function parse(yamlStr: string): Record<string, unknown> {
  return yaml.load(yamlStr) as Record<string, unknown>
}

// ---------------------------------------------------------------------------
// 1. Rocket-level fin_location honesty
// ---------------------------------------------------------------------------
describe('vehicleDraftToYaml — Rule #16 canard honesty', () => {
  it('emits fin_location=tail when topmost stage is tail-only', () => {
    const draft = draftWith([stage({ finLocation: 'tail' })])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('tail')
    expect(out.canard).toBeNull()
  })

  it('emits fin_location=canard when topmost stage is canard', () => {
    const draft = draftWith([
      stage({ finLocation: 'canard', canardGeom: canard() }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('canard')
    expect(out.canard).not.toBeNull()
  })

  it('emits fin_location=both when topmost stage is both', () => {
    const draft = draftWith([
      stage({ finLocation: 'both', canardGeom: canard() }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('both')
    expect(out.canard).not.toBeNull()
  })

  // ---------------------------------------------------------------------
  // 2. Canard block emission gating
  // ---------------------------------------------------------------------
  it('emits canard block under wire-shape keys (snake_case sweep_deg)', () => {
    const draft = draftWith([
      stage({
        finLocation: 'canard',
        canardGeom: canard({
          root_chord_m: 0.123,
          tip_chord_m: 0.077,
          span_m: 0.099,
          sweep_deg: 27,
          thickness_m: 0.005,
          position_from_tail_m: 1.27,
        }),
      }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    const c = out.canard as Record<string, number>
    expect(c.root_chord_m).toBe(0.123)
    expect(c.tip_chord_m).toBe(0.077)
    expect(c.span_m).toBe(0.099)
    expect(c.sweep_deg).toBe(27)
    expect(c.thickness_m).toBe(0.005)
    expect(c.position_from_tail_m).toBe(1.27)
    // J-R7.8.4 — TS interface is snake_case; ensure no phantom legacy
    // `sweepDeg` key leaks from old localStorage drafts into the YAML.
    expect((c as Record<string, unknown>).sweepDeg).toBeUndefined()
  })

  it('suppresses canard block when finLocation is tail (defensive)', () => {
    const draft = draftWith([
      stage({
        finLocation: 'tail',
        canardGeom: canard(),  // operator dimensions present but layout is tail
      }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    // Tail-only stage → no canard block at the rocket level.
    expect(out.canard).toBeNull()
  })

  it('suppresses canard block when canardGeom is null even on canard layout', () => {
    const draft = draftWith([
      stage({ finLocation: 'canard', canardGeom: null }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('canard')
    expect(out.canard).toBeNull()
  })

  // ---------------------------------------------------------------------
  // 3. Per-stage entries
  // ---------------------------------------------------------------------
  it('per-stage entry carries fin_location + canard for canard stages', () => {
    const draft = draftWith([
      stage({ index: 1, name: 'Booster', finLocation: 'tail' }),
      stage({
        index: 2,
        name: 'Sustainer',
        finLocation: 'canard',
        canardGeom: canard({ sweep_deg: 30 }),
      }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    const stages = out.stages as Array<Record<string, unknown>>
    expect(stages).toHaveLength(2)
    // Booster tail entry — fin_location preserved, canard null.
    expect(stages[0].fin_location).toBe('tail')
    expect(stages[0].canard).toBeNull()
    // Sustainer canard entry — fin_location preserved, canard block emitted.
    expect(stages[1].fin_location).toBe('canard')
    const c = stages[1].canard as Record<string, number>
    expect(c.sweep_deg).toBe(30)
    expect(c.root_chord_m).toBe(0.10)
  })

  it('rocket-level fin_location comes from topmost stage, not booster', () => {
    // Multi-stage rocket with tail booster + canard sustainer — the
    // headline `fin_location` should reflect the sustainer (topmost
    // stage = last in launch order = control-surface owner).
    const draft = draftWith([
      stage({ index: 1, name: 'Booster', finLocation: 'tail' }),
      stage({
        index: 2,
        name: 'Sustainer',
        finLocation: 'canard',
        canardGeom: canard(),
      }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('canard')
    expect(out.canard).not.toBeNull()
  })

  // ---------------------------------------------------------------------
  // 4. Tail-only drafts: no phantom canard fields
  // ---------------------------------------------------------------------
  it('tail-only single-stage produces null canard at both levels', () => {
    const draft = draftWith([stage({ finLocation: 'tail' })])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.canard).toBeNull()
    const stages = out.stages as Array<Record<string, unknown>>
    expect(stages[0].canard).toBeNull()
  })

  it('tail-only multi-stage produces null canard at both levels', () => {
    const draft = draftWith([
      stage({ index: 1, name: 'Booster', finLocation: 'tail' }),
      stage({ index: 2, name: 'Sustainer', finLocation: 'tail' }),
    ])
    const out = parse(vehicleDraftToYaml(draft))
    expect(out.fin_location).toBe('tail')
    expect(out.canard).toBeNull()
    const stages = out.stages as Array<Record<string, unknown>>
    expect(stages.every((s) => s.canard === null)).toBe(true)
  })
})
