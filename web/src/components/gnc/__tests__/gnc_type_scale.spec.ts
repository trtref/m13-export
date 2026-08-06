// SPDX-License-Identifier: Apache-2.0
/**
 * J-GNC-TYPE-SCALE — typographic hierarchy guard for the operator surfaces.
 *
 * The GNC cockpit had no perceivable type hierarchy, and the cause was
 * arithmetic rather than taste:
 *
 *   * the design system ships a proper compact scale (micro 11 / mini 12 /
 *     tiny 13 / regular 15 / large 18) that had ~ZERO adoption — one call site
 *     in the whole of `src` — while the surfaces reimplemented those same
 *     sizes ad hoc with 222 arbitrary `text-[Npx]` declarations across six
 *     values (7, 8, 9, 10, 11, 15 px);
 *   * seven distinct sizes were crowded into the 7–12 px band, so adjacent
 *     "levels" differ by 1 px — ratios of 1.10–1.14×, below the ~1.2× a step
 *     needs to register. Size therefore could not encode rank;
 *   * `text-3xs`, annotated in the Tailwind config as "ALL CAPS labels", was
 *     72% of all scale usage, so the caps-label treatment WAS the default body
 *     style and caps could not encode emphasis either.
 *
 * A one-off cleanup would decay. These tests are a RATCHET: the arbitrary-size
 * population may shrink but never grow, and the semantic roles that replace it
 * must keep existing with `uppercase` confined to exactly one of them.
 */
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

const SRC = join(process.cwd(), "src");

function readAllSources(): { path: string; text: string }[] {
  const dirs = [join(SRC, "components", "gnc"), join(SRC, "views", "stage3")];
  const out: { path: string; text: string }[] = [];
  for (const dir of dirs) {
    for (const name of readdirSync(dir)) {
      if (!name.endsWith(".vue")) continue;
      out.push({
        path: join(dir, name),
        text: readFileSync(join(dir, name), "utf8"),
      });
    }
  }
  return out;
}

describe("GNC type scale — hierarchy guard", () => {
  const sources = readAllSources();
  const css = readFileSync(join(SRC, "styles", "main.css"), "utf8");

  it("defines the semantic type roles that replace ad-hoc pixel sizes", () => {
    for (const role of [
      ".type-title",
      ".type-body",
      ".type-label",
      ".type-value",
      ".type-meta",
    ]) {
      expect(css).toContain(role);
    }
  });

  it("permits `uppercase` in exactly ONE role — caps must stay a signal", () => {
    // Isolate each role block and count which ones apply `uppercase`.
    const roleBlocks = [...css.matchAll(/\.type-([a-z]+)\s*\{([^}]*)\}/g)];
    expect(roleBlocks.length).toBeGreaterThanOrEqual(5);
    const shouting = roleBlocks
      .filter(([, , body]) => /\buppercase\b/.test(body!))
      .map(([, name]) => name);
    // `.type-label` names an adjacent datum; every other role is sentence case.
    // If a second role ever adopts caps, caps stop marking anything.
    expect(shouting).toEqual(["label"]);
  });

  it("ratchets down the arbitrary `text-[Npx]` population", () => {
    // Baseline measured at the time the roles were introduced. This number is
    // allowed to FALL as surfaces migrate to the semantic roles; any increase
    // means a new call site reinvented the scale instead of using it.
    const BASELINE = 222;
    const found = sources.flatMap(({ path, text }) =>
      [...text.matchAll(/text-\[[0-9.]+px\]/g)].map((m) => `${path}: ${m[0]}`),
    );
    expect(found.length).toBeLessThanOrEqual(BASELINE);
  });

  it("keeps the chart card title on the title role, not another caps line", () => {
    const header = readFileSync(
      join(SRC, "components", "gnc", "GncChartCardHeader.vue"),
      "utf8",
    );
    // Read the title element's own `class` attribute only — comments in this
    // file legitimately discuss `uppercase`, so slicing raw text would match
    // the prose rather than the markup.
    const titleClass = header.match(
      /<span\s+class="([^"]*)"[^>]*data-testid="gnc-chart-card-title"/,
    )?.[1];
    expect(titleClass).toBeTruthy();
    expect(titleClass).toContain("type-title");
    // The card subject must not be rendered in the micro-caps label treatment;
    // it wins by contrast with the caps around it, not by joining them.
    expect(titleClass).not.toMatch(/\buppercase\b/);
    expect(titleClass).not.toMatch(/\btext-3xs\b/);

    // The header wrapper must not re-impose caps on its children either.
    const headerClass = header.match(/<header\s+class="([^"]*)"/)?.[1];
    expect(headerClass).toBeTruthy();
    expect(headerClass).not.toMatch(/\buppercase\b/);
  });
});
