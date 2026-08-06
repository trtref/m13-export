// SPDX-License-Identifier: Apache-2.0
//
// J-R7.48 — Vitest regression guard for the Stage 2.1 `mission_type` wire-up.
//
// Closes the Rule #16 F12 runtime-reach gap found by the Page 2.1 deep
// inspection: the "Mission type" picker ("Defines the dynamics regime") was
// persisted to the mission store + reached the trajectory solver but the
// `useSimStore.startMockRun()` POST body NEVER carried it — so the 6-DOF run
// could not differ by regime.
//
// Locks three contracts:
//   1. `useSimulationScenarioStore.draft.missionType` reaches the `/api/runs` POST body
//      as `mission_type` (the actual closure — the option reaches the wire).
//   2. An untouched mission store forwards `mission_type: null` so unaware
//      callers / legacy fixtures stay bit-exact (server keeps open-loop).
//   3. The forwarded value is verbatim (intercept / ballistic / …) — no
//      remap drift between the wizard enum and the wire (Rule #14).
//
// @req SR-GUI-WIRE-001 Rule #14 Rule #16
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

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
    },
  }
}

function lastPostBody(spy: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  const calls = spy.mock.calls
  const call = calls[calls.length - 1] as unknown as [string, Record<string, unknown>]
  return call[1]
}

describe('mission_type wire-up (Stage 2.1 → /api/runs)', () => {
  it('forwards the chosen mission type to the POST body', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    const mission = useSimulationScenarioStore()
    mission.update({ missionType: 'intercept' })

    await useSimStore().startMockRun()

    expect(lastPostBody(spy).mission_type).toBe('intercept')
  })

  it('forwards null when the mission type is untouched (legacy bit-exact)', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    // freshSimulationScenarioDraft() leaves missionType null.
    await useSimStore().startMockRun()

    expect(lastPostBody(spy).mission_type).toBeNull()
  })

  it('forwards each regime verbatim (no enum drift)', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    for (const regime of ['ballistic', 'glide', 'cruise', 'data-collection'] as const) {
      setActivePinia(createPinia())
      spy.mockClear()
      useSimulationScenarioStore().update({ missionType: regime })
      await useSimStore().startMockRun()
      expect(lastPostBody(spy).mission_type).toBe(regime)
    }
  })
})
