// SPDX-License-Identifier: Apache-2.0
// useSimLoop.spec.ts — vitest coverage for the R4.2 sim loop composable.
//
// Locks the contracts:
//   * `SimHistory` ring buffer wraps correctly + `at()/latest()/toArray()`.
//   * Loop lifecycle: load → play → pause → restart, with status + handle
//     management.
//   * Speed scaling (0.25× / 1× / 4×) is integer-counted (deterministic) —
//     the same number of frames in 1× vs 4× must produce exactly 4× as
//     many simulator steps.
//   * 0.25× emits one step per 4 frames (sub-1× path).
//   * `freezeSnapshot` returns a *plain* JS array (no WASM proxy retained).
//   * R4.0 proxies: setFinCommand / clearFinCommand / setControlMode hit
//     the underlying simulator.
//
// The WASM module is mocked — vitest runs in jsdom without Emscripten.
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { ref } from 'vue'

import { SimHistory } from '../simHistory'
import { useSimLoop, type FrameScheduler, type SimSpeed } from '../useSimLoop'
import {
  ControlMode,
  defaultDesignSpec,
  emptyWasmAeroOverrides,
  type DesignSpec,
  type SimConfig,
  type Simulator,
  type SnapshotJs,
  type WasmAeroOverrides,
  type WasmLauncherReleaseMetrics,
} from '../types'

// ---------------------------------------------------------------------------
// Test fixtures — fake Simulator + JihadCoreModule
// ---------------------------------------------------------------------------

function makeSnapshot(t: number, alt: number, fins: number[] = [0, 0, 0, 0]): SnapshotJs {
  return {
    t,
    posNed: [0, 0, -alt],
    velNed: [0, 0, -50],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 130 - 0.1 * t,
    thrust: 1500,
    altitude: alt,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 0,
    machNumber: 0,
    flightPhase: 2,
    finDeflections: fins,
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
  }
}

class FakeSimulator implements Simulator {
  steps = 0
  initialized = false
  finOverride: number[] | null = null
  controlModeValue: ControlMode = ControlMode.Auto
  alive = true

  constructor(public terminationStep: number = Infinity) {}

  initialize(_pos: number[], _vel: number[], _quat: number[], _omega: number[], _mass: number) {
    this.initialized = true
    this.steps = 0
  }
  step(_finCmd: number[]): boolean {
    if (!this.alive) return false
    this.steps += 1
    if (this.steps >= this.terminationStep) {
      this.alive = false
      return false
    }
    return true
  }
  snapshot(): SnapshotJs {
    return makeSnapshot(this.steps * 0.01, 100 + this.steps * 0.5)
  }
  time(): number { return this.steps * 0.01 }
  flightPhase(): number { return 2 }
  setFinCommand(finCmd: number[]) { this.finOverride = [...finCmd] }
  clearFinCommand() { this.finOverride = null }
  hasFinOverride(): boolean { return this.finOverride != null }
  lastFinOverride(): number[] { return this.finOverride ? [...this.finOverride] : [0, 0, 0, 0] }
  setControlMode(mode: ControlMode) { this.controlModeValue = mode }
  controlMode(): ControlMode { return this.controlModeValue }

  attachLauncher(_launcherId: string, _cfgJson: string): void {}
  hasLauncher(): boolean { return false }
  launcherReleased(): boolean { return false }
  launcherReleaseMetrics(): WasmLauncherReleaseMetrics {
    return {
      exitVelocityMps: 0,
      tipOffOmegaRadS: 0,
      initialDispersionCepM: 0,
      releaseTimeS: 0,
    }
  }
  setThrustMisalignment(_pitchRad: number, _yawRad: number): void {}

  delete = vi.fn()
}

let lastSim: FakeSimulator | null = null
// J-CINEMA.1.2 — which factory the loop chose + the spec it was handed.
// J-CINEMA.1.1-AERO-C — extended with 'spec_and_aero' when the AERO-C
// branch is taken + the aero override the loop forwarded.
let lastSpec: DesignSpec | null = null
let lastAero: WasmAeroOverrides | null = null
let lastFactory: 'default' | 'spec' | 'spec_and_aero' | null = null

