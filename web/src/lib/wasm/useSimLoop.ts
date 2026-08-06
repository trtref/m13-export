// SPDX-License-Identifier: Apache-2.0
// useSimLoop.ts — R4.2 Sim loop composable.
//
// Drives a `Simulator` (from R4.1 WASM bindings) at the screen's natural
// frame rate via `requestAnimationFrame`, with deterministic speed control
// via `stepsPerFrame` (the underlying `dt` is *never* scaled — that would
// break parity with the native simulator).
//
// Public surface (Vue composable shape):
//
//   const { ready, playing, speed, snapshot, stepsTaken, history,
//           load, play, pause, restart } = useSimLoop({ ... })
//
// `play()` schedules the rAF loop; `pause()` cancels it without resetting
// the simulator. `restart(initial?)` creates a fresh `Simulator` from the
// WASM factory and re-initialises it from the same launch state.
//
// Speed control:
//   speed.value = 1   →  1 step/frame      (sim @ ~60 Hz at default dt=0.01)
//   speed.value = 4   →  4 steps/frame     (sim @ ~240 Hz wall-clock)
//   speed.value = 0.25 → 1 step every 4 frames (sim @ ~15 Hz wall-clock)
//
// The "0.25× = 1 step every N frames" path is integer-counted (no float
// drift) so a 1× run and a 0.25× run land on the *same* state at every
// integer multiple of 4 frames — the parity test in
// useSimLoop.spec.ts pins this contract.
//
// History: every emitted snapshot is pushed into a `SimHistory` ring
// buffer (default 12 000 entries ≈ 2 min @ 100 Hz). UI consumers (Cinema,
// Charts, Map) read `snapshot.value` for the live frame and `history`
// for trail rendering / scrubbing.
//
// @req SR-UX-060 live commands accepted on the WASM Simulator
// @req SR-UX-061 control mode switch persists across ticks
// @req SR-UX-062 sim loop @ 60 fps target with deterministic speed scaling
// @req SR-PER-005 deterministic ULP=0 between 1× and N× runs
import { getCurrentInstance, onBeforeUnmount, ref, shallowRef, unref, type Ref } from 'vue'

import { getJihadCore } from './jihad-core'
import { SimHistory } from './simHistory'
import type {
  ControlMode,
  DesignSpec,
  JihadCoreModule,
  Simulator,
  SimConfig,
  SnapshotJs,
  WasmAeroOverrides,
} from './types'

/** Frame-rate-independent speed multiplier. The sim's actual `dt` stays
 *  fixed; this just scales how many steps we run per browser frame. */
export type SimSpeed = 0.25 | 0.5 | 1 | 2 | 4

/** Initial state passed to `Simulator.initialize`. Defaults match the
 *  vertical-launch quaternion used by the host parity runner. */
export interface SimLaunchState {
  pos?: number[]    // length 3, NED metres (default [0, 0, 0])
  vel?: number[]    // length 3, NED m/s    (default [0, 0, -50])
  quat?: number[]   // length 4, body→NED   (default vertical: cos π/4, 0, sin π/4, 0)
  omega?: number[]  // length 3, body rad/s (default zero)
  mass?: number     // kg, or -1 for propulsion default
}

export interface UseSimLoopOptions {
  /** Sim config passed to the factory. Defaults: dt=0.01, duration=9999,
   *  historyMinDt=0.01, stopOnGroundImpact=false. */
  config?: Partial<SimConfig>
  /** Initial launch state. Defaults: vertical, 50 m/s upward. */
  initial?: SimLaunchState
  /** Initial speed multiplier. Default 1×. */
  initialSpeed?: SimSpeed
  /** J-CINEMA.1.2 (Rule #85 spec_in_constructor) — the user's vehicle
   *  DesignSpec. When present + non-null (and the WASM exposes
   *  `createSimulatorFromSpec`) the loop builds the Simulator from the
   *  authored vehicle (option (د) pragmatic-swap) so Live-mode physics track
   *  the user's design; otherwise it falls back to the default factory
   *  rocket. Accepts a reactive ref so the host can swap vehicles at runtime
   *  via `restart`. */
  spec?: DesignSpec | Ref<DesignSpec | null> | null
  /** J-CINEMA.1.1-AERO-C (Option C closure) — catalog-truth aero +
   *  inertia + reference areas bundle. When present + non-null (and the
   *  WASM exposes `createSimulatorFromSpecAndAero`) the loop builds the
   *  Simulator with the catalog aero (Rule #51 cross-source KPI parity);
   *  otherwise it falls back to the spec-only path (Option د) and the
   *  banner shows the synthetic-aero advisory.
   *
   *  Accepts a reactive ref so the Cinema can swap aero configs at runtime
   *  when the operator selects a different signed vehicle. Set to `null`
   *  (or omit) for unsaved drafts. */
  aeroOverrides?: WasmAeroOverrides | Ref<WasmAeroOverrides | null> | null
  /** History capacity in snapshots. Default 12 000 (~2 min @ 100 Hz). */
  historyCapacity?: number
  /** Override the rAF scheduler. Used by tests to drive the loop
   *  synchronously without browser timing. */
  scheduler?: FrameScheduler
}

