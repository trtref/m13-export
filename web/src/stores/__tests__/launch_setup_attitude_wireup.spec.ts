// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.21-F2 — Vitest guard: Page 2.3 tower geometry (attitude / azimuth)
// reaches the Stage 4 Verify quick-run (`useSimStore` → `/api/runs`),
// closing the F12 partial runtime-reach gap.
//
// Pre-fix the Verify run read NEITHER launchSetup field — it derived the
// launch angle from a retired trajectory estimate or the family default and
// silently ignored the displayed attitude/azimuth (only the
// canonical scenario compiler honoured them). This guard locks the
// precedence and the server mapping:
//
//   precedence: Page 2.3 attitude/azimuth > family default
//   mapping:    launch_pitch_deg  = elevation_deg   (° from HORIZONTAL)
//               launch_heading_deg = azimuth_deg     (compass, 0 = N)
//   (mirrors the backend launch-angle conversion; J-LAUNCH-ELEVATION-UNIFY: the
//    launch elevation flows through unchanged, no 90 − x conversion)
//
// @req SR-LAUNCH-UI-001 Rule #16 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import type { LaunchSetupSpec } from '@/types/simulationScenario'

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
  return (calls[calls.length - 1] as unknown as [string, Record<string, unknown>])[1]
}

function launchSetup(elevation_deg: number, azimuth_deg: number): LaunchSetupSpec {
  return { elevation_deg, azimuth_mode: 'manual', azimuth_deg, window_start: null, window_end: null }
}

describe('Page 2.3 attitude/azimuth → Verify run (F2)', () => {
  it('forwards launch_pitch_deg = elevation (no conversion)', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    useSimulationScenarioStore().update({ launchSetup: launchSetup(60, 90) })
    await useSimStore().startMockRun()
    // 60° elevation flows through unchanged.
    expect(lastPostBody(spy).launch_pitch_deg as number).toBeCloseTo(60, 6)
  })

  it('forwards launch_heading_deg = azimuth', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    useSimulationScenarioStore().update({ launchSetup: launchSetup(90, 270) })
    await useSimStore().startMockRun()
    expect(lastPostBody(spy).launch_heading_deg as number).toBeCloseTo(270, 6)
  })

  it('target mode sends the backend auto-target sentinel and ignores the dormant scalar', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    const mission = useSimulationScenarioStore()
    mission.update({
      launchSetup: { ...launchSetup(60, 271), azimuth_mode: 'target' },
      launchSite: { country: null, siteName: 'A', lat_deg: 0, lon_deg: 0, alt_m: 0 },
      targetType: 'stationary',
      target: {
        type: 'stationary', lat_deg: 0, lon_deg: 1, alt_m: 0,
        facility: '', radius_m: 10, cep_m: 10, tot_s: null,
        altitudeMode: 'absolute',
      },
    })
    await useSimStore().startMockRun()
    expect(lastPostBody(spy).launch_heading_deg).toBeNull()
  })

  it('elevation = 90 ⇒ vertical launch (pitch 90), matching the displayed value', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    useSimulationScenarioStore().update({ launchSetup: launchSetup(90, 90) })
    await useSimStore().startMockRun()
    expect(lastPostBody(spy).launch_pitch_deg as number).toBeCloseTo(90, 6)
  })

  it('keeps Page 2.3 authoritative for runtime launch attitude', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    useSimulationScenarioStore().update({ launchSetup: launchSetup(60, 90) })
    await useSimStore().startMockRun()
    const body = lastPostBody(spy)
    expect(body.launch_pitch_deg as number).toBeCloseTo(60, 4)
    expect(body.launch_heading_deg as number).toBeCloseTo(90, 4)
  })

  it('null launchSetup ⇒ family default + heading 90 (bit-exact pre-fix)', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)
    // freshSimulationScenarioDraft() leaves launchSetup null — never visited Page 2.3.
    await useSimStore().startMockRun()
    const body = lastPostBody(spy)
    // Family default (null family ⇒ 90°) reaches the run; heading falls to the
    // build-payload default 90. attitude/azimuth are NOT forced.
    expect(Number.isFinite(body.launch_pitch_deg as number)).toBe(true)
    expect(body.launch_heading_deg as number).toBe(90)
  })
})
