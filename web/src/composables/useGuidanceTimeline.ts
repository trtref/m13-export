// SPDX-License-Identifier: Apache-2.0
// web/src/composables/useGuidanceTimeline.ts
//
// GUIDANCE_ANALYSIS_COLOCATION_PLAN §2e / Phase B (Rule #106 closure) —
// resolves the operator's authored guidance program against the last live
// run into a per-segment timeline the Guidance Analysis panel + the flight
// canvas markers consume.
//
// Timing source priority (Rule #23 — the backend already computed it):
//   1. `meta.guidanceProgramEffective.segments[].activated_at_s/exited_at_s`
//      (RunResponse.guidance_program_effective — backend truth, no parsing).
//   2. Legacy fallback: `gncTrace[t].guidance.mode` transitions (older run
//      payloads without the effective summary).
//
// Pure by construction: `resolveGuidanceTimeline(program, dataset)` is a
// deterministic function of its inputs (Rule #20 — no RNG / no wall clock),
// unit-testable without mounting anything. The composable wrapper adds the
// `selectedIndex` ref + the provide/inject singleton plumbing (§2e — the
// panel AND the canvas markers share one instance from GncFlowView).
//
// @req Rule #20 Rule #23 Rule #36 Rule #94 Rule #106
import {
  computed,
  ref,
  watch,
  type ComputedRef,
  type InjectionKey,
  type Ref,
} from "vue";

import type {
  GncTraceSample,
  GuidanceProgramEffective,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";
import type { GuidancePhase } from "@/types/gnc";

/** PN-family law ids (mirrors the buildCurrentRequest gating set —
 *  gnc_factories.py union: pn / apn / pn-biased / optimal-pn). */
export const PN_FAMILY_LAW_IDS: ReadonlySet<string> = new Set([
  "pn",
  "apn",
  "optimal-pn",
  "pn-biased",
]);

export interface ResolvedSegment {
  index: number;
  lawId: string;
  guard: string;
  guardValue: number | null;
  /** Sim-time the sequencer activated this step (s); null = no run yet OR
   *  the segment was never reached (Rule #36 — honest gap, no fabricated 0). */
  tStart: number | null;
  tEnd: number | null;
  durationS: number | null;
  /** True when this is the last segment of the program. */
  isTerminal: boolean;
  /** True when the last run actually activated this segment. */
  activated: boolean;
  /** GNC trace samples inside [tStart, tEnd]. Empty when no run / not reached. */
  traceSlice: GncTraceSample[];
  /** Telemetry samples (alt/speed/pitch) inside [tStart, tEnd]. */
  telemetrySlice: TelemetrySample[];
}

export interface ResolvedTimelineData {
  segments: ResolvedSegment[];
  hasRun: boolean;
  /** Provenance of the effective program; null when no run / legacy payload. */
  source: "authored" | "template" | "single_law_default" | null;
  totalFlightTimeS: number | null;
  /** True when a technical failure made the run unreliable before its horizon;
   *  later segments honestly show "not reached" (Rule #36). */
  runFailed: boolean;
}

/** Lower-bound binary search over an ascending-`t` array: first index with
 *  `arr[i].t >= tMin`. Deterministic, O(log n). */
function lowerBound<T extends { t: number }>(
  arr: readonly T[],
  tMin: number,
): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid]!.t < tMin) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** Upper-bound binary search: first index with `arr[i].t > tMax`. */
function upperBound<T extends { t: number }>(
  arr: readonly T[],
  tMax: number,
): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid]!.t <= tMax) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function sliceByTime<T extends { t: number }>(
  arr: readonly T[] | null | undefined,
  tStart: number | null,
  tEnd: number | null,
): T[] {
  if (!arr || arr.length === 0 || tStart === null) return [];
  const hi = tEnd === null ? arr.length : upperBound(arr, tEnd);
  const lo = lowerBound(arr, tStart);
  if (lo >= hi) return [];
  return arr.slice(lo, hi);
}

interface SegmentWindow {
  tStart: number | null;
  tEnd: number | null;
  activated: boolean;
}

/** Timing windows from the backend's effective-program summary (primary
 *  source — `activated_at_s` / `exited_at_s` are backend-computed truth). */