function fakeCore(terminationStep: number = Infinity) {
  return {
    NoseShape: {} as never,
    ControlMode: {
      Auto: ControlMode.Auto,
      Manual: ControlMode.Manual,
      Hybrid: ControlMode.Hybrid,
    } as never,
    createDefaultSimulator(_cfg: SimConfig): Simulator {
      const sim = new FakeSimulator(terminationStep)
      lastSim = sim
      lastSpec = null      // factory did not receive a spec
      lastAero = null      // factory did not receive aero
      lastFactory = 'default'
      return sim
    },
    createSimulatorFromSpec(spec: DesignSpec, _cfg: SimConfig): Simulator {
      const sim = new FakeSimulator(terminationStep)
      lastSim = sim
      lastSpec = spec
      lastAero = null      // factory did not receive aero
      lastFactory = 'spec'
      return sim
    },
    createSimulatorFromSpecAndAero(
      spec: DesignSpec,
      aero: WasmAeroOverrides,
      _cfg: SimConfig,
    ): Simulator {
      const sim = new FakeSimulator(terminationStep)
      lastSim = sim
      lastSpec = spec
      lastAero = aero
      lastFactory = 'spec_and_aero'
      return sim
    },
  } as unknown as Awaited<ReturnType<typeof import('../jihad-core').getJihadCore>>
}

// J-CINEMA.1.2 — older WASM without the spec binding, to pin the graceful
// fallback to createDefaultSimulator (Rule #20 backward compat).
function fakeCoreNoSpec(terminationStep: number = Infinity) {
  const core = fakeCore(terminationStep) as unknown as Record<string, unknown>
  delete core.createSimulatorFromSpec
  delete core.createSimulatorFromSpecAndAero
  return core as unknown as Awaited<
    ReturnType<typeof import('../jihad-core').getJihadCore>
  >
}

// J-CINEMA.1.1-AERO-C — older WASM that has the spec binding but NOT the
// aero one (the AERO-C C++ landed mid-feature). The loop must gracefully
// fall back to the scalar-only spec_in_constructor path (Rule #20).
function fakeCoreSpecOnly(terminationStep: number = Infinity) {
  const core = fakeCore(terminationStep) as unknown as Record<string, unknown>
  delete core.createSimulatorFromSpecAndAero
  return core as unknown as Awaited<
    ReturnType<typeof import('../jihad-core').getJihadCore>
  >
}

// J-CINEMA.1.1-AERO-C — a populated WasmAeroOverrides fixture mirroring
// what the Cinema's `wasmAeroConfigToOverrides()` emits from a server
// `WasmAeroConfig` response. Distinct from `emptyWasmAeroOverrides()` so
// the AERO-C branch tests can assert the values flowed through.
function makeAeroFixture(): WasmAeroOverrides {
  return {
    machAxis: [0.5, 1.0, 1.5],
    alphaAxisDeg: [0.0, 5.0, 10.0],
    caGrid: [0.3, 0.32, 0.40, 0.45, 0.46, 0.50, 0.40, 0.42, 0.48],
    cnGrid: [0.0, 0.50, 1.00, 0.0, 0.45, 0.90, 0.0, 0.40, 0.80],
    cmGrid: [0.0, -0.30, -0.60, 0.0, -0.27, -0.54, 0.0, -0.24, -0.48],
    sRefM2: 0.0127,
    lRefM: 0.127,
    dBodyM: 0.127,
    ixxFullKgM2: 0.03,
    iyyFullKgM2: 5.5,
    izzFullKgM2: 5.5,
    ixxEmptyKgM2: 0.02,
    iyyEmptyKgM2: 4.0,
    izzEmptyKgM2: 4.0,
    xcgFullM: 1.8,
    xcgEmptyM: 1.5,
  }
}

