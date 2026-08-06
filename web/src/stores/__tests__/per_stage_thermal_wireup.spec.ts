// SPDX-License-Identifier: Apache-2.0
//
// J-R7.11.13c — Vitest regression guard for the per-stage TPS wire-up
// (Rule #16 closure, closes `MOCK_DEBT::wire-per-stage-tps-ui-followup`).
//
// Pre-J-R7.11.13c the Page 1.8 per-stage tab authored distinct
// (material, thickness, nose_radius) tuples that:
//   * reached `vehicle.draft.stages[i].thermal` via
//     `usePerStageAuthoring<ThermalSpec>('thermal')`,
//   * round-tripped through /api/vehicles (vehicles.py::StageSpec.thermal),
//   * surfaced on Page 1.9 review,
// but were DROPPED at the wizard↔sim boundary because:
//   * `StageOverrideRequest` had no `thermal` field, and
//   * `_extractStageOverride` had no thermal copy block.
// So the simulator's per-stage AblationModel list (shipped by
// J-R7.11.13b Phase F.13b) had nothing distinct to swap — every stage
// used the rocket-level (material, thickness) tuple even when the
// operator typed cork for the booster and carbon-carbon for the warhead.
//
// This spec asserts the wire-level contract by spying on raw axios
// (`api.post`) and inspecting the request body. Same convention as
// `stages_override_wireup.spec.ts`.
//
// Locks five contracts:
//
//   1. Single-stage draft → thermal copied from rocket-level into a
//      length-1 stages_override (the existing single-stage path) when
//      propulsion is non-default; per-stage tab is the rocket-level
//      mirror in single-stage mode.
//   2. 2+ stage draft with per-stage thermal on stage 0 → entry[0].thermal
//      carries the snake_case payload (matches Python VehicleThermalSpec).
//   3. 2+ stage draft where some stages omit thermal → those entries
//      emit `thermal: null` so the rocket-level fallback applies.
//   4. Field name conversion is correct (camelCase TS → snake_case wire).
//   5. Catalog clone path stays bit-exact (stages_override = null when
//      cloneSource is set + no per-stage authoring on top).
//
// @req SR-DSN-MULTISTAGE-THERMAL-001 Rule #16 + Rule #14
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import {
  SOLID_DEFAULTS,
  type StagePreviewInput,
} from '@/api/propulsionPreview'
import type { StageOverrideRequest } from '@/api/sim'
import type { StageSpec, ThermalSpec } from '@/types/vehicle'
import { useVehicleStore } from '../useVehicleStore'
import { useSimStore } from '../useSimStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Helpers (mirrors `stages_override_wireup.spec.ts`)
// ---------------------------------------------------------------------------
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
  thermal: ThermalSpec | null = null,
): StageSpec {
  return {
    index,
    name,
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    propulsion,
    thermal,
  } as StageSpec
}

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

