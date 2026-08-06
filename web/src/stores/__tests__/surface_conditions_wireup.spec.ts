/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Rule #31 Page 2.6 deep-inspection F12 closure (R7.PAGE27) — Vitest regression
// guard for the wizard-authored surface-condition wire-up (Page 2.6
// Environment → useSimStore → /api/runs POST body → server atmosphere table).
//
// The Page 2.6 deep inspection found that `mission.draft.environment`'s
// `surface_temp_c` / `surface_pressure_hpa` reached NO flight physics: they only
// fed the Page 2.9 engagement-solver hash, while the Stage-4 6-DOF run used
// pure US-Standard-1976 atmosphere regardless. The fix forwards the raw
// authored values so the server scales the run atmosphere (hot/cold day ΔT +
// surface-pressure ratio).
//
// This spec pins the TS store-layer contract (the Python wire-level physics
// effect is covered by `py_glue/tests/test_run_surface_conditions.py`):
//
//   a. environment present  → surface_temperature_c / surface_pressure_hpa
//      carry the authored values.
//   b. environment absent    → both null (bit-exact ISA legacy).
//   c. surface_temp_c === 0  → forwarded as 0, NOT dropped to null (0 °C is a
//      valid authored cold day, guards the `?? null` falsy trap).
//   d. non-finite cached values → null (finite guard, corrupt-draft defense).
//
// @req SR-AER-WIND-001 Rule #16 + Rule #31 + Rule #14 Page 2.6 surface-reach
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useSimStore } from '../useSimStore'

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

async function postBodyFor(
  environment: Record<string, unknown> | null,
): Promise<Record<string, unknown>> {
  if (environment !== null) {
    useSimulationScenarioStore().update({ environment })
  }
  const sim = useSimStore()
  const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
  await sim.startMockRun()
  expect(post).toHaveBeenCalledTimes(1)
  return post.mock.calls[0][1] as Record<string, unknown>
}

describe('useSimStore.startMockRun — surface conditions (Rule #16 Page 2.6 wire)', () => {
  it('forwards the authored surface temperature + pressure + humidity in custom mode', async () => {
    const body = await postBodyFor({
      atmosphere: 'custom',
      surface_temp_c: 35,
      surface_pressure_hpa: 950,
      humidityPct: 70,
      windLayers: [{ altitude_m: 0, speed_mps: 3, heading_deg: 270 }],
    })
    expect(body.surface_temperature_c).toBe(35)
    expect(body.surface_pressure_hpa).toBe(950)
    expect(body.humidity_pct).toBe(70)
  })

  it('gates all three to null in ISA mode even when authored (the toggle is the master switch)', async () => {
    // ISA mode ⇒ the surface values are the reference display only; the run
    // uses pure dry US-Standard-1976 regardless of what sits in the draft.
    const body = await postBodyFor({
      atmosphere: 'isa',
      surface_temp_c: 50,
      surface_pressure_hpa: 1080,
      humidityPct: 90,
      windLayers: [{ altitude_m: 0, speed_mps: 3, heading_deg: 270 }],
    })
    expect(body.surface_temperature_c).toBeNull()
    expect(body.surface_pressure_hpa).toBeNull()
    expect(body.humidity_pct).toBeNull()
  })

  it('keeps wind ungated in ISA mode (wind is a separate section)', async () => {
    // The toggle gates only the thermodynamic surface conditions; the wind
    // profile must still reach the run even on ISA.
    const body = await postBodyFor({
      atmosphere: 'isa',
      surface_temp_c: 15,
      surface_pressure_hpa: 1013.25,
      humidityPct: 50,
      windLayers: [{ altitude_m: 0, speed_mps: 12, heading_deg: 90 }],
    })
    expect(Array.isArray(body.wind_profile)).toBe(true)
    expect((body.wind_profile as unknown[]).length).toBe(1)
    expect(body.surface_temperature_c).toBeNull()
  })

  it('sends all null when no environment is authored (bit-exact ISA legacy)', async () => {
    const body = await postBodyFor(null)
    expect(body.surface_temperature_c).toBeNull()
    expect(body.surface_pressure_hpa).toBeNull()
    expect(body.humidity_pct).toBeNull()
  })

  it('forwards surface_temp_c === 0 (0 °C) as 0, not dropped to null (falsy-trap guard)', async () => {
    const body = await postBodyFor({
      atmosphere: 'custom',
      surface_temp_c: 0,
      surface_pressure_hpa: 1013.25,
      humidityPct: 50,
      windLayers: [{ altitude_m: 0, speed_mps: 0, heading_deg: 270 }],
    })
    expect(body.surface_temperature_c).toBe(0)
    expect(body.surface_temperature_c).not.toBeNull()
  })

  it('maps non-finite cached values to null (corrupt-draft finite guard)', async () => {
    const body = await postBodyFor({
      atmosphere: 'custom',
      surface_temp_c: NaN,
      surface_pressure_hpa: Infinity,
      humidityPct: NaN,
      windLayers: [{ altitude_m: 0, speed_mps: 3, heading_deg: 270 }],
    })
    expect(body.surface_temperature_c).toBeNull()
    expect(body.surface_pressure_hpa).toBeNull()
    expect(body.humidity_pct).toBeNull()
  })
})
