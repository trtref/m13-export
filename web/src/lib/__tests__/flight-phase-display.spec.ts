import { describe, expect, it } from "vitest";
import { gcsPhaseGroup, gcsPhaseIndex } from "@/lib/flight-phase-display";

describe("board flight phase projection", () => {
  it.each([
    ["preflight", "pre_launch"],
    ["powered_ascent", "boost"],
    ["exoatm_coast", "coast"],
    ["impact_prep", "terminal"],
    ["mission_complete", "recovery"],
  ])("maps %s to the compact %s operator phase", (input, expected) => {
    expect(gcsPhaseGroup(input)).toBe(expected);
    expect(gcsPhaseIndex(input)).toBeGreaterThanOrEqual(0);
  });

  it("does not disguise safe mode as a normal mission phase", () => {
    expect(gcsPhaseGroup("safe_mode")).toBeNull();
    expect(gcsPhaseIndex("safe_mode")).toBe(-1);
  });
});
