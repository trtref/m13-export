// SPDX-License-Identifier: Apache-2.0
//
// Rule #31 latitude physics-reach finding closure (J-R7.59.6) — Vitest regression guard for the
// wizard-authored launch-site LATITUDE wire-up (Page 2.2 → useSimStore →
// /api/runs POST body → server WGS84 Somigliana gravity).
//
// The Page 2.2 deep inspection found that `mission.draft.launchSite.lat_deg`
// reached NO simulation physics: body gravity was a flat-earth Constant and
// the atmosphere density is table-interpolated by geometric altitude, so the
// equator and the pole flew bit-identical trajectories. The fix forwards
// `launch_latitude_deg` so the server switches to Somigliana gravity.
//
// This spec pins the TS store-layer contract (the Python wire-level effect is
// covered by `test_run_endpoint_launch_latitude.py`):
//
//   a. launchSite present → launch_latitude_deg carries the authored lat_deg.
//   b. launchSite absent  → launch_latitude_deg is null (bit-exact legacy:
//      the server keeps Constant gravity — the legacy default is NOT 0, so the
//      null sentinel matters, unlike altitude's 0 fallback).
//   c. lat_deg === 0 (equator) is forwarded as 0, NOT dropped to null — a 0 is
//      a valid authored latitude, not "absent" (guards the `?? null` falsy
//      trap).
//   d. A finite non-zero latitude survives the round-trip unchanged.
//
// @req SR-AER-WIND-001 Rule #16 + Rule #31 + Rule #14 Page 2.2 latitude physics-reach finding
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useSimStore } from '../useSimStore'
import type { LaunchSiteSpec } from '../../types/simulationScenario'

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

function site(lat_deg: number): LaunchSiteSpec {
  return { country: null, siteName: 'Test pad', lat_deg, lon_deg: 0, alt_m: 0 }
}

async function postBodyFor(launchSite: LaunchSiteSpec | null): Promise<Record<string, unknown>> {
  if (launchSite !== null) {
    useSimulationScenarioStore().update({ launchSite })
  }
  const sim = useSimStore()
  const post = vi.spyOn(api, 'post').mockResolvedValue(mockEmptyRunResponse() as never)
  await sim.startMockRun()
  expect(post).toHaveBeenCalledTimes(1)
  return post.mock.calls[0][1] as Record<string, unknown>
}

describe('useSimStore.startMockRun — launch_latitude_deg (Rule #16 Page 2.2 wire)', () => {
  it('forwards the authored launch-site latitude (KSC ≈ 28.6°)', async () => {
    const body = await postBodyFor(site(28.6082))
    expect(body.launch_latitude_deg).toBe(28.6082)
  })

  it('sends launch_latitude_deg = null when no launch site is authored (bit-exact legacy)', async () => {
    // No mission.launchSite ⇒ the server must keep Constant gravity. The legacy
    // default is NOT 0° (which would be the equator), so this MUST be null.
    const body = await postBodyFor(null)
    expect(body.launch_latitude_deg).toBeNull()
  })

  it('forwards lat_deg === 0 (equator) as 0, not dropped to null (falsy-trap guard)', async () => {
    const body = await postBodyFor(site(0))
    expect(body.launch_latitude_deg).toBe(0)
    expect(body.launch_latitude_deg).not.toBeNull()
  })

  it('a finite non-zero latitude survives the round-trip unchanged', async () => {
    const body = await postBodyFor(site(-33.9))
    expect(body.launch_latitude_deg).toBe(-33.9)
  })
})
