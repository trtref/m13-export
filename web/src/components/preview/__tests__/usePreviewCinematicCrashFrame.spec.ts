// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5L -- crash/statistics frame driver contract.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it, vi } from 'vitest'

import { playImpactSound } from '@/lib/audio/impact-sounds'
import { createPreviewCinematicCrashFrameDriver } from '@/components/preview/usePreviewCinematicCrashFrame'
import type { SnapshotJs } from '@/lib/wasm/types'

vi.mock('@/lib/audio/impact-sounds', () => ({
  playImpactSound: vi.fn(),
}))

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicCrashFrame.ts'),
  'utf-8',
)

function snapshot(overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return {
    t: 0,
    posNed: [0, 0, 0],
    velNed: [0, 0, 0],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 100,
    thrust: 1000,
    altitude: 10,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 0,
    machNumber: 0,
    flightPhase: 5,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
    ...overrides,
  }
}

describe('usePreviewCinematicCrashFrame', () => {
  it('centralizes crash detector, flight stats, impact sound, and debris burst wiring', () => {
    expect(SRC).toContain('new CrashDetector()')
    expect(SRC).toContain('updateFlightStats(flightStats, activeSnapshot)')
    expect(SRC).toContain('playImpactSound(ev.impactSpeedMs, { enabled: soundEnabled })')
    expect(SRC).toContain('burstDebris(debrisOrigin)')
    expect(SRC).toContain('shakeStartSec = elapsedSec')
  })

  it('updates flight stats before impact and emits a one-shot crash event', () => {
    const driver = createPreviewCinematicCrashFrameDriver()
    const burstDebris = vi.fn()

    driver.applyFrame({
      activeSnapshot: snapshot({ t: 1, altitude: 20, velNed: [10, 0, -5] }),
      elapsedSec: 1,
      soundEnabled: true,
      debrisOrigin: [1, 2, 3],
      burstDebris,
    })
    const impact = driver.applyFrame({
      activeSnapshot: snapshot({ t: 2, altitude: 0.2, velNed: [0, 0, 40] }),
      elapsedSec: 2,
      soundEnabled: true,
      debrisOrigin: [1, 2, 3],
      burstDebris,
    })
    const repeat = driver.applyFrame({
      activeSnapshot: snapshot({ t: 3, altitude: 0.1, velNed: [0, 0, 50] }),
      elapsedSec: 3,
      soundEnabled: true,
      debrisOrigin: [9, 9, 9],
      burstDebris,
    })

    expect(impact.event?.impactSpeedMs).toBeCloseTo(40)
    expect(impact.shakeStartSec).toBe(2)
    expect(impact.crashed).toBe(true)
    expect(impact.flightStats.apogeeM).toBe(20)
    expect(playImpactSound).toHaveBeenCalledOnce()
    expect(playImpactSound).toHaveBeenCalledWith(40, { enabled: true })
    expect(burstDebris).toHaveBeenCalledOnce()
    expect(burstDebris).toHaveBeenCalledWith([1, 2, 3])
    expect(repeat.event).toBe(impact.event)
  })

  it('clears the visible event without resetting accumulated stats', () => {
    const driver = createPreviewCinematicCrashFrameDriver()
    driver.applyFrame({
      activeSnapshot: snapshot({ t: 1, altitude: 20, velNed: [10, 0, -5] }),
      elapsedSec: 1,
      soundEnabled: false,
    })
    driver.applyFrame({
      activeSnapshot: snapshot({ t: 2, altitude: 0.2, velNed: [0, 0, 40] }),
      elapsedSec: 2,
      soundEnabled: false,
    })

    const cleared = driver.clearEvent()

    expect(cleared.event).toBeNull()
    expect(cleared.crashed).toBe(true)
    expect(cleared.flightStats.apogeeM).toBe(20)
  })

  it('resets detector, event, stats, and shake clock', () => {
    const driver = createPreviewCinematicCrashFrameDriver()
    driver.applyFrame({
      activeSnapshot: snapshot({ t: 1, altitude: 20, velNed: [10, 0, -5] }),
      elapsedSec: 1,
      soundEnabled: false,
    })
    driver.applyFrame({
      activeSnapshot: snapshot({ t: 2, altitude: 0.2, velNed: [0, 0, 40] }),
      elapsedSec: 2,
      soundEnabled: false,
    })

    const reset = driver.reset()

    expect(reset.event).toBeNull()
    expect(reset.crashed).toBe(false)
    expect(reset.shakeStartSec).toBe(-Infinity)
    expect(reset.flightStats.apogeeM).toBe(0)
  })

  it('leaves state unchanged without an active snapshot', () => {
    const driver = createPreviewCinematicCrashFrameDriver()
    const before = driver.state
    const after = driver.applyFrame({
      activeSnapshot: null,
      elapsedSec: 10,
      soundEnabled: true,
    })

    expect(after).toEqual(before)
  })
})
