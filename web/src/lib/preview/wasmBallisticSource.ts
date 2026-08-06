// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 3 -- WASM-backed ballistic trajectory source for Stage 2.3.

import { flightPhaseCategory } from '@/types/enums/flight_phase.generated'
import { DEFAULT_SIM_DT_S } from '@/types/sim'
import type { TelemetrySample } from '@/lib/mock-telemetry'
import type { LauncherArchetype } from '@/types/rocket'
import { getJihadCore } from '@/lib/wasm/jihad-core'
import type {
  DesignSpec,
  JihadCoreModule,
  SimConfig,
  Simulator,
  SnapshotJs,
  WasmAeroOverrides,
  WasmLauncherReleaseMetrics,
} from '@/lib/wasm/types'
import {
  defaultDesignSpec,
} from '@/lib/wasm/types'
import type { LauncherReleaseMetrics } from '@/api/sim'
import type {
  TickState,
  TrajectorySource,
  TrajectorySourceMetadata,
  TrajectoryTimeRange,
} from './trajectoryTypes'
import {
  interpolateTrajectoryTick,
  trajectoryTimeRange,
  validateTrajectorySamples,
} from './trajectorySource'
import { reconcileLauncherConfigInvariants } from '@/composers/launcherScale'
import type { LauncherConfig } from '@/composers/buildLauncher'

/**
 * Operator-facing message for Emscripten aborts / WASM preview failures.
 * Never surface raw `Aborted(undefined)` (J-GAP14 / Rule #94).
 */
export function formatWasmPreviewError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err)
  if (
    /Aborted\s*\(\s*(?:undefined)?\s*\)/i.test(raw) ||
    /^Aborted$/i.test(raw.trim())
  ) {
    return (
      'Launcher ballistic preview stopped inside the WASM simulator before ' +
      'it returned a diagnostic. Revalidate the launcher and retry the ' +
      'preview; if it persists, reload the page to replace the aborted WASM ' +
      'instance.'
    )
  }
  const named = raw.match(/Aborted\s*\(\s*(.+?)\s*\)/i)
  if (named?.[1] && named[1] !== 'undefined') {
    return `Launcher ballistic preview failed: ${named[1]}`
  }
  return raw
}

export interface WasmBallisticLaunchState {
  pos: [number, number, number]
  vel: [number, number, number]
  quat: [number, number, number, number]
  omega: [number, number, number]
  mass: number
}

export interface WasmBallisticSourceOptions {
  label?: string
  spec?: DesignSpec | null
  aeroOverrides?: WasmAeroOverrides | null
  launcherType?: LauncherArchetype | null
  launcherConfig?: Record<string, unknown> | null
  simConfig?: Partial<SimConfig>
  launchState?: Partial<WasmBallisticLaunchState>
  loader?: () => Promise<JihadCoreModule>
  debounceMs?: number
  scheduler?: WasmBallisticDebounceScheduler
}

export interface WasmBallisticSourceReconfigure {
  spec?: DesignSpec | null
  aeroOverrides?: WasmAeroOverrides | null
  launcherType?: LauncherArchetype | null
  launcherConfig?: Record<string, unknown> | null
  simConfig?: Partial<SimConfig>
  launchState?: Partial<WasmBallisticLaunchState>
}

export interface WasmBallisticDebounceScheduler {
  setTimeout(cb: () => void, ms: number): unknown
  clearTimeout(handle: unknown): void
}

type WasmTelemetrySample = TelemetrySample & {
  pos_ned: [number, number, number]
  quat: [number, number, number, number]
}

const DEFAULT_CONFIG: SimConfig = {
  dt: DEFAULT_SIM_DT_S,
  duration: 30,
  historyMinDt: 0.02,
  logHistory: false,
  stopOnGroundImpact: false,
  groundAltitudeM: 0,
}

const HALF_PI_2 = Math.PI / 4
const DEFAULT_LAUNCH: WasmBallisticLaunchState = {
  pos: [0, 0, 0],
  vel: [0, 0, -50],
  quat: [Math.cos(HALF_PI_2), 0, Math.sin(HALF_PI_2), 0],
  omega: [0, 0, 0],
  mass: -1,
}

const G0 = 9.80665
const ZERO_FIN_CMD = [0, 0, 0, 0]

const browserScheduler: WasmBallisticDebounceScheduler = {
  setTimeout: (cb, ms) => window.setTimeout(cb, ms),
  clearTimeout: (handle) => window.clearTimeout(handle as number),
}

