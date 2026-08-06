// SPDX-License-Identifier: Apache-2.0
// useSimHud.spec.ts — Pure-logic tests for the R4.5 HUD projection.
//
// We test the composable (a plain TS module) directly so this suite runs
// without `@vue/test-utils` — the .vue presentation shell is a thin pass-
// through over `projectHud`, so locking the composable locks the HUD.
//
// @req SR-UX-067 HUD ≥ 8 KPIs synchronised with the 3D scene
import { describe, expect, it } from "vitest";

import {
  DEFAULT_DRY_MASS_KG,
  DEFAULT_PROPELLANT_KG,
  G0,
  angleOfAttackDeg,
  betaSideslipDeg,
  densityKgM3,
  dragForceN,
  dynamicPressurePa,
  eastOffsetM,
  fuelFraction,
  fuelFractionForSpec,
  flightPhaseLabel,
  fmtCompact,
  gLoad,
  groundRangeM,
  lateralAccelG,
  machNumber,
  modeBadge,
  northOffsetM,
  projectHud,
  slantRangeM,
  speedMagnitudeMs,
  speedOfSoundMs,
  telemetrySampleToSnapshot,
} from "../useSimHud";
import type { SnapshotJs } from "@/lib/wasm/types";

function snap(overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return {
    t: 1.0,
    posNed: [0, 0, -100],
    velNed: [50, 0, -200],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 120,
    thrust: 1500,
    altitude: 100,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 0,
    machNumber: 0,
    flightPhase: 5,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
    ...overrides,
  };
}

