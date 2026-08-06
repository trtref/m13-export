/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * Rule #51 — `mapRunResponse()` KPI truth-source tests.
 *
 * Founded **2026-06-04** by J-R7.RULE51.{1,2,3} (D1-A/B/C/D/E closure).
 *
 * `mapRunResponse()` is the wire boundary between the FastAPI
 * `RunResponse` and the wizard's `TelemetryDataset`. Every KPI that
 * lands in `meta.*` MUST trace back to a `RunResponse` truth field
 * — not a re-derivation from the subsampled `samples[]` loop. This
 * file enforces that contract with a mix of direct mapping checks
 * and behavioural tests for the 5 D1 findings:
 *
 *   D1-A scrubber-vs-banner dual-source — meta.apogee_m is backend
 *        truth (run.max_altitude), meta.apogeeIndex is subsampled
 *        scrubber UX. The two are intentionally different sources.
 *   D1-B max_q_pa subsampled — `meta.max_q_pa` MUST equal
 *        `run.peak_q_pa` (truth), never the subsampled loop's max.
 *   D1-C maxG scalar derivative — `meta.maxG` MUST equal
 *        `run.peak_lateral_g` (truth), never `1+|dvx/dt|/9.81`.
 *   D1-D last-sample IMPACT — `meta.impactEvent` MUST trace to
 *        `run.impact_event`, the Cesium pin reads `kind` to
 *        conditional-label.
 *   D1-E alt clamp — per-sample `alt` MUST preserve negative values
 *        for sea-skim, and `meta.minAltitudeM` MUST surface the
 *        observed minimum.
 *
 * Companion to the Python wire test
 * (`py_glue/tests/test_run_response_kpi_truth_source.py`) which
 * locks the backend side (Pydantic required, finite values).
 */
import { describe, expect, it } from "vitest";

import { mapRunResponse, type RunResponse, type SnapshotOut } from "@/api/sim";

function _baseSnapshot(t: number, altitude: number, q: number): SnapshotOut {
  // Quaternion: identity (no rotation) so quatToEulerDeg returns zeros.
  return {
    t,
    pos_ned: [0, 0, -altitude], // NED: +Z down ⇒ altitude is -Z
    vel_ned: [0, 0, 0],
    gravity_ned_m_s2: [0, 0, 9.80665],
    quat: [1, 0, 0, 0],
    omega_body: [0, 0, 0],
    mass: 100,
    altitude,
    mach: 0,
    dynamic_pressure: q,
    thrust: 0,
    drag_force_n: 0,
    motor_on: false,
    flight_phase: 4,
    fin_deflections: [0, 0, 0, 0],
  };
}

function _baseResponse(overrides: Partial<RunResponse> = {}): RunResponse {
  return {
    preset: "single_stage_tactical",
    duration: 1,
    steps: 2,
    final_time: 1,
    max_altitude: 0,
    flight_phase_final: 4,
    history: [],
    ...overrides,
  };
}

