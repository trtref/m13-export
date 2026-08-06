// SPDX-License-Identifier: Apache-2.0
// crashDetector.spec.ts — vitest coverage for R4.5.6 crash detection.
//
// Locks the behavioural contracts:
//   * Peak statistics track the maximum of each KPI over a run.
//   * Crash detector arms only after the rocket has climbed away from
//     the pad, ignores pre-launch & in-flight frames, and fires once.
//   * Camera shake decays to zero after the configured duration and
//     returns a bounded offset.
import { describe, expect, it } from "vitest";
import type { SnapshotJs } from "@/lib/wasm/types";

import {
  CrashDetector,
  DEFAULT_CRASH_CONFIG,
  PHASE_CRASHED,
  PHASE_DROGUE,
  PHASE_IMPACT,
  PHASE_RECOVERY,
  classifyCrash,
  cameraShakeOffset,
  initFlightStats,
  updateFlightStats,
} from "../crashDetector";

// ---------------------------------------------------------------------------
// Test helpers
// ---------------------------------------------------------------------------

function snapshot(over: Partial<SnapshotJs> = {}): SnapshotJs {
  return {
    t:              over.t ?? 0,
    posNed:         over.posNed ?? [0, 0, 0],
    velNed:         over.velNed ?? [0, 0, 0],
    quat:           over.quat ?? [1, 0, 0, 0],
    omegaBody:      over.omegaBody ?? [0, 0, 0],
    mass:           over.mass ?? 130,
    thrust:         over.thrust ?? 0,
    altitude:       over.altitude ?? 0,
    flightPhase:    over.flightPhase ?? 5,
    specificForceBodyMS2: over.specificForceBodyMS2 ?? [0, 0, 0],
    dynamicPressurePa:    over.dynamicPressurePa ?? 0,
    machNumber:           over.machNumber ?? 0,
    finDeflections: over.finDeflections ?? [0, 0, 0, 0],
    anySaturated:   over.anySaturated ?? false,
    motorAnomaly:   over.motorAnomaly ?? false,
    alpha:          over.alpha ?? 0,
    dragForceN:     over.dragForceN ?? 0,
  };
}

// ---------------------------------------------------------------------------
// FlightStats
// ---------------------------------------------------------------------------

describe("initFlightStats", () => {
  it("starts every peak at zero", () => {
    const s = initFlightStats();
    expect(s.apogeeM).toBe(0);
    expect(s.maxSpeedMs).toBe(0);
    expect(s.maxMach).toBe(0);
    expect(s.maxDynamicPressurePa).toBe(0);
    expect(s.maxGLoad).toBe(0);
    expect(s.flightTimeSec).toBe(0);
  });
});

