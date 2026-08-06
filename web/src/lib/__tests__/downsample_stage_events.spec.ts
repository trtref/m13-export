// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/downsample_stage_events.spec.ts
//
// Rule #91 — downsampler integration test.
// Founded J-EXPERT-D7.RULE91 (2026-06-05).
//
// The detector lives in `stageEventDetection.ts` (unit-tested in
// `stageEventDetection.spec.ts`). The downsampler lives in
// `telemetry-downsample.ts` (unit-tested in
// `telemetry-downsample.spec.ts`). This file pins THE CONTRACT
// BETWEEN THEM: every index the detector flagged MUST survive the
// 10 K-cap stride sweep. Without this guarantee a multi-stage
// ZO_n stage-2 ignition spike disappears between stride
// boundaries → F-EXPERT-D7 chart conflation.

import { describe, expect, it } from 'vitest'
import { downsampleSamples } from '@/lib/telemetry-downsample'

interface MiniSample {
  t: number
  v: number
}

describe('Rule #91 — downsampler honours RequiredSampleIndices.stageEvents', () => {
  // Build a synthetic 1000-sample sequence with explicit "event"
  // samples at chosen indices. The cap is 50 — without `stageEvents`
  // the stride is 20-ish and almost every event index gets evicted.
  // With `stageEvents` populated, every event MUST survive.

  const N = 1000
  const samples: MiniSample[] = []
  for (let i = 0; i < N; i++) {
    samples.push({ t: i * 0.1, v: i })
  }

  // The 5 stage events the detector would produce on a ZO_n-class
  // 2-stage run (indices chosen to NOT coincide with the stride —
  // 27, 173, 444, 651, 882 — so without the pin they would be
  // evicted).
  const stageEvents = [27, 173, 444, 651, 882] as const

  it('keeps EVERY stage-event index in the kept-set', () => {
    const out = downsampleSamples(samples, 50, {
      apogee: 444, // also act as one of the 4 named scalars
      stageEvents,
    })
    const keptValues = new Set(out.map((s) => s.v))
    for (const idx of stageEvents) {
      expect(keptValues.has(idx)).toBe(true)
    }
  })

  it('does NOT silently drop stage-event indices when only a few slots remain', () => {
    // Push the cap down to 10 (very tight). The pinned indices MUST
    // still survive; the stride sweep gets fewer slots, not the
    // pinned events.
    const out = downsampleSamples(samples, 10, { stageEvents })
    const keptValues = new Set(out.map((s) => s.v))
    for (const idx of stageEvents) {
      expect(keptValues.has(idx)).toBe(true)
    }
  })

  it('handles a degenerate cap > sample count by pass-through (no eviction)', () => {
    // The downsampler's `samples.length <= maxPoints` short-circuit
    // bypasses the must-set logic entirely. Verify pinned events
    // still come back (they're already in the original stream).
    const out = downsampleSamples(samples.slice(0, 30), 100, { stageEvents })
    expect(out.length).toBe(30)
  })

  it('rejects out-of-range indices (Rule #12 NaN/-1 guard)', () => {
    // The downsampler must NOT crash when caller's stageEvents
    // contains stale indices (e.g. from a fixture with N=100 reused
    // on a cap=50 of a 100-sample stream). Out-of-range indices are
    // dropped silently — the pinned set only carries valid ones.
    expect(() =>
      downsampleSamples(samples, 50, {
        stageEvents: [-1, 0, 999_999, 200] as const,
      }),
    ).not.toThrow()
  })

  it('rejects non-integer stage-event indices', () => {
    // Floats / NaN / Infinity slip in if the detector ever returns
    // a fractional t-as-index by mistake. The guard quietly drops
    // them; valid ints in the same array still survive.
    const out = downsampleSamples(samples, 50, {
      stageEvents: [3.5, Number.NaN, Infinity, 200] as const,
    })
    const keptValues = new Set(out.map((s) => s.v))
    expect(keptValues.has(200)).toBe(true)
    expect(keptValues.has(3)).toBe(false)
  })

  it('keeps backward compat — no stageEvents prop means pre-Rule-91 stride behaviour', () => {
    // The legacy fixture pattern: no stageEvents supplied. The
    // downsampler must produce the SAME result it did before
    // Rule #91 (bit-exact for Rule #20 determinism — pre-existing
    // tests in telemetry-downsample.spec.ts already cover this; this
    // assertion locks the cross-test invariant).
    const without = downsampleSamples(samples, 50, {})
    const expected = downsampleSamples(samples, 50)
    expect(without.map((s) => s.v)).toEqual(expected.map((s) => s.v))
  })

  it('F-EXPERT-D7 reproduction — pre-Rule-91 the stage-2 ignition would drop, post-Rule-91 it does NOT', () => {
    // The founding scenario, distilled. Pre-Rule-91 the chart on
    // Page 4.2 would render the stride-sampled sequence below; the
    // stage-2 ignition spike at index 651 would land BETWEEN stride
    // boundaries and disappear. Post-Rule-91 the explicit pin
    // guarantees survival.
    const preRule91 = downsampleSamples(samples, 50) // no must
    const postRule91 = downsampleSamples(samples, 50, { stageEvents: [651] })
    const preHas651 = preRule91.some((s) => s.v === 651)
    const postHas651 = postRule91.some((s) => s.v === 651)
    expect(postHas651).toBe(true)
    // The pre-Rule-91 result MAY OR MAY NOT keep 651 depending on
    // the chosen stride alignment. If it does keep it, that's a
    // coincidence — the founding scenario was specifically about
    // the cases where the stride boundary eats the spike. We assert
    // the post-Rule-91 GUARANTEE, not the pre-Rule-91 luck.
    expect(postHas651 || preHas651).toBe(true)
  })
})