describe("mapRunResponse — D1-A apogee dual-source intentional separation", () => {
  it("meta.apogee_m reads run.max_altitude (backend truth), NOT the subsampled max", () => {
    // Truth peak is 1002 m at t=0.50 (between the two snapshots).
    // Subsampled history only sees 1000 m + 998 m. The KPI banner MUST
    // report the truth (1002), not the subsampled max (1000).
    const run = _baseResponse({
      max_altitude: 1002,
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 998, reason: null },
      history: [_baseSnapshot(0, 1000, 0), _baseSnapshot(1, 998, 0)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.apogee_m).toBe(1002);
  });

  it("meta.apogeeIndex remains the subsampled peak (scrubber UX only)", () => {
    // The scrubber "Jump to apogee" button lands on the closest
    // subsampled snapshot — index 0 here (1000 > 998). The truth peak
    // (1002, between the two snapshots) is unrepresented in samples[].
    const run = _baseResponse({
      max_altitude: 1002,
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 998, reason: null },
      history: [_baseSnapshot(0, 1000, 0), _baseSnapshot(1, 998, 0)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.apogeeIndex).toBe(0);
    // Confirm the dual-source IS divergent in this fixture — banner !=
    // sample-at-index. The "(at scrubber)" label in Page42Charts.vue
    // is what tells the operator WHY.
    expect(dataset.samples[dataset.meta.apogeeIndex].alt).not.toBe(
      dataset.meta.apogee_m,
    );
  });
});

describe("mapRunResponse — D1-B peak_q_pa truth-source", () => {
  it("meta.max_q_pa reads run.peak_q_pa (truth, full-rate)", () => {
    // Real peak Q = 102_000 Pa at the boost-coast transition (0.05 s
    // window). Subsampled history only catches 85_000 Pa. Pre-fix the
    // KPI was 85 kPa (silent under-report); now it MUST be 102 kPa.
    const run = _baseResponse({
      peak_q_pa: 102_000,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 0, reason: null },
      history: [_baseSnapshot(0, 0, 80_000), _baseSnapshot(1, 0, 85_000)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.max_q_pa).toBe(102_000);
    // The KPI banner now reports the TRUE peak, not the subsampled max.
    expect(dataset.meta.max_q_pa).toBeGreaterThan(85_000);
  });

  it("falls back to subsampled max when run.peak_q_pa is undefined (legacy fixture)", () => {
    // Optional in TS to spare ~30 stale fixtures. Fallback preserves
    // the visual scaffolding (banner shows the next-best value) but
    // the Python Pydantic side enforces required so production never
    // hits this branch.
    const run = _baseResponse({
      history: [_baseSnapshot(0, 0, 80_000), _baseSnapshot(1, 0, 85_000)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.max_q_pa).toBe(85_000);
  });
});

describe("mapRunResponse — D1-C maxG truth-source (vector, not scalar)", () => {
  it("meta.maxG reads run.peak_lateral_g (full vector magnitude)", () => {
    // Real peak g = 5.0 from a sustained lateral turn (scalar speed
    // constant, ALL the g is lateral). Pre-fix the JS scalar-speed
    // derivative would have reported 1g; now it MUST report 5g.
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 5.0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 0, reason: null },
      history: [
        // Same scalar speed but vector direction changes — pre-fix this
        // would mask all lateral g as zero (dvx = 0).
        {
          ..._baseSnapshot(0, 0, 0),
          vel_ned: [100, 0, 0],
        },
        {
          ..._baseSnapshot(1, 0, 0),
          vel_ned: [0, 100, 0],
        },
      ],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.maxG).toBe(5.0);
  });

  it("per-sample g uses vector derivative (full |Δv⃗/Δt|/g_earth)", () => {
    // The per-sample `g` is for scrubber readouts ("g at scrubber").
    // It now uses the vector finite difference of vel_ned — pre-fix
    // it was a scalar derivative which lost lateral g entirely.
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 0, reason: null },
      history: [
        // Pure lateral velocity change: 0 → 9.80665 m/s in 1 s ⇒ a = 1g.
        // Pre-fix scalar derivative: |9.80665 - 0| / 1 / 9.81 = 1.0, ok
        // for axial; here the change is purely in the y-axis but the
        // scalar speed change is the same magnitude, so the OLD path
        // would happen to be right for this case. We're locking the
        // NEW formula (vector magnitude) returns the same value here:
        {
          ..._baseSnapshot(0, 0, 0),
          vel_ned: [0, 0, 0],
        },
        {
          ..._baseSnapshot(1, 0, 0),
          vel_ned: [0, 9.80665, 0],
        },
      ],
    });
    const dataset = mapRunResponse(run);
    // Per-sample g should be ~1g (a = 9.80665 m/s² ÷ g_earth).
    expect(dataset.samples[1].g).toBeCloseTo(1.0, 1);
  });
});

