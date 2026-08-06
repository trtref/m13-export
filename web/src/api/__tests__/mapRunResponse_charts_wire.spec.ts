/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
/**
 * J-GNC-LIVE-LAB.CHARTS — `mapRunResponse()` forwards the per-sample
 * wire fields the mini-charts band consumes (omega_body, fin_deflections,
 * mach, vel_ned). Pre-CHARTS these silently dropped from `TelemetrySample`,
 * capping the Live Lab at the 2D Range/Altitude plot (Gap A).
 *
 * Locks two contracts:
 *   1. Every wire field carried by `SnapshotOut` lands on the matching
 *      `TelemetrySample` key (Rule #20 — bit-exact pass-through, no
 *      conversion at the wire layer).
 *   2. The Python `SnapshotOut` already produces them; the failure
 *      mode the test guards against is a future refactor that drops
 *      them from `mapRunResponse` silently — which is exactly how this
 *      Gap A persisted unnoticed for the founding rounds of the Lab.
 */
import { describe, expect, it } from "vitest";

import { mapRunResponse, type RunResponse, type SnapshotOut } from "@/api/sim";
import {
  emptyGncGuidanceTrace,
  type GncTraceSample,
} from "@/lib/mock-telemetry";

function _snapshot(
  t: number,
  overrides: Partial<SnapshotOut> = {},
): SnapshotOut {
  return {
    t,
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
    motor_on: false,
    flight_phase: 0,
    fin_deflections: [],
    ...overrides,
    drag_force_n: overrides.drag_force_n ?? 0,
  };
}

function _runResponse(history: SnapshotOut[]): RunResponse {
  return {
    preset: "test",
    duration: history.length > 0 ? history[history.length - 1]!.t : 0,
    integrator: "rk4",
    max_altitude: 0,
    peak_q_pa: 0,
    peak_lateral_g: 0,
    history,
  } as unknown as RunResponse;
}