/** Pluggable rAF surface so tests can advance frames deterministically. */
export interface FrameScheduler {
  request(cb: FrameRequestCallback): number
  cancel(handle: number): void
}

const browserScheduler: FrameScheduler = {
  request: (cb) => requestAnimationFrame(cb),
  cancel: (h) => cancelAnimationFrame(h),
}

const HALF_PI_2 = Math.PI / 4
const DEFAULT_LAUNCH: Required<SimLaunchState> = {
  pos: [0, 0, 0],
  vel: [0, 0, -50],
  quat: [Math.cos(HALF_PI_2), 0, Math.sin(HALF_PI_2), 0],
  omega: [0, 0, 0],
  mass: -1,
}

const DEFAULT_CONFIG: SimConfig = {
  dt: 0.01,
  duration: 9999,
  historyMinDt: 0.01,
  logHistory: false,
  stopOnGroundImpact: false,
  groundAltitudeM: 0,
}

/** Loop status — exposed as a ref so the UI can render a Play/Pause icon. */
export type SimLoopStatus = 'idle' | 'playing' | 'paused' | 'terminated'

export interface UseSimLoopReturn {
  /** True once the WASM module + Simulator are constructed. */
  ready: Ref<boolean>
  /** Current lifecycle status. */
  status: Ref<SimLoopStatus>
  /** Convenience boolean for templates: ``v-if="playing"``. */
  playing: Ref<boolean>
  /** Speed multiplier (writable). */
  speed: Ref<SimSpeed>
  /** Latest snapshot from the simulator (null until first step). */
  snapshot: Ref<SnapshotJs | null>
  /** Total number of `step()` calls made since the last `restart`. */
  stepsTaken: Ref<number>
  /** Snapshot history (read-only ring buffer). */
  history: SimHistory

  /** Load the WASM module and build the simulator. Idempotent. */
  load(): Promise<void>
  /** Schedule the rAF loop. Lazily calls `load()`. */
  play(): Promise<void>
  /** Cancel the rAF loop without disposing the simulator. */
  pause(): void
  /** Dispose the current simulator and build a fresh one. Pass `spec` to
   *  swap the vehicle the Simulator is built from (J-CINEMA.1.2); omit it to
   *  keep the current source, or pass `null` to force the default factory.
   *
   *  Pass `aero` (J-CINEMA.1.1-AERO-C) to swap the catalog aero override
   *  for the new vehicle in the SAME atomic rebuild (Rule #70 atomicity
   *  applied at the construction boundary — never run with stale aero +
   *  fresh spec or vice versa). */
  restart(
    initial?: SimLaunchState,
    spec?: DesignSpec | null,
    aero?: WasmAeroOverrides | null,
  ): Promise<void>

  /** R4.0 surface — proxied through to the simulator so callers can
   *  latch a fin override / switch mode without reaching into internals. */
  setFinCommand(finCmd: number[]): void
  clearFinCommand(): void
  setControlMode(mode: ControlMode): void

}

