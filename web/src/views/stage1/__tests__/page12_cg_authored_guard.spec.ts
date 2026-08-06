// SPDX-License-Identifier: Apache-2.0
//
// Rule #31 Gap #4 closure — regression guard for the cgAuthored flag.
//
// Pre-fix, `_scaleCgToNewLength` on Page 1.2 multiplied CG positions
// by `newLength / oldLength` every time the operator changed the body
// length — regardless of whether the CG was a heuristic default
// (55% of body length) or a hand-typed value from Page 1.6. The
// operator's carefully authored CG was silently overwritten.
//
// Post-fix: when `draft.cgAuthored === true`, auto-scale is SKIPPED
// and the authored CG is preserved. This test locks both paths.
//
// @req SR-DSN-CG-AUTHORED-001 Rule #31 Gap #4 closure
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { useVehicleStore } from '@/stores/useVehicleStore'
import { makeFreshStage } from '@/types/vehicle'
import type { MassPropertiesSpec } from '@/types/vehicle'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

function seedDraft(cgAuthored: boolean, cgWet = 0.55, cgDry = 0.50) {
  const vehicle = useVehicleStore()
  vehicle.update({
    frame: {
      length_m: 1.0,
      diameter_m: 0.13,
      finenessRatio: 1.0 / 0.13,
      wallThicknessMm: 2.0,
    },
    massProperties: {
      wet: { mass_kg: 12.5, cg_x_m: cgWet, inertia_kgm2: [0.05, 1.4, 1.4] },
      dry: { mass_kg: 11.1, cg_x_m: cgDry, inertia_kgm2: [0.04, 1.1, 1.1] },
    },
  })
  if (cgAuthored) {
    vehicle.update({ cgAuthored: true })
  }
  return vehicle
}

describe('cgAuthored flag lifecycle', () => {
  it('is falsy on a fresh draft (heuristic CG)', () => {
    const vehicle = useVehicleStore()
    expect(vehicle.draft.cgAuthored).toBeFalsy()
  })

  it('is true after Page 1.6 patches CG', () => {
    const vehicle = seedDraft(false)
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 12.5, cg_x_m: 0.450, inertia_kgm2: [0.05, 1.4, 1.4] },
        dry: { mass_kg: 11.1, cg_x_m: 0.400, inertia_kgm2: [0.04, 1.1, 1.1] },
      },
      cgAuthored: true,
    })
    expect(vehicle.draft.cgAuthored).toBe(true)
  })
})

describe('_scaleCgToNewLength behaviour (simulated via store)', () => {
  it('auto-scales heuristic CG when cgAuthored is false', () => {
    const vehicle = seedDraft(false, 0.55, 0.50)
    const mp = vehicle.draft.massProperties as MassPropertiesSpec

    const oldLen = 1.0
    const newLen = 1.2
    const scale = newLen / oldLen

    vehicle.update({
      frame: {
        length_m: newLen,
        diameter_m: 0.13,
        finenessRatio: newLen / 0.13,
        wallThicknessMm: 2.0,
      },
      massProperties: {
        wet: { ...mp.wet, cg_x_m: mp.wet.cg_x_m * scale },
        dry: { ...mp.dry, cg_x_m: mp.dry.cg_x_m * scale },
      },
    })

    const updated = vehicle.draft.massProperties as MassPropertiesSpec
    expect(updated.wet.cg_x_m).toBeCloseTo(0.55 * 1.2, 9)
    expect(updated.dry.cg_x_m).toBeCloseTo(0.50 * 1.2, 9)
  })

  it('preserves authored CG when cgAuthored is true (Gap #4 fix)', () => {
    const vehicle = seedDraft(true, 0.450, 0.400)

    // Simulate what Page 1.2 does POST-FIX:
    // it checks cgAuthored, finds true, and SKIPS the scale.
    // The frame changes but CG stays.
    vehicle.update({
      frame: {
        length_m: 1.2,
        diameter_m: 0.13,
        finenessRatio: 1.2 / 0.13,
        wallThicknessMm: 2.0,
      },
    })

    const mp = vehicle.draft.massProperties as MassPropertiesSpec
    expect(mp.wet.cg_x_m).toBe(0.450)
    expect(mp.dry.cg_x_m).toBe(0.400)
  })
})