function _traceSample(overrides: Partial<GncTraceSample> = {}): GncTraceSample {
  return {
    tick: 0,
    t: 0,
    flight_phase: 0,
    nav_fired: true,
    guidance_fired: true,
    control_fired: true,
    allocation_fired: true,
    tick_us: 42,
    keep_running: true,
    sat_flag: false,
    allocator_saturation_available: true,
    allocator_saturated: false,
    nav: {
      pos_ned: [1, 2, 3],
      vel_ned: [4, 5, 6],
      quat: [1, 0, 0, 0],
      omega_body: [0.1, 0.2, 0.3],
      accel_body: [7, 8, 9],
      has_accel_body: true,
      mass: 100,
      thrust: 10,
      alt: 123,
      actuator_positions: [0.01, 0.02, 0.03, 0.04],
      has_actuator_positions: true,
      los_rate_meas_ned: [0.4, 0.5, 0.6],
      has_los_rate_meas: true,
      seeker_gated: false,
      target_accel_est_ned: [0.7, 0.8, 0.9],
      has_target_accel_est: true,
      has_covariance: true,
      covariance_rows: 15,
      covariance_cols: 15,
      covariance_trace: 1.5,
      has_filter_diagnostics: true,
      health: 1,
      failure_reason: 0,
      state_valid: true,
      reset_count: 0,
      innovation_norm: 0.12,
      innovation_chi2: 0.34,
      rejections_total: 2,
      gps: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      imu: {
        supported: true,
        samples: 1,
        propagated: 1,
        invalid: 0,
        last_sample_time_s: 0,
        last_propagated_time_s: 0,
        last_status: 3,
      },
      baro: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      mag: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      q_dynamic_pa_used: 0,
      previous_q_dynamic_pa: 0,
      has_previous_q_dynamic_pa: false,
      air_data_source: 0,
    },
    guidance: {
      ...emptyGncGuidanceTrace(),
      mode: 1,
      accel_cmd_ned: [11, 12, 13],
      has_accel_cmd: true,
      quat_cmd: [1, 0, 0, 0],
      has_quat_cmd: false,
      omega_cmd: [0.2, 0.3, 0.4],
      has_omega_cmd: true,
      thrust_cmd: 99,
      has_thrust_cmd: true,
      los_los_rate: [0.01, 0.02, 0.03],
      has_los_los_rate: true,
      time_to_go: 4.2,
      has_time_to_go: true,
      angular_accel_cmd_body: [0.5, 0.6, 0.7],
      has_angular_accel_cmd: true,
      fin_cmd_direct: [0.01, -0.02, 0.03, -0.04],
      has_fin_cmd_direct: true,
      alt_setpoint_m: 1320,
      has_alt_setpoint: true,
      alt_datum_m: 1200,
      air_alt_msl_offset_m: 2251.3,
      diagnostic_kind: 2,
      is_augmented_pn: true,
      los_filter_rejections: 3,
      has_min_range: true,
      min_range_m: 42,
      has_opn_diagnostics: true,
      opn_t_go: 3.2,
      opn_closing_speed: 145,
      opn_zem: [8, 9, 10],
      controller_selected_output_domains: ["attitude_quaternion"],
    },
    control: {
      moment_body: [21, 22, 23],
      force_body: [24, 25, 26],
      saturated: true,
      has_rcs_request: false,
      rcs_request_count: 0,
      rcs_request_l1: 0,
      diagnostic_kind: 4,
      has_pid_integrators: true,
      omega_integrator: [0.01, 0.02, 0.03],
      attitude_integrator: [0.04, 0.05, 0.06],
      has_lqr_diagnostics: true,
      lqr_gain_rows: 3,
      lqr_gain_cols: 6,
      lqr_gain_fro_norm: 1.25,
      lqr_cost_trace: 7.5,
      lqr_dare_iterations: 18,
      has_sliding_diagnostics: true,
      sliding_surface: [0.2, 0.3, 0.4],
      unsat_moment_body: [31, 32, 33],
      has_mpc_diagnostics: true,
      mpc_iterations: 9,
      mpc_converged: false,
      mpc_primal_residual: 0.001,
      mpc_dual_residual: 0.002,
      mpc_solution_l1: 4.5,
      has_hinf_diagnostics: true,
      hinf_controller_order: 4,
      hinf_state_l1: 0.75,
      has_active_gains: false,
      active_gain_count: 0,
      active_gains: [],
    },
    actuator: {
      fin_cmd: [0.01, -0.02, 0.03, -0.04],
      tvc_gimbal: [0.1, -0.1],
      rcs_pulse_count: 0,
      rcs_pulse_l1: 0,
    },
    actual: {
      fin_deflections: [0.011, -0.019, 0.029, -0.039],
      fin_pos_saturated: [false, true, false, false],
      fin_rate_saturated: [false, false, true, false],
      any_saturated: true,
      motor_anomaly: false,
      mach: 1.7,
      dynamic_pressure: 12000,
      alpha: 0.02,
      beta: -0.01,
      CA: 0.3,
      CN: 0.4,
      CM: 0.05,
      CM_static: 0.03,
      CM_damping: -0.01,
      CM_control: 0.02,
      CM_reference_transfer: 0.01,
      forces_body: [100, 200, 300],
      moments_body: [10, 20, 30],
      has_hinge_moment: false,
      hinge_moment_per_fin_Nm: [0, 0, 0, 0],
    },
    ...overrides,
  };
}

