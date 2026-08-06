// SPDX-License-Identifier: Apache-2.0
// web/tests/unit/wasmBallisticSource.spec.ts
//
// J-PMV Phase 3 -- WASM ballistic trajectory source tests.

import { describe, expect, it } from 'vitest'

import {
  WasmBallisticSource,
  type WasmBallisticDebounceScheduler,
} from '@/lib/preview/wasmBallisticSource'
import {
  ControlMode,
  defaultDesignSpec,
  type DesignSpec,
  type JihadCoreModule,
  type SimConfig,
  type Simulator,
  type SnapshotJs,
  type WasmLauncherReleaseMetrics,
} from '@/lib/wasm/types'

function snapshot(t: number, overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return {
    t,
    posNed: [t * 10, t * 2, -100 * t],
    velNed: [10, 2, -100],
    quat: [1, 0, 0, 0],
    omegaBody: [0.1 * t, 0.2 * t, 0.3 * t],
    mass: 130 - t,
    thrust: t < 1 ? 1500 : 0,
    altitude: 100 * t,
    specificForceBodyMS2: [0, 0, 9.80665],
    dynamicPressurePa: 50 * t,
    machNumber: 0.2 * t,
    flightPhase: t < 0.5 ? 2 : t < 1.5 ? 4 : 6,
    finDeflections: [t, t + 1, t + 2, t + 3],
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
    ...overrides,
  }
}

class FakeSimulator implements Simulator {
  calls: string[] = []
  steps = 0
  attached: { id: string; cfg: string } | null = null
  deleted = false

  constructor(private readonly dt: number, private readonly maxSteps = 2000) {}

  initialize(
    _pos: number[],
    _vel: number[],
    _quat: number[],
    _omega: number[],
    _mass: number,
  ): void {
    this.calls.push('initialize')
  }

  step(_finCmd: number[]): boolean {
    this.calls.push('step')
    this.steps += 1
    return this.steps < this.maxSteps
  }

  snapshot(): SnapshotJs {
    return snapshot(Number((this.steps * this.dt).toFixed(12)))
  }

  time(): number { return this.steps * this.dt }
  flightPhase(): number { return 4 }
  setFinCommand(_finCmd: number[]): void {}
  clearFinCommand(): void {}
  hasFinOverride(): boolean { return false }
  lastFinOverride(): number[] { return [0, 0, 0, 0] }
  setControlMode(_mode: ControlMode): void {}
  controlMode(): ControlMode { return ControlMode.Auto }
  attachLauncher(launcherId: string, cfgJson: string): void {
    this.calls.push('attachLauncher')
    this.attached = { id: launcherId, cfg: cfgJson }
  }
  hasLauncher(): boolean { return this.attached != null }
  launcherReleased(): boolean { return this.attached != null }
  launcherReleaseMetrics(): WasmLauncherReleaseMetrics {
    return {
      exitVelocityMps: 42,
      tipOffOmegaRadS: 0.7,
      initialDispersionCepM: 12,
      releaseTimeS: 0.4,
    }
  }
  setThrustMisalignment(_pitchRad: number, _yawRad: number): void {}
  delete(): void { this.deleted = true }
}

function fakeCore(): {
  core: JihadCoreModule
  sims: FakeSimulator[]
  factories: string[]
  specs: DesignSpec[]
} {
  const sims: FakeSimulator[] = []
  const factories: string[] = []
  const specs: DesignSpec[] = []
  const make = (cfg: SimConfig) => {
    const sim = new FakeSimulator(cfg.dt, Math.ceil(cfg.duration / cfg.dt) + 5)
    sims.push(sim)
    return sim
  }
  const core = {
    createDefaultSimulator(cfg: SimConfig): Simulator {
      factories.push('default')
      return make(cfg)
    },
    createSimulatorFromSpec(spec: DesignSpec, cfg: SimConfig): Simulator {
      factories.push('spec')
      specs.push(spec)
      return make(cfg)
    },
    createSimulatorFromSpecAndAero: undefined,
  } as unknown as JihadCoreModule
  return { core, sims, factories, specs }
}

class ManualDebounceScheduler implements WasmBallisticDebounceScheduler {
  callbacks: Array<() => void> = []
  clearCount = 0

  setTimeout(cb: () => void, _ms: number): unknown {
    this.callbacks.push(cb)
    return cb
  }

