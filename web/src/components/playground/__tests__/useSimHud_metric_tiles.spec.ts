// SPDX-License-Identifier: Apache-2.0
// useSimHud_metric_tiles.spec.ts — J-MOC Phase 2 STATIC half.
//
// Pins the 3 new HUD tiles + the 2 deferred tiles' NaN-sentinel contract.
// The Vue presentation shell is a thin pass-through over `projectHud`,
// so locking these projection functions locks the HUD's new tiles.

import { describe, expect, it } from "vitest";

import {
  G0,
  angleOfAttackDeg,
  betaSideslipDeg,
  dragForceN,
  fmtCompact,
  groundRangeM,
  lateralAccelG,
  omegaBodyMagRadS,
  projectHud,
  slantRangeM,
} from "../useSimHud";
import type { SnapshotJs } from "@/lib/wasm/types";

const baseSnapshot = (overrides: Partial<SnapshotJs> = {}): SnapshotJs =>
  ({
    t: 1.0,
    posNed: [0, 0, 0],
    velNed: [0, 0, 0],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 130,
    thrust: 0,
    altitude: 0,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 0,
    machNumber: 0,
    flightPhase: 0,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: 0,
    ...overrides,
  }) as SnapshotJs;

// ---------------------------------------------------------------------------
// omegaBodyMagRadS — the body-frame angular-rate magnitude tile
// ---------------------------------------------------------------------------

