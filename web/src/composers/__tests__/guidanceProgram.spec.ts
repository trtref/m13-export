// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/guidanceProgram.spec.ts
//
// J-GNC-FP §3.3/§6/§13.1 — the legacy boost/coast/terminal perPhase buckets
// are no longer a run path; this converter turns them into an explicit
// guidance program, and the migration helper rewrites a saved draft so it no
// longer carries the dead parallel field.

import { describe, expect, it } from "vitest";

import {
  assertGuidanceRunnable,
  guidanceRunIssues,
  guidancePhaseToWire,
  migrateGuidancePerPhaseToProgram,
  migrateMissingGuidanceGuardValues,
  perPhaseToProgram,
} from "../guidanceProgram";

describe("guidance synchronous run preflight", () => {
  it("rejects the visible PN gain instead of executing an older/default value", () => {
    const guidance = {
      pnGain: 2,
      program: [{ lawId: "pn-biased", guard: "manual", guardValue: null }],
    } as never;
    expect(guidanceRunIssues(guidance)).toContain(
      "PN gain must be finite and greater than 2, up to 10.",
    );
    expect(() => assertGuidanceRunnable(guidance)).toThrow(/PN gain/);
  });

  it("rejects terminal middle rows, negative time, and PN-biased lifecycle drift", () => {
    const issues = guidanceRunIssues({
      pnGain: 4,
      program: [
        {
          lawId: "pn-biased",
          guard: "immediate",
          guardValue: null,
          referenceEpoch: "launch",
          preactivationPolicy: "full_state_evolution",
          resetPolicy: "mission_start",
        },
        {
          lawId: "pn",
          guard: "time_since_start",
          guardValue: -1,
        },
      ],
    } as never);
    expect(issues.join(" ")).toMatch(/cannot use immediate/);
    expect(issues.join(" ")).toMatch(/cannot be negative/);
    expect(issues.join(" ")).toMatch(/reference epoch/);
    expect(issues.join(" ")).toMatch(/preactivation/);
    expect(issues.join(" ")).toMatch(/reset policy/);
  });
});

describe("guidancePhaseToWire lifecycle parity", () => {
  it("preserves an explicitly authored PN-biased execution contract", () => {
    expect(
      guidancePhaseToWire({
        lawId: "pn-biased",
        guard: "manual",
        guardValue: null,
        referenceEpoch: "segment_entry",
        preactivationPolicy: "none",
        resetPolicy: "segment_entry",
        guardDwellS: 0.05,
        handoffType: "crossfade",
        handoffDurationS: 0.5,
        handoffSlewRateMps3: 200,
      }),
    ).toEqual({
      law_id: "pn-biased",
      guard: "manual",
      guard_value: null,
      reference_epoch: "segment_entry",
      preactivation_policy: "none",
      reset_policy: "segment_entry",
      guard_dwell_s: 0.05,
      handoff_type: "crossfade",
      handoff_duration_s: 0.5,
      handoff_slew_rate_mps3: 200,
    });
  });

  it("does not manufacture lifecycle fields for a legacy segment", () => {
    expect(
      guidancePhaseToWire({ lawId: "pn", guard: "manual", guardValue: null }),
    ).toEqual({ law_id: "pn", guard: "manual", guard_value: null });
  });
});

describe("perPhaseToProgram", () => {
  it("converts a full boost/coast/terminal schedule into an ordered program", () => {
    const prog = perPhaseToProgram({
      boost: "pitch-program" as never,
      coast: "passthrough" as never,
      terminal: "pn" as never,
    });
    expect(prog).toEqual([
      { lawId: "pitch-program", guard: "burnout", guardValue: null },
      { lawId: "passthrough", guard: "flight_phase_reached", guardValue: 11 },
      { lawId: "pn", guard: "manual", guardValue: null },
    ]);
  });

  it("forces the LAST present bucket to a terminal guard when terminal is absent", () => {
    // coast is last → its flight_phase_reached guard is rewritten to manual so
    // the program satisfies the server "last segment immediate/manual" rule.
    const prog = perPhaseToProgram({
      boost: "pitch-program" as never,
      coast: "pn" as never,
    });
    expect(prog).toEqual([
      { lawId: "pitch-program", guard: "burnout", guardValue: null },
      { lawId: "pn", guard: "manual", guardValue: null },
    ]);
  });

  it("returns an empty program for an empty / null map", () => {
    expect(perPhaseToProgram({})).toEqual([]);
    expect(perPhaseToProgram(null)).toEqual([]);
    expect(perPhaseToProgram(undefined)).toEqual([]);
  });
});

describe("migrateGuidancePerPhaseToProgram (plan §13.1)", () => {
  it("migrates a legacy perPhase draft to a program and drops the stale field", () => {
    const draft = {
      guidance: {
        perPhase: {
          boost: "pitch-program",
          coast: "passthrough",
          terminal: "pn",
        },
        pnGain: 4,
      },
    };
    const changed = migrateGuidancePerPhaseToProgram(draft as never);
    expect(changed).toBe(true);
    // perPhase is GONE (no silent parallel decision path) ...
    expect("perPhase" in (draft.guidance as Record<string, unknown>)).toBe(
      false,
    );
    // ... replaced by an explicit program.
    expect((draft.guidance as { program?: unknown[] }).program).toEqual([
      { lawId: "pitch-program", guard: "burnout", guardValue: null },
      { lawId: "passthrough", guard: "flight_phase_reached", guardValue: 11 },
      { lawId: "pn", guard: "manual", guardValue: null },
    ]);
  });

  it("keeps an already-authored program and only drops the legacy perPhase", () => {
    const draft = {
      guidance: {
        perPhase: { boost: "pitch-program", terminal: "pn" },
        program: [{ lawId: "apn", guard: "manual", guardValue: null }],
        pnGain: 4,
      },
    };
    migrateGuidancePerPhaseToProgram(draft as never);
    expect("perPhase" in (draft.guidance as Record<string, unknown>)).toBe(
      false,
    );
    // The explicit program wins — the buckets are discarded, not merged.
    expect((draft.guidance as { program?: unknown[] }).program).toEqual([
      { lawId: "apn", guard: "manual", guardValue: null },
    ]);
  });

  it("is a no-op when there is no guidance / no perPhase", () => {
    expect(migrateGuidancePerPhaseToProgram({})).toBe(false);
    expect(migrateGuidancePerPhaseToProgram({ guidance: null })).toBe(false);
    expect(
      migrateGuidancePerPhaseToProgram({
        guidance: {
          program: [{ lawId: "pn", guard: "manual", guardValue: null }],
        },
      } as never),
    ).toBe(false);
  });
});

describe("migrateMissingGuidanceGuardValues", () => {
  it("repairs every threshold guard with a deterministic visible zero", () => {
    const draft = {
      guidance: {
        program: [
          { lawId: "ballistic", guard: "time_since_start", guardValue: null },
          {
            lawId: "passthrough",
            guard: "flight_phase_reached",
            guardValue: Number.NaN,
          },
          { lawId: "pn", guard: "manual", guardValue: null },
        ],
      },
    };

    expect(migrateMissingGuidanceGuardValues(draft as never)).toBe(true);
    expect(draft.guidance.program[0].guardValue).toBe(0);
    expect(draft.guidance.program[1].guardValue).toBe(0);
    expect(draft.guidance.program[2].guardValue).toBeNull();
    expect(migrateMissingGuidanceGuardValues(draft as never)).toBe(false);
  });
});
