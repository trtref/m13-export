// SPDX-License-Identifier: Apache-2.0
// engine-thrust-sound.spec.ts - Cinema thrust-curve engine audio.

import { describe, expect, it, vi } from 'vitest'
import {
  EngineThrustSound,
  engineThrustAudioParams,
  thrustCurveAudioLevel,
} from '@/lib/audio/engine-thrust-sound'

function audioParam() {
  return {
    setValueAtTime: vi.fn(),
    setTargetAtTime: vi.fn(),
    exponentialRampToValueAtTime: vi.fn(),
  }
}

function stubContext() {
  const makeNode = () => ({
    type: 'sine',
    buffer: null as unknown,
    loop: false,
    curve: null as Float32Array | null,
    oversample: 'none' as OverSampleType,
    frequency: audioParam(),
    gain: audioParam(),
    Q: audioParam(),
    connect: vi.fn((dst: unknown) => dst),
    disconnect: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
  })
  const ctx = {
    currentTime: 0,
    sampleRate: 48000,
    state: 'running' as AudioContextState,
    destination: {},
    resume: vi.fn(async () => undefined),
    createGain: vi.fn(makeNode),
    createOscillator: vi.fn(makeNode),
    createBufferSource: vi.fn(makeNode),
    createBiquadFilter: vi.fn(makeNode),
    createWaveShaper: vi.fn(makeNode),
    createBuffer: vi.fn((_ch: number, len: number) => ({
      getChannelData: () => new Float32Array(len),
    })),
  }
  return ctx as unknown as AudioContext & {
    createOscillator: ReturnType<typeof vi.fn>
    createBufferSource: ReturnType<typeof vi.fn>
    createWaveShaper: ReturnType<typeof vi.fn>
  }
}

describe('thrustCurveAudioLevel', () => {
  it('maps thrust to the normalized run thrust curve', () => {
    expect(thrustCurveAudioLevel(0, 1000)).toBe(0)
    expect(thrustCurveAudioLevel(-10, 1000)).toBe(0)
    expect(thrustCurveAudioLevel(250, 1000)).toBe(0.25)
    expect(thrustCurveAudioLevel(1000, 1000)).toBe(1)
    expect(thrustCurveAudioLevel(2500, 1000)).toBe(1)
  })

  it('is safe for missing legacy reference thrust', () => {
    expect(thrustCurveAudioLevel(100, 0)).toBe(1)
    expect(thrustCurveAudioLevel(100, Number.NaN)).toBe(1)
    expect(thrustCurveAudioLevel(Number.NaN, 1000)).toBe(0)
  })
})

describe('engineThrustAudioParams', () => {
  it('keeps every layer driven by the same normalized thrust level', () => {
    const idle = engineThrustAudioParams(0, 1000)
    const half = engineThrustAudioParams(500, 1000)
    const full = engineThrustAudioParams(1000, 1000)

    expect(idle.level).toBe(0)
    expect(half.level).toBe(0.5)
    expect(full.level).toBe(1)
    expect(half.masterGain).toBeGreaterThan(idle.masterGain)
    expect(full.masterGain).toBeGreaterThan(half.masterGain)
    expect(full.flameLowpassHz).toBeGreaterThan(half.flameLowpassHz)
    expect(full.crackleGain).toBeGreaterThan(half.crackleGain)
    expect(full.turbineGain).toBeGreaterThan(half.turbineGain)
  })

  it('changes pitch with replay speed without changing the thrust level', () => {
    const normal = engineThrustAudioParams(500, 1000, { playbackRate: 1 })
    const fast = engineThrustAudioParams(500, 1000, { playbackRate: 4 })

    expect(fast.level).toBe(normal.level)
    expect(fast.pressureHz).toBeGreaterThan(normal.pressureHz)
    expect(fast.flameLowpassHz).toBeGreaterThan(normal.flameLowpassHz)
  })
})

describe('EngineThrustSound', () => {
  it('schedules a layered engine graph plus ignition transient', () => {
    const ctx = stubContext()
    const sound = new EngineThrustSound({ context: ctx })

    expect(sound.update(700, 1000)).toBe(true)
    expect(sound.isActive).toBe(true)
    expect(ctx.createWaveShaper).toHaveBeenCalled()
    expect(ctx.createOscillator).toHaveBeenCalled()
    expect(ctx.createBufferSource).toHaveBeenCalled()

    sound.stop()
    expect(sound.isActive).toBe(false)
    sound.dispose()
  })

  it('is a silent no-op when disabled or unsupported', () => {
    const ctx = stubContext()
    const muted = new EngineThrustSound({ context: ctx })
    expect(muted.update(700, 1000, { enabled: false })).toBe(false)
    expect(ctx.createOscillator).not.toHaveBeenCalled()

    const unsupported = new EngineThrustSound({ context: null })
    expect(unsupported.update(700, 1000)).toBe(false)
  })
})
