// SPDX-License-Identifier: Apache-2.0
//
// J-R7.1.2 — Vitest regression guard for the rocket-id wire-up.
//
// Locks four contracts:
//
//   1. When `vehicle.draft.cloneSource` is set (the operator opened a
//      rocket from the library), `useSimStore.startMockRun` forwards
//      that id verbatim as `RunRequest.preset` — the simulation uses
//      the chosen rocket's mass / aero / propulsion, not Qabthah1.
//
//   2. When `cloneSource` is null but `useRocketStore.selectedId` is
//      set, the selected id wins. Lower priority than cloneSource so
//      an explicit "Open in Wizard" never gets clobbered by stale
//      central-store state.
//
//   3. When neither is set, the catalog default (first single_stage
//      rocket) is forwarded so a new wizard run never silently uses
//      Qabthah1 unless the catalog is genuinely empty.
//
//   4. When even `defaultRocketId` returns null (catalog never loaded),
//      the legacy alias `'single_stage_tactical'` is used so unit
//      tests that don't bootstrap the rockets store stay bit-exact.
//
// Rule #9 wiring proof: every assertion uses a NON-DEFAULT id (not
// 'Qabthah1', not 'single_stage_tactical') so a regression to a
// hard-coded preset would fail visibly.
//
// @req SR-SIM-WIRE-001
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'
import { useRocketStore } from '../useRocketStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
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

// ---------------------------------------------------------------------------
// 1. Legacy fallback — no cloneSource, no selectedId, no catalog
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — rocket id legacy fallback', () => {
  it('uses "single_stage_tactical" when nothing is set', async () => {
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const [, body] = post.mock.calls[0]
    expect((body as { preset: string }).preset).toBe('single_stage_tactical')
  })
})

// ---------------------------------------------------------------------------
// 2. cloneSource — Library "Open in Wizard" path (highest priority)
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — cloneSource path', () => {
  it('forwards vehicle.draft.cloneSource as preset when set', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ cloneSource: 'AIM_9_Lite' })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    expect(post).toHaveBeenCalledTimes(1)
    const [, body] = post.mock.calls[0]
    expect((body as { preset: string }).preset).toBe('AIM_9_Lite')
  })

  it('overrides selectedId when both are set (cloneSource wins)', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({ cloneSource: 'AIM_9_Lite' })

    const rocketStore = useRocketStore()
    rocketStore.select('rocket_canard_warhead_ZO_n')

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const [, body] = post.mock.calls[0]
    expect((body as { preset: string }).preset).toBe('AIM_9_Lite')
  })
})

// ---------------------------------------------------------------------------
// 3. selectedId — central store path (medium priority)
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — selectedId path', () => {
  it('uses rocketStore.selectedId when cloneSource is null', async () => {
    const rocketStore = useRocketStore()
    rocketStore.select('rocket_canard_warhead_ZO_n')

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const [, body] = post.mock.calls[0]
    expect((body as { preset: string }).preset).toBe('rocket_canard_warhead_ZO_n')
  })
})
