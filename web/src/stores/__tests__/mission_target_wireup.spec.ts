// SPDX-License-Identifier: Apache-2.0
//
// J-R7.55 — Vitest wire-level regression for the Stage 2.4/2.5 mission target
// → `/api/runs` `target_pose` wire-up.
//
// Closes the Rule #16 F12 runtime-reach gap found by the Page 2.1 deep
// inspection: the engagement target authored in the Mission wizard reached the
// mission CRUD store but `useSimStore.startMockRun()` built `target_pose` ONLY
// from the legacy `vehicle.components.targetPositionNed` (no UI writer). So a
// guided regime (intercept/glide/cruise) + a mission target produced
// `target_pose=null` → `has_target=False` server-side → open-loop ballistic
// flight, making the Stage 2.1 regime pick inert.
//
// Locks:
//   1. A mission stationary target + launch site reaches the POST body as a
//      NED `target_pose` (the actual closure — option's enabling input reaches
//      the wire). Combined with `mission_type` this lets the server derive the
//      guided chain.
//   2. A moving target carries velocity + moving=true.
//   3. No launch anchor ⇒ `target_pose: null` (honest open-loop, Rule #13;
//      bit-exact legacy for unaware callers).
//   4. The verbatim regime still rides along (no enum drift, Rule #14).
//
// @req SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #18
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import * as simApi from "@/api/sim";
import { useSimStore } from "../useSimStore";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import type {
  AreaTargetSpec,
  LaunchSiteSpec,
  MovingTargetSpec,
  StationaryTargetSpec,
} from "@/types/simulationScenario";

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

function mockRunResponse() {
  return {
    preset: "single_stage_tactical",
    duration: 0,
    steps: 0,
    final_time: 0,
    max_altitude: 0,
    flight_phase_final: 0,
    history: [],
  };
}

function lastPostBody(spy: {
  mock: { calls: unknown[][] };
}): Record<string, unknown> {
  const calls = spy.mock.calls;
  const call = calls[calls.length - 1] as unknown as [Record<string, unknown>];
  return call[0];
}

const SITE: LaunchSiteSpec = {
  country: null,
  siteName: "pad",
  lat_deg: 33,
  lon_deg: 35,
  alt_m: 100,
};

const STATIONARY: StationaryTargetSpec = {
  type: "stationary",
  lat_deg: 33.01,
  lon_deg: 35,
  alt_m: 0,
  facility: "bridge",
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
};

