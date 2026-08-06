/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * Rule #52 — `mapRunResponse()` phase categorisation tests.
 *
 * Founded **2026-06-04** by J-R7.RULE52.1 (D2 founding instance closure).
 *
 * Locks the corrected FlightPhase mapping so the founding D2 defect
 * can never silently regress. Pre-fix:
 *
 *   C++ id  C++ name        TS PHASE_NAMES (pre-fix)  Reality
 *   ──────  ──────────────  ────────────────────────  ──────────────
 *   0       SafeOnPad       "boost"                  ❌ should be preflight
 *   1       Preflight       "boost"                  ❌ should be preflight
 *   2       Armed           "coast"                  ❌ should be preflight
 *   3       Launch          "apogee"                 ❌ should be boost (motor lit!)
 *   4       PoweredAscent   "terminal"               ❌ should be boost (engine ON!)
 *   5       Burnout         "terminal"               🟡 coast is more accurate
 *   6-14    (8 phases)      undefined → "coast"      ❌ silent fallback
 *   255     SafeMode        undefined → "coast"      ❌ degraded state rendered healthy
 *
 * The new mapping sources from the generated mirror so adding any
 * C++ value triggers the codegen (Rule #52) before this test could
 * be wrong again.
 */
import { describe, expect, it } from "vitest";

import { mapRunResponse, type RunResponse, type SnapshotOut } from "@/api/sim";
import {
  FlightPhase,
  FLIGHT_PHASE_CATEGORY,
} from "@/types/enums/flight_phase.generated";

function _snapshot(phase: number): SnapshotOut {
  return {
    t: 0,
    pos_ned: [0, 0, 0],
    vel_ned: [0, 0, 0],
    gravity_ned_m_s2: [0, 0, 9.80665],
    quat: [1, 0, 0, 0],
    omega_body: [0, 0, 0],
    mass: 100,
    altitude: 0,
    mach: 0,
    dynamic_pressure: 0,
    thrust: 0,
    drag_force_n: 0,
    motor_on: false,
    flight_phase: phase,
    fin_deflections: [0, 0, 0, 0],
  };
}

function _response(history: SnapshotOut[]): RunResponse {
  return {
    preset: "single_stage_tactical",
    duration: 1,
    steps: history.length,
    final_time: history.length > 0 ? history[history.length - 1].t : 0,
    max_altitude: 0,
    flight_phase_final:
      history.length > 0 ? history[history.length - 1].flight_phase : 0,
    history,
  };
}

describe("mapRunResponse — D2 phase mapping closure (Rule #52)", () => {
  it("PoweredAscent (4) maps to boost, NOT terminal (pre-fix lie)", () => {
    // The single most operator-misleading defect: the motor was
    // FIRING but the HUD said "terminal" (the descent phase). An
    // operator watching the scrubber pre-fix would have thought
    // the rocket was already past apogee while it was still
    // accelerating upward.
    const dataset = mapRunResponse(
      _response([_snapshot(FlightPhase.PoweredAscent)]),
    );
    expect(dataset.samples[0].phase).toBe("boost");
  });

  it("Launch (3) maps to boost, NOT apogee (pre-fix lie)", () => {
    // Pre-fix Launch (first ignition moment) rendered as "apogee"
    // (the peak of flight). An operator watching real-time
    // telemetry would have seen the apogee phase at t=0.
    const dataset = mapRunResponse(_response([_snapshot(FlightPhase.Launch)]));
    expect(dataset.samples[0].phase).toBe("boost");
  });

  it("Armed (2) maps to preflight, NOT coast (pre-fix lie)", () => {
    const dataset = mapRunResponse(_response([_snapshot(FlightPhase.Armed)]));
    expect(dataset.samples[0].phase).toBe("preflight");
  });

  it("SafeMode (255) maps to safe, NOT silent coast", () => {
    const dataset = mapRunResponse(
      _response([_snapshot(FlightPhase.SafeMode)]),
    );
    expect(dataset.samples[0].phase).toBe("safe");
  });

  it("Midcourse (10) + Terminal (11) + ImpactPrep (12) all map honestly", () => {
    // Pre-fix all three fell through to "coast" — a Midcourse
    // homing phase looked the same as a CoastAscent gravity-turn,
    // and a Terminal+ImpactPrep dive looked identical too.
    const cases = [
      [FlightPhase.Midcourse, "coast"],
      [FlightPhase.Terminal, "terminal"],
      [FlightPhase.ImpactPrep, "terminal"],
      [FlightPhase.Impact, "terminal"],
      [FlightPhase.MissionComplete, "terminal"],
    ] as const;
    for (const [phaseId, expected] of cases) {
      const dataset = mapRunResponse(_response([_snapshot(phaseId)]));
      expect(dataset.samples[0].phase).toBe(expected);
    }
  });

  it("out-of-range phase id defaults to safe (defensive, NEVER coast)", () => {
    // A future C++ enum value that ships before the TS codegen
    // regenerates MUST render as `safe` — the most conservative
    // sentinel. Pre-fix the default was "coast" (the healthiest
    // category), so a malformed wire silently looked normal.
    const dataset = mapRunResponse(_response([_snapshot(999)]));
    expect(dataset.samples[0].phase).toBe("safe");
  });

  it("every C++ FlightPhase id has a defined UI category (Rule #52 coverage)", () => {
    // Walk the canonical generated id list and assert every
    // one resolves to a non-undefined category. A new C++ value
    // that the codegen forgot to map would trip this immediately
    // (defence-in-depth alongside the generator's
    // `assert_full_coverage` Python-side gate).
    for (const code of Object.values(FlightPhase)) {
      expect(FLIGHT_PHASE_CATEGORY[code]).toBeDefined();
    }
  });
});
