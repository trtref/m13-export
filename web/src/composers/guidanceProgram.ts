/**
 * Legacy per-phase guidance → guidance program converter (J-GNC-FP §3.3/§6/§13.1).
 *
 * The boost/coast/terminal `perPhase` buckets are NO LONGER a run path: the
 * server rejects `guidance_per_phase` with 422 (plan §5.1) and the only
 * sequencing wire is `guidance_program`. This pure converter turns the legacy
 * 3-bucket schedule into an explicit, ordered `GuidancePhase[]` program so:
 *
 *   1. `useSimStore` can send the operator's legacy picks as a real program
 *      (the run wire), and
 *   2. a saved scenario whose `gncDraft` still carries `perPhase` can be
 *      MIGRATED explicitly on load (plan §13.1 — never silently loaded, never
 *      silently dropped).
 *
 * Conversion rules (mirror the legacy PhaseDrivenGuidance flight-phase ranges):
 *   - boost    → runs until motor `burnout`
 *   - coast    → runs until `flight_phase_reached` Terminal (11)
 *   - terminal → `manual` (runs to end-of-flight)
 *   - the LAST present bucket is forced to a terminal guard (`manual`) so the
 *     program always satisfies the server's "last segment is immediate/manual"
 *     rule even when the operator only authored boost (+coast).
 *
 * Pure + deterministic (Rule #20): no store access, same input ⇒ same output.
 *
 * @req Rule #20 Rule #23
 */
import type { GuidancePhase, GuidanceGuard, GuidanceSpec } from "@/types/gnc";
import { GUIDANCE_GUARDS_NEEDING_VALUE } from "@/types/gnc";

const PN_FAMILY = new Set(["pn", "apn", "optimal-pn", "pn-biased"]);
const TERMINAL_GUARDS = new Set<GuidanceGuard>(["immediate", "manual"]);
const NONNEGATIVE_THRESHOLD_GUARDS = new Set<GuidanceGuard>([
  "time_since_start",
  "time_since_ignition",
  "velocity_above",
  "velocity_below",
]);

/**
 * Synchronous authoring preflight used before a Live-Lab request is queued.
 *
 * The server remains authoritative, but a debounced server validation cannot
 * protect the interval between an invalid keystroke and the next auto-run.
 * Returning every issue from this pure helper makes the bytes visible in the
 * editor the same bytes eligible for execution (Rule #73): an invalid PN gain
 * can no longer silently fall through to the previously valid/default gain.
 */
export function guidanceRunIssues(
  guidance: GuidanceSpec | null | undefined,
): string[] {
  if (!guidance) return [];
  const issues: string[] = [];
  const program = guidance.program ?? [];
  const usesPn = program.some((segment) => PN_FAMILY.has(segment.lawId));
  if (usesPn) {
    const gain = guidance.pnGain;
    if (
      typeof gain !== "number" ||
      !Number.isFinite(gain) ||
      gain <= 2 ||
      gain > 10
    ) {
      issues.push("PN gain must be finite and greater than 2, up to 10.");
    }
  }
  for (let index = 0; index < program.length; index += 1) {
    const segment = program[index]!;
    const isFinal = index === program.length - 1;
    if (isFinal !== TERMINAL_GUARDS.has(segment.guard)) {
      issues.push(
        isFinal
          ? `Guidance segment ${index + 1} must end with immediate or manual.`
          : `Guidance segment ${index + 1} cannot use immediate or manual before another segment.`,
      );
    }
    if (GUIDANCE_GUARDS_NEEDING_VALUE.has(segment.guard)) {
      const value = segment.guardValue;
      if (typeof value !== "number" || !Number.isFinite(value)) {
        issues.push(
          `Guidance segment ${index + 1} requires a finite guard threshold.`,
        );
      } else if (NONNEGATIVE_THRESHOLD_GUARDS.has(segment.guard) && value < 0) {
        issues.push(
          `Guidance segment ${index + 1} guard threshold cannot be negative.`,
        );
      }
    }
    if (segment.lawId === "pn-biased") {
      if (
        segment.referenceEpoch !== undefined &&
        !["law_default", "segment_entry"].includes(segment.referenceEpoch)
      ) {
        issues.push(
          "PN-biased reference epoch must be segment entry (or law default).",
        );
      }
      if (
        segment.preactivationPolicy !== undefined &&
        !["law_default", "none"].includes(
          segment.preactivationPolicy,
        )
      ) {
        issues.push(
          "PN-biased preactivation must be disabled (or law default).",
        );
      }
      if (
        segment.resetPolicy !== undefined &&
        !["law_default", "segment_entry"].includes(segment.resetPolicy)
      ) {
        issues.push(
          "PN-biased reset policy must be segment entry (or law default).",
        );
      }
    }
  }
  return issues;
}