export class WasmBallisticSource implements TrajectorySource {
  readonly kind = 'wasm-ballistic' as const
  label: string
  samples: readonly WasmTelemetrySample[]
  metadata: TrajectorySourceMetadata
  timeRange: TrajectoryTimeRange
  sampleCount: number

  private debounceHandle: unknown | null = null
  private pendingReconfigure: WasmBallisticSourceReconfigure | null = null
  private waiters: Array<{
    resolve: () => void
    reject: (err: unknown) => void
  }> = []

  private constructor(
    private readonly core: JihadCoreModule,
    private options: RequiredRuntimeOptions,
    generated: GeneratedTrajectory,
  ) {
    this.label = options.label
    this.samples = generated.samples
    this.metadata = generated.metadata
    this.timeRange = trajectoryTimeRange(generated.samples)
    this.sampleCount = generated.samples.length
  }

  static async create(
    options: WasmBallisticSourceOptions = {},
  ): Promise<WasmBallisticSource> {
    const core = await (options.loader ?? getJihadCore)()
    const runtime = normalizeOptions(options)
    const generated = generateTrajectory(core, runtime)
    return new WasmBallisticSource(core, runtime, generated)
  }

  tickAt(t_s: number): TickState | null {
    return interpolateTrajectoryTick(this.samples, t_s, { validate: false })
  }

  async reconfigure(next: WasmBallisticSourceReconfigure): Promise<void> {
    const runtime = normalizeOptions({
      ...this.options,
      ...next,
      simConfig: { ...this.options.simConfig, ...(next.simConfig ?? {}) },
      launchState: { ...this.options.launchState, ...(next.launchState ?? {}) },
    })
    const generated = generateTrajectory(this.core, runtime)
    this.options = runtime
    this.samples = generated.samples
    this.metadata = generated.metadata
    this.timeRange = trajectoryTimeRange(generated.samples)
    this.sampleCount = generated.samples.length
  }

  scheduleReconfigure(next: WasmBallisticSourceReconfigure): Promise<void> {
    this.pendingReconfigure = {
      ...(this.pendingReconfigure ?? {}),
      ...next,
      simConfig: {
        ...(this.pendingReconfigure?.simConfig ?? {}),
        ...(next.simConfig ?? {}),
      },
      launchState: {
        ...(this.pendingReconfigure?.launchState ?? {}),
        ...(next.launchState ?? {}),
      },
    }
    if (this.debounceHandle != null) {
      this.options.scheduler.clearTimeout(this.debounceHandle)
      this.debounceHandle = null
    }
    const promise = new Promise<void>((resolve, reject) => {
      this.waiters.push({ resolve, reject })
    })
    this.debounceHandle = this.options.scheduler.setTimeout(() => {
      this.debounceHandle = null
      void this.flushScheduledReconfigure()
    }, this.options.debounceMs)
    return promise
  }

  async flushScheduledReconfigure(): Promise<void> {
    if (this.debounceHandle != null) {
      this.options.scheduler.clearTimeout(this.debounceHandle)
      this.debounceHandle = null
    }
    const pending = this.pendingReconfigure
    this.pendingReconfigure = null
    if (!pending) return
    const waiters = this.waiters.splice(0)
    try {
      await this.reconfigure(pending)
      waiters.forEach((w) => w.resolve())
    } catch (err) {
      waiters.forEach((w) => w.reject(err))
      throw err
    }
  }
}

interface RequiredRuntimeOptions {
  label: string
  spec: DesignSpec | null
  aeroOverrides: WasmAeroOverrides | null
  launcherType: LauncherArchetype | null
  launcherConfig: Record<string, unknown> | null
  simConfig: SimConfig
  launchState: WasmBallisticLaunchState
  debounceMs: number
  scheduler: WasmBallisticDebounceScheduler
}

interface GeneratedTrajectory {
  samples: WasmTelemetrySample[]
  metadata: TrajectorySourceMetadata
}

function normalizeOptions(options: WasmBallisticSourceOptions): RequiredRuntimeOptions {
  return {
    label: options.label ?? 'wasm-ballistic',
    spec: options.spec === undefined ? defaultDesignSpec() : options.spec,
    aeroOverrides: options.aeroOverrides ?? null,
    launcherType: options.launcherType ?? null,
    launcherConfig: options.launcherConfig ?? null,
    simConfig: { ...DEFAULT_CONFIG, ...(options.simConfig ?? {}) },
    launchState: {
      ...DEFAULT_LAUNCH,
      ...(options.launchState ?? {}),
    },
    debounceMs: options.debounceMs ?? 150,
    scheduler: options.scheduler ?? browserScheduler,
  }
}