// Mock the WASM loader so vitest doesn't try to fetch jihad_core.js.
vi.mock('../jihad-core', () => {
  let coreImpl: Awaited<ReturnType<typeof import('../jihad-core').getJihadCore>> | null = null
  return {
    __setFakeCore(core: typeof coreImpl) { coreImpl = core },
    getJihadCore: vi.fn(async () => {
      if (coreImpl == null) throw new Error('test forgot to call __setFakeCore')
      return coreImpl
    }),
    isJihadCoreReady: () => coreImpl != null,
  }
})

// Manual scheduler — tests advance frames synchronously by calling
// `runFrame()`. No browser timing needed.
class ManualScheduler implements FrameScheduler {
  private next = 1
  private callbacks = new Map<number, FrameRequestCallback>()
  request(cb: FrameRequestCallback): number {
    const handle = this.next++
    this.callbacks.set(handle, cb)
    return handle
  }
  cancel(handle: number): void { this.callbacks.delete(handle) }
  /** Run all pending callbacks in fifo order. Returns how many fired. */
  runFrame(): number {
    const pending = [...this.callbacks.entries()]
    this.callbacks.clear()
    for (const [, cb] of pending) cb(performance.now())
    return pending.length
  }
}

beforeEach(async () => {
  // Fresh core per test.
  const mod = await import('../jihad-core') as unknown as { __setFakeCore: (c: unknown) => void }
  mod.__setFakeCore(fakeCore())
  lastSim = null
  lastSpec = null
  lastAero = null
  lastFactory = null
})

// ---------------------------------------------------------------------------
// SimHistory
// ---------------------------------------------------------------------------

describe('SimHistory', () => {
  it('rejects bad capacity', () => {
    expect(() => new SimHistory(0)).toThrow()
    expect(() => new SimHistory(-3)).toThrow()
    expect(() => new SimHistory(1.5)).toThrow()
  })

  it('starts empty', () => {
    const h = new SimHistory(4)
    expect(h.length).toBe(0)
    expect(h.hasData).toBe(false)
    expect(h.latest()).toBeNull()
    expect(h.at(-1)).toBeNull()
    expect(h.toArray()).toEqual([])
  })

  it('fills then wraps in chronological order', () => {
    const h = new SimHistory(3)
    const a = makeSnapshot(0.0, 0)
    const b = makeSnapshot(0.1, 5)
    const c = makeSnapshot(0.2, 10)
    const d = makeSnapshot(0.3, 15)
    h.push(a)
    h.push(b)
    h.push(c)
    expect(h.length).toBe(3)
    expect(h.toArray().map((s) => s.t)).toEqual([0.0, 0.1, 0.2])
    expect(h.latest()?.t).toBe(0.2)
    h.push(d)
    expect(h.length).toBe(3)
    // Oldest (a) is dropped, b/c/d in order.
    expect(h.toArray().map((s) => s.t)).toEqual([0.1, 0.2, 0.3])
    expect(h.latest()?.t).toBe(0.3)
    expect(h.at(-1)?.t).toBe(0.3)
    expect(h.at(-2)?.t).toBe(0.2)
    expect(h.at(-3)?.t).toBe(0.1)
    expect(h.at(-4)).toBeNull()
    expect(h.at(0)).toBeNull()
  })

  it('clear() empties without changing capacity', () => {
    const h = new SimHistory(2)
    h.push(makeSnapshot(0, 0))
    h.push(makeSnapshot(0.1, 5))
    h.clear()
    expect(h.length).toBe(0)
    expect(h.capacity).toBe(2)
    expect(h.latest()).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

describe('useSimLoop — lifecycle', () => {
  it('starts in idle state and is not playing', () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    expect(loop.ready.value).toBe(false)
    expect(loop.status.value).toBe('idle')
    expect(loop.playing.value).toBe(false)
    expect(loop.snapshot.value).toBeNull()
    expect(loop.history.length).toBe(0)
  })

  it('load() builds the simulator and seeds history with t=0 snapshot', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    expect(loop.ready.value).toBe(true)
    expect(loop.snapshot.value).not.toBeNull()
    expect(loop.snapshot.value?.t).toBe(0)
    expect(loop.history.length).toBe(1)
    expect(lastSim?.initialized).toBe(true)
  })

  it('play() schedules frames; pause() cancels them', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.play()
    expect(loop.status.value).toBe('playing')
    expect(loop.playing.value).toBe(true)

    sched.runFrame()  // first tick
    sched.runFrame()  // second tick
    expect(loop.stepsTaken.value).toBe(2)
    expect(loop.history.length).toBe(3)  // initial + 2 frames

    loop.pause()
    expect(loop.status.value).toBe('paused')
    expect(loop.playing.value).toBe(false)
    // Cancelled frames don't advance the simulator.
    sched.runFrame()
    expect(loop.stepsTaken.value).toBe(2)
  })

  it('restart() rebuilds the simulator and clears history', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.play()
    sched.runFrame()
    sched.runFrame()
    sched.runFrame()
    const before = lastSim
    expect(loop.history.length).toBeGreaterThan(1)

    await loop.restart()
    expect(lastSim).not.toBe(before)
    expect(loop.stepsTaken.value).toBe(0)
    expect(loop.history.length).toBe(1)  // re-seeded with t=0 snapshot
    expect(loop.playing.value).toBe(false)
    expect(loop.status.value).toBe('idle')
  })

  it('terminates cleanly when the simulator returns false', async () => {
    const mod = await import('../jihad-core') as unknown as { __setFakeCore: (c: unknown) => void }
    mod.__setFakeCore(fakeCore(3))   // sim dies on its 3rd step

    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.play()
    sched.runFrame()
    sched.runFrame()
    sched.runFrame()
    sched.runFrame()  // would be the 4th step but sim is dead

    expect(loop.status.value).toBe('terminated')
    expect(loop.playing.value).toBe(false)
    // After termination, additional play() calls are no-ops.
    await loop.play()
    expect(loop.status.value).toBe('terminated')
  })
})