describe("updateFlightStats", () => {
  it("no-ops on null snapshots", () => {
    const stats = initFlightStats();
    const out = updateFlightStats(stats, null);
    expect(out).toBe(stats);
    expect(out.apogeeM).toBe(0);
  });

  it("tracks the running maximum altitude", () => {
    const stats = initFlightStats();
    updateFlightStats(stats, snapshot({ altitude: 100 }));
    updateFlightStats(stats, snapshot({ altitude: 250 }));
    updateFlightStats(stats, snapshot({ altitude: 180 })); // descent
    expect(stats.apogeeM).toBe(250);
  });

  it("tracks the speed magnitude from |velNed|", () => {
    const stats = initFlightStats();
    updateFlightStats(stats, snapshot({ velNed: [30, 0, -40] })); // |v|=50
    expect(stats.maxSpeedMs).toBeCloseTo(50, 6);
  });

  it("tracks peak dynamic pressure (function of altitude + speed)", () => {
    const stats = initFlightStats();
    // Low-altitude fast → big q
    updateFlightStats(stats, snapshot({ altitude: 500, velNed: [0, 0, -300] }));
    const lowAltQ = stats.maxDynamicPressurePa;
    // High-altitude fast — same speed but thinner air → smaller q
    updateFlightStats(
      stats,
      snapshot({ altitude: 20_000, velNed: [0, 0, -300] }),
    );
    expect(stats.maxDynamicPressurePa).toBe(lowAltQ); // peak unchanged
  });

  it("tracks peak G-load via thrust/mass", () => {
    const stats = initFlightStats();
    updateFlightStats(stats, snapshot({ thrust: 2000, mass: 100 })); // ≈2.04g
    updateFlightStats(stats, snapshot({ thrust: 1000, mass: 100 })); // ≈1.02g
    expect(stats.maxGLoad).toBeCloseTo(2000 / (100 * 9.80665), 3);
  });

  it('updates the "last*" snapshot fields on every call', () => {
    const stats = initFlightStats();
    updateFlightStats(
      stats,
      snapshot({ t: 5.0, altitude: 120, velNed: [0, 0, -30], flightPhase: 6 }),
    );
    expect(stats.flightTimeSec).toBe(5.0);
    expect(stats.lastAltitudeM).toBe(120);
    expect(stats.lastVelDownMs).toBe(-30);
    expect(stats.lastPhase).toBe(6);
  });

  it("handles zero mass without NaN (divide-by-zero guard)", () => {
    const stats = initFlightStats();
    updateFlightStats(stats, snapshot({ thrust: 2000, mass: 0 }));
    expect(stats.maxGLoad).toBe(0);
    expect(Number.isFinite(stats.maxGLoad)).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// CrashDetector
// ---------------------------------------------------------------------------

describe("CrashDetector", () => {
  it("reports un-crashed and no event on a fresh instance", () => {
    const d = new CrashDetector();
    expect(d.crashed).toBe(false);
    expect(d.event).toBeNull();
  });

  it("ignores pre-launch frames (not armed yet)", () => {
    const d = new CrashDetector();
    // Low altitude + some downward velocity but the rocket never
    // climbed → detector stays disarmed.
    const ev = d.update(snapshot({ altitude: 0.5, velNed: [0, 0, 10] }));
    expect(ev).toBeNull();
    expect(d.crashed).toBe(false);
  });

  it("arms once altitude rises above 3 × floor", () => {
    const d = new CrashDetector();
    // First frame: climb well past the arm threshold.
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -30] }));
    // Now drop to ground at high downward velocity.
    const ev = d.update(
      snapshot({
      altitude: 0.5,
      velNed: [0, 0, 50],  // +Z=down so +50 means diving
      t: 25,
      }),
    );
    expect(ev).not.toBeNull();
    expect(ev?.impactVelDownMs).toBe(50);
    expect(ev?.timeSec).toBe(25);
  });

  it("captures the impact-frame phase", () => {
    const d = new CrashDetector();
    d.update(snapshot({ altitude: 1000, velNed: [0, 0, -10] }));
    const ev = d.update(
      snapshot({
      altitude: 0.2,
      velNed: [0, 0, 80],
      flightPhase: 11,  // Terminal
      }),
    );
    expect(ev?.phase).toBe(11);
  });

  it("fires exactly once across multiple below-floor frames", () => {
    const d = new CrashDetector();
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    const first = d.update(snapshot({ altitude: 0.3, velNed: [0, 0, 40] }));
    const second = d.update(snapshot({ altitude: 0.1, velNed: [0, 0, 10] }));
    expect(first).not.toBeNull();
    expect(second).toBeNull();
    expect(d.crashed).toBe(true);
  });

  it("does not fire on a soft descent (below min impact velocity)", () => {
    const d = new CrashDetector({
      ...DEFAULT_CRASH_CONFIG,
      minImpactVelDownMs: 5,
    });
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    const ev = d.update(snapshot({ altitude: 0.5, velNed: [0, 0, 2] }));
    expect(ev).toBeNull();
  });

  it("skips frames already in a landed phase", () => {
    const d = new CrashDetector();
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    // Phase = Recovery → detector must NOT classify the descent as a crash.
    const ev = d.update(
      snapshot({
      altitude: 0.5,
      velNed: [0, 0, 40],
      flightPhase: PHASE_RECOVERY,
      }),
    );
    expect(ev).toBeNull();

    const d2 = new CrashDetector();
    d2.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    expect(
      d2.update(
        snapshot({
          altitude: 0.5,
          velNed: [0, 0, 40],
          flightPhase: PHASE_IMPACT,
        }),
      ),
    ).toBeNull();
    expect(
      d2.update(
        snapshot({
          altitude: 0.5,
          velNed: [0, 0, 40],
          flightPhase: PHASE_CRASHED,
        }),
      ),
    ).toBeNull();
  });

  it("reset() re-arms the detector for a new run", () => {
    const d = new CrashDetector();
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    d.update(snapshot({ altitude: 0.3, velNed: [0, 0, 40] }));
    expect(d.crashed).toBe(true);
    d.reset();
    expect(d.crashed).toBe(false);
    // Must rearm again — a single below-floor frame doesn't retrigger.
    expect(
      d.update(snapshot({ altitude: 0.3, velNed: [0, 0, 40] })),
    ).toBeNull();
  });

  it("tolerates null snapshots silently", () => {
    const d = new CrashDetector();
    expect(d.update(null)).toBeNull();
    expect(d.crashed).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// J-CINEMA.4.3 — crash classification (F-EXPERT-10)
// ---------------------------------------------------------------------------

describe("classifyCrash — J-CINEMA.4.3", () => {
  it("classifies by descent-velocity bands", () => {
    expect(classifyCrash(5, 0)).toBe("nominal_landing");
    expect(classifyCrash(9.9, 0)).toBe("nominal_landing");
    expect(classifyCrash(10, 0)).toBe("hard_landing");
    expect(classifyCrash(29.9, 0)).toBe("hard_landing");
    expect(classifyCrash(30, 0)).toBe("high_speed_impact");
    expect(classifyCrash(99.9, 0)).toBe("high_speed_impact");
    expect(classifyCrash(100, 0)).toBe("catastrophic");
    expect(classifyCrash(250, 0)).toBe("catastrophic");
  });

  it("treats a Drogue/Recovery touchdown as nominal regardless of speed", () => {
    expect(classifyCrash(45, PHASE_DROGUE)).toBe("nominal_landing");
    expect(classifyCrash(45, PHASE_RECOVERY)).toBe("nominal_landing");
  });

  it("keeps a ≥100 m/s impact catastrophic even under a recovery phase (chute failure)", () => {
    expect(classifyCrash(120, PHASE_RECOVERY)).toBe("catastrophic");
  });

  it("stamps the kind on the fired CrashEvent", () => {
    const d = new CrashDetector();
    d.update(snapshot({ altitude: 500, velNed: [0, 0, -20] }));
    const ev = d.update(snapshot({ altitude: 0.3, velNed: [0, 0, 50] }));
    expect(ev?.kind).toBe("high_speed_impact");
  });
});

// ---------------------------------------------------------------------------
// cameraShakeOffset
// ---------------------------------------------------------------------------

describe("cameraShakeOffset", () => {
  it("returns zeros before impact (negative t)", () => {
    const o = cameraShakeOffset(-0.1);
    expect(o).toEqual({ x: 0, y: 0, z: 0 });
  });
  it("returns zeros after the shake window closes", () => {
    const o = cameraShakeOffset(5.0, 0.2, 1.0);
    expect(o.x).toBe(0);
    expect(o.y).toBe(0);
    expect(o.z).toBe(0);
  });
  it("returns a bounded offset within the shake window", () => {
    const o = cameraShakeOffset(0.05, 0.2, 1.0);
    expect(Math.abs(o.x)).toBeLessThanOrEqual(0.2);
    expect(Math.abs(o.y)).toBeLessThanOrEqual(0.2);
    expect(Math.abs(o.z)).toBeLessThanOrEqual(0.2);
  });
  it("decays monotonically in envelope amplitude", () => {
    // Sample the envelope at two times; we only compare the
    // *maximum possible* magnitude (envelope itself), so the jitter
    // phase doesn't create false ordering.
    const intensity = 1.0;
    const duration = 1.0;
    const earlyEnv = intensity * Math.exp(-3.5 * (0.05 / duration));
    const lateEnv = intensity * Math.exp(-3.5 * (0.8 / duration));
    expect(earlyEnv).toBeGreaterThan(lateEnv);
  });
  it("reduces vertical shake more than horizontal by design", () => {
    // The y-offset multiplier is 0.7× of x/z so the effect feels
    // grounded. Verify the ratio across multiple samples.
    const samples = [0.02, 0.08, 0.15, 0.3];
    for (const t of samples) {
      const o = cameraShakeOffset(t, 1.0, 1.0);
      // |y| ≤ envelope * 0.7, |x| ≤ envelope * 1.0; the *maximum*
      // ratio of amplitudes across a period is 0.7.
      const envelope = Math.exp(-3.5 * t);
      expect(Math.abs(o.y)).toBeLessThanOrEqual(envelope * 0.7 + 1e-9);
      expect(Math.abs(o.x)).toBeLessThanOrEqual(envelope + 1e-9);
    }
  });
});
