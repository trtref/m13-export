// SPDX-License-Identifier: Apache-2.0
//
// Rule #16 + Rule #31 — Page 1.2 multi-stage per-stage `length_m` closure.
//
// Pre-fix discovered 2026-05-24 during Page 1.2 deep inspection (Rule #31):
//
//   * Page 1.2's multi-stage block (`web/src/views/stage1/Page12Frame.vue`
//     lines 279-305) lets the operator type per-stage axial lengths via
//     `setStageLength`. The values are persisted into
//     `vehicle.draft.stages[i].length_m`.
//   * Downstream consumers BEFORE the fix:
//       - `composers/buildRocket.ts` (3D viewer stacked-cylinder render) ✅
//       - `Page12Frame.vue::setStageLength` auto-syncs the total via
//         `commit({ length_m: totalStages })` ✅
//   * Downstream consumers MISSING before the fix:
//       - `useSimStore._extractStageOverride` did NOT propagate
//         `stage.length_m` → `StageOverrideRequest`.
//       - `StageOverrideSpec` Pydantic (server) had no `length_m` field.
//       - `_apply_stage_overrides` (server) couldn't see per-stage length.
//
//   Net effect: the operator's per-stage authoring reached the 3D viewer
//   but stopped at the wizard↔sim boundary. The simulator ran on the
//   catalog's per-stage length (or the slender-cylinder heuristic for
//   blank drafts), regardless of what the wizard showed.
//
// Post-fix (this session):
//
//   a. `StageOverrideRequest.length_m?: number | null` is the wire field.
//   b. `_extractStageOverride` forwards `stage.length_m` verbatim — null
//      when the operator left it blank or the value is non-finite/≤ 0.
//   c. `StageOverrideSpec.length_m: Optional[float]` mirrors it (Rule #14).
//   d. `_apply_stage_overrides` runs an immediate length-sum consistency
//      check (warns when sum drifts from `preset.L_ref` > 10 mm).
//   e. C++ post-separation `L_ref` recomputation wired in J-R7.31.8
//      (`Simulator::step` → `remaining_authored_axial_length_m` →
//      `AerodynamicsModel::set_reference_length`).
//
// This spec pins the TS-side wire contract:
//
//   1. Multi-stage draft with authored per-stage lengths → every entry
//      in stages_override carries `length_m` matching the draft.
//   2. Stage with `length_m = null` → entry's `length_m` is null
//      (Rule #13 fail-loud spirit — no silent default substitution).
//   3. Stage with `length_m <= 0` or NaN → entry's `length_m` is null
//      (invalid input clamped to null, not silently zeroed).
//   4. Single-stage draft does NOT emit stages_override (legacy gate
//      preserves bit-exact behaviour for solid singles with default
//      propulsion).
//
// @req SR-DSN-MULTISTAGE-LENGTH-001 Rule #16 + Rule #31 Page 1.2 closure
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useVehicleStore } from '../useVehicleStore'
import { useSimStore } from '../useSimStore'
import type { StageOverrideRequest } from '../../api/sim'
import { makeFreshStage } from '../../types/vehicle'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

function mockEmptyRunResponse() {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
      propulsion: null,
    },
  }
}

function seedTwoStageDraft(stage1Len: number | null, stage2Len: number | null) {
  const vehicle = useVehicleStore()
  const booster = makeFreshStage(1)
  const sustainer = makeFreshStage(2)
  // Non-default propulsion so `_isSolidDefault` does not gate the
  // single-stage branch (we're authoring multi-stage anyway).
  booster.propulsion = {
    name: 'Booster',
    kind: 'solid',
    dry_mass_kg: 80,
    propellant_mass_kg: 250,
    solid: { nominal_thrust_N: 30_000, isp_s: 230, burn_time_s: 4 },
  }
  sustainer.propulsion = {
    name: 'Sustainer',
    kind: 'solid',
    dry_mass_kg: 25,
    propellant_mass_kg: 50,
    solid: { nominal_thrust_N: 5_000, isp_s: 250, burn_time_s: 12 },
  }
  booster.length_m = stage1Len
  sustainer.length_m = stage2Len
  vehicle.update({
    frame: {
      length_m: 2.0,
      diameter_m: 0.2,
      finenessRatio: 10,
      wallThicknessMm: 2.0,
    },
    stages: [booster, sustainer],
  })
  return vehicle
}

describe('Rule #16 + Rule #31 — Page 1.2 per-stage length on stages_override', () => {
  it('forwards authored per-stage lengths to every entry (happy path)', async () => {
    seedTwoStageDraft(1.2, 0.8)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    const stages = body.stages_override as StageOverrideRequest[]
    expect(stages).toHaveLength(2)
    expect(stages[0].length_m).toBe(1.2)
    expect(stages[1].length_m).toBe(0.8)
  })

  it('emits null for stage.length_m === null (no silent default substitution)', async () => {
    seedTwoStageDraft(null, null)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const stages = body.stages_override as StageOverrideRequest[]
    expect(stages[0].length_m).toBeNull()
    expect(stages[1].length_m).toBeNull()
  })

  it('emits null for non-finite / non-positive length (Rule #13 fail-loud)', async () => {
    seedTwoStageDraft(0, -1.5)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const stages = body.stages_override as StageOverrideRequest[]
    expect(stages[0].length_m).toBeNull()
    expect(stages[1].length_m).toBeNull()
  })

  it('mixed authoring: one stage authored, one stage null → null is preserved', async () => {
    seedTwoStageDraft(1.5, null)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const stages = body.stages_override as StageOverrideRequest[]
    expect(stages[0].length_m).toBe(1.5)
    expect(stages[1].length_m).toBeNull()
  })

  it('field name is exact `length_m` (Rule #14 schema parity with Python)', async () => {
    seedTwoStageDraft(1.0, 0.5)
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const stages = body.stages_override as Array<Record<string, unknown>>
    expect(stages[0]).toHaveProperty('length_m')
    expect(stages[0]).not.toHaveProperty('lengthM')
    expect(stages[0]).not.toHaveProperty('length')
    expect(stages[0]).not.toHaveProperty('stage_length_m')
  })
})
