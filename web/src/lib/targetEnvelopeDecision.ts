// SPDX-License-Identifier: Apache-2.0
/**
 * Canonical Page-2 target-range decision.
 *
 * The runtime Rule #18 collector accepts a range verdict only from a
 * ``mission_envelope`` that explicitly declares ``validated_upper_bound`` and
 * whose ``max_range_m`` is finite and positive. A finite empirical sweep is
 * an achieved benchmark, not an exhaustive limit. The UI uses that same
 * catalog semantics. In particular, ``recommended_mission.acceptance.within_envelope``
 * describes a historical campaign run; it is not a verdict for the target
 * currently authored in the mission and is deliberately absent from this
 * helper's inputs.
 */

export type TargetEnvelopeVerdict = "in" | "out" | "unknown";

export interface TargetRangeEnvelope {
  status: string | null | undefined;
  max_range_m: number | null | undefined;
  range_limit_kind?:
    | "empirical_sweep_benchmark"
    | "validated_upper_bound"
    | null;
}

export interface TargetEnvelopeDecision {
  verdict: TargetEnvelopeVerdict;
  /** Measured catalog boundary used for the decision, or null when unknown. */
  maxRangeM: number | null;
}

// Mirrors py_glue/m13_py/server/_warnings.py::_MISSION_RANGE_TOLERANCE.
// Applied only after the catalog has separately validated an upper bound.
export const MISSION_RANGE_TOLERANCE = 1.05;

/** Resolve a usable measured range boundary from the catalog envelope. */
export function measuredEnvelopeMaxRangeM(
  envelope: TargetRangeEnvelope | null | undefined,
): number | null {
  const maxRangeM = envelope?.max_range_m;
  return envelope?.status === "derived" &&
    typeof maxRangeM === "number" &&
    Number.isFinite(maxRangeM) &&
    maxRangeM > 0
    ? maxRangeM
    : null;
}

/** Resolve a range that is proven to be an upper bound, not merely achieved. */
export function authoritativeEnvelopeMaxRangeM(
  envelope: TargetRangeEnvelope | null | undefined,
): number | null {
  return envelope?.range_limit_kind === "validated_upper_bound"
    ? measuredEnvelopeMaxRangeM(envelope)
    : null;
}

/**
 * Evaluate the current target ground range against the measured catalog
 * envelope.  Invalid/missing inputs return ``unknown``; they never become a
 * fabricated in-envelope decision.
 */
export function decideTargetEnvelope(
  targetRangeM: number | null,
  envelope: TargetRangeEnvelope | null | undefined,
): TargetEnvelopeDecision {
  const maxRangeM = authoritativeEnvelopeMaxRangeM(envelope);
  if (
    targetRangeM === null ||
    !Number.isFinite(targetRangeM) ||
    targetRangeM < 0 ||
    maxRangeM === null
  ) {
    return { verdict: "unknown", maxRangeM: null };
  }

  return {
    verdict:
      targetRangeM <= maxRangeM * MISSION_RANGE_TOLERANCE ? "in" : "out",
    maxRangeM,
  };
}
