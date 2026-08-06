// SPDX-License-Identifier: Apache-2.0
// useSimHud_aero_pad_gate.spec.ts — GAP-31 frame-honesty.
//
// On the pad (pre-liftoff) the C++ aero model derives α/β from the WIND-
// relative velocity, so a ≥ 5 m/s crosswind makes it report a large angle of
// attack (e.g. α = −135°) and non-zero CN/CM while ground speed is 0. The HUD
// used to render those as flight quantities next to a `speed 0` KPI — a frame
// mix. `projectHud` now flags `aeroAnglesMeaningful=false` in the pre-liftoff
// phases so SimHud renders the `—` sentinel there. The raw projection VALUES
// stay unchanged (physics truth for the force path / history charts).

import { describe, expect, it } from "vitest";

import { areAeroAnglesMeaningful, projectHud } from "../useSimHud";
import { FlightPhase } from "@/types/enums/flight_phase.generated";
import type { SnapshotJs } from "@/lib/wasm/types";

const snap = (overrides: Partial<SnapshotJs> = {}): SnapshotJs =>
  ({
    t: 0,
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
    flightPhase: FlightPhase.SafeOnPad,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: 0,
    // The wind-induced pad angles the audit flagged (α = −135°, β = −14.8°).
    alpha: (-135 * Math.PI) / 180,
    beta: (-14.8 * Math.PI) / 180,
    caCoeff: 0.3,
    cnCoeff: 0.42,
    cmCoeff: -0.07,
    betaRad: (-14.8 * Math.PI) / 180,
    ...overrides,
  }) as SnapshotJs;

describe("areAeroAnglesMeaningful — pre-liftoff gate (GAP-31)", () => {
  it("is false for null", () => {
    expect(areAeroAnglesMeaningful(null)).toBe(false);
  });

  it("is false in every pre-liftoff (on-pad) phase", () => {
    for (const p of [
      FlightPhase.SafeOnPad,
      FlightPhase.Preflight,
      FlightPhase.Armed,
    ]) {
      expect(areAeroAnglesMeaningful(snap({ flightPhase: p }))).toBe(false);
    }
  });

  it("is true once the vehicle has lifted off (boost / coast / terminal)", () => {
    for (const p of [
      FlightPhase.Launch,
      FlightPhase.PoweredAscent,
      FlightPhase.CoastAscent,
      FlightPhase.Apogee,
      FlightPhase.Terminal,
    ]) {
      expect(areAeroAnglesMeaningful(snap({ flightPhase: p }))).toBe(true);
    }
  });
});

describe("projectHud — aero tiles gated on the pad (GAP-31)", () => {
  it("flags aeroAnglesMeaningful=false on the pad but PRESERVES the raw values", () => {
    const kpis = projectHud(snap({ flightPhase: FlightPhase.SafeOnPad }));
    // The SimHud template reads this flag to show `—` instead of a phantom AoA.
    expect(kpis.aeroAnglesMeaningful).toBe(false);
    // The physics-truth values are UNCHANGED (Rule #20) — the force path,
    // history charts, and PDF report keep the real numbers.
    expect(kpis.angleOfAttackDeg).toBeCloseTo(-135, 6);
    expect(kpis.betaSideslipDeg).toBeCloseTo(-14.8, 6);
    expect(kpis.caCoeff).toBeCloseTo(0.3, 6);
    expect(kpis.cnCoeff).toBeCloseTo(0.42, 6);
    expect(kpis.cmCoeff).toBeCloseTo(-0.07, 6);
  });

  it("flags aeroAnglesMeaningful=true in powered ascent", () => {
    const kpis = projectHud(snap({ flightPhase: FlightPhase.PoweredAscent }));
    expect(kpis.aeroAnglesMeaningful).toBe(true);
    expect(kpis.angleOfAttackDeg).toBeCloseTo(-135, 6);
  });
});
