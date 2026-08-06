// SPDX-License-Identifier: Apache-2.0
// web/src/lib/gncTerminalMetrics.ts
//
// J-GNC-SURFACE (Work A) — pure extraction helpers for the terminal-
// guidance curves the Live Lab did not yet draw. Every field consumed
// here is ALREADY on the wire (`GncGuidanceTraceOut`, schemas.py:6135)
// and mirrored in `GncTraceSample.guidance` (mock-telemetry.ts) — this
// module only PROJECTS it into plot-ready `{t, v}` series so the panel
// (`GncLiveComparisonPanel.vue`) can overlay reference + current traces
// with its existing `pairedTraces` machinery (Rule #16 — the consumer
// was the gap, not the compute; Rule #23 — reuse the draw helpers).
//
// Pure by construction (samples in → series out, no store, no Plotly) so
// the adversarial suite (Rule #57) can drive NaN / empty / single-sample
// cases without mounting the 3600-line panel (Rule #59 test-the-tester).
//
// Units: the wire carries SI (rad/s for LOS rate, m for ZEM, m/s for
// closing speed, s for time-to-go). These helpers return the raw wire
// value; the panel applies the operator-facing unit conversion at the
// draw site (Rule #25 + #94 — deg/s, km, s labelled per axis) so the
// conversion lives once, next to the axis title.
//
// @req Rule #16 Rule #23 Rule #36 Rule #38 Rule #57 Rule #59
import type {
  GncTraceSample,
  GncTraceVec3,
  GuidanceProgramEffective,
} from "@/lib/mock-telemetry";

/** Plot-ready paired arrays: `t[i]` is the sim-time of `v[i]`. */
export interface XySeries {
  t: number[];
  v: number[];
}

/** Euclidean norm of a NED 3-vector. Guards against a short/absent
 *  vector so a partial wire sample never throws (Rule #13). */
export function vec3Norm(vec: GncTraceVec3 | null | undefined): number {
  if (!vec || vec.length < 3) return Number.NaN;
  return Math.hypot(vec[0], vec[1], vec[2]);
}

/**
 * ‖ZEM‖(t) — zero-effort-miss magnitude from the OPN diagnostics. Only
 * ticks that carry `has_opn_diagnostics` AND a finite 3-vector
 * contribute — a tick without OPN diagnostics is skipped, never
 * rendered as a fabricated zero (Rule #36). ZEM is the terminal-quality
 * predictor: it must collapse toward the miss distance near intercept
 * (Zarchan Ch.3 CPA).
 */
export function zemNormSeries(samples: readonly GncTraceSample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    const g = s.guidance;
    if (!g || !g.has_opn_diagnostics) continue;
    const norm = vec3Norm(g.opn_zem);
    if (!Number.isFinite(norm)) continue;
    t.push(s.t);
    v.push(norm);
  }
  return { t, v };
}

/**
 * ‖LOS-rate‖(t) — line-of-sight angular-rate magnitude (rad/s). The core
 * PN observable: it should fade toward zero on a well-guided intercept
 * (Zarchan Ch.2). Only ticks with `has_los_los_rate` contribute.
 */
export function losRateNormSeries(samples: readonly GncTraceSample[]): XySeries {
  const t: number[] = [];
  const v: number[] = [];
  for (const s of samples) {
    const g = s.guidance;
    if (!g || !g.has_los_los_rate) continue;
    const norm = vec3Norm(g.los_los_rate);
    if (!Number.isFinite(norm)) continue;
    t.push(s.t);
    v.push(norm);
  }
  return { t, v };
}

/** True when ANY sample flagged augmented-PN — drives the APN/PN badge
 *  over the guidance curves (Rule #56 — the label reflects the run). */
export function isAugmentedPnRun(samples: readonly GncTraceSample[]): boolean {
  for (const s of samples) {
    if (s.guidance?.is_augmented_pn) return true;
  }
  return false;
}

/**
 * One horizontal bar of the guidance-program Gantt. `startS`/`endS`
 * bound the activation window read back from the closed-loop trace; an
 * open window (segment still active at the final tick) clamps to
 * `runEndS`. A segment whose guard phase was never reached carries
 * `activated=false` (an honest gap, never a fabricated bar — Rule #36).
 */
export interface ProgramTimelineBar {
  index: number;
  law_id: string;
  guard: string;
  /** Sim-time the sequencer activated this step (s); NaN if never activated. */
  startS: number;
  /** Sim-time the NEXT step took over, or `runEndS` if it ran to end. */
  endS: number;
  /** False when the guard phase was never reached (frozen mid-program). */
  activated: boolean;
  /** True when this step was still active at the final tick. */
  ranToEnd: boolean;
}

/**
 * Project the effective-guidance-program summary into Gantt bars. The
 * summary (`RunResponse.guidance_program_effective`, mirrored on
 * `TelemetryDataset.meta.guidanceProgramEffective`) already carries the
 * per-segment activation window; this only clamps open windows to the
 * run horizon so the last active step renders a full bar instead of a
 * zero-width sliver.
 *
 * Returns `[]` for `single_law_default` (a single passthrough / one-law
 * run has no authored program worth a Gantt — the caller hides the chart,
 * Rule #38 — we do NOT dress a non-program as a program).
 */
export function guidanceProgramTimeline(
  effective: GuidanceProgramEffective | null | undefined,
  runEndS: number,
): ProgramTimelineBar[] {
  if (!effective) return [];
  if (effective.source === "single_law_default") return [];
  const bars: ProgramTimelineBar[] = [];
  for (const seg of effective.segments) {
    const activated = seg.activated_at_s != null;
    const startS = activated ? (seg.activated_at_s as number) : Number.NaN;
    const ranToEnd = activated && seg.exited_at_s == null;
    const endS = activated
      ? (seg.exited_at_s ?? (Number.isFinite(runEndS) ? runEndS : startS))
      : Number.NaN;
    bars.push({
      index: seg.index,
      law_id: seg.law_id,
      guard: seg.guard,
      startS,
      endS,
      activated,
      ranToEnd,
    });
  }
  return bars;
}
