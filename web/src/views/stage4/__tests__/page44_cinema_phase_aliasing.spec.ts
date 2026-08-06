/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-R7.RULE53.1 — D4-D closure: Cinema phase transition aliasing.
 *
 * Founded **2026-06-04**. Locks the nearest-neighbour phase pick that
 * replaces the pre-fix left-bracket pick.
 *
 * Pre-fix: `phase: a.phase` (left-bracketing snapshot) delayed every
 * phase transition by up to a full `history_min_dt` (~50 ms typical,
 * ~25 ms expected average lag) past the real C++ tick boundary. The
 * plume kept burning through 25 ms of Burnout; the badge flashed Coast
 * 25 ms too late.
 *
 * Post-fix: `phase: frac >= 0.5 ? b.phase : a.phase` — the nearest
 * snapshot wins. Worst-case lag drops from `dt` to `dt/2` (12.5 ms
 * @ 20 Hz). Tie at `frac=0.5` goes to `b` so transitions never linger
 * one frame longer than necessary (Rule #20 deterministic boundary).
 *
 * Source-text contract test — locks the formula in `Page44Cinema.vue`.
 * A regression to the left-only pick (`phase: a.phase`) trips this
 * test before it can land. The mathematical proof for the worst-case
 * lag is in `bracketSampleIndices` invariants (already tested in
 * `telemetry-index.spec.ts`).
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

describe("Page 4.4 Cinema — D4-D phase aliasing fix (Rule #53)", () => {
  const src = readSrc("src/views/stage4/Page44Cinema.vue");

  it("uses nearest-snapshot phase pick (not left-only)", () => {
    // The fix replaces `phase: a.phase` with a nearest-neighbour
    // ternary on the bracketing fraction. The exact form is locked so
    // a contributor who tries to revert to the pre-fix left-only pick
    // (which silently delays every transition by up to dt) trips
    // immediately.
    expect(src).toMatch(
      /const nearestPhase = frac >= 0\.5 \? b\.phase : a\.phase/,
    );
    expect(src).toMatch(/phase: nearestPhase/);
  });

  it("does NOT use the pre-fix left-only formula", () => {
    // Negative regression — if someone re-introduces `phase: a.phase`
    // directly in the return object the test catches it. The post-fix
    // form uses the `nearestPhase` local so a bare `phase: a.phase`
    // in the returned object is a regression marker.
    //
    // We allow `a.phase` to APPEAR in the source (the conditional
    // expression contains both `a.phase` and `b.phase`), but the
    // returned-object value MUST be `nearestPhase`.
    const returnBlock = src.match(
      /return \{[\s\S]+?phase: nearestPhase[\s\S]+?\}/,
    );
    expect(returnBlock).not.toBeNull();
    if (returnBlock) {
      // The matched block must NOT additionally carry `phase: a.phase`
      // as a separate property — that would mean the property was
      // assigned twice (Vue would take the latter; a regression).
      expect(returnBlock[0]).not.toMatch(/phase: a\.phase/);
    }
  });

  it("still interpolates scalar fields linearly (no regression on lerp)", () => {
    // The phase fix MUST not have broken the lerp on the 7 scalar
    // fields that DO admit linear interpolation. Pin the calls so a
    // regression to nearest-neighbour on, e.g., `alt` trips here.
    expect(src).toMatch(/alt: lerp\(a\.alt, b\.alt, effectiveFrac\)/);
    expect(src).toMatch(/speed: lerp\(a\.speed, b\.speed, frac\)/);
    expect(src).toMatch(/g: lerp\(a\.g, b\.g, frac\)/);
    expect(src).toMatch(/q: lerp\(a\.q, b\.q, frac\)/);
  });

  it("does not drop source-backed telemetry diagnostics before the HUD adapter", () => {
    expect(src).toMatch(/mach: lerpOptional\(a\.mach, b\.mach, frac\)/);
    expect(src).toMatch(
      /mass_flow: lerpOptional\(a\.mass_flow, b\.mass_flow, frac\)/,
    );
    expect(src).toMatch(/alpha: lerpOptional\(a\.alpha, b\.alpha, frac\)/);
    expect(src).toMatch(/beta: lerpOptional\(a\.beta, b\.beta, frac\)/);
    expect(src).toMatch(
      /drag_force_n: lerpOptional\(a\.drag_force_n, b\.drag_force_n, frac\)/,
    );
    expect(src).toMatch(
      /omega_body: lerpVec3Optional\(a\.omega_body, b\.omega_body, frac\)/,
    );
    expect(src).toMatch(
      /forces_body: lerpVec3Optional\(a\.forces_body, b\.forces_body, frac\)/,
    );
    expect(src).toMatch(
      /moments_body: lerpVec3Optional\(a\.moments_body, b\.moments_body, frac\)/,
    );
  });
});
