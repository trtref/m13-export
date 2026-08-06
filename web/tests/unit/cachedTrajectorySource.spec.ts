// SPDX-License-Identifier: Apache-2.0
// web/tests/unit/cachedTrajectorySource.spec.ts
//
// J-PMV Phase 2 -- cached trajectory source adapter tests.

import { describe, expect, it } from 'vitest'

import type { TelemetryDataset, TelemetrySample } from '@/lib/mock-telemetry'
import { bracketSampleIndices } from '@/lib/telemetry-index'
import {
  CachedTrajectorySource,
} from '@/lib/preview/cachedTrajectorySource'
import type { TickState } from '@/lib/preview/trajectoryTypes'
import { InvalidTrajectoryError } from '@/lib/preview/trajectorySource'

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

function dataset(): TelemetryDataset {
  const samples = [
    sample({
      t: 0,
      alt: 0,
      speed: 10,
      q: 100,
      thrust: 1000,
      phase: 'preflight',
      fin_deflections: [0, 0.1],
      mass: 120,
      north_m: 0,
      east_m: 0,
    }),
    sample({
      t: 2,
      alt: 200,
      speed: 50,
      g: 3,
      q: 500,
      thrust: 3000,
      pitch: 20,
      roll: 2,
      yaw: 90,
      phase: 'boost',
      fin_deflections: [0.2, 0.3],
      mass: 100,
      north_m: 20,
      east_m: 10,
    }),
    sample({
      t: 4,
      alt: 300,
      speed: 30,
      g: 0.5,
      q: 200,
      thrust: 0,
      pitch: 40,
      roll: 4,
      yaw: 100,
      phase: 'coast',
      fin_deflections: [0.4, 0.5],
      mass: 90,
      north_m: 50,
      east_m: 20,
    }),
  ]
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: 4,
      apogee_m: 300,
      apogeeIndex: 2,
      max_q_pa: 500,
      maxQIndex: 1,
      maxG: 3,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 4,
      dtHistorySec: 2,
      impactEvent: {
        kind: 'horizon',
        t_s: 4,
        altitude_m: 300,
        reason: null,
      },
      minAltitudeM: 0,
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
      impactSite: { lat: 28.7, lon: -80.5, alt: 0 },
      stageEventIndices: [],
    } as TelemetryDataset['meta'],
  }
}

function legacyPage44Fields(samples: TelemetrySample[], t: number) {
  const { i0, i1, frac } = bracketSampleIndices(samples, t)
  const a = samples[i0]
  const b = samples[i1]
  const nearestPhase = frac >= 0.5 ? b.phase : a.phase
  return {
    t,
    alt: lerp(a.alt, b.alt, frac),
    speed: lerp(a.speed, b.speed, frac),
    g: lerp(a.g, b.g, frac),
    pitch: lerp(a.pitch, b.pitch, frac),
    roll: lerp(a.roll, b.roll, frac),
    yaw: lerp(a.yaw, b.yaw, frac),
    phase: nearestPhase,
    q: lerp(a.q, b.q, frac),
    thrust: lerp(a.thrust, b.thrust, frac),
    mass:
      a.mass != null && b.mass != null ? lerp(a.mass, b.mass, frac) : undefined,
    finDeflections: legacyFinDeflectionsAt(a.fin_deflections, b.fin_deflections, frac),
    north_m:
      a.north_m != null && b.north_m != null
        ? lerp(a.north_m, b.north_m, frac)
        : undefined,
    east_m:
      a.east_m != null && b.east_m != null
        ? lerp(a.east_m, b.east_m, frac)
        : undefined,
  }
}

function page44Fields(tick: TickState | null) {
  if (!tick) return null
  return {
    t: tick.t,
    alt: tick.alt,
    speed: tick.speed,
    g: tick.g,
    pitch: tick.pitch,
    roll: tick.roll,
    yaw: tick.yaw,
    phase: tick.phase,
    q: tick.q,
    thrust: tick.thrust,
    mass: tick.mass,
    finDeflections: tick.finDeflections,
    north_m: tick.north_m,
    east_m: tick.east_m,
  }
}

function lerp(a: number, b: number, f: number): number {
  return a + (b - a) * f
}

function legacyFinDeflectionsAt(
  a: number[] | undefined,
  b: number[] | undefined,
  f: number,
): number[] {
  const aa = a ?? []
  const bb = b ?? []
  if (aa.length === 0) return bb
  if (aa.length !== bb.length) return f >= 0.5 ? bb : aa
  return aa.map((v, i) => lerp(v, bb[i], f))
}

describe('CachedTrajectorySource', () => {
  it('loads a .trajectory JSON payload and exposes source metadata', () => {
    const src = CachedTrajectorySource.fromText(
      JSON.stringify({ telemetry: dataset() }),
      { label: 'fixture.trajectory' },
    )

    expect(src.kind).toBe('cached')
    expect(src.label).toBe('fixture.trajectory')
    expect(src.sampleCount).toBe(3)
    expect(src.timeRange).toEqual({ start_s: 0, end_s: 4 })
    expect(src.metadata.durationSec).toBe(4)
    expect(src.metadata.launcher_release_metrics).toBeNull()
  })

  it('interpolates between stored snapshots using Page44Cinema semantics', () => {
    const src = CachedTrajectorySource.fromDataset(dataset())
    const tick = src.tickAt(1)

    expect(tick).toMatchObject({
      t: 1,
      sampleIndex0: 0,
      sampleIndex1: 1,
      interpolationFraction: 0.5,
      alt: 100,
      speed: 30,
      g: 2,
      pitch: 10,
      roll: 1,
      yaw: 45,
      q: 300,
      thrust: 2000,
      mass: 110,
      north_m: 10,
      east_m: 5,
      phase: 'boost',
      finDeflections: [0.1, 0.2],
    })
  })

  it('is bit-exact against the legacy Page44Cinema sample reader fields', () => {
    const data = dataset()
    const src = CachedTrajectorySource.fromDataset(data)
    const tick = src.tickAt(3)
    const legacy = legacyPage44Fields(data.samples, 3)

    expect(page44Fields(tick)).toEqual(legacy)
  })

  it('nearest-picks fin vectors across stage-separation length changes', () => {
    const data = dataset()
    data.samples[1].fin_deflections = [1, 2, 3, 4]
    data.samples[2].fin_deflections = [9]
    const src = CachedTrajectorySource.fromDataset(data)

    expect(src.tickAt(2.9)?.finDeflections).toEqual([1, 2, 3, 4])
    expect(src.tickAt(3.1)?.finDeflections).toEqual([9])
  })

  it('fails loud on invalid JSON and invalid payload shape', () => {
    expect(() => CachedTrajectorySource.fromText('{')).toThrow(
      InvalidTrajectoryError,
    )
    expect(() => CachedTrajectorySource.fromPayload({ samples: [] })).toThrow(
      InvalidTrajectoryError,
    )
  })
})
