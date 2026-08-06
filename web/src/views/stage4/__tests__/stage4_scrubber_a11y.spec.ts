// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING9 — source-text regression guard: every Stage 4 scrubber
// `<input type="range">` MUST have an accessible name (WCAG 1.3.1
// Info-and-Relationships + WCAG 4.1.2 Name-Role-Value + Rule #31 cat 7
// a11y picker/label). Pre-fix all 3 scrubbers were bare `<input
// type="range">` elements next to a `<div class="text-2xs">Scrubber
// </div>` (Page 4.2) / `<div>Position</div>` (Page 4.3) / nothing
// (Page 4.4). Screen readers announced "slider 0 to 200" with no
// context — operators with assistive tech could not tell which
// scrubber they were on or what it controlled.
//
// Acceptable a11y patterns (both validate WCAG 4.1.2):
//   (a) `<label for="..."><input id="...">` — Page 4.2 + Page 4.3
//       reuse the existing visible "Scrubber" / "Position" text
//       (Rule #23 — follow the Page33Guidance convention this
//       codebase already uses 7 times: `id="pitch-program-burnout"`
//       + `<label for="pitch-program-burnout">`, etc.).
//   (b) inline `aria-label="..."` on the `<input>` — Page 4.4 uses
//       this because its transport bar has no visible label text to
//       elevate (matches the Play/Pause/Restart pattern at lines
//       1039-1051 — Rule #23 same-page convention).
//
// Source-text guard (no @vue/test-utils mount needed) — locks the
// contract on the literal `<label for>` / `id=` / `aria-label` shape
// so any future Stage 4 scrubber surface added by copying one of
// these three pages picks up the wiring automatically.
//
// @req Rule #15 root-cause (one a11y contract, 3 scrubber pages)
// @req Rule #23 reusability (follows existing Page33Guidance pattern)
// @req Rule #31 cat 7 a11y picker/label
// @req Rule #38 honest verdict (each scrubber's pattern documented)
// @req WCAG 1.3.1 + 4.1.2
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

function read(rel: string): string {
  return readFileSync(resolve(__dirname, "..", rel), "utf8");
}

/**
 * Strip JS line + block comments AND HTML block comments so the
 * docblocks in the .vue files (which intentionally cite the pre-fix
 * `<input type="range">` shape + the new `id="sim-scrubber-…"` shape
 * to explain the J-R7.FINDING9 closure) do not confuse a regex that
 * looks for the live attribute syntax. Mirror of the pattern used by
 * `stage4_scrubber_dynamic_dt.spec.ts` for the same reason.
 */
