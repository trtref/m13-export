/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-ENV-MSIS Phase 5D — Stage 4.4 Cinema atmosphere density overlay.
 *
 * The Cinema replay HUD gains an opt-in "Atmosphere" overlay that surfaces the
 * air density (ρ) the run integrated at the current replay-cursor altitude. The
 * value is the SAME per-sample density the C++ Simulator produced (threaded
 * through `mapRunResponse` → `currentSample.density` in Phase 4) — never
 * re-derived in the browser (Rule #36 provenance). The overlay is default OFF
 * so it never clutters the HUD unless the operator opts in (Rule #94).
 *
 * `Page44Cinema.vue` cannot be shallow-mounted in vitest without a live WebGL /
 * Cesium context, so — matching the established pattern for this file
 * (`page44_cinema_phase_aliasing.spec.ts`) — this is a source-contract test.
 * It locks:
 *   1. the toggle ref exists and defaults to `false`
 *   2. the density readout reads `currentSample.density` (the integrated value,
 *      not a fresh atmosphere query)
 *   3. the readout falls back to "—" for a missing density (Rule #36 — no
 *      fabricated zero on a mock-preview sample)
 *   4. the overlay badge + toolbar toggle are gated on the ref
 *   5. the i18n keys are wired (label + hint + readout format)
 *
 * A regression that (a) defaults the overlay ON, (b) re-queries a fresh
 * atmosphere table in the browser, or (c) drops the missing-density guard trips
 * one of these before it can land.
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

describe("Page 4.4 Cinema — atmosphere density overlay (Phase 5D)", () => {
  const src = readSrc("src/views/stage4/Page44Cinema.vue");

  it("declares the overlay toggle default OFF (Rule #94 opt-in)", () => {
    // Default MUST be false — the HUD stays uncluttered until the operator
    // asks for the overlay.
    expect(src).toMatch(/const atmosphereOverlayEnabled = ref\(false\)/);
  });

  it("derives the density readout from the integrated per-sample density", () => {
    // The readout reads `currentSample.density` — the density the run
    // integrated (forwarded by mapRunResponse in Phase 4). It MUST NOT
    // construct a fresh AtmosphereModel / re-query a table in the browser.
    expect(src).toMatch(/const hudDensityReadout = computed/);
    // sources the density off the replay sample
    expect(src).toMatch(/s\.density/);
    // altitude → km for the readout
    expect(src).toMatch(/s\.alt \/ 1000/);
    // No in-browser atmosphere re-derivation on the Cinema HUD path.
    expect(src).not.toMatch(/new\s+TabulatedAtmosphere/);
    expect(src).not.toMatch(/loadAtmosphereTable/);
  });

  it("guards a missing density with an em-dash (Rule #36 — no fabricated zero)", () => {
    // The readout renders "—" when density is absent (mock preview), never a
    // fabricated 0.000e+0 that would read as vacuum.
    expect(src).toMatch(/densityKgM3 == null \? "—"/);
    expect(src).toMatch(/altKm == null \? "—"/);
    // finite guard so NaN/Inf never reach the badge
    expect(src).toMatch(/Number\.isFinite\(s\.density\)/);
  });

  it("gates the overlay badge + toolbar toggle on the ref", () => {
    // The density readout badge only mounts when the overlay is enabled.
    expect(src).toMatch(
      /v-if="atmosphereOverlayEnabled"[\s\S]*?data-testid="cinema-atmosphere-density-readout"/,
    );
    // The toolbar toggle flips the ref + exposes aria-pressed for a11y.
    expect(src).toMatch(/data-testid="cinema-atmosphere-overlay-toggle"/);
    expect(src).toMatch(
      /@click="atmosphereOverlayEnabled = !atmosphereOverlayEnabled"/,
    );
    expect(src).toMatch(/:aria-pressed="atmosphereOverlayEnabled"/);
  });

  it("wires the i18n keys (label + hint + readout format)", () => {
    expect(src).toMatch(/stage4\.page44\.atmosphereOverlay/);
    expect(src).toMatch(/stage4\.page44\.atmosphereOverlayHint/);
    expect(src).toMatch(/stage4\.page44\.densityReadout/);
  });
});

describe("Page 4.4 Cinema — Phase 5D i18n parity", () => {
  const messages = readSrc("src/i18n/messages.ts");

  it("defines the three overlay keys in the source", () => {
    // Both EN + AR blocks carry the keys (parity is separately enforced by
    // messages_parity.spec.ts; here we just assert presence + the exact
    // {rho}/{alt} placeholders the readout formatter relies on).
    expect(messages).toMatch(/atmosphereOverlay: "Atmosphere"/);
    expect(messages).toMatch(/atmosphereOverlay: "الغلاف الجوّي"/);
    // Placeholder contract — the formatter passes { rho, alt }.
    const readoutLines = messages.match(/densityReadout: "[^"]*"/g) ?? [];
    expect(readoutLines.length).toBe(2);
    for (const line of readoutLines) {
      expect(line).toContain("{rho}");
      expect(line).toContain("{alt}");
    }
  });
});
