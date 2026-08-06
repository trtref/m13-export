// SPDX-License-Identifier: Apache-2.0
// impact-sounds.ts — J-CINEMA.4.2 (F-EXPERT-11) WebAudio crash impact cue.
//
// Synthesises a brief "thud" (low sine sweep + decaying noise burst) at the
// moment the Cinema's crash detector fires, so the camera shake + debris burst
// land with audio. WebAudio synthesis (NOT an MP3 asset) was chosen over the
// REV-1 asset approach because it carries:
//   * zero license risk (the tone is generated at runtime),
//   * zero bundle bytes (~40 lines of code, no binary),
//   * dynamic amplitude + pitch that scale with impact speed.
// Premium MP3 cinematic sound is deferred to
// MOCK_DEBT::cinema-audio-cinematic-mp3-deferred.
//
// Graceful no-op when AudioContext is unavailable (older Safari) or audio is
// disabled — the function returns false so callers/tests can assert the branch.

type AudioContextCtor = typeof AudioContext

let sharedCtx: AudioContext | null = null

function getContext(): AudioContext | null {
  if (typeof window === 'undefined') return null
  const Ctor: AudioContextCtor | undefined =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext
  if (!Ctor) return null
  if (!sharedCtx) {
    try {
      sharedCtx = new Ctor()
    } catch {
      return null
    }
  }
  return sharedCtx
}

export interface ImpactSoundOpts {
  /** Master gain multiplier (0..1). Default 1. */
  gain?: number
  /** When false, the call is a silent no-op (operator opt-out / global mute). */
  enabled?: boolean
  /** Inject a context for tests (or `null` to force the no-AudioContext path). */
  context?: AudioContext | null
}

/** Map impact speed (m/s) → master gain in [0.2, 1.0]. A 5 m/s bump is quiet;
 *  a ≥ 100 m/s CATO is full volume. NaN-safe. */
export function impactGain(impactSpeedMs: number): number {
  const s = Number.isFinite(impactSpeedMs) ? Math.max(0, impactSpeedMs) : 0
  const g = 0.2 + (s / 100) * 0.8
  return Math.max(0.2, Math.min(1.0, g))
}

/**
 * Play a one-shot impact thud whose loudness + pitch scale with impact speed.
 * Returns true if a sound was scheduled, false on a no-op (disabled / no
 * AudioContext / synthesis error) so callers + tests can assert the branch.
 */
export function playImpactSound(
  impactSpeedMs: number,
  opts: ImpactSoundOpts = {},
): boolean {
  if (opts.enabled === false) return false
  const ctx = opts.context !== undefined ? opts.context : getContext()
  if (!ctx) return false
  try {
    const now = ctx.currentTime
    const master = impactGain(impactSpeedMs) * (opts.gain ?? 1)

    // Low sine sweep 80 → 30 Hz over 0.3 s — the "boom".
    const dur = 0.3
    const osc = ctx.createOscillator()
    osc.type = 'sine'
    osc.frequency.setValueAtTime(80, now)
    osc.frequency.exponentialRampToValueAtTime(30, now + dur)
    const oscGain = ctx.createGain()
    oscGain.gain.setValueAtTime(master, now)
    oscGain.gain.exponentialRampToValueAtTime(0.0001, now + dur)
    osc.connect(oscGain).connect(ctx.destination)
    osc.start(now)
    osc.stop(now + dur)

    // Decaying noise burst over 0.15 s — the "crunch".
    const noiseDur = 0.15
    const frames = Math.max(1, Math.floor(ctx.sampleRate * noiseDur))
    const buffer = ctx.createBuffer(1, frames, ctx.sampleRate)
    const data = buffer.getChannelData(0)
    for (let i = 0; i < frames; ++i) {
      data[i] = (Math.random() * 2 - 1) * (1 - i / frames)
    }
    const noise = ctx.createBufferSource()
    noise.buffer = buffer
    const noiseGain = ctx.createGain()
    noiseGain.gain.setValueAtTime(master * 0.6, now)
    noiseGain.gain.exponentialRampToValueAtTime(0.0001, now + noiseDur)
    noise.connect(noiseGain).connect(ctx.destination)
    noise.start(now)
    noise.stop(now + noiseDur)
    return true
  } catch {
    return false
  }
}
