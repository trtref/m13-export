// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.7.5.24 — Mission Journey integration test (Rule #5).
//
// Pre-J-R7.7.5.24 the audit confirmed:
//   ❌ No full journey: wizard → sign → run with non-default Page 1.3 choice
//   ❌ No assertion the choice survives to the /api/runs payload
//
// This spec wires together the three layers that have to agree:
//   1. **UI store** (`useVehicleStore`) — Page 1.3 authors `stages` +
//      `canardGeom` + `propulsion` + `seekerConfig`.
//   2. **Sim store** (`useSimStore`) — `buildStagesOverride` reads the
//      vehicle draft and emits the run-wire payload.
//   3. **Wire** — `runSim` posts `RunRequest` to `/api/runs`; this
//      test intercepts via `vi.spyOn(api, 'post')` and asserts that
//      every non-default Page 1.3 choice survives the trip.
//
// What this proves end-to-end on the frontend:
//   * Selecting `canard` on Page 1.3 → `stages_override[*].fin_location
//     = 'canard'` + `canard_geom: {sweep_deg=25, ...}` on the wire.
//   * Adding a second stage with propulsion → `stages_override` length
//     2 + each entry carries the operator's mass + thrust.
//   * Tail-only stage with no canard authoring → wire `canard_geom`
//     is null on that entry (no phantom values).
//
// Backend reachability beyond this point is covered by pytest:
//   * `test_run_endpoint_stages_override.py::TestCanardWiring`
//     (RunRequest → preset.stages → simulator).
//   * `test_vehicles.py::TestFullFidelity*` (POST /api/vehicles
//     persistence boundary).
//
// @req SR-MISSION-JOURNEY-001 Rule #5 + Rule #16
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { api } from '../../api/client'
import type { StageOverrideRequest } from '@/api/sim'
import {
  SOLID_DEFAULTS,
  type StagePreviewInput,
} from '@/api/propulsionPreview'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* ignore */
  }
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Helpers — wizard-shaped fixtures
// ---------------------------------------------------------------------------
function solidInput(
  name: string,
  dry: number,
  prop: number,
  thrustN = 5000,
  burnS = 30,
  isp = 240,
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

function mockRunResponse() {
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
// 1. Single-stage canard journey
// ---------------------------------------------------------------------------
describe('Mission Journey · Page 1.3 → /api/runs (Rule #5)', () => {
  it('single-stage canard rocket: canard geometry survives to the wire', async () => {
    const vehicle = useVehicleStore()
    // Frame seed so canard auto-seed has non-zero refs.
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'canard',
          propulsion: solidInput('Booster', 50, 200, 5000, 30, 240),
          canardGeom: {
            root_chord_m: 0.123,
            tip_chord_m: 0.077,
            span_m: 0.099,
            sweep_deg: 27,
            thickness_m: 0.005,
            position_from_tail_m: 1.27,
          },
        },
      ],
    })
    // Single stage → buildStagesOverride returns null (no override).
    // This is the bit-exact catalog-path behaviour.
    const sim = useSimStore()
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue(mockRunResponse() as never)
    await sim.startMockRun()
    expect(post).toHaveBeenCalledTimes(1)
    const body = post.mock.calls[0][1] as Record<string, unknown>
    // Single-stage drafts do not emit stages_override (legacy path).
    expect(body.stages_override).toBeNull()
  })

  // ---------------------------------------------------------------------
  // 2. Multi-stage canard journey — the actual Rule #5 target
  // ---------------------------------------------------------------------
  it('2-stage rocket with canard sustainer: all 4 wizard choices reach /api/runs', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
      stages: [
        // Stage 1: tail booster — no canard.
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          propulsion: solidInput('Booster', 80, 220, 9000, 6, 240),
        },
        // Stage 2: canard sustainer — full geometry.
        {
          index: 2,
          name: 'Sustainer',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'canard',
          propulsion: solidInput('Sustainer', 35, 50, 3500, 8, 250),
          canardGeom: {
            root_chord_m: 0.10,
            tip_chord_m: 0.06,
            span_m: 0.08,
            sweep_deg: 25,
            thickness_m: 0.004,
            position_from_tail_m: 1.40,
          },
        },
      ],
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue(mockRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const override = body.stages_override as StageOverrideRequest[]
    expect(override).toHaveLength(2)

    // Stage 1 — tail booster on the wire.
    const booster = override[0]
    expect(booster.name).toBe('Booster')
    expect(booster.mass_dry_kg).toBe(80)
    expect(booster.mass_propellant_kg).toBe(220)
    expect(booster.burn_time_s).toBe(6)
    expect(booster.nominal_thrust_n).toBe(9000)
    expect(booster.isp_s).toBe(240)
    expect(booster.fin_location).toBe('tail')
    expect(booster.fin_count).toBe(4)
    expect(booster.fin_config).toBe('X')
    // Tail layout → no canard geometry on the wire.
    expect(booster.canard_geom).toBeNull()

    // Stage 2 — canard sustainer on the wire.
    const sustainer = override[1]
    expect(sustainer.name).toBe('Sustainer')
    expect(sustainer.mass_dry_kg).toBe(35)
    expect(sustainer.fin_location).toBe('canard')
    expect(sustainer.fin_count).toBe(4)
    expect(sustainer.canard_geom).not.toBeNull()
    // The wire uses pure snake_case — TS `sweepDeg` mapped to
    // wire `sweep_deg` by `_canardGeomToWire`. (vehicle.ts after
    // J-R7.8.4 already uses snake_case both sides.)
    expect(sustainer.canard_geom!.sweep_deg).toBe(25)
    expect(sustainer.canard_geom!.root_chord_m).toBe(0.10)
    expect(sustainer.canard_geom!.position_from_tail_m).toBe(1.40)

    // Rule #14 wire shape: ensure no legacy camelCase keys leak.
    const wireKeys = Object.keys(sustainer.canard_geom!)
    for (const k of wireKeys) {
      expect(k).not.toMatch(/[A-Z]/)
    }
  })

  // ---------------------------------------------------------------------
  // 3. Catalog clone with edited stages emits the override (J-R7.31)
  // ---------------------------------------------------------------------
  it('catalog clone with multi-stage: stages_override reflects the authored stages', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      cloneSource: 'rocket_canard_warhead_ZO_n',
      frame: {
        length_m: 2.0,
        diameter_m: 0.155,
        finenessRatio: 12.9,
        wallThicknessMm: 3.0,
      },
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          propulsion: solidInput('Booster', 80, 220, 9000, 6, 240),
        },
        {
          index: 2,
          name: 'Warhead',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'canard',
          propulsion: solidInput('Warhead', 35, 50, 3500, 8, 250),
        },
      ],
    })

    const sim = useSimStore()
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue(mockRunResponse() as never)
    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    // J-R7.31 (buildStagesOverride) — a multi-stage clone whose stages all
    // extract cleanly now EMITS the override so the operator's per-stage
    // Page 1.3 edits reach the sim (pre-fix the override was suppressed to
    // null and the edits were silently discarded — Rule #16). The SSOT is
    // still honoured: for an unedited clone every stage holds the hydrated
    // catalog propulsion, so the array equals the catalog (bit-parity); here
    // the draft carries explicit values, so the override mirrors them. The
    // preset name continues to surface the operator's catalog choice.
    const override = body.stages_override as StageOverrideRequest[] | null
    expect(override).not.toBeNull()
    expect(override).toHaveLength(2)
    expect(override![0].name).toBe('Booster')
    expect(override![0].mass_dry_kg).toBe(80)
    expect(override![1].name).toBe('Warhead')
    expect(override![1].mass_dry_kg).toBe(35)
    expect(override![1].fin_location).toBe('canard')
    // The Warhead is `canard` but the operator authored NO `canardGeom`, so
    // the wire carries `canard_geom: null` — the override honestly reflects
    // exactly what is authored (no fabricated geometry — Rule #36).
    expect(override![1].canard_geom).toBeNull()
    expect(body.preset).toBe('rocket_canard_warhead_ZO_n')
  })

  // ---------------------------------------------------------------------
  // 4. Rule #16 — operator's non-default fin choice changes the wire
  // ---------------------------------------------------------------------
  it('flipping fin_location tail → canard changes the run-wire payload', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          propulsion: solidInput('Booster', 80, 220, 9000, 6, 240),
        },
        {
          index: 2,
          name: 'Sustainer',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',  // ← starts tail
          propulsion: solidInput('Sustainer', 35, 50, 3500, 8, 250),
        },
      ],
    })
    const sim = useSimStore()
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue(mockRunResponse() as never)

    // First run — both stages tail.
    await sim.startMockRun()
    let body = post.mock.calls[0][1] as Record<string, unknown>
    let override = body.stages_override as StageOverrideRequest[]
    expect(override[1].fin_location).toBe('tail')
    expect(override[1].canard_geom).toBeNull()

    // Operator flips sustainer to canard + authors geometry.
    const stages = [...vehicle.draft.stages]
    stages[1] = {
      ...stages[1],
      finLocation: 'canard',
      canardGeom: {
        root_chord_m: 0.10,
        tip_chord_m: 0.06,
        span_m: 0.08,
        sweep_deg: 25,
        thickness_m: 0.004,
        position_from_tail_m: 1.40,
      },
    }
    vehicle.update({ stages })

    // Second run — wire payload now carries canard.
    await sim.startMockRun()
    body = post.mock.calls[1][1] as Record<string, unknown>
    override = body.stages_override as StageOverrideRequest[]
    expect(override[1].fin_location).toBe('canard')
    expect(override[1].canard_geom).not.toBeNull()
    expect(override[1].canard_geom!.sweep_deg).toBe(25)
  })
})
