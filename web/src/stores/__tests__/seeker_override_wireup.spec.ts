// SPDX-License-Identifier: Apache-2.0
// Wire-level regression for the sole official authorities:
// Mission owns the engagement target and GNC owns the seeker.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import * as simApi from '@/api/sim'
import type { SeekerReport } from '@/api/sim'
import type { LaunchSiteSpec, StationaryTargetSpec } from '@/types/simulationScenario'
import { freshComponentsConfig } from '@/types/components'
import { useGncStore } from '../useGncStore'
import { useSimulationScenarioStore } from '../useSimulationScenarioStore'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'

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

const SITE: LaunchSiteSpec = {
  country: null,
  siteName: 'pad',
  lat_deg: 33,
  lon_deg: 35,
  alt_m: 100,
}

const TARGET: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 33.01,
  lon_deg: 35,
  alt_m: 0,
  facility: 'target',
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
}

function mockRunResponse(seeker: SeekerReport | null = null) {
  return {
    preset: 'single_stage_tactical',
    duration: 0,
    steps: 0,
    final_time: 0,
    max_altitude: 0,
    flight_phase_final: 0,
    history: [],
    seeker,
  }
}

function sampleSeekerReport(): SeekerReport {
  return {
    kind: 'IR',
    measurements_total: 100,
    locked_ticks: 42,
    lock_acquired_time_s: 0.5,
    lock_lost_time_s: 4.8,
    lock_duration_s: 0.42,
    max_range_during_lock_m: 0,
    min_range_during_lock_m: 0,
    peak_snr_db: 30,
    final_snr_db: 25,
    final_los_rate_dps_norm: 1.5,
    lost_of_lock_count: 2,
    primary_fail_reason: 'OutOfFov',
    target_position_ned: [1000, 0, -10],
    target_velocity_ned: [0, 0, 0],
  }
}

function attachOfficialTarget() {
  useSimulationScenarioStore().update({
    missionType: 'intercept',
    launchSite: SITE,
    targetType: 'stationary',
    target: TARGET,
  })
}

function attachOfficialSeeker(
  kind: 'IR' | 'RFActive' | 'RFSemiActive' | 'Optical' | 'Multispectral' = 'IR',
  enabled = true,
) {
  useGncStore().update({
    seeker: {
      enabled,
      config: { kind },
      losNoise: null,
    },
  })
}

function lastBody(spy: {
  mock: { calls: unknown[][] }
}): Record<string, unknown> {
  const call = spy.mock.calls[spy.mock.calls.length - 1] as [
    Record<string, unknown>,
  ]
  return call[0]
}

describe('useSimStore.startMockRun — official seeker and target sources', () => {
  it('forwards a GNC seeker paired with the Mission target', async () => {
    attachOfficialTarget()
    attachOfficialSeeker('IR')
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse(sampleSeekerReport()) as never)

    await useSimStore().startMockRun()

    const body = lastBody(post)
    expect(body.seeker_override).toEqual({ kind: 'IR' })
    expect(body.target_pose).toBeNull()
    expect(body.target_geodetic).toMatchObject({
      lat_deg: TARGET.lat_deg,
      lon_deg: TARGET.lon_deg,
      moving: false,
    })
  })

  it('drops the GNC seeker when Mission has no target', async () => {
    attachOfficialSeeker('IR')
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await useSimStore().startMockRun()

    const body = lastBody(post)
    expect(body.seeker_override).toBeNull()
    expect(body.target_pose).toBeNull()
    expect(body.target_geodetic).toBeNull()
  })

  it('forwards the Mission target when the GNC seeker is absent', async () => {
    attachOfficialTarget()
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await useSimStore().startMockRun()

    const body = lastBody(post)
    expect(body.seeker_override).toBeNull()
    expect(body.target_geodetic).not.toBeNull()
  })

  it('does not forward a configured but disabled GNC seeker', async () => {
    attachOfficialTarget()
    attachOfficialSeeker('RFActive', false)
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await useSimStore().startMockRun()

    expect(lastBody(post).seeker_override).toBeNull()
  })

  it('forwards every official GNC seeker kind', async () => {
    const kinds = [
      'IR',
      'RFActive',
      'RFSemiActive',
      'Optical',
      'Multispectral',
    ] as const

    for (const kind of kinds) {
      setActivePinia(createPinia())
      attachOfficialTarget()
      attachOfficialSeeker(kind)
      const post = vi
        .spyOn(simApi, 'runSim')
        .mockResolvedValue(mockRunResponse() as never)

      await useSimStore().startMockRun()

      expect(lastBody(post).seeker_override).toEqual({ kind })
      vi.restoreAllMocks()
    }
  })

  it('round-trips the server seeker report independently of authoring', async () => {
    const report = sampleSeekerReport()
    vi.spyOn(simApi, 'runSim').mockResolvedValue(
      mockRunResponse(report) as never,
    )

    const sim = useSimStore()
    await sim.startMockRun()

    expect(sim.draft.verdict?.seeker).toEqual(report)
  })
})

describe('useSimStore.startMockRun — historical vehicle fields are inert', () => {
  it('ignores seeker and target values inside vehicle.components', async () => {
    useVehicleStore().update({
      components: {
        ...freshComponentsConfig(),
        seekerKind: 'IR',
        targetPositionNed: [1000, 0, -10],
        targetVelocityNed: [0, 50, 0],
        targetAccelerationNed: [0, 20, 0],
      } as unknown as Record<string, unknown>,
    })
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await useSimStore().startMockRun()

    const body = lastBody(post)
    expect(body.seeker_override).toBeNull()
    expect(body.target_pose).toBeNull()
    expect(body.target_geodetic).toBeNull()
  })

  it('ignores the historical VehicleDraft.seekerConfig slot', async () => {
    attachOfficialTarget()
    useVehicleStore().update({ seekerConfig: { kind: 'IR' } })
    const post = vi
      .spyOn(simApi, 'runSim')
      .mockResolvedValue(mockRunResponse() as never)

    await useSimStore().startMockRun()

    const body = lastBody(post)
    expect(body.seeker_override).toBeNull()
    expect(body.target_geodetic).not.toBeNull()
  })
})
