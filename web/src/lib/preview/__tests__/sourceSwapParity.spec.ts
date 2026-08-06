// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 8 CI gate -- WasmBallisticSource <-> CachedTrajectorySource parity.

import { describe, expect, it } from 'vitest'

import { CachedTrajectorySource } from '@/lib/preview/cachedTrajectorySource'
import { WasmBallisticSource } from '@/lib/preview/wasmBallisticSource'
import type { TelemetryDataset } from '@/lib/mock-telemetry'
import type {
  JihadCoreModule,
  SimConfig,
  Simulator,
  SnapshotJs,
  WasmLauncherReleaseMetrics,
} from '@/lib/wasm/types'
import type { TickState } from '@/lib/preview/trajectoryTypes'

class FakeBallisticSimulator {
  private t = 0
  private dt = 0.25
  private attachedLauncher: { id: string; cfgJson: string } | null = null
  private initialized = false

  constructor(config: Partial<SimConfig>) {
    this.dt = config.dt ?? 0.25
  }

  initialize(): void {
    this.t = 0
    this.initialized = true
  }

  step(): boolean {
    if (!this.initialized) throw new Error('FakeBallisticSimulator not initialized')
    this.t += this.dt
    return true
  }

  snapshot(): SnapshotJs {
    const t = this.t
    const altitude = 120 + 80 * t - 4 * t * t
    const east = 6 * t
    return {
      t,
      posNed: [40 * t, east, -altitude],
      velNed: [40, 6, -80 + 8 * t],
      quat: [1, 0.01 * t, 0.02 * t, 0.03 * t],
      omegaBody: [0.1 + t, 0.2 + 0.5 * t, 0.3 + 0.25 * t],
      mass: 90 - 0.8 * t,
      thrust: Math.max(0, 1500 - 60 * t),
      altitude,
      specificForceBodyMS2: [0.5 + t, 1.25, 9.80665],
      dynamicPressurePa: 240 + 20 * t,
      machNumber: 0.2 + 0.01 * t,
      flightPhase: t < 1 ? 2 : 7,
      finDeflections: [0.01 * t, -0.01 * t, 0.02 * t, -0.02 * t],
      anySaturated: t > 1.5,
      motorAnomaly: false,
    } as SnapshotJs
  }

  time(): number {
    return this.t
  }

  flightPhase(): number {
    return this.t < 1 ? 2 : 7
  }

  attachLauncher(id: string, cfgJson: string): void {
    this.attachedLauncher = { id, cfgJson }
  }

  hasLauncher(): boolean {
    return this.attachedLauncher !== null
  }

  launcherReleased(): boolean {
    return this.t >= 0.5
  }

  launcherReleaseMetrics(): WasmLauncherReleaseMetrics {
    return {
      exitVelocityMps: 42.5,
      tipOffOmegaRadS: 0.018,
      initialDispersionCepM: 3.2,
      releaseTimeS: 0.5,
    }
  }

  delete(): void {
    this.initialized = false
  }
}

function fakeCore(): JihadCoreModule {
  return {
    createDefaultSimulator: (config: Partial<SimConfig>) =>
      new FakeBallisticSimulator(config) as unknown as Simulator,
    createSimulatorFromSpec: (_spec: unknown, config: Partial<SimConfig>) =>
      new FakeBallisticSimulator(config) as unknown as Simulator,
    createSimulatorFromSpecAndAero: (
      _spec: unknown,
      _aero: unknown,
      config: Partial<SimConfig>,
    ) => new FakeBallisticSimulator(config) as unknown as Simulator,
  } as unknown as JihadCoreModule
}

describe('J-PMV source swap parity', () => {
  it('returns equivalent ticks after a WASM trajectory is cached and reloaded', async () => {
    const wasm = await WasmBallisticSource.create({
      label: 'live-fixture',
      loader: async () => fakeCore(),
      launcherType: 'tube',
      launcherConfig: { tube_length_m: 3.5 },
      simConfig: {
        dt: 0.25,
        duration: 2,
        historyMinDt: 0.25,
        logHistory: false,
        stopOnGroundImpact: false,
      },
    })
    const cached = CachedTrajectorySource.fromDataset(
      {
        samples: [...wasm.samples],
        gncTrace: null,
        meta: wasm.metadata,
      } as TelemetryDataset,
      {
        label: 'cached-fixture',
        launcherReleaseMetrics: wasm.metadata.launcher_release_metrics ?? null,
      },
    )

    expect(cached.timeRange).toEqual(wasm.timeRange)
    expect(cached.sampleCount).toBe(wasm.sampleCount)
    expect(cached.metadata.launcher_release_metrics).toEqual(
      wasm.metadata.launcher_release_metrics,
    )

    for (const t_s of [0, 0.125, 0.5, 1.125, 2]) {
      assertTicksNear(cached.tickAt(t_s), wasm.tickAt(t_s))
    }
  })
})

function assertTicksNear(actual: TickState | null, expected: TickState | null): void {
  expect(actual).not.toBeNull()
  expect(expected).not.toBeNull()
  if (!actual || !expected) return

  expect(actual.phase).toBe(expected.phase)
  expect(actual.sampleIndex0).toBe(expected.sampleIndex0)
  expect(actual.sampleIndex1).toBe(expected.sampleIndex1)
  expect(actual.interpolationFraction).toBeCloseTo(expected.interpolationFraction, 12)

  for (const field of [
    't',
    'alt',
    'speed',
    'vz',
    'g',
    'pitch',
    'roll',
    'yaw',
    'q',
    'thrust',
    'mass',
    'lat',
    'lon',
    'north_m',
    'east_m',
    'mach',
  ] as const) {
    assertNumberNear(actual[field], expected[field], field)
  }

  assertVectorNear(actual.pos_ned, expected.pos_ned, 'pos_ned')
  assertVectorNear(actual.vel_ned, expected.vel_ned, 'vel_ned')
  assertVectorNear(actual.omega_body, expected.omega_body, 'omega_body')
  assertVectorNear(actual.quat, expected.quat, 'quat')
  expect(actual.finDeflections.length).toBe(expected.finDeflections.length)
  actual.finDeflections.forEach((v, i) =>
    expect(v, `finDeflections[${i}]`).toBeCloseTo(expected.finDeflections[i], 12),
  )
  expect(actual.anySaturated).toBe(expected.anySaturated)
}

function assertNumberNear(
  actual: number | undefined,
  expected: number | undefined,
  label: string,
): void {
  if (expected == null) {
    expect(actual, label).toBeUndefined()
    return
  }
  expect(actual, label).toBeCloseTo(expected, 12)
}

function assertVectorNear(
  actual: readonly number[] | undefined,
  expected: readonly number[] | undefined,
  label: string,
): void {
  if (!expected) {
    expect(actual, label).toBeUndefined()
    return
  }
  expect(actual?.length, label).toBe(expected.length)
  expected.forEach((v, i) => expect(actual?.[i], `${label}[${i}]`).toBeCloseTo(v, 12))
}
