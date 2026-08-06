/**
 * R3.7.5 — Propulsion composer pane source-text contract tests.
 *
 * Source-text checks (vue-test-utils not available — see existing
 * compliance/controller_panes spec pattern). Locks the contracts that
 * any refactor would silently break:
 *
 *   1. Pane consumes `previewPropulsion` from `@/api/propulsionPreview`
 *      (Backend-First gate).
 *   2. Pane carries the canonical testids the e2e keys off.
 *   3. Pane is forbidden from importing math libraries — all
 *      propulsion math runs server-side.
 *   4. Pane uses `useDebounceFn` to throttle backend calls.
 *   5. Page13Stages mounts the composer.
 *
 * @req SR-UX-PROP-COMPOSER-001
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const __dirname = dirname(fileURLToPath(import.meta.url));

function readVue(relPath: string): string {
  return readFileSync(resolve(__dirname, "..", "..", relPath), "utf-8");
}

const BANNED_IMPORTS = ["mathjs", "numeric", "@stdlib", "ml-matrix"];

describe("R3.7.5 — PropulsionComposerPane source-text contracts", () => {
  const src = readVue("components/wizard/PropulsionComposerPane.vue");

  it("imports previewPropulsion from @/api/propulsionPreview", () => {
    expect(src).toMatch(
      /import\s*\{[\s\S]*?\bpreviewPropulsion\b[\s\S]*?\}\s*from\s*['"]@\/api\/propulsionPreview['"]/,
    );
  });

  it("carries the pane testid", () => {
    expect(src).toContain('data-testid="propulsion-composer-pane"');
  });

  it("exposes total-ΔV testid", () => {
    expect(src).toContain('data-testid="propulsion-total-dv"');
  });

  it("exposes per-stage testids via template literals", () => {
    expect(src).toContain("`propulsion-stage-${idx}`");
    expect(src).toContain("`propulsion-stage-${idx}-name`");
    expect(src).toContain("`propulsion-stage-${idx}-kind-${opt.value}`");
    expect(src).toContain("`propulsion-stage-${idx}-dry-mass`");
    expect(src).toContain("`propulsion-stage-${idx}-propellant-mass`");
  });

  it("exposes per-stage live-result testids", () => {
    expect(src).toContain("`propulsion-stage-${idx}-result-thrust`");
    expect(src).toContain("`propulsion-stage-${idx}-result-isp`");
    expect(src).toContain("`propulsion-stage-${idx}-result-burn`");
    expect(src).toContain("`propulsion-stage-${idx}-result-dv`");
  });

  it("uses useDebounceFn to throttle backend calls", () => {
    expect(src).toContain("useDebounceFn");
  });

  it("renders the catalog thrust-curve chart from stored thrust_curve_ref data", () => {
    expect(src).toContain("ThrustCurveChart");
    expect(src).toContain("fetchThrustCurveDataByRef");
    expect(src).toContain(':curve="curveDataFor(s)"');
    expect(src).toContain(':source-ref="s.thrust_curve_ref"');
  });

  it("exposes operator thrust table authoring with mdot and CSV upload", () => {
    expect(src).toContain("parseThrustCurve");
    expect(src).toContain("`propulsion-stage-${idx}-mode-table`");
    expect(src).toContain("`propulsion-stage-${idx}-operator-curve`");
    expect(src).toContain("`propulsion-stage-${idx}-thrust-csv-input`");
    expect(src).toContain("`propulsion-stage-${idx}-thrust-pt-${ptIdx}-mdot`");
    expect(src).toContain("mdot_kg_s");
  });

  it("does not lock the first operator thrust time cell", () => {
    expect(src).not.toContain(':disabled="ptIdx === 0"');
    expect(src).toContain("uploadedCurveRows");
  });

  it("derives new operator thrust rows instead of blindly copying the last thrust", () => {
    expect(src).toContain("function nextOperatorCurveThrust");
    expect(src).toContain("nextOperatorCurveThrust(rows)");
    expect(src).not.toContain("thrust_N: last.thrust_N");
  });

  it("does not import any banned math library", () => {
    for (const banned of BANNED_IMPORTS) {
      expect(src).not.toContain(`from '${banned}'`);
      expect(src).not.toContain(`from "${banned}"`);
    }
  });

  it("renders a 3-mode kind picker (solid / liquid / hybrid)", () => {
    expect(src).toMatch(/value:\s*["']solid["']/);
    expect(src).toMatch(/value:\s*["']liquid["']/);
    expect(src).toMatch(/value:\s*["']hybrid["']/);
  });

  // J-R7.11.0 — Composer no longer caps stage count (the cap moved
  // to Page 1.3 cards which own stage authoring).  The composer reads
  // from `vehicle.draft.stages` directly via `useVehicleStore()` and
  // renders whatever count the store carries.  No "+ Add Stage" button
  // either (also removed; cards alone control stage count).
  it('does NOT expose a stage-count "+ Add Stage" button (J-R7.11.0)', () => {
    expect(src).not.toMatch(/data-testid="propulsion-add-stage"/);
  });

  it("reads stage count from the vehicle store (store-driven)", () => {
    // The new architecture imports useVehicleStore and computes
    // `stages` from `vehicle.draft.stages`.  No more `props.initialStages`
    // local copy.
    expect(src).toMatch(
      /import\s*\{[\s\S]*?useVehicleStore[\s\S]*?\}\s*from\s*['"]@\/stores\/useVehicleStore['"]/,
    );
    expect(src).toMatch(/const\s+vehicle\s*=\s*useVehicleStore\(\)/);
    expect(src).toMatch(
      /const\s+stages\s*=\s*computed[\s\S]+?vehicle\.draft\.stages/,
    );
    // No local reactive copy.
    expect(src).not.toMatch(
      /const\s+stages\s*=\s*reactive<StagePreviewInput\[\]>/,
    );
  });

  // J-R7.10.5-FOLLOWUP-2 — Re-clicking the already-selected kind chip
  // must NOT destroy the catalog-hydrated propulsion sub-spec. Pre-fix
  // `setKind` unconditionally re-seeded `s.solid` from `SOLID_DEFAULTS`,
  // so an operator double-clicking Solid on a Qabthah1 clone watched
  // T/W jump from 6.6 to 40 and burn time from 4.4 s to 0.8 s.
  it("setKind early-returns when kind is unchanged (idempotent re-click)", () => {
    // The exact guard line.  Post J-R7.11.0 the local handle is named
    // `cur` (vs `s` pre-fix) but the contract — early-return when the
    // kind would not change — is identical.
    expect(src).toMatch(
      /function\s+setKind[\s\S]+?if\s*\(\s*!?cur(?:\?\.)?(?:\s*\|\|\s*cur)?(?:\.kind)?\s*[=,&|!?]/,
    );
    expect(src).toMatch(/cur\.kind\s*===\s*kind/);
  });

  // J-R7.10.5-FOLLOWUP-3 — Cross-kind state preservation.
  //
  // Different-kind switches must NOT clear the sub-spec of the OTHER
  // kinds. Pre-fix, `s.solid = kind === 'solid' ? {...} : undefined`
  // wiped the solid sub-spec the moment the operator clicked Liquid,
  // so the round-trip Solid → Liquid → Solid lost the catalog data
  // (and reset to bare SOLID_DEFAULTS).
  //
  // Post-fix the assignments are gated on `!cur.<kind>` so existing
  // sub-specs survive. The backend's StagePreviewInput accepts
  // multiple Optional sub-specs and uses `kind` to pick the active
  // one (see propulsion_preview.py:280-296) — no wire-level breakage.
  it("setKind preserves sub-specs of inactive kinds (cross-kind state)", () => {
    // Forbid the destructive `s.<kind> = ... : undefined` pattern that
    // the old code carried for every non-active branch.
    expect(src).not.toMatch(
      /s\.solid\s*=\s*kind\s*===\s*'solid'\s*\?\s*\{[\s\S]*?\}\s*:\s*undefined/,
    );
    expect(src).not.toMatch(
      /s\.liquid\s*=\s*kind\s*===\s*'liquid'\s*\?\s*\{[\s\S]*?\}\s*:\s*undefined/,
    );
    // Require the new "seed only if missing" idempotent pattern.  Post
    // J-R7.11.0 the local handle is `cur` (was `s`) and writes go
    // through `patchStagePropulsion` via the assembled `patch` object.
    expect(src).toMatch(
      /if\s*\(\s*kind\s*===\s*["']solid["']\s*&&\s*!cur\.solid\s*\)/,
    );
    expect(src).toMatch(
      /if\s*\(\s*kind\s*===\s*["']liquid["']\s*&&\s*!cur\.liquid\s*\)/,
    );
    expect(src).toMatch(
      /if\s*\(\s*kind\s*===\s*["']hybrid["']\s*&&\s*!cur\.hybrid\s*\)/,
    );
    expect(src).toMatch(
      /if\s*\(\s*kind\s*===\s*["']ramjet["']\s*&&\s*!cur\.ramjet\s*\)/,
    );
    expect(src).toMatch(
      /if\s*\(\s*kind\s*===\s*["']scramjet["']\s*&&\s*!cur\.scramjet\s*\)/,
    );
  });
});

describe("R3.7.5 — Page13Stages integration", () => {
  const src = readVue("views/stage1/Page13Stages.vue");
  it("imports + mounts PropulsionComposerPane", () => {
    expect(src).toContain("PropulsionComposerPane");
    expect(src).toContain("@/components/wizard/PropulsionComposerPane.vue");
    expect(src).toContain("<PropulsionComposerPane");
  });
  it("carries the section testid", () => {
    expect(src).toContain('data-testid="page13-propulsion-composer-section"');
  });
});