// ---------------------------------------------------------------------------
// Speed scaling
// ---------------------------------------------------------------------------

describe('useSimLoop — speed scaling', () => {
  it.each([
    [1 as SimSpeed, 10, 10],   // 10 frames @ 1×  → 10 steps
    [2 as SimSpeed, 10, 20],   // 10 frames @ 2×  → 20 steps
    [4 as SimSpeed, 10, 40],   // 10 frames @ 4×  → 40 steps
  ])('speed=%s for %d frames yields %d steps', async (s, frames, expected) => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched, initialSpeed: s })
    await loop.play()
    for (let i = 0; i < frames; ++i) sched.runFrame()
    expect(loop.stepsTaken.value).toBe(expected)
  })

  it('speed=0.25 emits one step every 4 frames (no float drift)', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched, initialSpeed: 0.25 })
    await loop.play()
    // First 3 frames accumulate 0.25 × 3 = 0.75 → no step yet.
    sched.runFrame()
    sched.runFrame()
    sched.runFrame()
    expect(loop.stepsTaken.value).toBe(0)
    // 4th frame: accumulator hits 1.0 → exactly one step.
    sched.runFrame()
    expect(loop.stepsTaken.value).toBe(1)
    // Repeat the pattern for 16 frames total → 4 steps.
    for (let i = 0; i < 12; ++i) sched.runFrame()
    expect(loop.stepsTaken.value).toBe(4)
  })

  it('runtime speed change applies on the next frame (no restart needed)', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched, initialSpeed: 1 })
    await loop.play()
    sched.runFrame()   // 1 step at 1×
    expect(loop.stepsTaken.value).toBe(1)
    loop.speed.value = 4
    sched.runFrame()   // 4 steps at 4×
    expect(loop.stepsTaken.value).toBe(5)
  })
})

// ---------------------------------------------------------------------------
// Snapshot freezing — must not retain the WASM-side proxy
// ---------------------------------------------------------------------------

