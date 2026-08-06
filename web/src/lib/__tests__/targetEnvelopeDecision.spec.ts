import { describe, expect, it } from "vitest";
import { decideTargetEnvelope } from "@/lib/targetEnvelopeDecision";

describe("decideTargetEnvelope", () => {
  const QABTHAH1_ENVELOPE = {
    status: "derived",
    max_range_m: 4513.5,
    range_limit_kind: "validated_upper_bound",
  } as const;

  it("keeps a 4.0 km target inside the 4.5135 km measured envelope", () => {
    // Founding regression: the verified campaign point is 3.5 km, but that
    // historical point is not the maximum.  The old page compared against
    // 3.5 km and emitted a false out-of-envelope warning.
    expect(decideTargetEnvelope(4000, QABTHAH1_ENVELOPE)).toEqual({
      verdict: "in",
      maxRangeM: 4513.5,
    });
  });

  it("marks a target beyond the measured maximum as out", () => {
    expect(decideTargetEnvelope(5000, QABTHAH1_ENVELOPE)).toEqual({
      verdict: "out",
      maxRangeM: 4513.5,
    });
  });

  it("treats the exact measured boundary as in-envelope", () => {
    expect(decideTargetEnvelope(4513.5, QABTHAH1_ENVELOPE).verdict).toBe("in");
  });

  it("mirrors the backend 5% empirical-sweep tolerance", () => {
    expect(decideTargetEnvelope(4600, QABTHAH1_ENVELOPE).verdict).toBe("in");
    expect(decideTargetEnvelope(4740, QABTHAH1_ENVELOPE).verdict).toBe("out");
  });

  it("does not turn an empirical sweep benchmark into an upper-bound verdict", () => {
    expect(
      decideTargetEnvelope(5000, {
        status: "derived",
        max_range_m: 4513.5,
        range_limit_kind: "empirical_sweep_benchmark",
      }),
    ).toEqual({ verdict: "unknown", maxRangeM: null });
  });

  it.each([
    [null, QABTHAH1_ENVELOPE],
    [Number.NaN, QABTHAH1_ENVELOPE],
    [Number.POSITIVE_INFINITY, QABTHAH1_ENVELOPE],
    [-1, QABTHAH1_ENVELOPE],
    [3500, null],
    [3500, { status: "blocked", max_range_m: 4513.5 }],
    [3500, { status: "derived", max_range_m: null }],
    [3500, { status: "derived", max_range_m: Number.NaN }],
    [3500, { status: "derived", max_range_m: 0 }],
  ])(
    "returns unknown for unavailable or invalid inputs",
    (targetRangeM, envelope) => {
      expect(decideTargetEnvelope(targetRangeM, envelope)).toEqual({
        verdict: "unknown",
        maxRangeM: null,
      });
    },
  );
});
