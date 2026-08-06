// SPDX-License-Identifier: Apache-2.0
// web/src/lib/preview/__tests__/stage4ReplayLabel.spec.ts
//
// GAP-29/30 — the Cinema replay source label must stop claiming "verified
// run" once the result is stale. Locks the semantic-conditional mapping
// (Rule #56) so a future refactor cannot silently re-hardcode the label.

import { describe, expect, it } from "vitest";
import { stage4ReplayLabel } from "../stage4ReplayLabel";

describe("stage4ReplayLabel — honest verified/stale label (GAP-29/30)", () => {
  it("claims a verified run only when the result is fresh", () => {
    expect(stage4ReplayLabel(false)).toBe("Stage 4 verified run");
  });

  it("drops the 'verified' claim and prompts a re-run when stale", () => {
    const label = stage4ReplayLabel(true);
    expect(label).not.toContain("verified");
    expect(label.toLowerCase()).toContain("stale");
    expect(label.toLowerCase()).toContain("re-run");
  });

  it("is a pure, deterministic mapping (Rule #20)", () => {
    expect(stage4ReplayLabel(true)).toBe(stage4ReplayLabel(true));
    expect(stage4ReplayLabel(false)).toBe(stage4ReplayLabel(false));
    expect(stage4ReplayLabel(true)).not.toBe(stage4ReplayLabel(false));
  });
});
