/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-CINEMA-IMPACT-FREEZE (2026-07-02) — Post-impact drift regression test.
 *
 * Founded 2026-07-02 after the operator reported the rocket mesh "moved
 * slightly after impact" on the simulation page. The investigation
 * (J-SIM-IMPACT-INTERP) traced the symptom across 5 layers:
 *
 *   1. C++ impact gate fires AFTER the integrator oversteps the deck
 *      (simulator.cpp) ⇒ last_snap_ carries altitude < 0
 *   2. C++ history pushes the below-ground sample verbatim (simulator.cpp)
 *   3. Python serialises the history unfiltered (app.py)
 *   4. Frontend scrubber clamps targetT >= last.t with frac=1
 *      (telemetry-index.ts) ⇒ lerp animates the below-ground sample
 *   5. Frontend 3D pose applies `currentSample` directly without freezing
 *      on impactEvent (Page44Cinema.vue + replayFrame.applyFrame)
 *
 * The C++ fix (J-SIM-IMPACT-INTERP) closes layers 1-2 by back-projecting
 * the last sample onto the ground plane. This test locks the frontend
 * half (layers 4-5): `currentSample` MUST clamp the effective scrubber
 * time to `meta.impactEvent.t_s` when `kind === 'ground_impact'`, so the
 * lerp cannot drift the mesh past the impact instant even if the samples
 * array carries a tail beyond it (defensive — works regardless of the C++
 * fix landing or not).
 *
 * Source-text contract test — locks the clamp formula in
 * `Page44Cinema.vue`. A regression that removes the clamp (so the mesh
 * sinks/drifts past the impact point again) trips this test immediately.
 *
 * @req SR-UX-067 (HUD + Cinema share one snapshot source)
 * @req SR-UX-070 (impact freeze — no drift past the impact instant)
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

describe("Page 4.4 Cinema — J-CINEMA-IMPACT-FREEZE (post-impact drift fix)", () => {
  const src = readSrc("src/views/stage4/Page44Cinema.vue");

  it("reads meta.impactEvent from the telemetry dataset", () => {
    // The freeze depends on the backend-authoritative end-of-run verdict
    // being available in the local reactive dataset. Lock the read so a
    // regression that drops the lookup (and falls back to animating the
    // tail sample) trips immediately.
    expect(src).toMatch(/sim\.telemetry\.meta\.impactEvent/);
  });

  it("clamps the effective scrubber time to impactEvent.t_s on ground_impact", () => {
    // The exact guard form: only when kind === 'ground_impact' AND t_s is
    // finite do we clamp raw scrubberT via Math.min. Bit-exact on every
    // other verdict (failed / horizon / null) ⇒ no clamp.
    expect(src).toMatch(
      /impact\.kind === ['"]ground_impact['"]\s*&&\s*Number\.isFinite\(impact\.t_s\)/,
    );
    expect(src).toMatch(/Math\.min\(rawT,\s*impact\.t_s\)/);
  });

  it("feeds the CLAMPED time to bracketSampleIndices (not the raw scrubberT)", () => {
    // The clamp must reach the binary-search call. Lock that
    // `bracketSampleIndices(samples, t)` uses the post-clamp local `t`,
    // not `sim.scrubberT` or a `rawT` alias.
    const m = src.match(
      /const\s+\{\s*i0,\s*i1,\s*frac\s*\}\s*=\s*bracketSampleIndices\(samples,\s*(\w+)\s*\)/,
    );
    expect(m).not.toBeNull();
    if (m) {
      expect(m[1]).not.toBe("rawT");
      // The variable used MUST be the one assigned from the clamp
      // expression (the ternary on impact.kind). We assert it is defined
      // in the same computed block AFTER the impact lookup.
      const varName = m[1];
      const defPattern = new RegExp(
        `const\\s+${varName}\\s*=\\s*[\\s\\S]*?impact\\.kind\\s*===\\s*['"]ground_impact['"]`,
      );
      expect(src).toMatch(defPattern);
    }
  });

  it("does NOT bypass the clamp by re-reading sim.scrubberT downstream", () => {
    // Negative regression — the returned object's `t` field MUST be the
    // clamped value, not a fresh read of `sim.scrubberT`. A regression
    // that writes `t: sim.scrubberT` (or `t: rawT`) defeats the freeze
    // and re-introduces the drift.
    const retBlock = src.match(/return \{[\s\S]+?\}\s*\n\s*\}/);
    expect(retBlock).not.toBeNull();
    if (retBlock) {
      expect(retBlock[0]).not.toMatch(/t:\s*sim\.scrubberT/);
      expect(retBlock[0]).not.toMatch(/t:\s*rawT/);
    }
  });
});