describe('useSimLoop — snapshot freezing', () => {
  it('snapshot arrays are plain JS arrays, not the original sim returns', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.play()
    sched.runFrame()
    const snap = loop.snapshot.value!
    // posNed must be a fresh Array, not a proxy onto the sim return value.
    const original = lastSim!.snapshot()
    expect(snap.posNed).not.toBe(original.posNed)
    expect(Array.isArray(snap.posNed)).toBe(true)
    expect(Array.isArray(snap.quat)).toBe(true)
    expect(Array.isArray(snap.finDeflections)).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// R4.0 surface proxies
// ---------------------------------------------------------------------------

describe('useSimLoop — R4.0 command channel', () => {
  it('setFinCommand reaches the simulator', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    loop.setFinCommand([0.05, -0.05, 0.05, -0.05])
    expect(lastSim?.hasFinOverride()).toBe(true)
    expect(lastSim?.lastFinOverride()).toEqual([0.05, -0.05, 0.05, -0.05])
  })

  it('clearFinCommand drops the override', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    loop.setFinCommand([0.1, 0, 0, 0])
    loop.clearFinCommand()
    expect(lastSim?.hasFinOverride()).toBe(false)
  })

  it('setControlMode forwards the enum', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    loop.setControlMode(ControlMode.Manual)
    expect(lastSim?.controlMode()).toBe(ControlMode.Manual)
    loop.setControlMode(ControlMode.Hybrid)
    expect(lastSim?.controlMode()).toBe(ControlMode.Hybrid)
  })

  it('throws if setFinCommand is called before load', () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    expect(() => loop.setFinCommand([0, 0, 0, 0])).toThrow(/not loaded/)
  })
})

// ---------------------------------------------------------------------------
// J-CINEMA.1.2 — DesignSpec → Simulator wiring (Rule #85 spec_in_constructor)
// ---------------------------------------------------------------------------

describe('useSimLoop — J-CINEMA.1.2 spec wiring', () => {
  it('builds via createSimulatorFromSpec when a spec is provided', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 12.5, thrust_max_N: 500 }
    const loop = useSimLoop({ scheduler: sched, spec })
    await loop.load()
    expect(lastFactory).toBe('spec')
    expect(lastSpec?.mass_dry_kg).toBe(12.5)
    expect(lastSpec?.thrust_max_N).toBe(500)
  })

  it('falls back to createDefaultSimulator when no spec is given', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    expect(lastFactory).toBe('default')
    expect(lastSpec).toBeNull()
  })

  it('treats a null spec as the default factory', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched, spec: null })
    await loop.load()
    expect(lastFactory).toBe('default')
  })

  it('reads a reactive ref spec on each rebuild', async () => {
    const sched = new ManualScheduler()
    const specRef = ref<DesignSpec | null>({ ...defaultDesignSpec(), mass_dry_kg: 10 })
    const loop = useSimLoop({ scheduler: sched, spec: specRef })
    await loop.load()
    expect(lastSpec?.mass_dry_kg).toBe(10)
    specRef.value = { ...defaultDesignSpec(), mass_dry_kg: 42 }
    await loop.restart()
    expect(lastSpec?.mass_dry_kg).toBe(42)
  })

  it('restart(initial, spec) swaps the vehicle the sim is built from', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    expect(lastFactory).toBe('default')
    await loop.restart({}, { ...defaultDesignSpec(), mass_dry_kg: 7 })
    expect(lastFactory).toBe('spec')
    expect(lastSpec?.mass_dry_kg).toBe(7)
  })

  it('restart(_, null) forces the default factory even when opts.spec is set', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 12.5 }
    const loop = useSimLoop({ scheduler: sched, spec })
    await loop.load()
    expect(lastFactory).toBe('spec')
    await loop.restart({}, null)
    expect(lastFactory).toBe('default')
  })

  it('falls back to the default factory on older WASM without the binding', async () => {
    const mod = (await import('../jihad-core')) as unknown as {
      __setFakeCore: (c: unknown) => void
    }
    mod.__setFakeCore(fakeCoreNoSpec())
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 12.5 }
    const loop = useSimLoop({ scheduler: sched, spec })
    await loop.load()
    expect(lastFactory).toBe('default')  // graceful fallback (Rule #20)
  })
})