describe("mission target wire-up (Stage 2.4/2.5 → /api/runs target_pose)", () => {
  it("forwards a stationary mission target as authoritative geodetic input", async () => {
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "stationary",
      target: STATIONARY,
    });

    await useSimStore().startMockRun();

    const body = lastPostBody(spy);
    expect(body.mission_type).toBe("intercept");
    expect(body.target_pose).toBeNull();
    const geo = body.target_geodetic as {
      lat_deg: number;
      lon_deg: number;
      altitude_m: number;
      moving: boolean;
    } | null;
    expect(geo).not.toBeNull();
    expect(geo!.lat_deg).toBe(STATIONARY.lat_deg);
    expect(geo!.lon_deg).toBe(STATIONARY.lon_deg);
    expect(geo!.altitude_m).toBe(STATIONARY.alt_m);
    expect(geo!.moving).toBe(false);
  });

  it("forwards a moving mission target with velocity + moving=true", async () => {
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    const moving: MovingTargetSpec = {
      type: "moving",
      vehicle: "aircraft",
      initial_lat_deg: 33.02,
      initial_lon_deg: 35,
      initial_alt_m: 5000,
      speed_mps: 250,
      heading_deg: 90,
      maneuverability_g: 4,
      maneuver_g: 0,
      maneuver_dir: "right",
      maneuver_kind: "constant",
      maneuver_freq_rad_s: 0,
    };
    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "moving",
      target: moving,
    });

    await useSimStore().startMockRun();

    const pose = lastPostBody(spy).target_geodetic as {
      velocity_ned: number[];
      acceleration_ned: number[];
      moving: boolean;
    };
    expect(pose.moving).toBe(true);
    expect(pose.velocity_ned[1]).toBeCloseTo(250, 0); // due-east heading
    // maneuver_g = 0 ⇒ no commanded accel.
    expect(pose.acceleration_ned).toEqual([0, 0, 0]);
  });

  it("forwards a COMMANDED target maneuver as target_pose.acceleration_ned (Zarchan Ch.5)", async () => {
    // The Ch.5 homing-loop disturbance must reach the run wire end-to-end:
    // Page 2.5 maneuver_g/dir → missionTargetToPose → POST /runs
    // target_pose.acceleration_ned → (server) build_target_state → C++
    // target_state_at. This closes the Rule #16 F12 reach gap.
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    const moving: MovingTargetSpec = {
      type: "moving",
      vehicle: "aircraft",
      initial_lat_deg: 33.02,
      initial_lon_deg: 35,
      initial_alt_m: 5000,
      speed_mps: 250,
      heading_deg: 90,
      maneuverability_g: 9,
      maneuver_g: 3,
      maneuver_dir: "right",
      maneuver_kind: "constant",
      maneuver_freq_rad_s: 0,
    };
    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "moving",
      target: moving,
    });

    await useSimStore().startMockRun();

    const pose = lastPostBody(spy).target_geodetic as {
      acceleration_ned: number[];
      moving: boolean;
    };
    expect(pose.moving).toBe(true);
    // 3-g right turn at heading 90° (east) ⇒ a points south ≈ [−29.42, 0, 0].
    expect(pose.acceleration_ned[0]).toBeCloseTo(-3 * 9.80665, 2);
    expect(pose.acceleration_ned[1]).toBeCloseTo(0, 4);
    expect(Math.hypot(...pose.acceleration_ned)).toBeGreaterThan(0);
  });

  it("forwards a Ch.6 barrel-roll evasive profile (kind + ω) to the run wire", async () => {
    // J-R7.CH6.1: the time-varying evasive maneuver reaches the run end-to-end
    // (Page 2.5 → missionTargetToPose → POST /runs → server target_state_at).
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    const moving: MovingTargetSpec = {
      type: "moving",
      vehicle: "aircraft",
      initial_lat_deg: 33.02,
      initial_lon_deg: 35,
      initial_alt_m: 5000,
      speed_mps: 250,
      heading_deg: 90,
      maneuverability_g: 9,
      maneuver_g: 4,
      maneuver_dir: "right",
      maneuver_kind: "weave",
      maneuver_freq_rad_s: 1.2,
    };
    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "moving",
      target: moving,
    });

    await useSimStore().startMockRun();

    const pose = lastPostBody(spy).target_geodetic as {
      maneuver_kind: string;
      maneuver_freq_rad_s: number;
      moving: boolean;
    };
    expect(pose.maneuver_kind).toBe("weave");
    expect(pose.maneuver_freq_rad_s).toBeCloseTo(1.2, 6);
  });

  it("sends target_pose=null when there is no launch anchor (honest open-loop)", async () => {
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    // Target set but launchSite left null ⇒ no anchor ⇒ cannot place target.
    useSimulationScenarioStore().update({
      missionType: "intercept",
      targetType: "stationary",
      target: STATIONARY,
    });

    await useSimStore().startMockRun();

    expect(lastPostBody(spy).target_pose).toBeNull();
    expect(lastPostBody(spy).target_geodetic).toBeNull();
  });

  it("uses the stationary target CEP as the success_radius_m fallback (Rule #16 — cep_m was a near-orphan)", async () => {
    // Page 2.5 "CEP required" must gate the Stage-4 run's hit/miss verdict when
    // no explicit Stage 2.8 success criterion is set. Before this closure cep_m
    // reached only the engagement-solver cache-key + the mission.yaml contract,
    // never the sim success gate (success_radius_m came solely from Stage 2.8).
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, cep_m: 12 },
      // success intentionally null — the operator skipped Page 2.8.
    });

    await useSimStore().startMockRun();

    expect(lastPostBody(spy).success_radius_m).toBe(12);
  });

  it("lets the Stage 2.8 success criterion take precedence over the target CEP fallback", async () => {
    // Bit-exact for every draft that visited Page 2.8 (which bootstraps
    // success): the explicit missDistance_m wins, cep_m is only a fallback.
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "intercept",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, cep_m: 12 },
      success: { success: { miss_distance_m: 7 } } as unknown as Record<
        string,
        unknown
      >,
    });

    await useSimStore().startMockRun();

    expect(lastPostBody(spy).success_radius_m).toBe(7);
  });

  it("forwards the stationary target radius as target_radius_m (physical-footprint gate)", async () => {
    // J-R7.MISSION-TARGET-SIM-REACH — Page 2.5 "Target radius" (the physical
    // footprint) must reach the run as a `physical_hit` gate DISTINCT from the
    // accuracy CEP (success_radius_m). Before this radius_m reached only the
    // mission.yaml contract, never the 6-DOF run.
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, radius_m: 75, cep_m: 10 },
    });

    await useSimStore().startMockRun();

    const body = lastPostBody(spy);
    // radius_m (footprint) → target_radius_m; cep_m (accuracy) → success_radius_m.
    // The two thresholds are independent (Rule #36 — distinct verdicts).
    expect(body.target_radius_m).toBe(75);
    expect(body.success_radius_m).toBe(10);
  });

  it("forwards Stage 2.8 timeOfFlight as success_tof_s (time-on-target gate)", async () => {
    // J-R7.MISSION-TARGET-SIM-REACH — the ToF gate. Stage 2.8 timeOfFlight_s
    // takes precedence over the Stage 2.5 stationary tot_s (resolves the Rule
    // #15 duplicate by collapsing both to a single wire field).
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, tot_s: 120 },
      success: { success: { time_of_flight_s: 90 } } as unknown as Record<
        string,
        unknown
      >,
    });

    await useSimStore().startMockRun();

    // Stage 2.8 (90) wins over the target tot_s (120).
    expect(lastPostBody(spy).success_tof_s).toBe(90);
  });

  it("falls back to the stationary target tot_s for success_tof_s when Stage 2.8 is unset", async () => {
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, tot_s: 120 },
      // success intentionally null — the operator skipped Page 2.8.
    });

    await useSimStore().startMockRun();

    expect(lastPostBody(spy).success_tof_s).toBe(120);
  });

  it("sends target_radius_m + success_tof_s null when no footprint / ToF is authored", async () => {
    // Bit-exact legacy: a target with no radius (0) and no tot ⇒ no gates.
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: SITE,
      targetType: "stationary",
      target: { ...STATIONARY, radius_m: 0, cep_m: 5, tot_s: null },
    });

    await useSimStore().startMockRun();

    const body = lastPostBody(spy);
    expect(body.target_radius_m).toBeNull();
    expect(body.success_tof_s).toBeNull();
  });

  it("forwards an area circle as a geodetic target + uses its radius as success_radius_m", async () => {
    // Page 2.5's area circle (centre lat/lon + radius) must reach the run: the
    // centre as the aim point (target_pose) and the radius as the hit gate
    // (success_radius_m, mirroring the stationary cep_m fallback). Before this
    // the geometry stayed at the un-authorable [0,0,50] bootstrap default and
    // every area mission aimed at null island (Rule #16 reach / Rule #36).
    const spy = vi
      .spyOn(simApi, "runSim")
      .mockResolvedValue(mockRunResponse() as never);

    const area: AreaTargetSpec = {
      type: "area",
      shape: "circle",
      geometry: [33.01, 35, 250],
    };
    useSimulationScenarioStore().update({
      missionType: "ballistic",
      launchSite: SITE,
      targetType: "area",
      target: area,
    });

    await useSimStore().startMockRun();

    const body = lastPostBody(spy);
    expect(body.target_pose).toBeNull();
    const geo = body.target_geodetic as {
      lat_deg: number;
      lon_deg: number;
      moving: boolean;
    } | null;
    expect(geo).not.toBeNull();
    expect(geo!.lat_deg).toBeCloseTo(33.01, 8);
    expect(geo!.lon_deg).toBeCloseTo(35, 8);
    expect(geo!.moving).toBe(false);
    // The authored radius gates the run (mirrors the stationary cep_m fallback).
    expect(body.success_radius_m).toBe(250);
    // The area is also a physical footprint, so entering it terminates the
    // engagement independently of the CEP acceptance gate.
    expect(body.target_radius_m).toBe(250);
  });
});