  clearTimeout(handle: unknown): void {
    this.clearCount += 1
    this.callbacks = this.callbacks.filter((cb) => cb !== handle)
  }

  flush(): void {
    const pending = [...this.callbacks]
    this.callbacks = []
    pending.forEach((cb) => cb())
  }
}

describe('WasmBallisticSource', () => {
  it('precomputes a 30 s ballistic buffer and returns valid ticks', async () => {
    const { core, sims, factories } = fakeCore()
    const source = await WasmBallisticSource.create({
      loader: async () => core,
      spec: null,
      simConfig: { dt: 0.5, duration: 30, historyMinDt: 0.5 },
    })

    expect(factories).toEqual(['default'])
    expect(source.kind).toBe('wasm-ballistic')
    expect(source.sampleCount).toBe(61)
    expect(source.timeRange).toEqual({ start_s: 0, end_s: 30 })
    expect(sims[0].deleted).toBe(true)

    const tick = source.tickAt(15)
    expect(tick).toMatchObject({
      t: 15,
      alt: 1500,
      speed: Math.hypot(10, 2, -100),
      phase: 'coast',
      pos_ned: [150, 30, -1500],
      vel_ned: [10, 2, -100],
      quat: [1, 0, 0, 0],
      omega_body: [1.5, 3, 4.5],
      finDeflections: [15, 16, 17, 18],
    })
  })

  it('attaches launcher before initialize and exposes release metrics in metadata', async () => {
    const { core, sims } = fakeCore()
    const source = await WasmBallisticSource.create({
      loader: async () => core,
      launcherType: 'tube',
      launcherConfig: { tube_length_m: 4.5 },
      simConfig: { dt: 1, duration: 3, historyMinDt: 1 },
    })

    expect(sims[0].calls.slice(0, 2)).toEqual(['attachLauncher', 'initialize'])
    expect(sims[0].attached).toEqual({
      id: 'tube',
      cfg: JSON.stringify({ tube_length_m: 4.5 }),
    })
    expect(source.metadata.launcher_release_metrics).toEqual({
      exit_velocity_mps: 42,
      tip_off_omega_rad_s: 0.7,
      initial_dispersion_cep_m: 12,
      release_time_s: 0.4,
    })
  })

  it('uses createSimulatorFromSpec when a design spec is provided', async () => {
    const { core, factories, specs } = fakeCore()
    const spec = { ...defaultDesignSpec(), thrust_max_N: 2500 }
    await WasmBallisticSource.create({
      loader: async () => core,
      spec,
      simConfig: { dt: 1, duration: 1, historyMinDt: 1 },
    })

    expect(factories).toEqual(['spec'])
    expect(specs[0]).toBe(spec)
  })

  it('debounces repeated reconfiguration and rebuilds once with latest launcher config', async () => {
    const { core, sims } = fakeCore()
    const scheduler = new ManualDebounceScheduler()
    const source = await WasmBallisticSource.create({
      loader: async () => core,
      scheduler,
      launcherType: 'rail',
      launcherConfig: { rail_length_m: 3 },
      simConfig: { dt: 1, duration: 2, historyMinDt: 1 },
    })

    const p1 = source.scheduleReconfigure({
      launcherConfig: { rail_length_m: 4 },
    })
    const p2 = source.scheduleReconfigure({
      launcherConfig: { rail_length_m: 5 },
    })
    expect(scheduler.clearCount).toBe(1)
    scheduler.flush()
    await Promise.all([p1, p2])

    expect(sims).toHaveLength(2)
    expect(sims[1].attached).toEqual({
      id: 'rail',
      cfg: JSON.stringify({
        rail_length_m: 5,
        rail_effective_length_m: 5 * (4.85 / 9.5),
      }),
    })
    expect(source.sampleCount).toBe(3)
  })

  it('fails loud when a non-free launcher is requested on stale WASM', async () => {
    const { core } = fakeCore()
    const staleCore = {
      ...core,
      createDefaultSimulator(cfg: SimConfig): Simulator {
        const sim = new FakeSimulator(cfg.dt)
        ;(sim as Partial<Simulator>).attachLauncher = undefined
        return sim
      },
    } as JihadCoreModule

    await expect(WasmBallisticSource.create({
      loader: async () => staleCore,
      spec: null,
      launcherType: 'tube',
      simConfig: { dt: 1, duration: 1, historyMinDt: 1 },
    })).rejects.toThrow(/attachLauncher/)
  })
})