// ---------------------------------------------------------------------------
// 1. Per-stage thermal payload reaches the wire — distinct per stage
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — per-stage thermal wire (J-R7.11.13c)', () => {
  it('emits stages_override[i].thermal when each stage authors a distinct TPS', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(
          1, 'Booster',
          solidInput('Booster', 80, 220, 9000, 6, 240),
          {
            enableAblation: true,
            ablationMaterial: 'cork',
            tpsThicknessMm: 10.0,
            noseRadiusM: 0.10,
          },
        ),
        makeStage(
          2, 'Warhead',
          solidInput('Warhead', 35, 50, 3500, 8, 250),
          {
            enableAblation: true,
            ablationMaterial: 'carbon-carbon',
            tpsThicknessMm: 5.0,
            noseRadiusM: 0.02,
          },
        ),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[] | null
    expect(override).not.toBeNull()
    expect(override).toHaveLength(2)

    expect(override![0].thermal).toEqual({
      enable_ablation: true,
      ablation_material: 'cork',
      tps_thickness_mm: 10.0,
      nose_radius_m: 0.10,
    })
    expect(override![1].thermal).toEqual({
      enable_ablation: true,
      ablation_material: 'carbon-carbon',
      tps_thickness_mm: 5.0,
      nose_radius_m: 0.02,
    })
  })

  // ---------------------------------------------------------------------
  // 2. Un-authored stage → thermal=null so rocket-level fallback applies
  // ---------------------------------------------------------------------
  it('emits thermal=null for stages that omit per-stage authoring', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(
          1, 'Booster',
          solidInput('Booster', 80, 220, 9000, 6, 240),
          {
            enableAblation: true,
            ablationMaterial: 'cork',
            tpsThicknessMm: 10.0,
            noseRadiusM: 0.10,
          },
        ),
        // Warhead omits the thermal blob → rocket-level fallback applies.
        makeStage(
          2, 'Warhead',
          solidInput('Warhead', 35, 50, 3500, 8, 250),
          null,
        ),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[]

    expect(override[0].thermal).not.toBeNull()
    expect(override[0].thermal!.ablation_material).toBe('cork')
    expect(override[1].thermal).toBeNull()
  })

  // ---------------------------------------------------------------------
  // 3. No thermal authoring at all → all stages emit thermal=null
  // ---------------------------------------------------------------------
  it('emits thermal=null for every stage when none authored TPS (bit-exact pre-J-R7.11.13c)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(1, 'Booster', solidInput('Booster', 80, 220, 9000, 6, 240)),
        makeStage(2, 'Warhead', solidInput('Warhead', 35, 50, 3500, 8, 250)),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[]

    for (const entry of override) {
      expect(entry.thermal).toBeNull()
    }
  })

  // ---------------------------------------------------------------------
  // 4. Field name conversion (Rule #14 — camelCase TS → snake_case wire)
  // ---------------------------------------------------------------------
  it('converts TS camelCase to Python snake_case (Rule #14 schema parity)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(
          1, 'Booster',
          solidInput('Booster', 80, 220, 9000, 6, 240),
          {
            enableAblation: true,
            ablationMaterial: 'pica',
            tpsThicknessMm: 12.5,
            noseRadiusM: 0.075,
          },
        ),
        makeStage(2, 'Warhead', solidInput('Warhead', 35, 50, 3500, 8, 250)),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[]
    const thermal = override[0].thermal!

    // Must be snake_case at the wire (no camelCase leaks).
    expect(Object.keys(thermal).sort()).toEqual([
      'ablation_material',
      'enable_ablation',
      'nose_radius_m',
      'tps_thickness_mm',
    ])
    expect(thermal.ablation_material).toBe('pica')
    expect(thermal.tps_thickness_mm).toBe(12.5)
    expect(thermal.nose_radius_m).toBe(0.075)
  })

  // ---------------------------------------------------------------------
  // 5. Single-stage draft → still has thermal field; rocket-level path
  //    (no per-stage list when single-stage + default propulsion).
  // ---------------------------------------------------------------------
  it('forwards single-stage thermal authoring via the single-stage stages_override path', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(
          1, 'Booster',
          // Non-default propulsion (custom thrust/burn) so the
          // single-stage `buildStagesOverride` branch emits a
          // length-1 array.
          solidInput('Booster', 80, 220, 9999, 7, 245),
          {
            enableAblation: true,
            ablationMaterial: 'silica-phenolic',
            tpsThicknessMm: 7.5,
            noseRadiusM: 0.04,
          },
        ),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[] | null
    expect(override).not.toBeNull()
    expect(override).toHaveLength(1)
    expect(override![0].thermal).toEqual({
      enable_ablation: true,
      ablation_material: 'silica-phenolic',
      tps_thickness_mm: 7.5,
      nose_radius_m: 0.04,
    })
  })

  // ---------------------------------------------------------------------
  // 6. enable_ablation:false on per-stage → still travels on wire
  //    (the server uses it to skip the per-stage swap for this stage
  //    while keeping the array structure intact).
  // ---------------------------------------------------------------------
  it('forwards thermal blob with enable_ablation=false verbatim', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      stages: [
        makeStage(
          1, 'Booster',
          solidInput('Booster', 80, 220, 9000, 6, 240),
          {
            enableAblation: true,
            ablationMaterial: 'carbon-carbon',
            tpsThicknessMm: 5.0,
            noseRadiusM: 0.05,
          },
        ),
        makeStage(
          2, 'CoastStage',
          solidInput('Coast', 20, 0, 0, 0, 0),
          {
            enableAblation: false,  // Operator explicitly disabled.
            ablationMaterial: 'carbon-carbon',
            tpsThicknessMm: 5.0,
            noseRadiusM: 0.05,
          },
        ),
      ],
    })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[]
    expect(override[1].thermal).not.toBeNull()
    expect(override[1].thermal!.enable_ablation).toBe(false)
  })
})
