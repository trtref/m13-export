/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.RULE57.D7-D — Telemetry sample downsampler for render layers.
 *
 * The Stage 4 visualisations (Cesium globe, Plotly charts, Three.js
 * Cinema) all consume the full `sim.telemetry.samples` array. When the
 * operator dials `history_min_dt` down to 1 ms (the `audience: expert`
 * minimum in `RunRequest.history_min_dt`) on a 200 s run, each panel
 * receives **200 000 points × N traces**:
 *
 *   • Plotly: ~1 M points across 5 panels → > 4 GB JS heap, 1-2 FPS
 *   • Cesium: 200 000-vertex polyline → 60 → 5 FPS, billboard lag
 *   • Three.js: 200 000-point trail buffer → GL_OUT_OF_MEMORY
 *
 * Pre-fix none of the renderers capped the input. The downsampler is
 * a SHARED renderer-side helper (Rule #23) that:
 *
 *   1. **Preserves operationally critical indices** — `apogeeIndex`,
 *      `maxQIndex`, and the last sample (impact) are ALWAYS kept so
 *      the «Jump to peak» UX + the impact pin land on real data.
 *
 *   2. **Stride-samples the rest** — every Nth sample is kept where N
 *      = ⌈samples.length / (maxPoints - keptIndices.length)⌉.
 *
 *   3. **Never reorders** — the output is monotonic in time so a
 *      polyline / line trace remains valid.
 *
 *   4. **Returns the original array unchanged when no cap needed** —
 *      same reference (bit-exact, no copy) so existing fixtures
 *      that compare by reference identity pass through (Rule #20).
 *
 *   5. **Is PURE** — same inputs ⇒ same output, no RNG, no side
 *      effect (Rule #20). The renderer can re-downsample on every
 *      animation frame without state drift.
 *
 * @req SR-DSN-DOWNSAMPLE-001 J-R7.RULE57.D7-D
 */

/**
 * Recommended caps per render layer — tuned for "smooth 60 FPS on a
 * mid-range laptop" + "no perceived loss of resolution on a 1080p
 * canvas". Operators with high-resolution displays can override via
 * the optional `maxPoints` parameter, but the defaults are the
 * documented Rule #36 honest values: the canvas literally cannot
 * resolve more than these many distinct points horizontally on a
 * standard scrubber.
 *
 * | Layer        | Cap     | Rationale                                              |
 * |--------------|---------|--------------------------------------------------------|
 * | Plotly       | 10 000  | scattergl GPU path stays smooth; ~3 ms paint per panel |
 * | Cesium poly  | 20 000  | polyline > 20 K vertices starts dropping FPS on M1     |
 * | Three.js trail | 5 000 | BufferGeometry update budget ≤ 5 ms at 60 FPS          |
 */
export const RENDER_CAPS = {
  plotly: 10_000,
  cesiumPolyline: 20_000,
  cesiumPositions: 20_000, // alias — same budget
  threeTrail: 5_000,
} as const

export type RenderCapKey = keyof typeof RENDER_CAPS

/**
 * Mandatory indices the downsampler ALWAYS keeps when reducing the
 * sample stream. The operator's "Jump to peak" + impact-pin UX land
 * on these indices specifically; dropping them would teleport the
 * scrubber to a neighbouring tick.
 */
export interface RequiredSampleIndices {
  /** First valid sample (launch). Always 0 unless the run was empty. */
  launch?: number
  /** Apogee — `meta.apogeeIndex` from `mapRunResponse`. */
  apogee?: number
  /** Max-Q — `meta.maxQIndex` from `mapRunResponse`. */
  maxQ?: number
  /**
   * Rule #91 (J-EXPERT-D7.RULE91, 2026-06-05) — F-EXPERT-D7 closure.
   *
   * Stage-transition indices (cold-stage separation, fairing/drop-tank,
   * multi-stage ignition + burnout, pulse boundaries, dual-thrust
   * boost→sustain step). Computed by `detectStageEvents` in
   * `stageEventDetection.ts` from the snapshot stream's mass + thrust
   * discontinuities. Pre-Rule-91 the downsampler kept ONLY the 4
   * scalars below (launch / apogee / maxQ / impact); a multi-stage
   * ZO_n run's stage-2 ignition spike (0 → 80 kN in one tick) would
   * land between stride boundaries and the Plotly chart rendered a
   * smooth ramp where the real run had a discontinuity.
   *
   * The downsampler treats every index here the same as the 4
   * scalars: pinned through the stride sweep, reserved a slot in
   * the kept-set, never silently dropped to make room for stride
   * samples. The chart layer (Page 4.2 Plotly, Page 4.3 Cesium) draws
   * a labeled vertical marker at each pinned index so the discontinuity
   * is visible even on a 10 K-cap downsample.
   *
   * Optional + readonly: legacy callers that don't supply this field
   * keep their pre-Rule-91 behaviour bit-exact (Rule #20 determinism).
   *
   * @req SR-RULE91-001 Rule #91
   */
  stageEvents?: ReadonlyArray<number>
  /** Impact / last sample. Defaults to `samples.length - 1`. */
  impact?: number
}

/**
 * Downsample a sample array to at most `maxPoints` while preserving
 * the indices the operator UX depends on.
 *
 * Returns the SAME array reference when `samples.length <= maxPoints`
 * (no copy, no cost — Rule #20 backward-compat for fixtures + Rule #26
 * bounded execution per render frame).
 *
 * The output is monotonically ordered by index (no reordering), every
 * `must.*` index that exists in the input survives, and the gaps
 * between kept samples are as uniform as the constraint set allows.
 *
 * @param samples   The full sample stream (any object with sortable indices).
 * @param maxPoints Upper bound on the returned array length (must be ≥ 2).
 * @param must      Indices that MUST appear in the output if they exist.
 */
export function downsampleSamples<T>(
  samples: ReadonlyArray<T>,
  maxPoints: number,
  must: RequiredSampleIndices = {},
): ReadonlyArray<T> {
  if (maxPoints < 2 || !Number.isFinite(maxPoints)) {
    // A cap below 2 has no meaningful "polyline" semantics; pass-
    // through so the renderer surfaces the degenerate run instead of
    // silently dropping every sample (Rule #36 honest fallback —
    // never fabricate a 1-point downsample).
    return samples
  }
  if (samples.length <= maxPoints) return samples

  const n = samples.length
  // Collect the mandatory indices, dropping invalid / out-of-range
  // ones (Rule #12 NaN/-1 guard — never trust meta blindly).
  const mustSet = new Set<number>()
  for (const i of [must.launch, must.apogee, must.maxQ, must.impact]) {
    if (typeof i === 'number' && Number.isInteger(i) && i >= 0 && i < n) {
      mustSet.add(i)
    }
  }
  // Rule #91 (J-EXPERT-D7.RULE91) — stage-transition indices. Treated
  // the SAME as the 4 named scalars above: pinned through the stride
  // sweep so a multi-stage ZO_n run's stage-2 ignition spike (0 →
  // 80 kN in one tick) lands in the 10 K-cap output instead of
  // disappearing into a stride boundary. The same NaN/-1 guard
  // applies — never trust the caller's array blindly.
  if (must.stageEvents) {
    for (const i of must.stageEvents) {
      if (typeof i === 'number' && Number.isInteger(i) && i >= 0 && i < n) {
        mustSet.add(i)
      }
    }
  }
  // Always keep first + last so a polyline starts at launch + ends at
  // the last sample even if `must` was empty.
  mustSet.add(0)
  mustSet.add(n - 1)

  // Stride for the non-mandatory body. Reserve slots for mandatory
  // indices so the stride-sampled count + mandatory count ≤ maxPoints.
  const reserved = mustSet.size
  const stridePoints = Math.max(0, maxPoints - reserved)
  const stride = stridePoints > 0 ? Math.max(1, Math.ceil(n / stridePoints)) : n

  const kept = new Set<number>(mustSet)
  for (let i = 0; i < n; i += stride) {
    kept.add(i)
    if (kept.size >= maxPoints) break
  }

  const indices = Array.from(kept).sort((a, b) => a - b)
  // If the stride pushed us slightly over (e.g. mandatory indices
  // landed on a stride boundary so the dedup count is ≤ maxPoints
  // anyway), keep the full set. If we somehow accumulated more than
  // maxPoints (impossible with the stride formula, but defensive),
  // bias toward mandatory + evenly-distributed survivors.
  if (indices.length <= maxPoints) {
    return indices.map((i) => samples[i])
  }
  const ratio = (indices.length - 1) / (maxPoints - 1)
  const out: T[] = []
  for (let k = 0; k < maxPoints; k++) {
    const idx = indices[Math.round(k * ratio)]
    if (idx != null) out.push(samples[idx])
  }
  return out
}

/**
 * Render-cap-aware convenience: pick `maxPoints` from the canonical
 * `RENDER_CAPS` table by layer name.
 */
export function downsampleForLayer<T>(
  samples: ReadonlyArray<T>,
  layer: RenderCapKey,
  must: RequiredSampleIndices = {},
): ReadonlyArray<T> {
  return downsampleSamples(samples, RENDER_CAPS[layer], must)
}
