// SPDX-License-Identifier: Apache-2.0
// engine-thrust-sound.ts - Cinema engine audio driven by run thrust samples.
//
// WebAudio synthesis only: no binary sound assets and no licensing surface.
// Every audible layer is driven from the same normalized thrust curve used by
// the visual plume: level = thrust_N / peak_thrust_N for the current run.

type AudioContextCtor = typeof AudioContext

export interface EngineThrustSoundUpdate {
  enabled?: boolean
  playbackRate?: number
  gain?: number
}

export interface EngineThrustSoundOptions {
  context?: AudioContext | null
}

export interface EngineThrustAudioParams {
  level: number
  masterGain: number
  pressureHz: number
  pressureGain: number
  pressureDriveGain: number
  flameHighpassHz: number
  flameLowpassHz: number
  flameGain: number
  crackleHz: number
  crackleGain: number
  turbineHz: number
  turbineGain: number
  ignitionGain: number
}

function clamp01(x: number): number {
  if (!Number.isFinite(x)) return 0
  if (x < 0) return 0
  if (x > 1) return 1
  return x
}

function playbackRateFactor(rate: number | undefined): number {
  if (!Number.isFinite(rate ?? 1)) return 1
  return Math.max(0.25, Math.min(4, rate ?? 1))
}

export function thrustCurveAudioLevel(thrustN: number, thrustRefN: number): number {
  const thrust = Number.isFinite(thrustN) ? Math.max(0, thrustN) : 0
  if (thrust <= 0) return 0
  if (!Number.isFinite(thrustRefN) || thrustRefN <= 0) return 1
  return clamp01(thrust / thrustRefN)
}

export function engineThrustAudioParams(
  thrustN: number,
  thrustRefN: number,
  opts: EngineThrustSoundUpdate = {},
): EngineThrustAudioParams {
  const level = opts.enabled === false ? 0 : thrustCurveAudioLevel(thrustN, thrustRefN)
  const ratePitch = Math.sqrt(playbackRateFactor(opts.playbackRate))
  const heat = Math.pow(level, 0.72)
  const hard = Math.pow(level, 1.45)
  const gain = Number.isFinite(opts.gain ?? 1) ? Math.max(0, opts.gain ?? 1) : 1

  return {
    level,
    masterGain: gain * level * 0.34,
    pressureHz: (24 + heat * 54) * ratePitch,
    pressureGain: 0.38 + heat * 0.72,
    pressureDriveGain: 0.75 + hard * 2.1,
    flameHighpassHz: (42 + hard * 130) * ratePitch,
    flameLowpassHz: (720 + heat * 5400) * ratePitch,
    flameGain: 0.32 + heat * 0.95,
    crackleHz: (1300 + hard * 4700) * ratePitch,
    crackleGain: 0.02 + hard * 0.52,
    turbineHz: (480 + level * 1250) * ratePitch,
    turbineGain: 0.012 + hard * 0.12,
    ignitionGain: Math.max(0.1, Math.min(0.28, 0.1 + level * 0.18)),
  }
}