// ---------------------------------------------------------------------------
// J-CINEMA.1.1-AERO-C — DesignSpec + WasmAeroOverrides → Simulator wiring
// (Rule #85 spec_in_constructor + aero_in_constructor for SAVED vehicles)
// ---------------------------------------------------------------------------

describe('useSimLoop — J-CINEMA.1.1-AERO-C aero wiring', () => {
  it('builds via createSimulatorFromSpecAndAero when both spec + aero given', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 55, thrust_max_N: 11000 }
    const aero = makeAeroFixture()
    const loop = useSimLoop({ scheduler: sched, spec, aeroOverrides: aero })
    await loop.load()
    expect(lastFactory).toBe('spec_and_aero')
    expect(lastSpec?.mass_dry_kg).toBe(55)
    expect(lastSpec?.thrust_max_N).toBe(11000)
    // Aero override flowed through verbatim — bit-exact reflects the
    // Cinema → useSimLoop → WASM wire (no implicit transformation).
    expect(lastAero?.sRefM2).toBe(0.0127)
    expect(lastAero?.iyyFullKgM2).toBe(5.5)
    expect(lastAero?.xcgFullM).toBe(1.8)
    expect(lastAero?.machAxis).toEqual([0.5, 1.0, 1.5])
    expect(lastAero?.caGrid?.length).toBe(9)  // 3 Mach × 3 alpha
  })

  it('falls back to createSimulatorFromSpec when aero is null', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 55 }
    const loop = useSimLoop({ scheduler: sched, spec, aeroOverrides: null })
    await loop.load()
    expect(lastFactory).toBe('spec')
    expect(lastSpec?.mass_dry_kg).toBe(55)
    expect(lastAero).toBeNull()
  })

  it('falls back to createDefaultSimulator when neither spec nor aero given', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    expect(lastFactory).toBe('default')
    expect(lastSpec).toBeNull()
    expect(lastAero).toBeNull()
  })

  it('reactive aero ref triggers AERO-C rebuild on restart', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 55 }
    const aeroRef = ref<WasmAeroOverrides | null>(null)
    const loop = useSimLoop({ scheduler: sched, spec, aeroOverrides: aeroRef })
    await loop.load()
    expect(lastFactory).toBe('spec')  // no aero yet → scalar-only path

    // Operator selects a saved vehicle → catalog aero arrives.
    aeroRef.value = makeAeroFixture()
    await loop.restart()
    expect(lastFactory).toBe('spec_and_aero')
    expect(lastAero?.iyyFullKgM2).toBe(5.5)

    // Operator unselects (back to unsaved draft) → aero cleared.
    aeroRef.value = null
    await loop.restart()
    expect(lastFactory).toBe('spec')
    expect(lastAero).toBeNull()
  })

  it('restart(initial, spec, aero) atomically swaps both inputs', async () => {
    const sched = new ManualScheduler()
    const loop = useSimLoop({ scheduler: sched })
    await loop.load()
    expect(lastFactory).toBe('default')

    const spec = { ...defaultDesignSpec(), mass_dry_kg: 7 }
    const aero = makeAeroFixture()
    await loop.restart({}, spec, aero)
    expect(lastFactory).toBe('spec_and_aero')
    expect(lastSpec?.mass_dry_kg).toBe(7)
    expect(lastAero?.sRefM2).toBe(0.0127)
  })

  it('restart(_, _, null) forces the scalar-only path even when opts.aeroOverrides was set', async () => {
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 55 }
    const aero = makeAeroFixture()
    const loop = useSimLoop({ scheduler: sched, spec, aeroOverrides: aero })
    await loop.load()
    expect(lastFactory).toBe('spec_and_aero')

    await loop.restart({}, undefined, null)
    expect(lastFactory).toBe('spec')
    expect(lastAero).toBeNull()
  })

  it('falls back to spec-only on older WASM without the AERO-C binding (Rule #20)', async () => {
    const mod = (await import('../jihad-core')) as unknown as {
      __setFakeCore: (c: unknown) => void
    }
    mod.__setFakeCore(fakeCoreSpecOnly())
    const sched = new ManualScheduler()
    const spec = { ...defaultDesignSpec(), mass_dry_kg: 55 }
    const aero = makeAeroFixture()
    const loop = useSimLoop({ scheduler: sched, spec, aeroOverrides: aero })
    await loop.load()
    // Graceful: the spec still flows through createSimulatorFromSpec,
    // the aero just doesn't (no AERO-C binding available).
    expect(lastFactory).toBe('spec')
    expect(lastSpec?.mass_dry_kg).toBe(55)
    expect(lastAero).toBeNull()
  })

  it('emptyWasmAeroOverrides() returns an all-zeros backward-compat fixture', () => {
    const empty = emptyWasmAeroOverrides()
    expect(empty.machAxis).toEqual([])
    expect(empty.alphaAxisDeg).toEqual([])
    expect(empty.caGrid).toEqual([])
    expect(empty.sRefM2).toBe(0)
    expect(empty.iyyFullKgM2).toBe(0)
    expect(empty.xcgFullM).toBe(0)
  })
})