export function assertGuidanceRunnable(
  guidance: GuidanceSpec | null | undefined,
): void {
  const issues = guidanceRunIssues(guidance);
  if (issues.length > 0) {
    throw new Error(
      `Guidance configuration is not runnable: ${issues.join(" ")}`,
    );
  }
}

/** Snake-case run-wire segment. Lifecycle keys remain optional for backward
 * compatibility; once authored, every key is preserved verbatim. */
export type GuidanceProgramWireSegment = {
  law_id: string;
  guard: string;
  guard_value: number | null;
  force_phase_override?: boolean;
  reference_epoch?: GuidancePhase["referenceEpoch"];
  preactivation_policy?: GuidancePhase["preactivationPolicy"];
  reset_policy?: GuidancePhase["resetPolicy"];
  guard_dwell_s?: number;
  handoff_type?: GuidancePhase["handoffType"];
  handoff_duration_s?: number;
  handoff_slew_rate_mps3?: number;
};

/** One SSOT for camelCase authoring → snake_case execution contract. */
export function guidancePhaseToWire(
  seg: GuidancePhase,
): GuidanceProgramWireSegment {
  return {
    law_id: seg.lawId,
    guard: seg.guard,
    guard_value: seg.guardValue ?? null,
    ...(seg.forcePhaseOverride === true ? { force_phase_override: true } : {}),
    ...(seg.referenceEpoch !== undefined
      ? { reference_epoch: seg.referenceEpoch }
      : {}),
    ...(seg.preactivationPolicy !== undefined
      ? { preactivation_policy: seg.preactivationPolicy }
      : {}),
    ...(seg.resetPolicy !== undefined ? { reset_policy: seg.resetPolicy } : {}),
    ...(seg.guardDwellS !== undefined
      ? { guard_dwell_s: seg.guardDwellS }
      : {}),
    ...(seg.handoffType !== undefined ? { handoff_type: seg.handoffType } : {}),
    ...(seg.handoffDurationS !== undefined
      ? { handoff_duration_s: seg.handoffDurationS }
      : {}),
    ...(seg.handoffSlewRateMps3 !== undefined
      ? { handoff_slew_rate_mps3: seg.handoffSlewRateMps3 }
      : {}),
  };
}

/** FlightPhase Terminal ordinal (generated FlightPhase SSOT). */
const FLIGHT_PHASE_TERMINAL = 11;

/**
 * Convert a legacy `perPhase` map into an ordered guidance program. Returns an
 * empty array when no bucket is populated (caller decides the fallback).
 */
export function perPhaseToProgram(
  perPhase: GuidanceSpec["perPhase"] | null | undefined,
): GuidancePhase[] {
  if (!perPhase) return [];
  const order: Array<
    ["boost" | "coast" | "terminal", GuidanceGuard, number | null]
  > = [
    ["boost", "burnout", null],
    ["coast", "flight_phase_reached", FLIGHT_PHASE_TERMINAL],
    ["terminal", "manual", null],
  ];
  const segs: GuidancePhase[] = [];
  for (const [key, guard, guardValue] of order) {
    const lawId = perPhase[key];
    if (typeof lawId === "string" && lawId.length > 0) {
      segs.push({ lawId, guard, guardValue });
    }
  }
  if (segs.length === 0) return [];
  // The last segment runs to end-of-flight — force a terminal guard.
  const last = segs[segs.length - 1];
  if (last.guard !== "immediate" && last.guard !== "manual") {
    segs[segs.length - 1] = { ...last, guard: "manual", guardValue: null };
  }
  return segs;
}