function tlm(
  overrides: Partial<Parameters<typeof telemetrySampleToSnapshot>[0]> = {},
) {
  return {
    t: 1.5,
    alt: 1000,
    speed: 300,
    g: 2.5,
    thrust: 1500,
    pitch: 80,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost" as const,
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Atmosphere helpers
// ---------------------------------------------------------------------------

describe("densityKgM3", () => {
  it("returns 1.225 at sea level", () => {
    expect(densityKgM3(0)).toBeCloseTo(1.225, 6);
  });
  it("matches the 7-point table at the boundary points", () => {
    // The interpolator anchors at every lookup row, so the boundary
    // values must reproduce the table verbatim.
    expect(densityKgM3(5000)).toBeCloseTo(0.7364, 6);
    expect(densityKgM3(10000)).toBeCloseTo(0.4135, 6);
    expect(densityKgM3(20000)).toBeCloseTo(0.0889, 6);
    expect(densityKgM3(50000)).toBeCloseTo(0.001027, 6);
  });
  it("is monotonically decreasing across the troposphere", () => {
    const samples = [0, 1500, 3000, 6000, 9000, 12000, 18000, 25000];
    const values = samples.map(densityKgM3);
    for (let i = 1; i < values.length; ++i) {
      expect(values[i]).toBeLessThanOrEqual(values[i - 1]);
    }
  });
  it("clamps negative altitudes to sea-level density", () => {
    expect(densityKgM3(-100)).toBeCloseTo(1.225, 6);
  });
});

describe("speedOfSoundMs", () => {
  it("matches the table at the standard reference altitudes", () => {
    expect(speedOfSoundMs(0)).toBeCloseTo(340.29, 2);
    expect(speedOfSoundMs(11000)).toBeCloseTo(295.07, 2);
    expect(speedOfSoundMs(20000)).toBeCloseTo(295.07, 2);
  });
});

// ---------------------------------------------------------------------------
// Per-KPI projections
// ---------------------------------------------------------------------------

describe("speedMagnitudeMs", () => {
  it("returns 0 for null snapshot", () => {
    expect(speedMagnitudeMs(null)).toBe(0);
  });
  it("returns the L2 norm of velNed", () => {
    expect(speedMagnitudeMs(snap({ velNed: [3, 4, 0] }))).toBe(5);
    expect(speedMagnitudeMs(snap({ velNed: [0, 0, 0] }))).toBe(0);
  });
});

describe("machNumber", () => {
  it("is ≈ 1.0 at sea level with sound-speed velocity", () => {
    expect(
      machNumber(snap({ altitude: 0, velNed: [340.29, 0, 0] })),
    ).toBeCloseTo(1.0, 2);
  });
  it("is 0 for zero velocity", () => {
    expect(machNumber(snap({ altitude: 5000, velNed: [0, 0, 0] }))).toBe(0);
  });
});

// J-R7.35.7 — Mach number from the C++ simulator (no client recompute drift).
describe("J-R7.35.7 — Mach number from the wire", () => {
  it("uses the snapshot machNumber (C++ |V_air|/a) when > 0", () => {
    // Pick a value the client estimate would NOT produce, to prove the wire
    // wins: velNed/altitude here would give Mach ≈ 0.15, but the wire says 2.4.
    expect(
      machNumber(snap({ machNumber: 2.4, velNed: [50, 0, 0], altitude: 100 })),
    ).toBe(2.4);
  });
  it("falls back to the client speed/altitude estimate for legacy snapshots (machNumber 0)", () => {
    // Replay telemetry + pre-wire snapshots carry machNumber = 0 → client calc.
    const s = snap({ machNumber: 0, altitude: 0, velNed: [340.29, 0, 0] });
    expect(machNumber(s)).toBeCloseTo(1.0, 2);
  });
  it("replay adapter leaves machNumber 0 so the HUD uses the client estimate", () => {
    const s = telemetrySampleToSnapshot({
      t: 1,
      alt: 0,
      speed: 340.29,
      phase: "boost",
    });
    expect(s.machNumber).toBe(0);
    expect(machNumber(s)).toBeCloseTo(1.0, 2);
  });
  it("replay adapter uses explicit backend Mach when the sample carries it", () => {
    const s = telemetrySampleToSnapshot({
      t: 1,
      alt: 0,
      speed: 100,
      mach: 2.25,
      phase: "boost",
    });
    expect(s.machNumber).toBe(2.25);
    expect(machNumber(s)).toBe(2.25);
  });
});

describe("dynamicPressurePa", () => {
  it("is ½ ρ v² at sea level", () => {
    const q = dynamicPressurePa(snap({ altitude: 0, velNed: [10, 0, 0] }));
    expect(q).toBeCloseTo(0.5 * 1.225 * 100, 4);
  });
  it("drops as altitude rises (same speed)", () => {
    const v = [200, 0, 0] as number[];
    const qLow = dynamicPressurePa(snap({ altitude: 0, velNed: v }));
    const qHigh = dynamicPressurePa(snap({ altitude: 20000, velNed: v }));
    expect(qHigh).toBeLessThan(qLow);
  });
});

describe("gLoad", () => {
  it("returns 0 for null snapshot", () => {
    expect(gLoad(null)).toBe(0);
  });
  it("returns thrust / (mass · g)", () => {
    const s = snap({ mass: 100, thrust: 1000 });
    expect(gLoad(s)).toBeCloseTo(1000 / (100 * G0), 6);
  });
  it("returns 0 for zero / negative mass (no NaN)", () => {
    expect(gLoad(snap({ mass: 0, thrust: 1000 }))).toBe(0);
    expect(gLoad(snap({ mass: -1, thrust: 1000 }))).toBe(0);
  });
});

describe("fuelFraction", () => {
  it("is 1.0 for full tank (mass = dry + propellant)", () => {
    const total = DEFAULT_DRY_MASS_KG + DEFAULT_PROPELLANT_KG;
    expect(fuelFraction(snap({ mass: total }))).toBeCloseTo(1.0, 6);
  });
  it("is 0.0 when only dry mass remains", () => {
    expect(fuelFraction(snap({ mass: DEFAULT_DRY_MASS_KG }))).toBeCloseTo(
      0.0,
      6,
    );
  });
  it("clamps below 0 (over-burnt) and above 1 (over-fuelled)", () => {
    expect(fuelFraction(snap({ mass: 1 }))).toBe(0);
    expect(fuelFraction(snap({ mass: 9999 }))).toBe(1);
  });
});

// ---------------------------------------------------------------------------
// J-CINEMA.2.1 — g-load from body-frame specific force (F-EXPERT-2)
// ---------------------------------------------------------------------------

describe("J-CINEMA.2.1 — g-load from specific force", () => {
  it("uses |specificForceBodyMS2|/g0 when present + non-zero", () => {
    expect(gLoad(snap({ specificForceBodyMS2: [0, 0, 5 * G0] }))).toBeCloseTo(
      5,
      6,
    );
    expect(
      gLoad(snap({ specificForceBodyMS2: [3 * G0, 0, 4 * G0] })),
    ).toBeCloseTo(5, 6);
  });
  it("reads exactly 0 in free-fall (gravity excluded), not 1", () => {
    expect(
      gLoad(snap({ specificForceBodyMS2: [0, 0, 0], thrust: 0, mass: 100 })),
    ).toBe(0);
  });
  it("falls back to the T/W proxy for legacy snapshots (zero specific force)", () => {
    const s = snap({
      specificForceBodyMS2: [0, 0, 0],
      thrust: 1500,
      mass: 120,
    });
    expect(gLoad(s)).toBeCloseTo(1500 / (120 * G0), 6);
  });
});

// ---------------------------------------------------------------------------
// J-CINEMA.2.3 — dynamic pressure from airspeed (F-EXPERT-8)
// ---------------------------------------------------------------------------

describe("J-CINEMA.2.3 — dynamic pressure from airspeed", () => {
  it("uses the snapshot dynamicPressurePa (C++ airspeed-based) when > 0", () => {
    expect(dynamicPressurePa(snap({ dynamicPressurePa: 27000 }))).toBe(27000);
  });
  it("falls back to the groundspeed estimate when absent/zero", () => {
    const s = snap({ dynamicPressurePa: 0, velNed: [0, 0, -100], altitude: 0 });
    expect(dynamicPressurePa(s)).toBeCloseTo(0.5 * 1.225 * 100 * 100, 3);
  });
});

// ---------------------------------------------------------------------------
// J-CINEMA.2.2 — fuel% from the user's vehicle spec (F-EXPERT-6)
// ---------------------------------------------------------------------------

describe("J-CINEMA.2.2 — fuel% from vehicle spec", () => {
  const falcon = {
    mass_propellant_kg: 25000,
    mass_dry_kg: 4000,
    payload_mass_kg: 0,
  };
  it("tracks a large-propellant vehicle (Falcon 9) smoothly", () => {
    // half-burned: mass = dry + 0.5·prop = 4000 + 12500 = 16500
    expect(fuelFractionForSpec(snap({ mass: 16500 }), falcon)).toBeCloseTo(
      0.5,
      6,
    );
    expect(fuelFractionForSpec(snap({ mass: 29000 }), falcon)).toBeCloseTo(
      1.0,
      6,
    );
    expect(fuelFractionForSpec(snap({ mass: 4000 }), falcon)).toBeCloseTo(
      0.0,
      6,
    );
  });
  it("does NOT add payload to dry mass (metadata only)", () => {
    const spec = {
      mass_propellant_kg: 100,
      mass_dry_kg: 50,
      payload_mass_kg: 30,
    };
    // full = dry + prop = 150 (payload NOT added); half-burned mass = 100 → 0.5
    expect(fuelFractionForSpec(snap({ mass: 100 }), spec)).toBeCloseTo(0.5, 6);
  });
  it("falls back to the default constants without a usable spec", () => {
    const total = DEFAULT_DRY_MASS_KG + DEFAULT_PROPELLANT_KG;
    expect(fuelFractionForSpec(snap({ mass: total }), null)).toBeCloseTo(
      1.0,
      6,
    );
    expect(
      fuelFractionForSpec(snap({ mass: total }), {
        mass_propellant_kg: 0,
        mass_dry_kg: 10,
      }),
    ).toBeCloseTo(1.0, 6);
  });
});

// ---------------------------------------------------------------------------
// J-CINEMA.2.1/2.3 — telemetry adapter carries the server-run g + q
// ---------------------------------------------------------------------------

describe("J-CINEMA.2.1/2.3 — telemetry adapter carries g + q", () => {
  it("maps telemetry g into the body-X specific force so Replay shows real g", () => {
    const s = telemetrySampleToSnapshot({ t: 1, alt: 1000, speed: 200, g: 4 });
    expect(gLoad(s)).toBeCloseTo(4, 6);
  });
  it("maps telemetry q into dynamicPressurePa", () => {
    const s = telemetrySampleToSnapshot({
      t: 1,
      alt: 1000,
      speed: 200,
      q: 15000,
    });
    expect(dynamicPressurePa(s)).toBe(15000);
  });
  it("maps backend forces_body / mass into specific force and lateral g", () => {
    const s = telemetrySampleToSnapshot(
      tlm({
        mass: 100,
        forces_body: [1200, 30, 40],
        g: 99,
      }),
    );
    expect(gLoad(s)).toBeCloseTo(Math.hypot(12, 0.3, 0.4) / G0, 6);
    expect(lateralAccelG(s)).toBeCloseTo(0.5 / G0, 6);
  });
  it("keeps legacy scalar g axial so it does not masquerade as lateral g", () => {
    const s = telemetrySampleToSnapshot(tlm({ g: 4, forces_body: undefined }));
    expect(gLoad(s)).toBeCloseTo(4, 6);
    expect(lateralAccelG(s)).toBe(0);
  });
});

describe("flightPhaseLabel — Rule #52 generated mirror", () => {
  // J-R7.RULE52.1 — pre-fix this function hand-listed 15 invented
  // phase names ('Init', 'Loaded', 'Ignite', 'Liftoff', 'Boost',
  // 'Descent', 'Stage', 'Drogue', 'Crashed', 'Recovery') that did
  // NOT exist in the canonical C++ `FlightPhase` enum. The
  // re-export now sources from `flight_phase.generated.ts` so the
  // HUD reads the canonical names; this test locks the corrected
  // labels.
  it("maps integer phase enum to canonical C++ labels", () => {
    expect(flightPhaseLabel(0)).toBe("Safe on pad"); // was 'Init'
    expect(flightPhaseLabel(4)).toBe("Powered ascent"); // was unmapped → 'Liftoff'
    expect(flightPhaseLabel(5)).toBe("Burnout"); // was 'Boost'
    expect(flightPhaseLabel(11)).toBe("Terminal"); // ✓ already correct
    expect(flightPhaseLabel(13)).toBe("Impact"); // was 'Crashed'
    expect(flightPhaseLabel(255)).toBe("Safe mode"); // was unmapped → fallback
  });
  it('emits "Unknown" for null/undefined and a typed fallback for out-of-range', () => {
    expect(flightPhaseLabel(null)).toBe("Unknown");
    expect(flightPhaseLabel(undefined)).toBe("Unknown");
    expect(flightPhaseLabel(99)).toBe("Unknown phase 99");
  });
});

describe("fmtCompact", () => {
  it("formats sub-1k values with the requested precision", () => {
    expect(fmtCompact(123.456, 2)).toBe("123.46");
    expect(fmtCompact(7, 1)).toBe("7.0");
  });
  it("formats k-range values", () => {
    expect(fmtCompact(5000, 1)).toBe("5.0k");
    expect(fmtCompact(25400, 1)).toBe("25.4k");
  });
  it("formats M-range values", () => {
    expect(fmtCompact(2_500_000, 2)).toBe("2.50M");
  });
  it("appends a suffix when provided", () => {
    expect(fmtCompact(50, 1, " Pa")).toBe("50.0 Pa");
  });
  it('returns "—" for non-finite inputs', () => {
    expect(fmtCompact(Number.NaN)).toBe("—");
    expect(fmtCompact(Number.POSITIVE_INFINITY)).toBe("—");
  });
});

describe("modeBadge", () => {
  it.each([
    ["live" as const, "LIVE" as const, true],
    ["replay" as const, "REPLAY" as const, false],
    ["idle" as const, "IDLE" as const, false],
  ])(
    "mode=%s → badge text=%s pulse=%s",
    (mode, expectedText, expectedPulse) => {
      const b = modeBadge(mode);
      expect(b.text).toBe(expectedText);
      expect(b.pulse).toBe(expectedPulse);
    },
  );
});

// ---------------------------------------------------------------------------
// Aggregate projection — the shape the SimHud template renders
// ---------------------------------------------------------------------------

describe("projectHud", () => {
  it("returns idle defaults for null snapshot", () => {
    const k = projectHud(null);
    expect(k.t).toBe(0);
    expect(k.altitudeM).toBe(0);
    expect(k.speedMs).toBe(0);
    expect(k.mach).toBe(0);
    expect(k.gLoad).toBe(0);
    expect(k.dynamicPressurePa).toBe(0);
    expect(k.massKg).toBe(0);
    expect(k.fuelFraction).toBe(0);
    // J-R7.RULE52.1 — generated mirror returns 'Unknown' (canonical
    // sentinel) for a null phase, not the pre-fix '—' glyph.
    expect(k.phaseLabel).toBe("Unknown");
    expect(k.saturated).toBe(false);
  });

  it("exposes all 8 numeric KPIs + 2 status flags from a populated snapshot", () => {
    const k = projectHud(
      snap({
        t: 5.5,
        altitude: 8000,
        mass: 105,
        velNed: [0, 0, -300],
        thrust: 1200,
        flightPhase: 11,
        anySaturated: true,
      }),
    );
    expect(k.t).toBe(5.5);
    expect(k.altitudeM).toBe(8000);
    expect(k.speedMs).toBe(300);
    expect(k.mach).toBeGreaterThan(0);
    expect(k.gLoad).toBeGreaterThan(0);
    expect(k.dynamicPressurePa).toBeGreaterThan(0);
    expect(k.massKg).toBe(105);
    expect(k.fuelFraction).toBeGreaterThan(0);
    expect(k.fuelFraction).toBeLessThanOrEqual(1);
    expect(k.phaseLabel).toBe("Terminal");
    expect(k.saturated).toBe(true);
  });

  it("reactively reflects snapshot changes (no hidden caching)", () => {
    const a = projectHud(snap({ altitude: 100 }));
    const b = projectHud(snap({ altitude: 5000 }));
    expect(b.altitudeM).toBe(5000);
    expect(a.altitudeM).toBe(100);
    // Different snapshots → different objects (no shared mutable state).
    expect(a).not.toBe(b);
  });
});

// ---------------------------------------------------------------------------
// telemetrySampleToSnapshot — Replay-mode adapter
// ---------------------------------------------------------------------------

describe("telemetrySampleToSnapshot", () => {
  it("preserves t, altitude, thrust, anySaturated", () => {
    const s = telemetrySampleToSnapshot(
      tlm({ t: 3.2, alt: 500, thrust: 800, anySaturated: true }),
    );
    expect(s.t).toBe(3.2);
    expect(s.altitude).toBe(500);
    expect(s.thrust).toBe(800);
    expect(s.anySaturated).toBe(true);
  });

  it("passes replay-only telemetry diagnostics through to the HUD projection", () => {
    const s = telemetrySampleToSnapshot(
      tlm({
        alt: 300,
        north_m: 300,
        east_m: 400,
        mach: 1.8,
        omega_body: [0.1, -0.2, 0.3],
        alpha: Math.PI / 36,
        beta: -Math.PI / 90,
        drag_force_n: 456,
        density: 0.95,
        temperature: 277.5,
        speed_of_sound: 333.3,
        mass_flow: 1.25,
        CA: 0.31,
        CN: 0.42,
        CM: -0.08,
        forces_body: [100, 200, 300],
        moments_body: [1, 2, 2],
      }),
    );
    const k = projectHud(s);
    expect(s.omegaBody).toEqual([0.1, -0.2, 0.3]);
    expect(angleOfAttackDeg(s)).toBeCloseTo(5, 9);
    expect(betaSideslipDeg(s)).toBeCloseTo(-2, 9);
    expect(dragForceN(s)).toBe(456);
    expect(k.mach).toBe(1.8);
    expect(k.massFlowKgS).toBe(1.25);
    expect(k.densityKgM3).toBe(0.95);
    expect(k.temperatureK).toBe(277.5);
    expect(k.speedOfSoundMS).toBe(333.3);
    expect(k.groundRangeM).toBe(500);
    expect(k.slantRangeM).toBeCloseTo(Math.hypot(300, 400, 300), 9);
    expect(k.northM).toBe(300);
    expect(k.eastM).toBe(400);
    expect(k.caCoeff).toBe(0.31);
    expect(k.cnCoeff).toBe(0.42);
    expect(k.cmCoeff).toBe(-0.08);
    expect(k.forceBodyMagN).toBeCloseTo(Math.hypot(100, 200, 300), 9);
    expect(k.momentBodyMagNm).toBe(3);
  });

  it("does not fabricate replay range when north/east are absent", () => {
    const s = telemetrySampleToSnapshot(tlm({ alt: 300 }));
    expect(s.posNed).toEqual([0, 0, -300]);
    expect(groundRangeM(s)).toBeNaN();
    expect(slantRangeM(s)).toBeNaN();
    expect(northOffsetM(s)).toBeNaN();
    expect(eastOffsetM(s)).toBeNaN();
    const k = projectHud(s);
    expect(k.groundRangeM).toBeNaN();
    expect(k.slantRangeM).toBeNaN();
  });

  // J-CINEMA.FIN-THRUST-PARITY (2026-06-17) — the adapter must carry the run's
  // REAL per-fin deflections through to the 3D fin visualizer, not a hardcoded
  // zero vector. The Cinema control authority was invisible before this fix.
  it("passes the real finDeflections through when the sample supplies them", () => {
    const fins = [0.12, -0.05, 0.03, -0.11];
    const s = telemetrySampleToSnapshot(tlm({ finDeflections: fins }));
    expect(s.finDeflections).toEqual(fins);
  });

  it("falls back to the neutral [0,0,0,0] fin vector when the sample omits fins", () => {
    const s = telemetrySampleToSnapshot(tlm());
    expect(s.finDeflections).toEqual([0, 0, 0, 0]);
  });

  it("places vertical velocity along NED -Z when vz is omitted", () => {
    const s = telemetrySampleToSnapshot(tlm({ speed: 250 }));
    // vz default = -speed; rest of L2 norm is 0.
    expect(s.velNed[2]).toBe(-250);
    expect(s.velNed[0]).toBe(0);
  });

  it("honours an explicit vz and back-fills horizontal speed (with NED sign flip)", () => {
    // TelemetrySample.vz is up-positive; adapter flips to NED (+Z = down).
    const s = telemetrySampleToSnapshot(tlm({ speed: 50, vz: -30 }));
    // -s.vz = +30 → velNed[2] = +30 (descending in NED)
    expect(s.velNed[2]).toBe(30);
    // |v| = 50 → horizontal² = 2500 - 900 = 1600 → horizontal = 40
    expect(s.velNed[0]).toBeCloseTo(40, 6);
  });

  it("flips sign so up-positive vz becomes NED-down velNed[2]", () => {
    // Climbing rocket (up-positive vz=+300) → NED velNed[2] = -300.
    const climbing = telemetrySampleToSnapshot(tlm({ speed: 300, vz: 300 }));
    expect(climbing.velNed[2]).toBe(-300);
    // Descending rocket (vz=-260 up-positive) → NED velNed[2] = +260.
    const descending = telemetrySampleToSnapshot(tlm({ speed: 260, vz: -260 }));
    expect(descending.velNed[2]).toBe(260);
  });

  it("maps phase strings to the canonical FlightPhase int (J-R7.RULE52.1)", () => {
    // J-R7.RULE52.1 — D2 closure. The category → int mapping uses the
    // canonical representative for each UI bucket from the generated
    // `FlightPhase` enum (`web/src/types/enums/flight_phase.generated.ts`).
    // Pre-fix the mapping returned wrong codes (`boost → 5 (Burnout!)`,
    // `apogee → 7 (NearSpaceAscent!)`) — the test lawful here locks the
    // CORRECTED mapping so a future regression to the old hand-written
    // table trips immediately.
    expect(
      telemetrySampleToSnapshot(tlm({ phase: "preflight" })).flightPhase,
    ).toBe(0); // SafeOnPad
    expect(telemetrySampleToSnapshot(tlm({ phase: "boost" })).flightPhase).toBe(
      4,
    ); // PoweredAscent
    expect(telemetrySampleToSnapshot(tlm({ phase: "coast" })).flightPhase).toBe(
      6,
    ); // CoastAscent
    expect(
      telemetrySampleToSnapshot(tlm({ phase: "apogee" })).flightPhase,
    ).toBe(9); // Apogee
    expect(
      telemetrySampleToSnapshot(tlm({ phase: "terminal" })).flightPhase,
    ).toBe(11); // Terminal
    expect(telemetrySampleToSnapshot(tlm({ phase: "safe" })).flightPhase).toBe(
      255,
    ); // SafeMode
    expect(
      telemetrySampleToSnapshot(tlm({ phase: "unknown" as never })).flightPhase,
    ).toBe(0);
  });

  it("uses explicit mass when provided", () => {
    const s = telemetrySampleToSnapshot(tlm({ mass: 75 }));
    expect(s.mass).toBe(75);
  });

  it("back-fills mass from thrust + g-load when not provided", () => {
    // thrust = 1500 N, g = 2.5 → mass = 1500 / (2.5 · 9.80665) ≈ 61.18 kg
    const s = telemetrySampleToSnapshot(
      tlm({ thrust: 1500, g: 2.5, mass: undefined }),
    );
    expect(s.mass).toBeCloseTo(1500 / (2.5 * G0), 6);
  });

  it("falls back to full-tank default mass when thrust + g are missing", () => {
    const s = telemetrySampleToSnapshot(
      tlm({ thrust: undefined, g: undefined, mass: undefined }),
    );
    expect(s.mass).toBe(DEFAULT_DRY_MASS_KG + DEFAULT_PROPELLANT_KG);
  });

  it("emits identity quaternion (rotation handled by the 3D layer separately)", () => {
    const s = telemetrySampleToSnapshot(tlm({ pitch: 45, roll: 30, yaw: 90 }));
    expect(s.quat).toEqual([1, 0, 0, 0]);
  });
});