function generateTrajectory(
  core: JihadCoreModule,
  options: RequiredRuntimeOptions,
): GeneratedTrajectory {
  const sim = createSimulator(core, options)
  const samples: WasmTelemetrySample[] = []
  let launcherMetrics: LauncherReleaseMetrics | null = null
  try {
    maybeAttachLauncher(sim, options.launcherType, options.launcherConfig)
    sim.initialize(
      [...options.launchState.pos],
      [...options.launchState.vel],
      [...options.launchState.quat],
      [...options.launchState.omega],
      options.launchState.mass,
    )
    samples.push(snapshotToSample(sim.snapshot()))
    const maxSteps = Math.ceil(options.simConfig.duration / options.simConfig.dt)
    for (let i = 0; i < maxSteps; i++) {
      const keepRunning = sim.step(ZERO_FIN_CMD)
      const sample = snapshotToSample(sim.snapshot())
      samples.push(sample)
      if (!keepRunning) break
      if (sample.t >= options.simConfig.duration - 1e-9) break
    }
    validateTrajectorySamples(samples)
    launcherMetrics = readLauncherMetrics(sim, options.launcherType)
  } finally {
    sim.delete?.()
  }
  return {
    samples,
    metadata: deriveMetadata(samples, options, launcherMetrics),
  }
}

function createSimulator(
  core: JihadCoreModule,
  options: RequiredRuntimeOptions,
): Simulator {
  if (
    options.spec != null &&
    options.aeroOverrides != null &&
    typeof core.createSimulatorFromSpecAndAero === 'function'
  ) {
    return core.createSimulatorFromSpecAndAero(
      options.spec,
      options.aeroOverrides,
      options.simConfig,
    )
  }
  if (options.spec != null && typeof core.createSimulatorFromSpec === 'function') {
    return core.createSimulatorFromSpec(options.spec, options.simConfig)
  }
  return core.createDefaultSimulator(options.simConfig)
}

function maybeAttachLauncher(
  sim: Simulator,
  launcherType: LauncherArchetype | null,
  launcherConfig: Record<string, unknown> | null,
): void {
  if (launcherType == null || launcherType === 'free_body') return
  if (typeof sim.attachLauncher !== 'function') {
    throw new Error('WasmBallisticSource: WASM Simulator lacks attachLauncher')
  }
  // J-GAP14 — reconcile before attach so scaled rail_length alone cannot
  // leave C++ default effective_length > length → JIHAD_ASSERT → Aborted.
  const safe = reconcileLauncherConfigInvariants(
    (launcherConfig ?? {}) as LauncherConfig,
  )
  sim.attachLauncher(launcherType, JSON.stringify(safe))
}

function readLauncherMetrics(
  sim: Simulator,
  launcherType: LauncherArchetype | null,
): LauncherReleaseMetrics | null {
  if (launcherType == null || launcherType === 'free_body') return null
  if (typeof sim.launcherReleaseMetrics !== 'function') return null
  return wasmLauncherMetricsToApi(sim.launcherReleaseMetrics())
}

function snapshotToSample(s: SnapshotJs): WasmTelemetrySample {
  const posNed = vector3(s.posNed, 'posNed')
  const velNed = vector3(s.velNed, 'velNed')
  const quat = vector4(s.quat, 'quat')
  const omegaBody = vector3(s.omegaBody, 'omegaBody')
  const force = vector3(s.specificForceBodyMS2 ?? [0, 0, 0], 'specificForceBodyMS2')
  const { roll, pitch, yaw } = quatToEulerDeg(quat)
  return {
    t: s.t,
    alt: s.altitude,
    speed: Math.hypot(...velNed),
    vz: -velNed[2],
    g: Math.hypot(...force) / G0,
    q: s.dynamicPressurePa ?? 0,
    thrust: s.thrust ?? 0,
    pitch,
    roll,
    yaw,
    lat: 0,
    lon: 0,
    north_m: posNed[0],
    east_m: posNed[1],
    mach: s.machNumber ?? 0,
    mass: s.mass,
    omega_body: omegaBody,
    fin_deflections: numberArray(s.finDeflections ?? [], 'finDeflections'),
    any_saturated: s.anySaturated,
    phase: flightPhaseCategory(s.flightPhase),
    pos_ned: posNed,
    vel_ned: velNed,
    quat,
  }
}