/** A guidance-bearing draft fragment (loose shape — the migration only touches
 *  `guidance.perPhase` / `guidance.program`, never the rest of the draft). */
interface GuidanceDraftLike {
  guidance?: {
    perPhase?: GuidanceSpec["perPhase"] | null;
    program?: GuidancePhase[] | null;
  } | null;
}

/**
 * Explicit migration (plan §13.1): if a draft's guidance carries the legacy
 * `perPhase` buckets, convert them to a `program` (when none is authored yet)
 * and REMOVE the stale `perPhase` field so the draft no longer carries the
 * dead parallel path. When an explicit `program` already exists it wins and
 * `perPhase` is simply dropped. Returns true when the draft was changed.
 *
 * Mutates `draft.guidance` in place (the caller owns the freshly-assigned
 * draft object). NOT a silent acceptance: the conversion is deterministic and
 * the field is migrated, not silently honoured as a second decision path.
 */
export function migrateGuidancePerPhaseToProgram(
  draft: GuidanceDraftLike,
): boolean {
  const guidance = draft.guidance;
  if (!guidance || guidance.perPhase == null) return false;
  const hasBuckets = Object.values(guidance.perPhase).some(
    (v) => typeof v === "string" && v.length > 0,
  );
  const hasProgram =
    Array.isArray(guidance.program) && guidance.program.length > 0;
  if (!hasProgram && hasBuckets) {
    guidance.program = perPhaseToProgram(guidance.perPhase);
  }
  // Drop the legacy field either way (migrated above, or superseded by an
  // explicit program). The draft must not keep a parallel decision path.
  delete guidance.perPhase;
  return true;
}

/** Repair drafts created by the former Add-segment behaviour.
 *
 * That UI appended a new terminal row but left a preceding pitch-program row
 * on the terminal `immediate` sentinel. Once it became non-final the C++
 * evaluator treated that sentinel as non-firing, so the program stayed on the
 * pitch segment forever. Pitch-program has an unambiguous physical boundary:
 * motor burnout. Restrict the migration to that exact historical shape; no
 * generic law receives an invented exit condition.
 */
export function migrateZeroDurationPitchProgram(
  draft: GuidanceDraftLike,
): boolean {
  const program = draft.guidance?.program;
  if (!Array.isArray(program) || program.length < 2) return false;
  let changed = false;
  for (let index = 0; index < program.length - 1; index += 1) {
    const segment = program[index];
    if (segment.lawId === "pitch-program" && segment.guard === "immediate") {
      program[index] = { ...segment, guard: "burnout", guardValue: null };
      changed = true;
    }
  }
  return changed;
}

/** Repair threshold guards persisted without their required threshold.
 *
 * Older Add-segment / guard-picker behaviour wrote ``guardValue: null`` for
 * guards whose schema requires a number. ``0`` is the deterministic neutral
 * value: time/altitude/velocity guards become immediately eligible and phase
 * zero is the generated PreLaunch id. The repaired value remains visible in
 * the editor, so the operator can replace it before sign-off.
 */
export function migrateMissingGuidanceGuardValues(
  draft: GuidanceDraftLike,
): boolean {
  const program = draft.guidance?.program;
  if (!Array.isArray(program)) return false;
  const guardsNeedingValue = new Set<GuidanceGuard>([
    "time_since_start",
    "time_since_ignition",
    "altitude_above",
    "altitude_below",
    "velocity_above",
    "velocity_below",
    "flight_phase_reached",
  ]);
  let changed = false;
  for (let index = 0; index < program.length; index += 1) {
    const segment = program[index];
    if (
      guardsNeedingValue.has(segment.guard) &&
      (segment.guardValue == null || !Number.isFinite(segment.guardValue))
    ) {
      program[index] = { ...segment, guardValue: 0 };
      changed = true;
    }
  }
  return changed;
}