function stripComments(src: string): string {
  return src
    .replace(/^\s*\/\/.*$/gmu, "") // JS line comments
    .replace(/\/\*[\s\S]*?\*\//gu, "") // JS block comments
    .replace(/<!--[\s\S]*?-->/gu, ""); // HTML block comments
}

// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — Stage 4 collapsed to Cinema.
// Page42Charts + Page43Map were retired (their visualisations moved
// into the GNC Live Lab live comparison panel). Cinema is the only
// surviving Stage 4 surface with a scrubber, so the sweep below
// scopes to one page.
describe("Stage 4 scrubber accessible name (J-R7.FINDING9)", () => {
  describe("Page44Cinema.vue — delegates scrubber a11y to PreviewPlayControls", () => {
    const src = read("Page44Cinema.vue");
    const controls = readFileSync(
      resolve(__dirname, "../../../components/preview/PreviewPlayControls.vue"),
      "utf8",
    );

    it("Cinema delegates inline + theater transports to PreviewMultiView", () => {
      // J-CINEMA.TRANSPORT-OWNERSHIP — PreviewPlayControls belongs to the
      // shared replay orchestrator, not to the cinematic slot. Otherwise Map
      // and Charts lose play/scrub/speed controls when theater mode hides the
      // outer transport shell.
      const live = stripComments(src);
      expect(live).not.toMatch(/import\s+PreviewPlayControls/u);
      expect(live.match(/<PreviewPlayControls\b/gu) ?? []).toHaveLength(0);
      expect(live).toMatch(/<PreviewMultiView\b/u);
      const multiView = stripComments(
        readFileSync(
          resolve(
            __dirname,
            "../../../components/preview/PreviewMultiView.vue",
          ),
          "utf8",
        ),
      );
      const orchestratorMounts =
        multiView.match(/<PreviewPlayControls\b/gu) ?? [];
      expect(orchestratorMounts.length).toBe(2);
      expect(multiView).toMatch(
        /data-testid="preview-inframe-transport-shell"/u,
      );
      expect(multiView).toMatch(/v-if="usesInFrameTransport"/u);
    });

    it("the shared scrubber `<input>` declares an `aria-label` naming the control", () => {
      expect(controls).toMatch(
        /<input[\s\S]*?type=["']range["'][\s\S]*?:aria-label=["']scrubberAria["']/iu,
      );
      expect(controls).toContain("t('previewPlayControls.scrubber'");
      const msgs = read("../../i18n/messages.ts");
      expect(msgs).toMatch(/Preview time cursor/iu);
    });

    it("Cinema passes source time, play state, dynamic step, and handlers into PreviewMultiView", () => {
      expect(src).toMatch(
        /<PreviewMultiView[\s\S]*?:current-time-s="sim\.scrubberT"/u,
      );
      expect(src).toMatch(/<PreviewMultiView[\s\S]*?:is-playing="playing"/u);
      expect(src).toMatch(/<PreviewMultiView[\s\S]*?:play-speed="playSpeed"/u);
      expect(src).toMatch(
        /<PreviewMultiView[\s\S]*?:step-s="sim\.telemetry\?\.meta\.dtHistorySec \?\? 0\.05"/u,
      );
      expect(src).toMatch(
        /<PreviewMultiView[\s\S]*?@toggle-play="togglePlay"/u,
      );
      expect(src).toMatch(/<PreviewMultiView[\s\S]*?@seek="seekPreview"/u);
    });

    it("Cinema no longer owns duplicated raw range inputs", () => {
      const live = stripComments(src);
      const inputs =
        live.match(/<input\b[\s\S]*?type=["']range["'][\s\S]*?\/?>/gu) ?? [];
      expect(inputs).toHaveLength(0);
    });
  });

  describe("Rule #15 — no Stage 4 scrubber regresses to unlabelled range input", () => {
    // J-STAGE4-LIVE.PHASE-2 — Stage 4 reduced to one scrubber surface
    // (Cinema). Page42/43 retired (router redirects to Cinema; the
    // visualisations live in the GNC Live Lab now).
    const STAGE4_SCRUBBER_PAGES = ["Page44Cinema.vue"] as const;

    it.each(STAGE4_SCRUBBER_PAGES)(
      '%s has no `<input type="range">` without an accessible name',
      (page) => {
        // Strip comments first — docblocks in these files intentionally
        // cite the pre-fix `<input type="range">` shape when explaining
        // the J-R7.FINDING9 closure (Rule #15 audit trail) and would
        // otherwise be flagged as unlabelled live inputs.
        const live = stripComments(read(page));
        // For each LIVE range input, the same element must carry EITHER
        // an `id=` (paired with `<label for>` checked above) OR an
        // inline `aria-label=` / `aria-labelledby=`. At least one MUST
        // be present (WCAG 4.1.2). The match terminator `>(?![^<]*<\/)`
        // accepts both `<input … />` and `<input … >` shapes.
        const inputs =
          live.match(/<input\b[\s\S]*?type=["']range["'][\s\S]*?\/?>/gu) ?? [];
        for (const inputTag of inputs) {
          const hasId = /\bid=["'][^"']+["']/u.test(inputTag);
          const hasAriaLabel = /\baria-label=["'][^"']+["']/u.test(inputTag);
          const hasAriaLabelledby = /\baria-labelledby=["'][^"']+["']/u.test(
            inputTag,
          );
          expect(
            hasId || hasAriaLabel || hasAriaLabelledby,
            `${page}: range input without accessible name — ${inputTag.slice(0, 220)}…`,
          ).toBe(true);
        }
      },
    );
  });
});
