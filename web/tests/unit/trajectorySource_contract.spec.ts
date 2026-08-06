// SPDX-License-Identifier: Apache-2.0
// web/tests/unit/trajectorySource_contract.spec.ts
//
// J-PMV Phase 1 -- contract tests for the shared trajectory source interface.

import { describe, expect, it } from 'vitest'

import type { TelemetryDataset, TelemetrySample } from '@/lib/mock-telemetry'
import type {
  TickState,
  TrajectorySource,
  TrajectorySourceMetadata,
} from '@/lib/preview/trajectoryTypes'
import {
  InvalidTrajectoryError,
  assertTrajectorySourceContract,
  interpolateTrajectoryTick,
  trajectoryTimeRange,
} from '@/lib/preview/trajectorySource'

function sample(overrides: Partial<TelemetrySample>): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 28.6,
    lon: -80.6,
    phase: 'preflight',
    ...overrides,
  }
}

function dataset(samples: TelemetrySample[]): TelemetryDataset {
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: samples.at(-1)?.t ?? 0,
      apogee_m: Math.max(...samples.map((s) => s.alt)),
      apogeeIndex: 0,
      max_q_pa: Math.max(...samples.map((s) => s.q)),
      maxQIndex: 0,
      maxG: Math.max(...samples.map((s) => s.g)),
      reliable: true,
      unreliableReason: null,
      flight_time_s: samples.at(-1)?.t ?? 0,
      dtHistorySec: samples.length >= 2 ? samples[1].t - samples[0].t : 0.05,
      impactEvent: {
        kind: 'horizon',
        t_s: samples.at(-1)?.t ?? 0,
        altitude_m: samples.at(-1)?.alt ?? 0,
        reason: null,
      },
      minAltitudeM: Math.min(...samples.map((s) => s.alt)),
      missDistanceM: null,
      missVerticalM: null,
      missMetricKind: null,
      missIntercepted: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      launchSite: { lat: 28.6, lon: -80.6, alt: 5 },
      impactSite: { lat: 28.61, lon: -80.59, alt: 0 },
      stageEventIndices: [],
    } as TelemetryDataset['meta'],
  }
}

class MockTrajectorySource implements TrajectorySource {
  readonly kind = 'mock' as const
  readonly label = 'mock-source'
  readonly samples: readonly TelemetrySample[]
  readonly metadata: TrajectorySourceMetadata
  readonly timeRange
  readonly sampleCount

  constructor(data: TelemetryDataset) {
    this.samples = data.samples
    this.metadata = data.meta
    this.timeRange = trajectoryTimeRange(data.samples)
    this.sampleCount = data.samples.length
  }

  tickAt(t_s: number): TickState | null {
    return interpolateTrajectoryTick(this.samples, t_s)
  }
}

describe('trajectorySource contract', () => {
  it('accepts non-decreasing sample time and returns a valid TickState shape', () => {
    const src = new MockTrajectorySource(dataset([
      sample({ t: 0, alt: 0, speed: 10, phase: 'preflight' }),
      sample({ t: 0.5, alt: 100, speed: 40, phase: 'boost' }),
      sample({ t: 1.0, alt: 300, speed: 60, phase: 'boost' }),
    ]))

    expect(() => assertTrajectorySourceContract(src)).not.toThrow()
    const tick = src.tickAt(0.25)
    expect(tick).not.toBeNull()
    expect(tick).toMatchObject({
      t: 0.25,
      sampleIndex0: 0,
      sampleIndex1: 1,
      interpolationFraction: 0.5,
      alt: 50,
      speed: 25,
      phase: 'boost',
      finDeflections: [],
    })
  })

  it('clamps before the first sample and after the last sample', () => {
    const src = new MockTrajectorySource(dataset([
      sample({ t: 10, alt: 100 }),
      sample({ t: 20, alt: 200 }),
    ]))

    expect(src.tickAt(-100)?.alt).toBe(100)
    expect(src.tickAt(100)?.alt).toBe(200)
  })

  it('fails loud on invalid sample order', () => {
    const src = new MockTrajectorySource(dataset([
      sample({ t: 1 }),
      sample({ t: 0.5 }),
    ]))

    expect(() => assertTrajectorySourceContract(src)).toThrow(InvalidTrajectoryError)
  })

  it('fails loud on invalid phase values', () => {
    const badSample = sample({ phase: 'boost' }) as TelemetrySample
    ;(badSample as { phase: string }).phase = 'unknown'

    expect(() => interpolateTrajectoryTick([badSample], 0)).toThrow(
      InvalidTrajectoryError,
    )
  })
})