/** Create a sim loop bound to the WASM `Simulator`. */
export function useSimLoop(opts: UseSimLoopOptions = {}): UseSimLoopReturn {
  const config: SimConfig = { ...DEFAULT_CONFIG, ...(opts.config ?? {}) }
  const launchState = mergeLaunchState(opts.initial)
  const sched = opts.scheduler ?? browserScheduler

  const ready = ref(false)
  const status = ref<SimLoopStatus>('idle')
  const playing = ref(false)
  const speed = ref<SimSpeed>(opts.initialSpeed ?? 1)
  const snapshot = shallowRef<SnapshotJs | null>(null)
  const stepsTaken = ref(0)
  const history = new SimHistory(opts.historyCapacity ?? 12_000)

  let core: JihadCoreModule | null = null
  let sim: Simulator | null = null
  let rafHandle: number | null = null
  // J-CINEMA.1.2 — sticky spec override set by `restart(_, spec)`. `undefined`
  // means "resolve from opts.spec" (the reactive source); `null` forces the
  // default factory rocket.
  let specOverride: DesignSpec | null | undefined = undefined
  // J-CINEMA.1.1-AERO-C — sticky aero override set by `restart(_, _, aero)`.
  // Same convention: `undefined` = resolve from opts.aeroOverrides; `null` =
  // force no aero override (Cinema falls back to scalar-only Option د path).
  let aeroOverride: WasmAeroOverrides | null | undefined = undefined

  // Fractional-step accumulator for sub-1× speeds. With speed=0.25 we
  // accumulate 0.25 per frame and emit one step every 4 frames — exact
  // integer arithmetic, no float drift across long runs.
  let pendingSteps = 0

  // Zero-cmd is the default each frame; the operator override is held by
  // the simulator itself (R4.0 Manual / Hybrid mode).
  const zeroCmd = [0, 0, 0, 0]

  async function load(): Promise<void> {
    if (sim != null) return
    core = await getJihadCore()
    rebuildSim()
    ready.value = true
  }

  // J-CINEMA.1.2 — resolve the spec to build from: an explicit restart
  // override wins, otherwise the (possibly reactive) opts.spec, otherwise null
  // (the default factory rocket).
  function resolveSpec(): DesignSpec | null {
    if (specOverride !== undefined) return specOverride
    if (opts.spec == null) return null
    return unref(opts.spec) ?? null
  }

  // J-CINEMA.1.1-AERO-C — same resolution policy for the aero override.
  function resolveAero(): WasmAeroOverrides | null {
    if (aeroOverride !== undefined) return aeroOverride
    if (opts.aeroOverrides == null) return null
    return unref(opts.aeroOverrides) ?? null
  }

  function rebuildSim(): void {
    if (core == null) {
      throw new Error('useSimLoop: WASM core not loaded — call load() first')
    }
    if (sim != null) {
      sim.delete?.()
      sim = null
    }
    // J-CINEMA.1.2 (Rule #85) — build from the user's vehicle when a spec is
    // available and the WASM exposes the binding; else the default factory
    // (backward compatible with older WASM + spec-less callers, Rule #20).
    //
    // J-CINEMA.1.1-AERO-C (Option C closure) — when BOTH a spec and a
    // catalog aero override are available AND the WASM exposes the AERO-C
    // binding, build with createSimulatorFromSpecAndAero so Cinema Live ↔
    // /api/runs KPIs match. Falls through to scalar-only or default-factory
    // path when any of the three is absent (graceful degradation, Rule #20).
    const designSpec = resolveSpec()
    const aero = resolveAero()
    let fresh: Simulator
    if (
      designSpec != null
      && aero != null
      && typeof core.createSimulatorFromSpecAndAero === 'function'
    ) {
      fresh = core.createSimulatorFromSpecAndAero(designSpec, aero, config)
    } else if (
      designSpec != null
      && typeof core.createSimulatorFromSpec === 'function'
    ) {
      fresh = core.createSimulatorFromSpec(designSpec, config)
    } else {
      fresh = core.createDefaultSimulator(config)
    }
    fresh.initialize(
      launchState.pos,
      launchState.vel,
      launchState.quat,
      launchState.omega,
      launchState.mass,
    )
    sim = fresh
    snapshot.value = freezeSnapshot(fresh.snapshot())
    stepsTaken.value = 0
    pendingSteps = 0
    history.clear()
    history.push(snapshot.value!)
    status.value = 'idle'
  }

  function tick(): void {
    if (sim == null) return
    pendingSteps += speed.value
    let stepsThisFrame = Math.floor(pendingSteps)
    pendingSteps -= stepsThisFrame
    let stillAlive = true
    while (stillAlive && stepsThisFrame > 0) {
      stillAlive = sim.step(zeroCmd)
      stepsTaken.value += 1
      stepsThisFrame -= 1
    }
    snapshot.value = freezeSnapshot(sim.snapshot())
    history.push(snapshot.value)
    if (!stillAlive) {
      cancelLoop()
      status.value = 'terminated'
      playing.value = false
      return
    }
    rafHandle = sched.request(tick)
  }

  function cancelLoop(): void {
    if (rafHandle != null) {
      sched.cancel(rafHandle)
      rafHandle = null
    }
  }

  async function play(): Promise<void> {
    if (status.value === 'terminated') return
    if (sim == null) await load()
    if (rafHandle != null) return
    status.value = 'playing'
    playing.value = true
    rafHandle = sched.request(tick)
  }

  function pause(): void {
    cancelLoop()
    if (status.value !== 'terminated') status.value = 'paused'
    playing.value = false
  }

  async function restart(
    initial?: SimLaunchState,
    spec?: DesignSpec | null,
    aero?: WasmAeroOverrides | null,
  ): Promise<void> {
    cancelLoop()
    if (initial != null) Object.assign(launchState, mergeLaunchState(initial))
    // J-CINEMA.1.2 — a spec arg (including an explicit null) becomes the
    // sticky source for this and subsequent rebuilds; omit it to keep the
    // current source (opts.spec). Same convention for the J-CINEMA.1.1-AERO-C
    // aero override.
    if (spec !== undefined) specOverride = spec
    if (aero !== undefined) aeroOverride = aero
    if (core == null) await load()
    else rebuildSim()
    playing.value = false
  }

  function setFinCommand(finCmd: number[]): void {
    if (sim == null) {
      throw new Error('useSimLoop: simulator not loaded — call play()/load() first')
    }
    sim.setFinCommand(finCmd)
  }

  function clearFinCommand(): void {
    sim?.clearFinCommand()
  }

  function setControlMode(mode: ControlMode): void {
    if (sim == null) {
      throw new Error('useSimLoop: simulator not loaded — call play()/load() first')
    }
    sim.setControlMode(mode)
  }

  // Vue lifecycle — release WASM resources on unmount. Guarded by
  // ``getCurrentInstance`` so calling the composable from a non-component
  // context (e.g. unit tests) does not emit a Vue warning.
  if (getCurrentInstance() != null) {
    onBeforeUnmount(() => {
      cancelLoop()
      sim?.delete?.()
      sim = null
    })
  }

  return {
    ready,
    status,
    playing,
    speed,
    snapshot,
    stepsTaken,
    history,
    load,
    play,
    pause,
    restart,
    setFinCommand,
    clearFinCommand,
    setControlMode,
  }
}