function deriveMetadata(
  samples: readonly WasmTelemetrySample[],
  options: RequiredRuntimeOptions,
  launcherMetrics: LauncherReleaseMetrics | null,
): TrajectorySourceMetadata {
  let apogeeIndex = 0
  let maxQIndex = 0
  let apogee = Number.NEGATIVE_INFINITY
  let maxQ = Number.NEGATIVE_INFINITY
  let maxG = Number.NEGATIVE_INFINITY
  let minAltitudeM = Number.POSITIVE_INFINITY
  samples.forEach((s, i) => {
    if (s.alt > apogee) {
      apogee = s.alt
      apogeeIndex = i
    }
    if (s.q > maxQ) {
      maxQ = s.q
      maxQIndex = i
    }
    if (s.g > maxG) maxG = s.g
    if (s.alt < minAltitudeM) minAltitudeM = s.alt
  })
  const last = samples[samples.length - 1]
  const durationSec = last?.t ?? 0
  return {
    durationSec,
    apogee_m: Number.isFinite(apogee) ? apogee : 0,
    apogeeIndex,
    max_q_pa: Number.isFinite(maxQ) ? maxQ : 0,
    maxQIndex,
    maxG: Number.isFinite(maxG) ? maxG : 0,
    reliable: true,
    unreliableReason: null,
    flight_time_s: durationSec,
    dtHistorySec: options.simConfig.historyMinDt,
    impactEvent: {
      kind: 'horizon',
      t_s: durationSec,
      altitude_m: last?.alt ?? 0,
      reason: null,
    },
    minAltitudeM: Number.isFinite(minAltitudeM) ? minAltitudeM : 0,
    missDistanceM: null,
    missVerticalM: null,
    missMetricKind: null,
    missIntercepted: null,
    missHit: null,
    missSuccessRadiusM: null,
    missPhysicalHit: null,
    missTargetRadiusM: null,
    missTofMet: null,
    terminalVelocityMps: null,
    terminalVelocityMet: null,
    launchSite: { lat: 0, lon: 0, alt: 0 },
    impactSite: {
      lat: last?.lat ?? 0,
      lon: last?.lon ?? 0,
      alt: last?.alt ?? 0,
    },
    stageEventIndices: [],
    launcher_release_metrics: launcherMetrics,
  }
}

function wasmLauncherMetricsToApi(
  metrics: WasmLauncherReleaseMetrics,
): LauncherReleaseMetrics {
  return {
    exit_velocity_mps: metrics.exitVelocityMps,
    tip_off_omega_rad_s: metrics.tipOffOmegaRadS,
    initial_dispersion_cep_m: metrics.initialDispersionCepM,
    release_time_s: metrics.releaseTimeS,
  }
}

function numberArray(value: unknown, field: string): number[] {
  if (Array.isArray(value)) return value.map((n) => finiteNumber(n, field))
  if (isVectorLike(value)) {
    return Array.from({ length: value.size() }, (_unused, i) =>
      finiteNumber(value.get(i), field),
    )
  }
  throw new Error(`WasmBallisticSource: ${field} must be an array`)
}

function vector3(value: unknown, field: string): [number, number, number] {
  const arr = numberArray(value, field)
  if (arr.length !== 3) {
    throw new Error(`WasmBallisticSource: ${field} must have 3 components`)
  }
  return [arr[0], arr[1], arr[2]]
}

function vector4(value: unknown, field: string): [number, number, number, number] {
  const arr = numberArray(value, field)
  if (arr.length !== 4) {
    throw new Error(`WasmBallisticSource: ${field} must have 4 components`)
  }
  return [arr[0], arr[1], arr[2], arr[3]]
}

function isVectorLike(value: unknown): value is {
  size(): number
  get(i: number): unknown
} {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as { size?: unknown }).size === 'function' &&
    typeof (value as { get?: unknown }).get === 'function'
  )
}

function finiteNumber(value: unknown, field: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new Error(`WasmBallisticSource: ${field} contains a non-finite value`)
  }
  return value
}

function quatToEulerDeg(q: [number, number, number, number]): {
  roll: number
  pitch: number
  yaw: number
} {
  const [w, x, y, z] = q
  const sinrCosp = 2 * (w * x + y * z)
  const cosrCosp = 1 - 2 * (x * x + y * y)
  const roll = Math.atan2(sinrCosp, cosrCosp)
  const sinp = 2 * (w * y - z * x)
  const pitch =
    Math.abs(sinp) >= 1 ? Math.sign(sinp) * (Math.PI / 2) : Math.asin(sinp)
  const sinyCosp = 2 * (w * z + x * y)
  const cosyCosp = 1 - 2 * (y * y + z * z)
  const yaw = Math.atan2(sinyCosp, cosyCosp)
  const r2d = 180 / Math.PI
  return { roll: roll * r2d, pitch: pitch * r2d, yaw: yaw * r2d }
}