// ---------------------------------------------------------------------------
// J-CINEMA.1.1-AERO-C — API client `wasmAeroConfigToOverrides` parity
// ---------------------------------------------------------------------------

describe('rockets.wasmAeroConfigToOverrides', () => {
  it('converts snake_case server WasmAeroConfig → camelCase WasmAeroOverrides', async () => {
    // Lazy import: the tested helper lives outside the WASM module.
    const { wasmAeroConfigToOverrides } = await import('@/api/rockets')
    const cfg = {
      rocket_id: 'aim9_lite',
      display_name: 'AIM-9X Sidewinder (lite)',
      aero: {
        mach_axis: [0.5, 1.0, 1.5],
        alpha_axis_deg: [0.0, 5.0, 10.0],
        ca_grid: [0.3, 0.32, 0.4, 0.45, 0.46, 0.5, 0.4, 0.42, 0.48],
        cn_grid: [0, 0.5, 1, 0, 0.45, 0.9, 0, 0.4, 0.8],
        cm_grid: [0, -0.3, -0.6, 0, -0.27, -0.54, 0, -0.24, -0.48],
        source: 'catalog_csv' as const,
      },
      s_ref_m2: 0.0127,
      l_ref_m: 0.127,
      d_body_m: 0.127,
      mass_dry_kg: 55,
      mass_propellant_kg: 30,
      burn_time_s: 6,
      inertia: {
        ixx_full_kg_m2: 0.03,
        iyy_full_kg_m2: 5.5,
        izz_full_kg_m2: 5.5,
        ixx_empty_kg_m2: 0.02,
        iyy_empty_kg_m2: 4.0,
        izz_empty_kg_m2: 4.0,
        xcg_full_m: 1.8,
        xcg_empty_m: 1.5,
      },
    }
    const out = wasmAeroConfigToOverrides(cfg)
    // Field-name conversion: snake_case → camelCase, identical values.
    expect(out.machAxis).toEqual(cfg.aero.mach_axis)
    expect(out.alphaAxisDeg).toEqual(cfg.aero.alpha_axis_deg)
    expect(out.caGrid).toEqual(cfg.aero.ca_grid)
    expect(out.cnGrid).toEqual(cfg.aero.cn_grid)
    expect(out.cmGrid).toEqual(cfg.aero.cm_grid)
    expect(out.sRefM2).toBe(0.0127)
    expect(out.lRefM).toBe(0.127)
    expect(out.dBodyM).toBe(0.127)
    expect(out.ixxFullKgM2).toBe(0.03)
    expect(out.iyyFullKgM2).toBe(5.5)
    expect(out.izzFullKgM2).toBe(5.5)
    expect(out.ixxEmptyKgM2).toBe(0.02)
    expect(out.iyyEmptyKgM2).toBe(4.0)
    expect(out.izzEmptyKgM2).toBe(4.0)
    expect(out.xcgFullM).toBe(1.8)
    expect(out.xcgEmptyM).toBe(1.5)
  })
})
