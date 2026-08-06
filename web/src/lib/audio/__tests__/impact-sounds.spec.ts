// SPDX-License-Identifier: Apache-2.0
// impact-sounds.spec.ts — J-CINEMA.4.2 (F-EXPERT-11) WebAudio crash cue.

import { describe, expect, it, vi } from 'vitest'
import { impactGain, playImpactSound } from '@/lib/audio/impact-sounds'

// Minimal AudioContext stub — records the node-factory calls so we can assert
// a sound was actually scheduled, without a real Web Audio backend.
function stubContext() {
  const make = () => ({
    type: 'sine',
    buffer: null as unknown,
    frequency: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
    gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
    connect: vi.fn((dst: unknown) => dst),
    start: vi.fn(),
    stop: vi.fn(),
  })
  const ctx = {
    currentTime: 0,
    sampleRate: 48000,
    destination: {},
    createOscillator: vi.fn(make),
    createGain: vi.fn(make),
    createBufferSource: vi.fn(make),
    createBuffer: vi.fn((_ch: number, len: number) => ({
      getChannelData: () => new Float32Array(len),
    })),
  }
  return ctx as unknown as AudioContext & {
    createOscillator: ReturnType<typeof vi.fn>
    createBufferSource: ReturnType<typeof vi.fn>
  }
}

describe('impactGain — J-CINEMA.4.2', () => {
  it('scales with impact speed, clamped to [0.2, 1.0]', () => {
    expect(impactGain(0)).toBe(0.2)
    expect(impactGain(5)).toBeCloseTo(0.24, 6)
    expect(impactGain(50)).toBeCloseTo(0.6, 6)
    expect(impactGain(100)).toBe(1.0)
    expect(impactGain(250)).toBe(1.0) // clamp
  })
  it('is NaN- + negative-safe (floors at 0.2)', () => {
    expect(impactGain(NaN)).toBe(0.2)
    expect(impactGain(-10)).toBe(0.2)
  })
  it('is louder for a high-speed impact than a low-speed bump', () => {
    expect(impactGain(100)).toBeGreaterThan(impactGain(5))
  })
})

describe('playImpactSound — J-CINEMA.4.2', () => {
  it('schedules an oscillator + noise burst on a real context', () => {
    const ctx = stubContext()
    expect(playImpactSound(40, { context: ctx })).toBe(true)
    expect(ctx.createOscillator).toHaveBeenCalled()
    expect(ctx.createBufferSource).toHaveBeenCalled()
  })

  it('is a silent no-op when disabled (operator opt-out / global mute)', () => {
    const ctx = stubContext()
    expect(playImpactSound(40, { context: ctx, enabled: false })).toBe(false)
    expect(ctx.createOscillator).not.toHaveBeenCalled()
  })

  it('is a silent no-op without an AudioContext (older browser)', () => {
    expect(playImpactSound(40, { context: null })).toBe(false)
  })
})