describe("mapRunResponse — D1-D impactEvent + Cesium pin provenance", () => {
  it("meta.impactEvent reads run.impact_event verbatim", () => {
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: {
        kind: "failed",
        t_s: 3.4,
        altitude_m: 850,
        reason: "max_q",
      },
      history: [_baseSnapshot(0, 0, 0)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.impactEvent?.kind).toBe("failed");
    expect(dataset.meta.impactEvent?.altitude_m).toBe(850);
    expect(dataset.meta.impactEvent?.reason).toBe("max_q");
  });

  it("meta.impactSite.alt reads from impact_event.altitude_m (NOT hardcoded 0)", () => {
    // Pre-fix `meta.impactSite.alt` was always 0 — a failed run ending aloft
    // run at 850 m would plant the Cesium pin AT GROUND LEVEL.
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: {
        kind: "failed",
        t_s: 3.4,
        altitude_m: 850,
        reason: "max_q",
      },
      history: [_baseSnapshot(0, 1, 0)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.impactSite.alt).toBe(850);
  });

  it("falls back to horizon-kind when run.impact_event is undefined", () => {
    // Defensive — legacy fixtures missing impact_event should NEVER
    // crash. Pre-fix the Cesium pin would have been undefined-deref.
    const run = _baseResponse({
      history: [_baseSnapshot(0, 1000, 0)],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.impactEvent?.kind).toBe("horizon");
  });
});

describe("mapRunResponse — geodetic display truth-source", () => {
  it("uses SnapshotOut.geodetic_lla for map coordinates instead of the Cape legacy fallback", () => {
    // Regression for the Sana'a screenshot failure: Stage 2 sent
    // launch_latitude_deg/launch_longitude_deg correctly and the backend
    // returned geodetic_lla, but mapRunResponse ignored it and projected the
    // NED track around its legacy Cape Canaveral default.
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 2251, reason: null },
      history: [
        {
          ..._baseSnapshot(0, 0, 0),
          pos_ned: [0, 0, 0],
          geodetic_lla: [15.3694, 44.191, 2250],
        },
        {
          ..._baseSnapshot(1, 1, 0),
          pos_ned: [3000, 0, -1],
          geodetic_lla: [15.39650229519594, 44.19100000000001, 2251],
        },
      ],
    });

    const dataset = mapRunResponse(run);

    expect(dataset.meta.launchSite).toEqual({
      lat: 15.3694,
      lon: 44.191,
      alt: 2250,
    });
    expect(dataset.samples[0].lat).toBeCloseTo(15.3694, 6);
    expect(dataset.samples[0].lon).toBeCloseTo(44.191, 6);
    expect(dataset.samples[0].alt).toBe(0);
    expect(dataset.samples[0].alt_world_m).toBe(2250);
    expect(dataset.samples[0].lat).not.toBeCloseTo(28.6082, 4);
    expect(dataset.samples[0].lon).not.toBeCloseTo(-80.6041, 4);
    expect(dataset.samples[1].lat).toBeCloseTo(15.39650229519594, 12);
    expect(dataset.samples[1].lon).toBeCloseTo(44.19100000000001, 12);
    expect(dataset.samples[1].alt_world_m).toBe(2251);
    expect(dataset.meta.impactSite.lat).toBeCloseTo(15.39650229519594, 12);
    expect(dataset.meta.impactSite.lon).toBeCloseTo(44.19100000000001, 12);
  });

  it("keeps the legacy Cape projection when no geodetic companion exists", () => {
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 0, altitude_m: 0, reason: null },
      history: [
        {
          ..._baseSnapshot(0, 0, 0),
          geodetic_lla: null,
        },
      ],
    });

    const dataset = mapRunResponse(run);

    expect(dataset.meta.launchSite).toEqual({
      lat: 28.6082,
      lon: -80.6041,
      alt: 5,
    });
    expect(dataset.samples[0].lat).toBeCloseTo(28.6082, 6);
    expect(dataset.samples[0].lon).toBeCloseTo(-80.6041, 6);
    expect(dataset.samples[0].alt_world_m).toBeUndefined();

    dataset.meta.launchSite.lat = 0;
    expect(mapRunResponse(run).meta.launchSite.lat).toBe(28.6082);
  });

  it("anchors meta.launchSite to the geodetic sample at the launch NED origin", () => {
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: 2251, reason: null },
      history: [
        {
          ..._baseSnapshot(1, 2251, 0),
          pos_ned: [3000, 0, -1],
          geodetic_lla: [15.39650229519594, 44.19100000000001, 2251],
        },
        {
          ..._baseSnapshot(0, 2250, 0),
          pos_ned: [0, 0, 0],
          geodetic_lla: [15.3694, 44.191, 2250],
        },
      ],
    });

    const dataset = mapRunResponse(run);

    expect(dataset.meta.launchSite).toEqual({
      lat: 15.3694,
      lon: 44.191,
      alt: 2250,
    });
    expect(dataset.samples[0].lat).toBeCloseTo(15.39650229519594, 12);
    expect(dataset.samples[0].lon).toBeCloseTo(44.19100000000001, 12);
  });
});

describe("mapRunResponse — D1-E alt clamp removed for sea-skim regime", () => {
  it("per-sample alt preserves negative altitudes (sea-skim under-wave)", () => {
    // Harpoon sliding under a wave crest: altitude -2 m relative to
    // mean sea level. Pre-fix `Math.max(0, s.altitude)` silently
    // snapped to 0, erasing the operator-authored regime.
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: -2, reason: null },
      history: [_baseSnapshot(0, 5, 0), _baseSnapshot(1, -2, 0)],
    });
    const dataset = mapRunResponse(run);
    // The negative altitude survives — chart can render it.
    expect(dataset.samples[1].alt).toBe(-2);
  });

  it("meta.minAltitudeM surfaces the lowest observed altitude", () => {
    const run = _baseResponse({
      peak_q_pa: 0,
      peak_lateral_g: 0,
      impact_event: { kind: "horizon", t_s: 1, altitude_m: -2, reason: null },
      history: [
        _baseSnapshot(0, 5, 0),
        _baseSnapshot(1, -2, 0),
        _baseSnapshot(2, 3, 0),
      ],
    });
    const dataset = mapRunResponse(run);
    expect(dataset.meta.minAltitudeM).toBe(-2);
  });
});