// ---------------------------------------------------------------------------
// Internals
// ---------------------------------------------------------------------------

function mergeLaunchState(init?: SimLaunchState): Required<SimLaunchState> {
  return {
    pos:   init?.pos   ? [...init.pos]   : [...DEFAULT_LAUNCH.pos],
    vel:   init?.vel   ? [...init.vel]   : [...DEFAULT_LAUNCH.vel],
    quat:  init?.quat  ? [...init.quat]  : [...DEFAULT_LAUNCH.quat],
    omega: init?.omega ? [...init.omega] : [...DEFAULT_LAUNCH.omega],
    mass:  init?.mass  ?? DEFAULT_LAUNCH.mass,
  }
}

/** Embind `register_vector` returns a JS class instance whose array fields
 *  must be spread into plain arrays before storing in reactive state —
 *  otherwise Vue reactivity tracks the WASM-side proxy and we leak memory
 *  by holding it past `delete()`. */
function freezeSnapshot(s: SnapshotJs): SnapshotJs {
  return {
    t: s.t,
    posNed:         [...s.posNed],
    velNed:         [...s.velNed],
    quat:           [...s.quat],
    omegaBody:      [...s.omegaBody],
    mass: s.mass,
    thrust: s.thrust,
    altitude: s.altitude,
    // J-CINEMA.2.1/2.3 — carry the specific force + airspeed-based dynamic
    // pressure through so the HUD reads the C++ physics truth, not TS proxies.
    specificForceBodyMS2: [...(s.specificForceBodyMS2 ?? [0, 0, 0])],
    dynamicPressurePa: s.dynamicPressurePa ?? 0,
    // J-R7.35.7 — carry the C++ Mach number through so the HUD / sonic cone
    // read the physics truth instead of recomputing client-side.
    machNumber: s.machNumber ?? 0,
    flightPhase: s.flightPhase,
    finDeflections: [...s.finDeflections],
    anySaturated: s.anySaturated,
    motorAnomaly: s.motorAnomaly,
    // J-MOC Phase 2 — carry the C++ aero diagnostics (AoA rad + wind-axis drag
    // N) through so the HUD reads the physics truth, not a client recompute.
    // `?? NaN` (not 0) so a stale module without the field degrades to the HUD
    // `—` sentinel rather than a fabricated zero (Rule #36 honest disclosure).
    alpha: s.alpha ?? Number.NaN,
    dragForceN: s.dragForceN ?? Number.NaN,
  }
}