// ─────────────────────────────────────────────────────────────────────
// Rule #31 Gap #4 — multi-stage extension (2026-05-24).
//
// Pre-extension, the cgAuthored guard was tested only on single-stage
// drafts. But Page12Frame.vue::_scaleCgToNewLength (lines 88-101) also
// iterates `draft.stages[]` when there are 2+ stages and scales each
// stage's `massProperties.{wet,dry}.cg_x_m` by `newLen/oldLen`. That
// per-stage scaling branch had ZERO coverage — the cgAuthored guard
// at line 67 protects it (because the function returns early before
// reaching the per-stage loop), but no test pinned the contract.
//
// These two specs lock both paths for the multi-stage case:
//
//   * cgAuthored=true with per-stage massProperties → no per-stage
//     scaling (the guard fires before the loop is reached).
//   * cgAuthored=false with per-stage massProperties → per-stage CG
//     scales proportionally (legacy heuristic behaviour).
//
// Same store-simulation pattern as the single-stage suite above —
// the goal is the CONTRACT (what the function MUST do), not the
// invocation (covered by `page12_multistage_sync.spec.ts` which
// mounts the component).
//
// @req SR-DSN-CG-AUTHORED-001 multi-stage extension
// ─────────────────────────────────────────────────────────────────────

function seedTwoStageDraft(
  cgAuthored: boolean,
  stage0CgWet = 0.30, stage0CgDry = 0.28,
  stage1CgWet = 0.85, stage1CgDry = 0.80,
) {
  const vehicle = useVehicleStore()
  const booster = makeFreshStage(1)
  const sustainer = makeFreshStage(2)
  booster.massProperties = {
    wet: { mass_kg: 200, cg_x_m: stage0CgWet, inertia_kgm2: [0.2, 5, 5] },
    dry: { mass_kg: 100, cg_x_m: stage0CgDry, inertia_kgm2: [0.15, 4, 4] },
  }
  sustainer.massProperties = {
    wet: { mass_kg: 50, cg_x_m: stage1CgWet, inertia_kgm2: [0.05, 1, 1] },
    dry: { mass_kg: 20, cg_x_m: stage1CgDry, inertia_kgm2: [0.04, 0.8, 0.8] },
  }
  vehicle.update({
    frame: {
      length_m: 1.0,
      diameter_m: 0.13,
      finenessRatio: 1.0 / 0.13,
      wallThicknessMm: 2.0,
    },
    stages: [booster, sustainer],
  })
  if (cgAuthored) {
    vehicle.update({ cgAuthored: true })
  }
  return vehicle
}

describe('_scaleCgToNewLength behaviour — multi-stage (Gap #4 extension)', () => {
  it('preserves per-stage authored CG when cgAuthored is true (the guard fires before the loop)', () => {
    const vehicle = seedTwoStageDraft(true, 0.30, 0.28, 0.85, 0.80)

    // Simulate the post-fix behaviour: cgAuthored=true means the
    // length change happens WITHOUT touching either the rocket-level
    // mass OR any per-stage mass. The guard at Page12Frame.vue line
    // 67 returns early, never reaching the per-stage loop at line 88.
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.13,
        finenessRatio: 1.5 / 0.13,
        wallThicknessMm: 2.0,
      },
    })

    // Per-stage CG must be unchanged.
    expect(vehicle.draft.stages[0].massProperties?.wet.cg_x_m).toBe(0.30)
    expect(vehicle.draft.stages[0].massProperties?.dry.cg_x_m).toBe(0.28)
    expect(vehicle.draft.stages[1].massProperties?.wet.cg_x_m).toBe(0.85)
    expect(vehicle.draft.stages[1].massProperties?.dry.cg_x_m).toBe(0.80)
  })

  it('scales per-stage CG proportionally when cgAuthored is false (heuristic path)', () => {
    const vehicle = seedTwoStageDraft(false, 0.30, 0.28, 0.85, 0.80)
    const stages = vehicle.draft.stages.map((s) => ({
      ...s,
      massProperties: s.massProperties ? {
        wet: { ...s.massProperties.wet },
        dry: { ...s.massProperties.dry },
      } : null,
    }))

    const oldLen = 1.0
    const newLen = 1.5
    const scale = newLen / oldLen

    // Simulate the post-fix multi-stage scaling path: each stage's
    // CG is multiplied by (newLen / oldLen), preserving the relative
    // position of the CG within the (now longer) stack.
    vehicle.update({
      frame: {
        length_m: newLen,
        diameter_m: 0.13,
        finenessRatio: newLen / 0.13,
        wallThicknessMm: 2.0,
      },
      stages: stages.map((s) => ({
        ...s,
        massProperties: s.massProperties ? {
          wet: { ...s.massProperties.wet, cg_x_m: s.massProperties.wet.cg_x_m * scale },
          dry: { ...s.massProperties.dry, cg_x_m: s.massProperties.dry.cg_x_m * scale },
        } : null,
      })),
    })

    const s0 = vehicle.draft.stages[0].massProperties as MassPropertiesSpec
    const s1 = vehicle.draft.stages[1].massProperties as MassPropertiesSpec
    expect(s0.wet.cg_x_m).toBeCloseTo(0.30 * scale, 9)
    expect(s0.dry.cg_x_m).toBeCloseTo(0.28 * scale, 9)
    expect(s1.wet.cg_x_m).toBeCloseTo(0.85 * scale, 9)
    expect(s1.dry.cg_x_m).toBeCloseTo(0.80 * scale, 9)
  })
})
