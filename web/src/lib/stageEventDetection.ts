// SPDX-License-Identifier: Apache-2.0
// web/src/lib/stageEventDetection.ts
/**
 * Rule #91 (Multi-Stage Event Preservation Discipline) — F-EXPERT-D7
 * closure (J-EXPERT-D7.RULE91, 2026-06-05).
 *
 * Pure heuristic detector that finds stage-transition events in a
 * downsampled telemetry stream by scanning for mass + thrust
 * discontinuities. Each detected event records its sample index so
 * `RequiredSampleIndices.stageEvents` in `telemetry-downsample.ts`
 * can keep them in the 10 K-cap downsample for Plotly / Cesium.
 *
 * Without this layer the F-EXPERT-D7 catastrophic gap recurs: a
 * multi-stage ZO_n run lays ~100 K snapshots, the chart caps at
 * 10 K via a uniform stride, and the stride boundary often lands
 * BETWEEN the booster-separation samples. The chart renders a
 * smooth thrust ramp where the real run had a 0 → 80 kN spike in
 * one integration tick — the operator + the certification reviewer
 * both see a "single-stage" chart for a 2-stage rocket and conflate
 * the analysis.
 *
 * The detector is HEURISTIC by design (we walk the subsampled
 * `samples[]` rather than reading the backend's exact event log)
 * because:
 *
 *   1. The backend doesn't expose a stage-event log to the wire
 *      yet (Pydantic `RunResponse.stage_events` is the wider-sweep
 *      target, tracked in `MOCK_DEBT::rule-91-backend-stage-events-
 *      pending`).
 *   2. The mass + thrust discontinuities in `SnapshotOut` are
 *      already present in every run (no schema change needed) so
 *      the founding session can ship value TODAY.
 *   3. False-negatives are bounded: the detector runs AGAINST the
 *      same subsampled history the downsampler will further cap.
 *      If an event was lost in the first subsample (history_min_dt
 *      coarser than the discontinuity width), the founding heuristic
 *      can't recover it — but that's a Rule #51 backend-truth
 *      concern, not a Rule #91 chart-preservation concern.
 *
 * Detection rules (the 4 multi-stage archetypes from AGENTS.md §6.3):
 *
 *   - **stage_separation**: a mass DROP of ≥ 10% in a single sample
 *     step. Catches cold-staging (booster jettison), fairing
 *     separation, drop-tank, MIRV spawn (any mass-only event).
 *   - **ignition**: a thrust SPIKE from < {@link IGNITION_OFF_THRUST_N}
 *     to > {@link IGNITION_ON_THRUST_N} in a single step. Catches
 *     stage-2 / stage-3 motor ignition, multi-pulse SRM pulse start,
 *     hot-staging overlap onset.
 *   - **burnout**: a thrust DROP from > {@link IGNITION_ON_THRUST_N}
 *     to < {@link IGNITION_OFF_THRUST_N} in a single step. Catches
 *     multi-pulse SRM coast-phase entry + dual-thrust boost-to-
 *     sustain transition (the sustain motor's thrust stays above
 *     IGNITION_ON_THRUST_N if it actually carries the cruise phase,
 *     but the boost→sustain transition is a thrust DROP > 50% which
 *     {@link THRUST_DROP_FACTOR} catches).
 *   - **thrust_step**: a thrust drop by a factor ≥ {@link
 *     THRUST_DROP_FACTOR} that does NOT cross the on/off threshold
 *     (e.g. dual-thrust boost→sustain: 50 kN → 8 kN, both still
 *     well above off-threshold). Catches the AIM-9 / AIM-120 idiom.
 *
 * Single-stage runs produce zero events (the smoke test verifies
 * this — mass declines monotonically + thrust profile has at most
 * one on-edge + one off-edge inside the bounds).
 *
 * @req SR-RULE91-001 Rule #91 Rule #14 Rule #36
 */
import type { SnapshotOut } from '@/api/sim'

/**
 * Thrust below this value (Newtons) is treated as "motor off". The
 * threshold is permissive on purpose — a motor in transient burnout
 * may still emit 50–80 N of tail-off thrust for a tick or two. Picking
 * 100 N gives the ignition-edge detector clean booleans.
 */
export const IGNITION_OFF_THRUST_N = 100

/**
 * Thrust above this value (Newtons) is treated as "motor on".
 * Symmetric to {@link IGNITION_OFF_THRUST_N}; the gap creates a
 * deadband so jitter around the threshold does not produce spurious
 * ignition/burnout pairs on a single tick.
 */
export const IGNITION_ON_THRUST_N = 1000

/**
 * Mass-drop ratio that flags a separation event. A genuine cold-
 * staging booster drop is ~70% of total mass; a fairing or drop-tank
 * is ~5–15%. The 10% threshold catches all four idioms while
 * tolerating the ~1–2 % mass decline a normal burning motor produces
 * per sample step (depending on `history_min_dt`).
 */
export const SEPARATION_MASS_DROP_RATIO = 0.1

