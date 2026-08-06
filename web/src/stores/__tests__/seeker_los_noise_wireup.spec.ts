// SPDX-License-Identifier: Apache-2.0
//
// J-R7.46 (Zarchan Ch.4) — Vitest regression guard for the seeker LOS-rate
// noise wire-up. Locks that `useSimStore.startMockRun` forwards the Stage
// 3.3b `gnc.draft.seeker.losNoise` verbatim as `RunRequest.seeker_los_noise`
// (snake_case wire keys, Rule #14), and that the default (null) preserves
// the bit-exact ideal-LOS-rate path (Rule #20 deterministic default).
//
// @req SR-SIM-SEEKER-LOS-001 SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #20
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import type { SeekerLosNoiseRequest } from '@/api/sim'
import { useSimStore } from '../useSimStore'
import { useGncStore } from '../useGncStore'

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
      seeker: null,
    },
  }
}

const SAMPLE_LOS_NOISE: SeekerLosNoiseRequest = {
  angle_noise_sigma_mrad: 1.5,
  angle_bias_sigma_mrad: 0.3,
  filter_beta: 0.8, // Zarchan Ch.7 two-state fading-memory factor
}

describe('useSimStore.startMockRun — seeker LOS-rate noise wire-up', () => {
  it('forwards seeker_los_noise verbatim when authored on Stage 3.3b', async () => {
    const gnc = useGncStore()
    gnc.update({ seeker: { enabled: false, config: null, losNoise: { ...SAMPLE_LOS_NOISE } } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.seeker_los_noise).toEqual(SAMPLE_LOS_NOISE)
  })

  it('uses snake_case wire keys (Rule #14 parity with Python SeekerLosNoise)', async () => {
    const gnc = useGncStore()
    gnc.update({ seeker: { enabled: true, config: null, losNoise: { ...SAMPLE_LOS_NOISE } } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const keys = Object.keys(body.seeker_los_noise as Record<string, unknown>).sort()
    expect(keys).toEqual(
      ['angle_bias_sigma_mrad', 'angle_noise_sigma_mrad', 'filter_beta'],
    )
  })

  it('sends seeker_los_noise=null when losNoise is null (ideal default)', async () => {
    const gnc = useGncStore()
    gnc.update({ seeker: { enabled: false, config: null, losNoise: null } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.seeker_los_noise).toBeNull()
  })

  it('sends seeker_los_noise=null when no seeker authored at all (legacy bit-exact)', async () => {
    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.seeker_los_noise).toBeNull()
  })

  it('forwards sample_rate_hz verbatim (J-R7.CH7.4 Zarchan Ch.7 Ts/H decoupling)', async () => {
    const gnc = useGncStore()
    const withRate: SeekerLosNoiseRequest = { ...SAMPLE_LOS_NOISE, sample_rate_hz: 20 }
    gnc.update({ seeker: { enabled: true, config: null, losNoise: { ...withRate } } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const noise = body.seeker_los_noise as Record<string, unknown>
    expect(noise.sample_rate_hz).toBe(20)
    // snake_case wire key (Rule #14 parity with Python SeekerLosNoise).
    expect(Object.keys(noise)).toContain('sample_rate_hz')
  })

  it('forwards estimate_target_maneuver verbatim (J-R7.CH7.5 Zarchan Ch.7 Listing 7.4)', async () => {
    const gnc = useGncStore()
    const withEst: SeekerLosNoiseRequest = { ...SAMPLE_LOS_NOISE, estimate_target_maneuver: true }
    gnc.update({ seeker: { enabled: true, config: null, losNoise: { ...withEst } } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    const noise = body.seeker_los_noise as Record<string, unknown>
    expect(noise.estimate_target_maneuver).toBe(true)
    // snake_case wire key (Rule #14 parity with Python SeekerLosNoise).
    expect(Object.keys(noise)).toContain('estimate_target_maneuver')
  })

  it('forwards losNoise independently of the seeker analyser toggle', async () => {
    // The post-run SNR/FOV analyser (`enabled`) is decoupled from the live
    // guidance LOS-rate noise: a PN missile measures the LOS rate even with
    // the analyser off.
    const gnc = useGncStore()
    gnc.update({ seeker: { enabled: false, config: null, losNoise: { ...SAMPLE_LOS_NOISE } } })

    const sim = useSimStore()
    const post = vi.spyOn(api, 'post').mockResolvedValue(mockRunResponse() as never)

    await sim.startMockRun()

    const body = post.mock.calls[0][1] as Record<string, unknown>
    expect(body.seeker_override).toBeNull()
    expect(body.seeker_los_noise).toEqual(SAMPLE_LOS_NOISE)
  })
})