describe("mapRunResponse — J-GNC-LIVE-LAB.CHARTS wire forwards", () => {
  it("preserves world altitudes, target snapshot, and CPA time separately from pad-relative altitude", () => {
    const run = {
      ..._runResponse([
        _snapshot(0, {
          altitude: 0,
          quat: [0.5, 0.5, 0.5, 0.5],
          altitude_msl_m: 2255,
          ground_clearance_m: 12.5,
          ground_surface_kind: "route_dem_wgs84_hae",
          has_altitude_msl: true,
          geodetic_lla: [15.3694, 44.191, 2250.3],
        }),
        _snapshot(3.456, {
          altitude: -8930,
          altitude_msl_m: -1.94,
          ground_clearance_m: -3.2e-11,
          ground_surface_kind: "route_dem_wgs84_hae",
          has_altitude_msl: true,
          terminal_interpolated: true,
          terminal_interpolation_fraction: 0.37,
          geodetic_lla: [16.824, 41.978, -5.8],
        }),
      ]),
      target_geodetic_at_run: {
        lat_deg: 16.8241664,
        lon_deg: 41.9783172,
        altitude_m: -1.94,
        altitude_reference: "msl" as const,
        resolved_altitude_hae_m: -5.88,
      },
      target_pose_at_run: {
        position_ned: [162166.96, -235769.79, 8942.87] as [
          number,
          number,
          number,
        ],
      },
      miss: {
        metric_kind: "cpa" as const,
        intercepted: true,
        miss_distance_m: 2.1,
        miss_vertical_m: 0.4,
        time_of_cpa_s: 3.4557,
        min_range_m: 2.1,
        success_radius_m: 5,
        hit: true,
        target_radius_m: 5,
        physical_hit: true,
        success_tof_s: null,
        tof_met: null,
      },
    } as RunResponse;

    const dataset = mapRunResponse(run);
    expect(dataset.samples[0]!.alt).toBe(0);
    expect(dataset.samples[0]!.quat_body_to_launch_ned).toEqual([
      0.5, 0.5, 0.5, 0.5,
    ]);
    expect(dataset.samples[0]!.alt_msl_m).toBe(2255);
    expect(dataset.samples[0]!.ground_clearance_m).toBe(12.5);
    expect(dataset.samples[0]!.ground_surface_kind).toBe("route_dem_wgs84_hae");
    expect(dataset.samples[1]!.alt_msl_m).toBe(-1.94);
    expect(dataset.samples[1]!.ground_clearance_m).toBe(-3.2e-11);
    expect(dataset.samples[1]!.ground_surface_kind).toBe("route_dem_wgs84_hae");
    expect(dataset.samples[1]!.terminal_interpolated).toBe(true);
    expect(dataset.samples[1]!.terminal_interpolation_fraction).toBe(0.37);
    expect(dataset.meta.launchWorldAltitudeM).toBeCloseTo(2250.3, 6);
    expect(dataset.meta.endWorldAltitudeM).toBeCloseTo(-5.8, 6);
    expect(dataset.meta.targetWorldAltitudeM).toBeCloseTo(-5.88, 6);
    expect(dataset.meta.timeOfCpaS).toBeCloseTo(3.4557, 7);
    expect(dataset.meta.missSuccessRadiusM).toBe(5);
    expect(dataset.meta.missHit).toBe(true);
    expect(dataset.meta.missTargetRadiusM).toBe(5);
    expect(dataset.meta.missPhysicalHit).toBe(true);
    expect(dataset.meta.targetPoseNed).toEqual([
      162166.96, -235769.79, 8942.87,
    ]);
  });

  it("keeps target-radius entry distinct from CPA in telemetry metadata", () => {
    const run = {
      ..._runResponse([_snapshot(0), _snapshot(0.581)]),
      impact_event: {
        kind: "target_intercept" as const,
        t_s: 0.581,
        altitude_m: 9,
        geodetic_altitude_hae_m: 2259.31,
        ground_clearance_m: 9,
        reason: null,
      },
      miss: {
        metric_kind: "target_entry" as const,
        intercepted: false,
        miss_distance_m: 1,
        miss_vertical_m: null,
        time_of_cpa_s: null,
        min_range_m: 1,
        target_reached: true,
        time_of_target_reach_s: 0.581,
        range_at_target_reach_m: 1,
        success_radius_m: 0.5,
        hit: false,
        target_radius_m: 1,
        physical_hit: true,
        success_tof_s: null,
        tof_met: null,
      },
    } as RunResponse;

    const dataset = mapRunResponse(run);
    const impactEvent = dataset.meta.impactEvent;
    expect(impactEvent).not.toBeNull();
    expect(impactEvent!.kind).toBe("target_intercept");
    expect(impactEvent!.geodetic_altitude_hae_m).toBe(2259.31);
    expect(dataset.meta.missMetricKind).toBe("target_entry");
    expect(dataset.meta.targetReached).toBe(true);
    expect(dataset.meta.timeOfTargetReachS).toBe(0.581);
    expect(dataset.meta.missSuccessRadiusM).toBe(0.5);
    expect(dataset.meta.missTargetRadiusM).toBe(1);
    expect(dataset.meta.rangeAtTargetReachM).toBe(1);
    expect(dataset.meta.timeOfCpaS).toBeNull();
  });

  it("forwards omega_body verbatim as a 3-tuple", () => {
    const run = _runResponse([
      _snapshot(0.0, { omega_body: [0.1, -0.2, 0.05] }),
      _snapshot(0.1, { omega_body: [0.15, -0.18, 0.06] }),
    ]);
    const dataset = mapRunResponse(run);
    expect(dataset.samples[0]!.omega_body).toEqual([0.1, -0.2, 0.05]);
    expect(dataset.samples[1]!.omega_body).toEqual([0.15, -0.18, 0.06]);
  });

  it("forwards fin_deflections preserving array length (4-fin canonical)", () => {
    const run = _runResponse([
      _snapshot(0.0, { fin_deflections: [0.01, -0.01, 0.02, -0.02] }),
    ]);
    const dataset = mapRunResponse(run);
    expect(dataset.samples[0]!.fin_deflections).toEqual([
      0.01, -0.01, 0.02, -0.02,
    ]);
    expect(dataset.samples[0]!.fin_deflections!.length).toBe(4);
  });

  it("forwards mach as a number (chart consumes directly, no conversion at the wire layer)", () => {
    const run = _runResponse([
      _snapshot(0.0, { mach: 0.3 }),
      _snapshot(1.0, { mach: 2.4 }),
    ]);
    const dataset = mapRunResponse(run);
    expect(dataset.samples[0]!.mach).toBe(0.3);
    expect(dataset.samples[1]!.mach).toBe(2.4);
  });

  it("forwards aero, atmosphere, and propulsion diagnostics verbatim for the HUD", () => {
    const dataset = mapRunResponse(
      _runResponse([
        _snapshot(0.0, {
          density: 0.95,
          temperature: 275.5,
          speed_of_sound: 332.1,
          mass_flow: 1.25,
          alpha: 0.02,
          beta: -0.01,
          CA: 0.3,
          CN: 0.4,
          CM: -0.05,
          CM_static: -0.03,
          CM_damping: -0.01,
          CM_control: -0.02,
          CM_reference_transfer: 0.01,
          drag_force_n: 456.7,
          forces_body: [100, 200, 300],
          moments_body: [10, 20, 30],
        }),
      ]),
    );
    const sample = dataset.samples[0]!;
    expect(sample.density).toBe(0.95);
    expect(sample.temperature).toBe(275.5);
    expect(sample.speed_of_sound).toBe(332.1);
    expect(sample.mass_flow).toBe(1.25);
    expect(sample.alpha).toBe(0.02);
    expect(sample.beta).toBe(-0.01);
    expect(sample.CA).toBe(0.3);
    expect(sample.CN).toBe(0.4);
    expect(sample.CM).toBe(-0.05);
    expect(sample.CM_static).toBe(-0.03);
    expect(sample.CM_damping).toBe(-0.01);
    expect(sample.CM_control).toBe(-0.02);
    expect(sample.CM_reference_transfer).toBe(0.01);
    expect(sample.drag_force_n).toBe(456.7);
    expect(sample.forces_body).toEqual([100, 200, 300]);
    expect(sample.moments_body).toEqual([10, 20, 30]);
  });

  // J-CINEMA.MASS-FIX (2026-06-17) — the mapper forwarded mass_flow but DROPPED
  // the absolute vehicle mass, so the 3D HUD fell back to a fixed 130 kg / FUEL
  // 100% that did not match the airframe or the burn. mass must reach the
  // dataset so the HUD shows the real mass + fuel fraction.
  it("forwards the absolute vehicle mass (SnapshotOut.mass) so the 3D HUD shows real mass + fuel", () => {
    const dataset = mapRunResponse(
      _runResponse([
        _snapshot(0.0, { mass: 130 }),
        _snapshot(7.27, { mass: 110.5 }),
      ]),
    );
    expect(dataset.samples[0]!.mass).toBe(130);
    expect(dataset.samples[1]!.mass).toBe(110.5);
  });

  it("forwards the native stage identity and exact separation row for Cinema", () => {
    const dataset = mapRunResponse(
      _runResponse([
        _snapshot(4.9, {
          current_stage: 0,
          num_stages: 2,
          stage_separation_event: false,
        }),
        _snapshot(5.0, {
          current_stage: 1,
          num_stages: 2,
          stage_separation_event: true,
        }),
      ]),
    );

    expect(dataset.samples[0]).toMatchObject({
      current_stage: 0,
      num_stages: 2,
      stage_separation_event: false,
    });
    expect(dataset.samples[1]).toMatchObject({
      current_stage: 1,
      num_stages: 2,
      stage_separation_event: true,
    });
  });

  it("forwards vel_ned as a 3-tuple (chart axes split N/E/D), not just the speed scalar", () => {
    const run = _runResponse([_snapshot(0.0, { vel_ned: [10, 5, -2] })]);
    const dataset = mapRunResponse(run);
    expect(dataset.samples[0]!.vel_ned).toEqual([10, 5, -2]);
    // `speed` (existing field) is the scalar magnitude — sanity check
    // that we kept it as well (Rule #20 — no regression of legacy KPIs).
    expect(dataset.samples[0]!.speed).toBeCloseTo(Math.hypot(10, 5, -2));
  });

  it("clones the arrays — mutating a returned sample never bleeds back into the next mapRunResponse call", () => {
    const run = _runResponse([
      _snapshot(0.0, { omega_body: [1, 2, 3], fin_deflections: [0.1, 0.2] }),
    ]);
    const dataset = mapRunResponse(run);
    // Mutate the returned tuple — the source SnapshotOut MUST stay
    // untouched so a parallel consumer (e.g. Cinema) sees the original.
    dataset.samples[0]!.omega_body![0] = 999;
    dataset.samples[0]!.fin_deflections![0] = 999;
    expect(run.history[0]!.omega_body[0]).toBe(1);
    expect(run.history[0]!.fin_deflections[0]).toBe(0.1);
  });

  it("forwards closed-loop gnc_trace into TelemetryDataset.gncTrace with cloned nested arrays", () => {
    const trace = _traceSample();
    const run = {
      ..._runResponse([_snapshot(0.0)]),
      gnc_trace: [trace],
    } as RunResponse;

    const dataset = mapRunResponse(run);

    expect(dataset.gncTrace).toHaveLength(1);
    expect(dataset.gncTrace![0]!.control.saturated).toBe(true);
    expect(dataset.gncTrace![0]!.allocator_saturation_available).toBe(true);
    expect(dataset.gncTrace![0]!.allocator_saturated).toBe(false);
    expect(dataset.gncTrace![0]!.guidance.accel_cmd_ned).toEqual([11, 12, 13]);
    expect(dataset.gncTrace![0]!.guidance.opn_zem).toEqual([8, 9, 10]);
    expect(dataset.gncTrace![0]!.guidance.fin_cmd_direct).toEqual([
      0.01, -0.02, 0.03, -0.04,
    ]);
    expect(dataset.gncTrace![0]!.guidance.alt_setpoint_m).toBe(1320);
    expect(dataset.gncTrace![0]!.guidance.has_alt_setpoint).toBe(true);
    expect(dataset.gncTrace![0]!.guidance.alt_datum_m).toBe(1200);
    expect(dataset.gncTrace![0]!.guidance.air_alt_msl_offset_m).toBe(2251.3);
    expect(
      dataset.gncTrace![0]!.guidance.controller_selected_output_domains,
    ).toEqual(["attitude_quaternion"]);
    expect(dataset.gncTrace![0]!.control.moment_body).toEqual([21, 22, 23]);
    expect(dataset.gncTrace![0]!.control.omega_integrator).toEqual([
      0.01, 0.02, 0.03,
    ]);
    expect(dataset.gncTrace![0]!.nav.innovation_chi2).toBe(0.34);
    expect(dataset.gncTrace![0]!.actuator.fin_cmd).toEqual([
      0.01, -0.02, 0.03, -0.04,
    ]);
    expect(dataset.gncTrace![0]!.actual.forces_body).toEqual([100, 200, 300]);

    dataset.gncTrace![0]!.guidance.accel_cmd_ned[0] = 999;
    dataset.gncTrace![0]!.guidance.opn_zem[0] = 999;
    dataset.gncTrace![0]!.guidance.fin_cmd_direct![0] = 999;
    dataset.gncTrace![0]!.guidance.controller_selected_output_domains![0] =
      "acceleration_ned";
    dataset.gncTrace![0]!.control.omega_integrator[0] = 999;
    dataset.gncTrace![0]!.actuator.fin_cmd[0] = 999;
    expect(run.gnc_trace![0]!.guidance.accel_cmd_ned[0]).toBe(11);
    expect(run.gnc_trace![0]!.guidance.opn_zem[0]).toBe(8);
    expect(run.gnc_trace![0]!.guidance.fin_cmd_direct![0]).toBe(0.01);
    expect(
      run.gnc_trace![0]!.guidance.controller_selected_output_domains![0],
    ).toBe("attitude_quaternion");
    expect(run.gnc_trace![0]!.control.omega_integrator[0]).toBe(0.01);
    expect(run.gnc_trace![0]!.actuator.fin_cmd[0]).toBe(0.01);
  });

  it("forwards guidance_program_effective into meta (cloned, not aliased)", () => {
    // J-GNC-FP (plan §5.5/§6.5) — the effective-program summary reaches the
    // dataset so the run result can show the real flight phase separately
    // from the active guidance step.
    const run = {
      ..._runResponse([_snapshot(0.0)]),
      guidance_program_effective: {
        source: "authored",
        segments: [
          {
            index: 0,
            law_id: "pitch-program",
            guard: "burnout",
            guard_value: null,
            activated_at_s: 0.0,
            activated_at_flight_phase: 3,
            exited_at_s: 2.0,
            exited_at_flight_phase: 6,
          },
          {
            index: 1,
            law_id: "apn",
            guard: "manual",
            guard_value: null,
            activated_at_s: 2.0,
            activated_at_flight_phase: 6,
            exited_at_s: null,
            exited_at_flight_phase: null,
          },
        ],
      },
    } as RunResponse;

    const dataset = mapRunResponse(run);
    const eff = dataset.meta.guidanceProgramEffective;
    expect(eff).not.toBeNull();
    expect(eff!.source).toBe("authored");
    expect(eff!.segments.map((s) => s.law_id)).toEqual([
      "pitch-program",
      "apn",
    ]);
    // seg 1 activated at flight phase 6 and ran to end-of-flight (no exit).
    expect(eff!.segments[1]!.activated_at_flight_phase).toBe(6);
    expect(eff!.segments[1]!.exited_at_s).toBeNull();

    // Cloned, not aliased — mutating the dataset must not bleed back.
    eff!.segments[0]!.law_id = "MUTATED";
    expect(run.guidance_program_effective!.segments[0]!.law_id).toBe(
      "pitch-program",
    );
  });

  it("leaves meta.guidanceProgramEffective null on an open-loop run", () => {
    const run = _runResponse([_snapshot(0.0)]);
    const dataset = mapRunResponse(run);
    expect(dataset.meta.guidanceProgramEffective).toBeNull();
  });

  it("forwards subsystem_health into meta verbatim (J-GNC-UI-05 §5.9)", () => {
    const run = {
      ..._runResponse([_snapshot(0.0)]),
      subsystem_health: {
        source: "derived_from_gnc_trace",
        nodes: [
          {
            subsystem: "navigation",
            status: "failed",
            reason_code: "estimator_failed",
            reason_text: "estimator health peak=failed; rejections=9",
            source: "gnc_trace.nav.health",
            sample_time_s: 2.0,
            causal_role: "candidate_cause",
            linked_chart_id: "nav-health",
            navigation_usable: false,
            navigation_state_valid: false,
            navigation_failure_reason: 9,
            navigation_failure_reason_name: "invalid_gps_measurement",
            first_invalid_time_s: 2.0,
            last_valid_time_s: 1.5,
            measurement_time_reference_s: 2.0,
            measurement_freshness: [
              {
                sensor: "gps",
                supported: true,
                last_accepted_time_s: 1.75,
                age_s: 0.25,
                last_status: 1,
              },
            ],
          },
        ],
      },
    } as RunResponse;
    const dataset = mapRunResponse(run);
    const health = dataset.meta.subsystemHealth;
    expect(health).not.toBeNull();
    expect(health!.source).toBe("derived_from_gnc_trace");
    const navigation = health!.nodes[0]!;
    expect(navigation.subsystem).toBe("navigation");
    expect(navigation.status).toBe("failed");
    expect(navigation.causal_role).toBe("candidate_cause");
    if (navigation.subsystem !== "navigation")
      throw new Error("expected navigation node");
    expect(navigation.navigation_state_valid).toBe(false);
    expect(navigation.navigation_failure_reason).toBe(9);
    expect(navigation.navigation_failure_reason_name).toBe(
      "invalid_gps_measurement",
    );
    expect(navigation.first_invalid_time_s).toBe(2.0);
    expect(navigation.last_valid_time_s).toBe(1.5);
    expect(navigation.measurement_freshness[0]).toEqual({
      sensor: "gps",
      supported: true,
      last_accepted_time_s: 1.75,
      age_s: 0.25,
      last_status: 1,
    });
  });

  it("leaves meta.subsystemHealth null when the wire omits it", () => {
    const run = _runResponse([_snapshot(0.0)]);
    const dataset = mapRunResponse(run);
    expect(dataset.meta.subsystemHealth ?? null).toBeNull();
  });

  it("echoes and deep-clones the accepted fused reference package identity", () => {
    const run = {
      ..._runResponse([_snapshot(0.0)]),
      guidance_reference_package: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "rocket_canard_warhead_raj",
        caseId: "raj_v4_bl5t1",
        artifactSha256: "a".repeat(64),
        sourceArtifactSha256: "b".repeat(64),
        missionSolveRequestSha256: "c".repeat(64),
        runtimeAcceptance: {
          schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
          runtimeStatus: "accepted",
          verificationScope: "software_sil",
          hardwareValidationStatus: "hil_deferred",
        },
        readyForGuidanceReplay: true,
        readyForControlTuningReference: true,
        appliedComponents: ["attitude_schedule", "lateral_reference"],
        missingComponents: [],
      },
    } as RunResponse;

    const dataset = mapRunResponse(run);
    expect(dataset.meta.guidanceReferencePackage?.artifactSha256).toBe(
      "a".repeat(64),
    );
    expect(
      dataset.meta.guidanceReferencePackage?.runtimeAcceptance
        ?.verificationScope,
    ).toBe("software_sil");
    dataset.meta.guidanceReferencePackage!.runtimeAcceptance!.verificationScope =
      "mutated" as "software_sil";
    expect(
      run.guidance_reference_package!.runtimeAcceptance?.verificationScope,
    ).toBe("software_sil");
    dataset.meta.guidanceReferencePackage!.appliedComponents[0] = "mutated";
    expect(run.guidance_reference_package!.appliedComponents[0]).toBe(
      "attitude_schedule",
    );
  });

  it("echoes and deep-clones the fused reserve execution identity", () => {
    const run = {
      ..._runResponse([_snapshot(0.0)]),
      frg_execution: {
        requested_mode: "fused_reserve",
        executed_mode: "fused_reserve",
        topology: "FusedDirectFin",
        authority_owner: "fused_gnc_core",
        has_fin_cmd_direct: true,
        direct_fin_sample_count: 240,
        gnc_sample_count: 240,
        verified_from_trace: true,
        frg_config_hash: "a".repeat(64),
        reference_package_artifact_sha256: "b".repeat(64),
        core_name: "fused-reserve",
        core_output_domain: "DirectFin",
        core_output_composition: "Single",
        core_contract_verified: true,
      },
    } as RunResponse;

    const dataset = mapRunResponse(run);
    expect(dataset.meta.frgExecution?.executed_mode).toBe("fused_reserve");
    expect(dataset.meta.frgExecution?.core_output_domain).toBe("DirectFin");
    expect(dataset.meta.frgExecution?.core_contract_verified).toBe(true);
    // Deep-cloned: mutating the dataset must not touch the server payload.
    dataset.meta.frgExecution!.executed_mode = "mutated";
    expect(run.frg_execution!.executed_mode).toBe("fused_reserve");
  });

  it("leaves meta.frgExecution null when the wire omits it (Rule #36)", () => {
    const dataset = mapRunResponse(_runResponse([_snapshot(0.0)]));
    expect(dataset.meta.frgExecution ?? null).toBeNull();
  });
});