function windowsFromEffective(
  effective: GuidanceProgramEffective,
  segmentCount: number,
  runEndS: number | null,
): SegmentWindow[] {
  const out: SegmentWindow[] = [];
  for (let i = 0; i < segmentCount; i += 1) {
    const eff = effective.segments.find((s) => s.index === i);
    if (!eff || eff.activated_at_s == null) {
      out.push({ tStart: null, tEnd: null, activated: false });
      continue;
    }
    const tStart = eff.activated_at_s;
    const tEnd = eff.exited_at_s ?? runEndS;
    out.push({ tStart, tEnd, activated: true });
  }
  return out;
}

/** Legacy fallback: parse `gncTrace[t].guidance.mode` transitions (the mode
 *  value is the active segment index). Only used when the run payload
 *  predates `guidance_program_effective`. */
function windowsFromModeTransitions(
  trace: readonly GncTraceSample[],
  segmentCount: number,
  runEndS: number | null,
): SegmentWindow[] {
  const firstSeen = new Map<number, number>();
  const lastSeen = new Map<number, number>();
  for (const s of trace) {
    const mode = s.guidance?.mode;
    if (typeof mode !== "number" || !Number.isFinite(mode)) continue;
    if (!firstSeen.has(mode)) firstSeen.set(mode, s.t);
    lastSeen.set(mode, s.t);
  }
  const out: SegmentWindow[] = [];
  for (let i = 0; i < segmentCount; i += 1) {
    const tStart = firstSeen.get(i);
    if (tStart === undefined) {
      out.push({ tStart: null, tEnd: null, activated: false });
      continue;
    }
    // Exit = the NEXT activated segment's start; the final active segment
    // clamps to the run horizon.
    let tEnd: number | null = null;
    for (let j = i + 1; j < segmentCount; j += 1) {
      const nextStart = firstSeen.get(j);
      if (nextStart !== undefined) {
        tEnd = nextStart;
        break;
      }
    }
    if (tEnd === null) tEnd = runEndS ?? lastSeen.get(i) ?? null;
    out.push({ tStart, tEnd, activated: true });
  }
  return out;
}

/**
 * Pure resolution: authored program + run dataset → per-segment timeline.
 * Deterministic (Rule #20): same inputs → same output, no hidden state.
 */
export function resolveGuidanceTimeline(
  program: readonly GuidancePhase[] | undefined | null,
  dataset: TelemetryDataset | null,
): ResolvedTimelineData {
  const effective = dataset?.meta.guidanceProgramEffective ?? null;
  const trace = dataset?.gncTrace ?? null;
  const samples = dataset?.samples ?? null;
  const hasRun = dataset !== null;
  const runFailed = dataset?.meta.reliable === false;
  const totalFlightTimeS = dataset
    ? Number.isFinite(dataset.meta.flight_time_s)
      ? dataset.meta.flight_time_s
      : (dataset.meta.durationSec ?? null)
    : null;
  const runEndS =
    totalFlightTimeS ??
    (samples && samples.length > 0 ? samples[samples.length - 1]!.t : null);

  // Authored program is the primary surface; when the draft has none but the
  // run derived one (template / single_law_default), show the runtime truth.
  const authored: readonly GuidancePhase[] =
    program && program.length > 0
      ? program
      : (effective?.segments ?? []).map((s) => ({
          lawId: s.law_id as GuidancePhase["lawId"],
          guard: s.guard as GuidancePhase["guard"],
          guardValue: s.guard_value,
        }));

  if (authored.length === 0) {
    return {
      segments: [],
      hasRun,
      source: effective?.source ?? null,
      totalFlightTimeS,
      runFailed,
    };
  }

  // Timing windows: effective summary first, mode-transition fallback second.
  // Enrichment only applies when the run's law ids agree with the authored
  // program at each index — a draft edited AFTER the run must not wear the
  // stale run's timings (Rule #73 identity binding).
  let windows: SegmentWindow[];
  const lawsMatch =
    effective !== null &&
    authored.every((seg, i) => {
      const eff = effective.segments.find((s) => s.index === i);
      return eff === undefined || eff.law_id === seg.lawId;
    });
  if (effective && lawsMatch) {
    windows = windowsFromEffective(effective, authored.length, runEndS);
  } else if (effective && !lawsMatch) {
    windows = authored.map(() => ({
      tStart: null,
      tEnd: null,
      activated: false,
    }));
  } else if (trace && trace.length > 0) {
    windows = windowsFromModeTransitions(trace, authored.length, runEndS);
  } else {
    windows = authored.map(() => ({
      tStart: null,
      tEnd: null,
      activated: false,
    }));
  }

  const segments: ResolvedSegment[] = authored.map((seg, i) => {
    const w = windows[i]!;
    return {
      index: i,
      lawId: seg.lawId,
      guard: seg.guard,
      guardValue: seg.guardValue ?? null,
      tStart: w.tStart,
      tEnd: w.tEnd,
      durationS:
        w.tStart !== null && w.tEnd !== null
          ? Math.max(0, w.tEnd - w.tStart)
          : null,
      isTerminal: i === authored.length - 1,
      activated: w.activated,
      traceSlice: sliceByTime(trace, w.tStart, w.tEnd),
      telemetrySlice: sliceByTime(samples, w.tStart, w.tEnd),
    };
  });

  return {
    segments,
    hasRun,
    source: effective?.source ?? null,
    totalFlightTimeS,
    runFailed,
  };
}