function audioContextCtor(): AudioContextCtor | undefined {
  if (typeof window === 'undefined') return undefined
  return window.AudioContext ??
    (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext
}

function makeFlameNoiseBuffer(ctx: AudioContext, seconds: number): AudioBuffer {
  const frames = Math.max(1, Math.floor(ctx.sampleRate * seconds))
  const buffer = ctx.createBuffer(1, frames, ctx.sampleRate)
  const data = buffer.getChannelData(0)
  let brown = 0
  let slow = 0
  for (let i = 0; i < frames; i += 1) {
    const white = Math.random() * 2 - 1
    brown = (brown + white * 0.2) * 0.984
    slow += (white - slow) * 0.055
    const mixed = brown * 0.68 + slow * 0.22 + white * 0.1
    data[i] = Math.max(-1, Math.min(1, mixed))
  }
  return buffer
}

function makeCrackleBuffer(ctx: AudioContext, seconds: number): AudioBuffer {
  const frames = Math.max(1, Math.floor(ctx.sampleRate * seconds))
  const buffer = ctx.createBuffer(1, frames, ctx.sampleRate)
  const data = buffer.getChannelData(0)
  let impulse = 0
  for (let i = 0; i < frames; i += 1) {
    if (Math.random() < 0.015) {
      impulse += (Math.random() * 2 - 1) * (0.45 + Math.random() * 0.55)
    }
    impulse *= 0.86
    data[i] = Math.max(-1, Math.min(1, impulse + (Math.random() * 2 - 1) * 0.025))
  }
  return buffer
}

function makeSaturationCurve(amount: number): Float32Array {
  const samples = 2048
  const curve = new Float32Array(samples)
  const drive = Math.max(0.1, amount)
  for (let i = 0; i < samples; i += 1) {
    const x = i * 2 / (samples - 1) - 1
    curve[i] = ((1 + drive) * x) / (1 + drive * Math.abs(x))
  }
  return curve
}

export class EngineThrustSound {
  private readonly injectedContext: AudioContext | null | undefined
  private ctx: AudioContext | null = null
  private master: GainNode | null = null
  private pressure: OscillatorNode | null = null
  private pressureDrive: GainNode | null = null
  private pressureShape: WaveShaperNode | null = null
  private pressureGain: GainNode | null = null
  private flame: AudioBufferSourceNode | null = null
  private flameHighpass: BiquadFilterNode | null = null
  private flameLowpass: BiquadFilterNode | null = null
  private flameGain: GainNode | null = null
  private crackle: AudioBufferSourceNode | null = null
  private crackleFilter: BiquadFilterNode | null = null
  private crackleGain: GainNode | null = null
  private turbine: OscillatorNode | null = null
  private turbineGain: GainNode | null = null
  private active = false

  constructor(opts: EngineThrustSoundOptions = {}) {
    this.injectedContext = opts.context
  }

  get isActive(): boolean {
    return this.active
  }

  async prime(enabled = true): Promise<boolean> {
    if (!enabled) return false
    const ctx = this.ensureGraph()
    if (!ctx) return false
    if (ctx.state === 'suspended') {
      try {
        await ctx.resume()
      } catch {
        return false
      }
    }
    return ctx.state === 'running'
  }

  update(thrustN: number, thrustRefN: number, opts: EngineThrustSoundUpdate = {}): boolean {
    const params = engineThrustAudioParams(thrustN, thrustRefN, opts)
    if (params.level <= 0.002) {
      this.stop()
      return false
    }

    const ctx = this.ensureGraph()
    if (
      !ctx || !this.master || !this.pressure || !this.pressureDrive ||
      !this.pressureGain || !this.flameHighpass || !this.flameLowpass ||
      !this.flameGain || !this.crackleFilter || !this.crackleGain ||
      !this.turbine || !this.turbineGain
    ) {
      return false
    }
    if (ctx.state === 'suspended') {
      void ctx.resume().catch(() => undefined)
    }

    const now = ctx.currentTime
    if (!this.active) {
      this.playIgnitionTransient(params)
      this.active = true
    }

    this.master.gain.setTargetAtTime(params.masterGain, now, 0.035)
    this.pressure.frequency.setTargetAtTime(params.pressureHz, now, 0.07)
    this.pressureDrive.gain.setTargetAtTime(params.pressureDriveGain, now, 0.045)
    this.pressureGain.gain.setTargetAtTime(params.pressureGain, now, 0.055)
    this.flameHighpass.frequency.setTargetAtTime(params.flameHighpassHz, now, 0.05)
    this.flameLowpass.frequency.setTargetAtTime(params.flameLowpassHz, now, 0.05)
    this.flameLowpass.Q.setTargetAtTime(0.85 + params.level * 1.35, now, 0.05)
    this.flameGain.gain.setTargetAtTime(params.flameGain, now, 0.05)
    this.crackleFilter.frequency.setTargetAtTime(params.crackleHz, now, 0.04)
    this.crackleFilter.Q.setTargetAtTime(2.3 + params.level * 2.2, now, 0.04)
    this.crackleGain.gain.setTargetAtTime(params.crackleGain, now, 0.035)
    this.turbine.frequency.setTargetAtTime(params.turbineHz, now, 0.08)
    this.turbineGain.gain.setTargetAtTime(params.turbineGain, now, 0.07)
    return true
  }

  stop(): void {
    if (!this.ctx || !this.master) {
      this.active = false
      return
    }
    this.master.gain.setTargetAtTime(0, this.ctx.currentTime, 0.06)
    this.active = false
  }

  dispose(): void {
    this.stop()
    try { this.pressure?.stop() } catch { /* already stopped */ }
    try { this.flame?.stop() } catch { /* already stopped */ }
    try { this.crackle?.stop() } catch { /* already stopped */ }
    try { this.turbine?.stop() } catch { /* already stopped */ }
    this.pressure?.disconnect()
    this.pressureDrive?.disconnect()
    this.pressureShape?.disconnect()
    this.pressureGain?.disconnect()
    this.flame?.disconnect()
    this.flameHighpass?.disconnect()
    this.flameLowpass?.disconnect()
    this.flameGain?.disconnect()
    this.crackle?.disconnect()
    this.crackleFilter?.disconnect()
    this.crackleGain?.disconnect()
    this.turbine?.disconnect()
    this.turbineGain?.disconnect()
    this.master?.disconnect()
    this.ctx = null
    this.master = null
    this.pressure = null
    this.pressureDrive = null
    this.pressureShape = null
    this.pressureGain = null
    this.flame = null
    this.flameHighpass = null
    this.flameLowpass = null
    this.flameGain = null
    this.crackle = null
    this.crackleFilter = null
    this.crackleGain = null
    this.turbine = null
    this.turbineGain = null
    this.active = false
  }

  private createContext(): AudioContext | null {
    if (this.injectedContext !== undefined) return this.injectedContext
    const Ctor = audioContextCtor()
    if (!Ctor) return null
    try {
      return new Ctor()
    } catch {
      return null
    }
  }

  private ensureGraph(): AudioContext | null {
    if (this.ctx && this.master) return this.ctx
    const ctx = this.createContext()
    if (!ctx) return null
    try {
      const master = ctx.createGain()
      master.gain.setValueAtTime(0, ctx.currentTime)
      master.connect(ctx.destination)

      const pressure = ctx.createOscillator()
      pressure.type = 'sawtooth'
      pressure.frequency.setValueAtTime(28, ctx.currentTime)
      const pressureDrive = ctx.createGain()
      pressureDrive.gain.setValueAtTime(0.75, ctx.currentTime)
      const pressureShape = ctx.createWaveShaper()
      pressureShape.curve = makeSaturationCurve(1.9)
      pressureShape.oversample = '2x'
      const pressureGain = ctx.createGain()
      pressureGain.gain.setValueAtTime(0, ctx.currentTime)
      pressure.connect(pressureDrive).connect(pressureShape).connect(pressureGain).connect(master)
      pressure.start()

      const flame = ctx.createBufferSource()
      flame.buffer = makeFlameNoiseBuffer(ctx, 2.4)
      flame.loop = true
      const flameHighpass = ctx.createBiquadFilter()
      flameHighpass.type = 'highpass'
      flameHighpass.frequency.setValueAtTime(48, ctx.currentTime)
      const flameLowpass = ctx.createBiquadFilter()
      flameLowpass.type = 'lowpass'
      flameLowpass.frequency.setValueAtTime(900, ctx.currentTime)
      flameLowpass.Q.setValueAtTime(0.9, ctx.currentTime)
      const flameGain = ctx.createGain()
      flameGain.gain.setValueAtTime(0, ctx.currentTime)
      flame.connect(flameHighpass).connect(flameLowpass).connect(flameGain).connect(master)
      flame.start()

      const crackle = ctx.createBufferSource()
      crackle.buffer = makeCrackleBuffer(ctx, 1.6)
      crackle.loop = true
      const crackleFilter = ctx.createBiquadFilter()
      crackleFilter.type = 'bandpass'
      crackleFilter.frequency.setValueAtTime(1800, ctx.currentTime)
      crackleFilter.Q.setValueAtTime(2.4, ctx.currentTime)
      const crackleGain = ctx.createGain()
      crackleGain.gain.setValueAtTime(0, ctx.currentTime)
      crackle.connect(crackleFilter).connect(crackleGain).connect(master)
      crackle.start()

      const turbine = ctx.createOscillator()
      turbine.type = 'triangle'
      turbine.frequency.setValueAtTime(520, ctx.currentTime)
      const turbineGain = ctx.createGain()
      turbineGain.gain.setValueAtTime(0, ctx.currentTime)
      turbine.connect(turbineGain).connect(master)
      turbine.start()

      this.ctx = ctx
      this.master = master
      this.pressure = pressure
      this.pressureDrive = pressureDrive
      this.pressureShape = pressureShape
      this.pressureGain = pressureGain
      this.flame = flame
      this.flameHighpass = flameHighpass
      this.flameLowpass = flameLowpass
      this.flameGain = flameGain
      this.crackle = crackle
      this.crackleFilter = crackleFilter
      this.crackleGain = crackleGain
      this.turbine = turbine
      this.turbineGain = turbineGain
      return ctx
    } catch {
      this.dispose()
      return null
    }
  }

  private playIgnitionTransient(params: EngineThrustAudioParams): void {
    if (!this.ctx || !this.master) return
    try {
      const now = this.ctx.currentTime
      const transientGain = params.ignitionGain

      const thump = this.ctx.createOscillator()
      thump.type = 'triangle'
      thump.frequency.setValueAtTime(118, now)
      thump.frequency.exponentialRampToValueAtTime(32, now + 0.24)
      const thumpGain = this.ctx.createGain()
      thumpGain.gain.setValueAtTime(transientGain * 1.2, now)
      thumpGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.25)
      thump.connect(thumpGain).connect(this.master)
      thump.start(now)
      thump.stop(now + 0.27)

      const flash = this.ctx.createBufferSource()
      flash.buffer = makeCrackleBuffer(this.ctx, 0.22)
      const flashFilter = this.ctx.createBiquadFilter()
      flashFilter.type = 'bandpass'
      flashFilter.frequency.setValueAtTime(850 + params.level * 3200, now)
      flashFilter.Q.setValueAtTime(1.6, now)
      const flashGain = this.ctx.createGain()
      flashGain.gain.setValueAtTime(transientGain, now)
      flashGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.22)
      flash.connect(flashFilter).connect(flashGain).connect(this.master)
      flash.start(now)
      flash.stop(now + 0.23)

      const torch = this.ctx.createBufferSource()
      torch.buffer = makeFlameNoiseBuffer(this.ctx, 0.38)
      const torchFilter = this.ctx.createBiquadFilter()
      torchFilter.type = 'lowpass'
      torchFilter.frequency.setValueAtTime(2600 + params.level * 3200, now)
      torchFilter.Q.setValueAtTime(0.8, now)
      const torchGain = this.ctx.createGain()
      torchGain.gain.setValueAtTime(transientGain * 0.65, now)
      torchGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.38)
      torch.connect(torchFilter).connect(torchGain).connect(this.master)
      torch.start(now)
      torch.stop(now + 0.39)
    } catch {
      // Audio is non-critical; the visual replay remains authoritative.
    }
  }
}