describe("omegaBodyMagRadS — STATIC half (already on SnapshotJs)", () => {
  it("returns 0 for null snapshot", () => {
    expect(omegaBodyMagRadS(null)).toBe(0);
  });

  it("returns 0 for zero rotation", () => {
    expect(omegaBodyMagRadS(baseSnapshot({ omegaBody: [0, 0, 0] }))).toBe(0);
  });

  it("matches sqrt(x² + y² + z²) for the canonical (3,4,12) case → 13", () => {
    expect(
      omegaBodyMagRadS(baseSnapshot({ omegaBody: [3, 4, 12] })),
    ).toBeCloseTo(13, 10);
  });

  it("handles single-axis spin (pitch only)", () => {
    expect(
      omegaBodyMagRadS(baseSnapshot({ omegaBody: [0, 1.5, 0] })),
    ).toBeCloseTo(1.5, 10);
  });

  it("treats NaN component as 0 (defensive)", () => {
    expect(
      omegaBodyMagRadS(baseSnapshot({ omegaBody: [NaN, 3, 4] })),
    ).toBeCloseTo(5, 10);
  });

  it("returns 0 for malformed shape", () => {
    expect(
      omegaBodyMagRadS(
        baseSnapshot({
          omegaBody: [1, 2] as unknown as [number, number, number],
        }),
      ),
    ).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// lateralAccelG — lateral specific-force magnitude tile
// ---------------------------------------------------------------------------

describe("lateralAccelG — STATIC half (derived from specificForceBodyMS2)", () => {
  it("returns 0 for null snapshot", () => {
    expect(lateralAccelG(null)).toBe(0);
  });

  it("returns 0 when only axial component (+X) is non-zero", () => {
    // Pure boost along nose axis (+X) is 0 lateral g — a textbook check.
    expect(
      lateralAccelG(baseSnapshot({ specificForceBodyMS2: [9.80665, 0, 0] })),
    ).toBe(0);
  });

  it("returns √(ay² + az²)/g0 for axial-orthogonal components", () => {
    // ay = 6 m/s², az = 8 m/s² → hypot = 10 m/s² → 10/g0 ≈ 1.0197 g.
    expect(
      lateralAccelG(baseSnapshot({ specificForceBodyMS2: [0, 6, 8] })),
    ).toBeCloseTo(10 / G0, 10);
  });

  it("ignores +X axial component when computing lateral", () => {
    // Booster + lateral wind: the axial X component must NOT contribute.
    const withAxial = lateralAccelG(
      baseSnapshot({ specificForceBodyMS2: [30, 3, 4] }),
    );
    const withoutAxial = lateralAccelG(
      baseSnapshot({ specificForceBodyMS2: [0, 3, 4] }),
    );
    expect(withAxial).toBeCloseTo(withoutAxial, 10);
    expect(withAxial).toBeCloseTo(5 / G0, 10);
  });

  it("treats malformed array as 0", () => {
    expect(
      lateralAccelG(
        baseSnapshot({
          specificForceBodyMS2: [1, 2] as unknown as [number, number, number],
        }),
      ),
    ).toBe(0);
  });

  it("NaN component → 0 (defensive)", () => {
    expect(
      lateralAccelG(baseSnapshot({ specificForceBodyMS2: [NaN, 0, NaN] })),
    ).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// J-MOC Phase 2 CLOSED — AoA + drag force read the genuine C++ aero fields.
// NaN sentinel survives ONLY for a stale module that omits the field.
// ---------------------------------------------------------------------------

describe("angleOfAttackDeg — reads SnapshotJs.alpha (rad → deg)", () => {
  it("converts the C++ radian alpha to degrees", () => {
    // alpha = π/18 rad → 10°.
    expect(
      angleOfAttackDeg(
        baseSnapshot({ alpha: Math.PI / 18 } as Partial<SnapshotJs>),
      ),
    ).toBeCloseTo(10, 9);
    // alpha = 0 is a VALID zero AoA — not a sentinel.
    expect(
      angleOfAttackDeg(baseSnapshot({ alpha: 0 } as Partial<SnapshotJs>)),
    ).toBe(0);
  });

  it("returns NaN for null OR a stale module without the alpha field", () => {
    expect(angleOfAttackDeg(null)).toBeNaN();
    // baseSnapshot() omits `alpha` → stale-module path → `—` sentinel.
    expect(angleOfAttackDeg(baseSnapshot({ machNumber: 2.5 }))).toBeNaN();
  });
});

describe("dragForceN — reads SnapshotJs.dragForceN (wind-axis N)", () => {
  it("forwards the genuine C++ drag verbatim", () => {
    expect(
      dragForceN(baseSnapshot({ dragForceN: 1234.5 } as Partial<SnapshotJs>)),
    ).toBe(1234.5);
    // Zero drag (low airspeed) is a VALID value, not a sentinel.
    expect(
      dragForceN(baseSnapshot({ dragForceN: 0 } as Partial<SnapshotJs>)),
    ).toBe(0);
  });

  it("returns NaN for null OR a stale module without the field", () => {
    expect(dragForceN(null)).toBeNaN();
    expect(dragForceN(baseSnapshot({ dynamicPressurePa: 50_000 }))).toBeNaN();
  });

  it("fmtCompact renders the — sentinel for the stale-module NaN", () => {
    expect(fmtCompact(NaN, 2)).toBe("—");
    expect(fmtCompact(angleOfAttackDeg(baseSnapshot()), 2)).toBe("—");
    expect(fmtCompact(dragForceN(baseSnapshot()), 1)).toBe("—");
  });
});

// ---------------------------------------------------------------------------
// projectHud — aggregate now exposes the 4 new fields
// ---------------------------------------------------------------------------

describe("projectHud — aggregates the new fields", () => {
  it("null snapshot → zeros for derived tiles, NaN for aero-diagnostic tiles", () => {
    const kpis = projectHud(null);
    expect(kpis.omegaBodyMagRadS).toBe(0);
    expect(kpis.lateralAccelG).toBe(0);
    expect(kpis.angleOfAttackDeg).toBeNaN();
    expect(kpis.dragForceN).toBeNaN();
  });

  it("snapshot with aero fields → all four tiles populated", () => {
    const kpis = projectHud(
      baseSnapshot({
        omegaBody: [0, 0, 5],
        specificForceBodyMS2: [0, 3, 4],
        alpha: Math.PI / 36,
        dragForceN: 880,
      } as Partial<SnapshotJs>),
    );
    expect(kpis.omegaBodyMagRadS).toBeCloseTo(5, 10);
    expect(kpis.lateralAccelG).toBeCloseTo(5 / G0, 10);
    expect(kpis.angleOfAttackDeg).toBeCloseTo(5, 9);
    expect(kpis.dragForceN).toBe(880);
  });

  it("stale module (no aero fields) → derived tiles populated, aero tiles NaN", () => {
    const kpis = projectHud(
      baseSnapshot({
        omegaBody: [0, 0, 5],
        specificForceBodyMS2: [0, 3, 4],
      }),
    );
    expect(kpis.omegaBodyMagRadS).toBeCloseTo(5, 10);
    expect(kpis.lateralAccelG).toBeCloseTo(5 / G0, 10);
    expect(kpis.angleOfAttackDeg).toBeNaN();
    expect(kpis.dragForceN).toBeNaN();
  });

  it("does not regress pre-J-MOC fields (Rule #20 backward-compat)", () => {
    const s = baseSnapshot({
      altitude: 1000,
      mass: 100,
      dynamicPressurePa: 5_000,
      machNumber: 0.85,
    });
    const kpis = projectHud(s);
    expect(kpis.altitudeM).toBe(1000);
    expect(kpis.massKg).toBe(100);
    expect(kpis.dynamicPressurePa).toBe(5_000);
    expect(kpis.mach).toBeCloseTo(0.85, 10);
  });

  it("exposes replay telemetry extras when present", () => {
    const kpis = projectHud(
      baseSnapshot({
        thrust: 1500,
        betaRad: Math.PI / 90,
        caCoeff: 0.31,
        cnCoeff: 0.42,
        cmCoeff: -0.07,
        densityKgM3: 0.9,
        temperatureK: 270,
        speedOfSoundMS: 330,
        massFlowKgS: 2.5,
        forceBodyMagN: 1500,
        momentBodyMagNm: 12,
      } as Partial<SnapshotJs>),
    );
    expect(kpis.thrustN).toBe(1500);
    expect(kpis.massFlowKgS).toBe(2.5);
    expect(kpis.betaSideslipDeg).toBeCloseTo(2, 9);
    expect(kpis.caCoeff).toBe(0.31);
    expect(kpis.cnCoeff).toBe(0.42);
    expect(kpis.cmCoeff).toBe(-0.07);
    expect(kpis.densityKgM3).toBe(0.9);
    expect(kpis.temperatureK).toBe(270);
    expect(kpis.speedOfSoundMS).toBe(330);
    expect(kpis.forceBodyMagN).toBe(1500);
    expect(kpis.momentBodyMagNm).toBe(12);
  });

  it("derives launch-relative distances from source posNed", () => {
    const s = baseSnapshot({ posNed: [300, 400, -120] });
    const kpis = projectHud(s);
    expect(groundRangeM(s)).toBe(500);
    expect(slantRangeM(s)).toBeCloseTo(Math.hypot(300, 400, 120), 10);
    expect(kpis.groundRangeM).toBe(500);
    expect(kpis.slantRangeM).toBeCloseTo(Math.hypot(300, 400, 120), 10);
    expect(kpis.northM).toBe(300);
    expect(kpis.eastM).toBe(400);
  });

  it("betaSideslipDeg returns NaN when the replay extra is absent", () => {
    expect(betaSideslipDeg(baseSnapshot())).toBeNaN();
  });
});
