// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5A — Rule #16 runtime-reach guard for the wizard-authored
// empirical-atmosphere PROFILE wire-up (Stage 2.6 → useSimStore → /api/runs
// POST body → server profile loader → C++ AtmosphereModel density column).
//
// A UI option that never reaches a runtime consumer is UI theatre (Rule #16 /
// F16). This spec pins the TS store-layer contract; the Python wire-level effect
// (a non-ISA id actually swaps the density table) is covered by
// test_atmosphere_profile_parity.py + the run-endpoint test.
//
// Precedence (mirrors deriveAtmosphereProfileId in defaults.ts, Rule #23/#20):
//   a. an explicit operator selection wins verbatim;
//   b. a null selection auto-derives from the launch-site latitude band
//      (|lat|<30 ⇒ tropical, 30-60 ⇒ midlat, ≥60 ⇒ polar);
//   c. no launch site + no selection ⇒ the documented mid-latitude default
//      (deterministic fallback, never undefined — a fresh mission still flies a
//      named climatology, Rule #20).
//
// @req SR-ENV-ATM-MSIS-001 Rule #16 Rule #20 Rule #23
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useSimStore } from '../useSimStore'
import {
  DEFAULT_ATMOSPHERE_PROFILE_ID,
  type AtmosphereProfileId,
} from '../../lib/atmosphere/defaults'
import type { LaunchSiteSpec } from '../../types/simulationScenario'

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

/** Build the /api/runs POST body for a given (launch site, explicit profile). */
async function postBodyFor(opts: {
  launchSite?: LaunchSiteSpec | null
  profileId?: AtmosphereProfileId | null
  environmentPatch?: Record<string, unknown>
}): Promise<Record<string, unknown>> {
  const mission = useSimulationScenarioStore()
  if (opts.launchSite != null) {
    mission.update({ launchSite: opts.launchSite })
  }
  if (opts.profileId !== undefined) {
    mission.update({
      environment: {
        ...(mission.draft.environment as Record<string, unknown>),
        atmosphereProfileId: opts.profileId,
        ...(opts.environmentPatch ?? {}),
      } as unknown as Record<string, unknown>,
    })
  }
  const sim = useSimStore()
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValue(mockEmptyRunResponse() as never)
  await sim.startMockRun()
  expect(post).toHaveBeenCalledTimes(1)
  return post.mock.calls[0][1] as Record<string, unknown>
}

describe('useSimStore.startMockRun — atmosphere_profile_id (Rule #16 Stage 2.6 wire)', () => {
  it('forwards an explicit operator selection verbatim', async () => {
    const body = await postBodyFor({
      launchSite: site(40),
      profileId: 'midlat_summer_solarmax',
    })
    // Explicit wins even though lat=40 would auto-derive midlat_avg_solaravg.
    expect(body.atmosphere_profile_id).toBe('midlat_summer_solarmax')
  })

  it.each([
    ['M397 HL2T16', 'm397_hl2t16_legacy' as const, 18.09999967],
    ['Raj v4', 'raj_v4_bl5t1_legacy' as const, 15.3333333333],
  ])(
    'forwards %s legacy exact but suppresses incompatible custom surface offsets',
    async (_label, profileId, latitude) => {
      const body = await postBodyFor({
        launchSite: site(latitude),
        profileId,
        environmentPatch: {
          atmosphere: 'custom',
          surface_temp_c: 35,
          surface_pressure_hpa: 900,
          humidityPct: 50,
        },
      })
      expect(body.atmosphere_profile_id).toBe(profileId)
      expect(body.surface_temperature_c).toBeNull()
      expect(body.surface_pressure_hpa).toBeNull()
      expect(body.humidity_pct).toBeNull()
    },
  )

  it('auto-derives tropical from a low-latitude launch site (no selection)', async () => {
    const body = await postBodyFor({ launchSite: site(10), profileId: null })
    expect(body.atmosphere_profile_id).toBe('tropical_avg_solaravg')
  })

  it('auto-derives mid-latitude from a mid-band launch site', async () => {
    const body = await postBodyFor({ launchSite: site(45), profileId: null })
    expect(body.atmosphere_profile_id).toBe('midlat_avg_solaravg')
  })

  it('auto-derives polar from a high-latitude launch site', async () => {
    const body = await postBodyFor({ launchSite: site(70), profileId: null })
    expect(body.atmosphere_profile_id).toBe('polar_avg_solaravg')
  })

  it('uses |lat| — a southern-hemisphere tropical pad still derives tropical', async () => {
    const body = await postBodyFor({ launchSite: site(-12), profileId: null })
    expect(body.atmosphere_profile_id).toBe('tropical_avg_solaravg')
  })

  it('falls back to the documented mid-latitude default with no launch site + no selection', async () => {
    const body = await postBodyFor({ launchSite: null, profileId: null })
    expect(body.atmosphere_profile_id).toBe(DEFAULT_ATMOSPHERE_PROFILE_ID)
    // The id is ALWAYS a concrete string — never undefined/null (Rule #20).
    expect(body.atmosphere_profile_id).toBeTruthy()
  })
})