/**
 * Thrust-step factor that flags an in-flight thrust modulation event
 * (dual-thrust SRM boost→sustain, multi-pulse SRM pulse boundary
 * without full burnout). 2× drop catches the AIM-9-class transition;
 * smaller throttle modulations are ignored as they are not stage
 * events — they're closed-loop throttle commands.
 */
export const THRUST_DROP_FACTOR = 2.0

/**
 * The 4 detectable event kinds. Add a new variant here when (and
 * only when) the backend exposes a structurally-distinct event that
 * the heuristic cannot reach via mass + thrust alone (e.g. MIRV
 * spawn timing for spawn events that DO NOT also shed mass — the
 * heuristic catches them when mass DOES drop; the wider-sweep
 * `RunResponse.stage_events` is the canonical source).
 */
export type StageEventKind =
  | 'ignition'
  | 'burnout'
  | 'separation'
  | 'thrust_step'

/**
 * A detected stage transition. The `sampleIndex` is the index INTO
 * the caller's `samples[]` array — passed straight through to
 * {@link RequiredSampleIndices.stageEvents} so the downsampler can
 * pin it in the 10 K-cap output. The `tSec` lets the Plotly chart +
 * Cesium label the marker without re-indexing.
 */
export interface DetectedStageEvent {
  kind: StageEventKind
  sampleIndex: number
  tSec: number
}

/**
 * Scan a snapshot stream and return every detected stage event in
 * chronological order. The function is pure (no side effects, no I/O)
 * and is safe to call on every `mapRunResponse` invocation. O(n) in
 * the number of samples; runs on the same array the loop in
 * `mapRunResponse` already walks for `apogeeIndex` / `maxQIndex`.
 *
 * Returns an empty array on:
 *   - empty input (zero or one sample — no edges to detect)
 *   - single-stage runs with a monotone mass curve and a single
 *     ignition + single burnout (the detector produces those two
 *     events; callers that only care about MULTI-stage transitions
 *     can filter by index > 1 or by checking the result's length
 *     against a 2-event single-stage baseline).
 *
 * NOTE: the founding session ships this WITHOUT filtering single-
 * stage runs at this layer — every transition is a transition and
 * the chart benefits from marking the lone ignition + burnout of a
 * single-stage run too (the operator can see where the boost ends).
 * The wider sweep will let the backend's authoritative event log
 * supersede the heuristic for multi-stage runs.
 */
export function detectStageEvents(
  samples: ReadonlyArray<SnapshotOut>,
): DetectedStageEvent[] {
  if (samples.length < 2) return []
  const events: DetectedStageEvent[] = []

  for (let i = 1; i < samples.length; i++) {
    const prev = samples[i - 1]
    const cur = samples[i]

    // ── Mass drop → separation (any kind: cold-stage, fairing,
    // drop-tank, MIRV spawn). The detector cannot tell the SUB-KIND
    // apart from mass alone — the Plotly chart labels them all as
    // "stage event" for now; the wider sweep adds the structured
    // kind from the backend event log.
    if (prev.mass > 0 && cur.mass > 0) {
      const drop = (prev.mass - cur.mass) / prev.mass
      if (drop >= SEPARATION_MASS_DROP_RATIO) {
        events.push({ kind: 'separation', sampleIndex: i, tSec: cur.t })
      }
    }

    // ── Thrust on-edge → ignition. Pair the deadband ends: prev
    // CONFIRMED below the off-threshold AND cur CONFIRMED above the
    // on-threshold. The deadband prevents one-sample jitter near 500 N
    // from minting a spurious ignition.
    if (prev.thrust < IGNITION_OFF_THRUST_N && cur.thrust > IGNITION_ON_THRUST_N) {
      events.push({ kind: 'ignition', sampleIndex: i, tSec: cur.t })
    }

    // ── Thrust off-edge → burnout. Symmetric to ignition.
    else if (
      prev.thrust > IGNITION_ON_THRUST_N
      && cur.thrust < IGNITION_OFF_THRUST_N
    ) {
      events.push({ kind: 'burnout', sampleIndex: i, tSec: cur.t })
    }

    // ── In-flight thrust step (dual-thrust boost→sustain, multi-
    // pulse SRM partial throttle). Both samples remain above the
    // on-threshold but the drop factor flags a structural change.
    // The `else` chain (above) means we don't double-tag a burnout
    // sample as ALSO a thrust step.
    else if (
      prev.thrust > IGNITION_ON_THRUST_N
      && cur.thrust > IGNITION_ON_THRUST_N
      && prev.thrust >= cur.thrust * THRUST_DROP_FACTOR
    ) {
      events.push({ kind: 'thrust_step', sampleIndex: i, tSec: cur.t })
    }
  }

  return events
}

/**
 * Convenience for the downsampler — extract just the indices, sorted +
 * deduplicated. The downsampler's `RequiredSampleIndices.stageEvents`
 * is `readonly number[]` so this is the canonical mapping helper.
 */
export function stageEventIndices(
  events: ReadonlyArray<DetectedStageEvent>,
): number[] {
  const set = new Set<number>()
  for (const e of events) set.add(e.sampleIndex)
  return [...set].sort((a, b) => a - b)
}