export interface UseGuidanceTimelineReturn {
  timeline: ComputedRef<ResolvedTimelineData>;
  /** Index of the segment the analysis view focuses on. */
  selectedIndex: Ref<number>;
  selectedSegment: ComputedRef<ResolvedSegment | null>;
  /** Explicit operator pick (chip click). Unlike writing `selectedIndex`
   *  directly, this pins the selection against auto re-defaulting. */
  select: (index: number) => void;
}

/** Deterministic default selection: the last activated PN-family segment
 *  (the terminal endgame — 80% of analysis value), else the first segment. */
export function defaultSelectedIndex(data: ResolvedTimelineData): number {
  for (let i = data.segments.length - 1; i >= 0; i -= 1) {
    const seg = data.segments[i]!;
    if (PN_FAMILY_LAW_IDS.has(seg.lawId) && seg.activated) return i;
  }
  return 0;
}

/** Provide/inject key — GncFlowView owns the singleton (§2e) so the panel
 *  and the canvas markers share one instance. */
export const GUIDANCE_TIMELINE_KEY: InjectionKey<UseGuidanceTimelineReturn> =
  Symbol("guidanceTimeline");

export function useGuidanceTimeline(
  program: Ref<GuidancePhase[] | undefined>,
  currentTrajectory: Ref<TelemetryDataset | null>,
): UseGuidanceTimelineReturn {
  const timeline = computed<ResolvedTimelineData>(() =>
    resolveGuidanceTimeline(program.value ?? null, currentTrajectory.value),
  );

  const selectedIndex = ref<number>(defaultSelectedIndex(timeline.value));
  // Once the operator explicitly picks a chip the auto-default stops
  // stealing the selection (Rule #94 — no surprise jumps under the cursor).
  let userPicked = false;

  function select(index: number): void {
    const count = timeline.value.segments.length;
    if (index < 0 || index >= count) return;
    userPicked = true;
    selectedIndex.value = index;
  }

  // Re-clamp + re-default when the program shape or the run changes so the
  // selection never dangles past the segment list (Rule #94 — no blank view).
  watch(
    () => [timeline.value.segments.length, timeline.value.hasRun] as const,
    () => {
      const data = timeline.value;
      if (data.segments.length === 0) {
        selectedIndex.value = 0;
        userPicked = false;
        return;
      }
      if (selectedIndex.value >= data.segments.length) {
        selectedIndex.value = defaultSelectedIndex(data);
        userPicked = false;
        return;
      }
      // A run landing (or program reshape) re-defaults to the terminal
      // PN segment unless the operator explicitly pinned a chip.
      if (!userPicked) {
        selectedIndex.value = defaultSelectedIndex(data);
      }
    },
  );

  const selectedSegment = computed<ResolvedSegment | null>(
    () => timeline.value.segments[selectedIndex.value] ?? null,
  );

  return { timeline, selectedIndex, selectedSegment, select };
}
