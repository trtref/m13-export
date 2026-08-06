// SPDX-License-Identifier: Apache-2.0
//
// Telemetry sample-index lookup helpers.
//
// @file
// Shared scrubber-index resolver used by Page 4.2 Charts + Page 4.3 Map +
// Page 4.4 Cinema. Replaces hardcoded `Math.round(t / 0.05)` (Finding #6,
// J-R7.FINDING6 2026-06-04) which silently drifted whenever a run used
// `history_min_dt != 0.05` (RunRequest field, `audience: expert`).
//
// Root cause (Rule #15): the frontend hardcoded a sample spacing it did not
// own. The actual spacing is data-driven (`samples[i].t`); the lookup must
// be sample-driven too — not arithmetic on a hardcoded denominator. A run
// launched at `history_min_dt: 0.1` would have made the index drift by
// 2× silently — scrubber-readout sample, Cesium marker, Cinema
// interpolation, and trail-emission catch-up would all have misaligned.
//
// Pre-fix sites (8 across 3 pages):
//   Page42Charts.vue:197 (Math.round(scrubberT / 0.05))
//   Page42Charts.vue:269 (step="0.05")
//   Page43Map.vue:167    (Math.round(scrubberT / 0.05))
//   Page43Map.vue:205    (Math.round(scrubberT / 0.05))
//   Page43Map.vue:294    (step="0.05")
//   Page44Cinema.vue:182 (t / 0.05 with lerp interpolation)
//   Page44Cinema.vue:508 (Math.round(scrubberT / 0.05))
//   Page44Cinema.vue:1065 (step="0.05")
//
// @req Rule #14 schema parity (UI lookup vs backend `history_min_dt`)
// @req Rule #15 root-cause (no band-aid: 8 sites \u2192 one helper, one slider attr)
// @req Rule #16 runtime reach (scrubber respects the run's actual spacing)
// @req Rule #20 determinism (same scrubberT + same samples \u2192 same index)
// @req Rule #23 reusability (one resolver, 3 consumer pages, 8 call sites)
// @req Rule #25 self-documenting (`_s` unit suffix, named bounds)

/**
 * Find the index of the sample whose `t` is closest to `targetT_s`.
 *
 * Uses binary search so it remains O(log N) for the long histories common
 * to multi-stage runs (10k+ samples). Robust to non-uniform spacing
 * (e.g. variable-step integrator output, post-separation re-sampling).
 *
 * Clamps to [0, samples.length - 1]. Returns 0 for empty input.
 *
 * @param samples chronologically ordered telemetry (ascending `t`)
 * @param targetT_s scrubber position in seconds
 * @returns index of the nearest sample
 */
export function closestSampleIndex(
  samples: ReadonlyArray<{ t: number }>,
  targetT_s: number,
): number {
  if (samples.length === 0) return 0
  if (samples.length === 1) return 0
  // Rule #12 — NaN/non-finite scrubber position falls back to t=0
  // deterministically instead of letting NaN propagate through the
  // `<=` comparisons (NaN comparisons always return false, which would
  // otherwise leak whichever sample the bisection landed on by accident).
  if (!Number.isFinite(targetT_s)) return 0
  if (targetT_s <= samples[0].t) return 0
  if (targetT_s >= samples[samples.length - 1].t) return samples.length - 1
  let lo = 0
  let hi = samples.length - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >>> 1
    if (samples[mid].t <= targetT_s) lo = mid
    else hi = mid
  }
  // lo and hi bracket targetT_s — pick whichever sample is closer.
  return targetT_s - samples[lo].t <= samples[hi].t - targetT_s ? lo : hi
}

/**
 * Find the bracketing index pair `{i0, i1}` plus interpolation fraction
 * `frac \u2208 [0, 1]` for `targetT_s`. Used by Page 4.4 Cinema's `lerp`
 * interpolation so animations stay smooth between sample timestamps.
 *
 * Contract:
 *   - `frac == 0` \u21d2 sample at `i0` is exact (target \u2264 first.t)
 *   - `frac == 1` \u21d2 sample at `i1` is exact (target \u2265 last.t)
 *   - `i0 == i1` when samples.length < 2
 *   - Duplicate timestamps (degenerate at stage separation) \u2192 frac=0
 *
 * @param samples chronologically ordered telemetry (ascending `t`)
 * @param targetT_s scrubber position in seconds
 */
export function bracketSampleIndices(
  samples: ReadonlyArray<{ t: number }>,
  targetT_s: number,
): { i0: number; i1: number; frac: number } {
  if (samples.length === 0) return { i0: 0, i1: 0, frac: 0 }
  if (samples.length === 1) return { i0: 0, i1: 0, frac: 0 }
  // Rule #12 — NaN/non-finite scrubber position falls back to the
  // leading pair (frac=0) so the consumer renders the start of the run
  // instead of an interpolated nondeterministic position.
  if (!Number.isFinite(targetT_s)) return { i0: 0, i1: 1, frac: 0 }
  if (targetT_s <= samples[0].t) return { i0: 0, i1: 1, frac: 0 }
  if (targetT_s >= samples[samples.length - 1].t) {
    const last = samples.length - 1
    return { i0: last - 1, i1: last, frac: 1 }
  }
  let lo = 0
  let hi = samples.length - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >>> 1
    if (samples[mid].t <= targetT_s) lo = mid
    else hi = mid
  }
  const dt = samples[hi].t - samples[lo].t
  // Guard divide-by-zero on duplicate-timestamp samples (degenerate but
  // possible at separation events): fall through with frac=0 (Rule #12).
  const frac = dt > 0 ? (targetT_s - samples[lo].t) / dt : 0
  return { i0: lo, i1: hi, frac: Math.max(0, Math.min(1, frac)) }
}

/**
 * Derive the typical sample spacing (s) from the first two timestamps.
 *
 * Falls back to 0.05 (the Pydantic default for `RunRequest.history_min_dt`)
 * when there are fewer than 2 samples — keeps mock-preview UX bit-exact
 * (Rule #20 determinism, no surprise change for callers with single-tick
 * data). The result is suitable for `<input type="range" :step>` so the
 * slider snaps to sample boundaries instead of drifting between them.
 *
 * @param samples chronologically ordered telemetry (ascending `t`)
 * @returns dt_history_s (clamped to a sane minimum of 1e-4 s)
 */
export function deriveDtHistorySec(
  samples: ReadonlyArray<{ t: number }>,
): number {
  const FALLBACK_S = 0.05
  if (samples.length < 2) return FALLBACK_S
  const dt = samples[1].t - samples[0].t
  return dt > 1e-4 ? dt : FALLBACK_S
}
