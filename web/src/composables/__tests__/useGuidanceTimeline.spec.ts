// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/useGuidanceTimeline.spec.ts
//
// GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase B — unit tests for the pure
// timeline resolver + the composable wrapper (Rule #20 determinism,
// Rule #36 honest gaps, Rule #59 test-the-tester).
import { describe, expect, it } from "vitest";
import { nextTick, ref } from "vue";

import {
  defaultSelectedIndex,
  resolveGuidanceTimeline,
  useGuidanceTimeline,
} from "../useGuidanceTimeline";
import {
  emptyGncGuidanceTrace,
  type GncTraceSample,
  type GuidanceProgramEffective,
  type TelemetryDataset,
  type TelemetrySample,
} from "@/lib/mock-telemetry";
import type { GuidancePhase } from "@/types/gnc";

// ── fixtures ────────────────────────────────────────────────────────

function traceSample(t: number, mode: number): GncTraceSample {
  return {
    tick: Math.round(t * 100),
    t,
    flight_phase: 0,
    nav_fired: true,
    guidance_fired: true,
    control_fired: true,
    allocation_fired: true,
    tick_us: 10,
    keep_running: true,
    sat_flag: false,
    allocator_saturation_available: true,
    allocator_saturated: false,
    nav: {
      pos_ned: [0, 0, 0],
      vel_ned: [0, 0, 0],
      quat: [1, 0, 0, 0],
      omega_body: [0, 0, 0],
      accel_body: [0, 0, 0],
      has_accel_body: false,
      mass: 50,
      thrust: 0,
      alt: 100,
      actuator_positions: [],
      has_actuator_positions: false,
      los_rate_meas_ned: [0, 0, 0],
      has_los_rate_meas: false,
      seeker_gated: false,
      target_accel_est_ned: [0, 0, 0],
      has_target_accel_est: false,
      has_covariance: false,
      covariance_rows: 0,
      covariance_cols: 0,
      covariance_trace: 0,
      has_filter_diagnostics: false,
      health: 1,
      failure_reason: 0,
      state_valid: true,
      reset_count: 0,
      innovation_norm: 0,
      innovation_chi2: 0,
      rejections_total: 0,
      gps: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: t,
        last_accepted_time_s: t,
        last_status: 1,
      },
      imu: {
        supported: true,
        samples: 1,
        propagated: 1,
        invalid: 0,
        last_sample_time_s: t,
        last_propagated_time_s: t,
        last_status: 3,
      },
      baro: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: t,
        last_accepted_time_s: t,
        last_status: 1,
      },
      mag: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: t,
        last_accepted_time_s: t,
        last_status: 1,
      },
      q_dynamic_pa_used: 0,
      previous_q_dynamic_pa: 0,
      has_previous_q_dynamic_pa: false,
      air_data_source: 0,
    },
    guidance: {
      ...emptyGncGuidanceTrace(),
      mode,
      accel_cmd_ned: [0, 0, 0],
      has_accel_cmd: false,
      quat_cmd: [1, 0, 0, 0],
      has_quat_cmd: false,
      omega_cmd: [0, 0, 0],
      has_omega_cmd: false,
      thrust_cmd: 0,
      has_thrust_cmd: false,
      los_los_rate: [0, 0, 0],
      has_los_los_rate: false,
      time_to_go: 0,
      has_time_to_go: false,
      angular_accel_cmd_body: [0, 0, 0],
      has_angular_accel_cmd: false,
      diagnostic_kind: 0,
      is_augmented_pn: false,
      los_filter_rejections: 0,
      has_min_range: false,
      min_range_m: 0,
      has_opn_diagnostics: false,
      opn_t_go: 0,
      opn_closing_speed: 0,
      opn_zem: [0, 0, 0],
    },
    control: {
      moment_body: [0, 0, 0],
      force_body: [0, 0, 0],
      saturated: false,
      has_rcs_request: false,
      rcs_request_count: 0,
      rcs_request_l1: 0,
      diagnostic_kind: 0,
      has_pid_integrators: false,
      omega_integrator: [0, 0, 0],
      attitude_integrator: [0, 0, 0],
      has_lqr_diagnostics: false,
      lqr_gain_rows: 0,
      lqr_gain_cols: 0,
      lqr_gain_fro_norm: 0,
      lqr_cost_trace: 0,
      lqr_dare_iterations: 0,
      has_sliding_diagnostics: false,
      sliding_surface: [0, 0, 0],
      unsat_moment_body: [0, 0, 0],
      has_mpc_diagnostics: false,
      mpc_iterations: 0,
      mpc_converged: false,
      mpc_primal_residual: 0,
      mpc_dual_residual: 0,
      mpc_solution_l1: 0,
      has_hinf_diagnostics: false,
      hinf_controller_order: 0,
      hinf_state_l1: 0,
      has_active_gains: false,
      active_gain_count: 0,
      active_gains: [],
    },
    actuator: {
      fin_cmd: [],
      tvc_gimbal: [],
      rcs_pulse_count: 0,
      rcs_pulse_l1: 0,
    },
    actual: {
      fin_deflections: [],
      fin_pos_saturated: [],
      fin_rate_saturated: [],
      any_saturated: false,
      motor_anomaly: false,
      mach: 0,
      dynamic_pressure: 0,
      alpha: 0,
      beta: 0,
      CA: 0,
      CN: 0,
      CM: 0,
      forces_body: [0, 0, 0],
      moments_body: [0, 0, 0],
      has_hinge_moment: false,
      hinge_moment_per_fin_Nm: [0, 0, 0, 0],
    },
  };
}

function telemetrySample(t: number, alt = 100): TelemetrySample {
  return {
    t,
    alt,
    speed: 200,
    vz: 0,
    g: 1,
    q: 1000,
    thrust: 0,
    pitch: 10,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "coast",
  };
}

function dataset(opts: {
  trace?: GncTraceSample[] | null;
  samples?: TelemetrySample[];
  effective?: GuidanceProgramEffective | null;
  flightTimeS?: number;
  reliable?: boolean;
}): TelemetryDataset {
  const samples = opts.samples ?? [];
  return {
    samples,
    gncTrace: opts.trace ?? null,
    meta: {
      durationSec: opts.flightTimeS ?? 20,
      apogee_m: 1000,
      apogeeIndex: 0,
      max_q_pa: 1,
      maxQIndex: 0,
      maxG: 3,
      reliable: opts.reliable,
      flight_time_s: opts.flightTimeS ?? 20,
      impactEvent: null,
      minAltitudeM: 0,
      dtHistorySec: 0.05,
      missDistanceM: null,
      missVerticalM: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      missMetricKind: null,
      missIntercepted: null,
      launchSite: { lat: 0, lon: 0, alt: 0 },
      impactSite: { lat: 0, lon: 0, alt: 0 },
      stageEventIndices: [],
      guidanceProgramEffective: opts.effective ?? null,
    },
  };
}

const THREE_SEG_PROGRAM: GuidancePhase[] = [
  { lawId: "pitch-program", guard: "burnout", guardValue: null },
  { lawId: "boost-alt-hold", guard: "time_since_start", guardValue: 8 },
  { lawId: "pn", guard: "manual", guardValue: null },
];

const THREE_SEG_EFFECTIVE: GuidanceProgramEffective = {
  source: "authored",
  segments: [
    {
      index: 0,
      law_id: "pitch-program",
      guard: "burnout",
      guard_value: null,
      activated_at_s: 0,
      activated_at_flight_phase: 3,
      exited_at_s: 4.8,
      exited_at_flight_phase: 5,
    },
    {
      index: 1,
      law_id: "boost-alt-hold",
      guard: "time_since_start",
      guard_value: 8,
      activated_at_s: 4.8,
      activated_at_flight_phase: 5,
      exited_at_s: 8.2,
      exited_at_flight_phase: 9,
    },
    {
      index: 2,
      law_id: "pn",
      guard: "manual",
      guard_value: null,
      activated_at_s: 8.2,
      activated_at_flight_phase: 11,
      exited_at_s: null,
      exited_at_flight_phase: null,
    },
  ],
};

function makeTrace(): GncTraceSample[] {
  const out: GncTraceSample[] = [];
  for (let t = 0; t <= 20.001; t += 0.5) {
    const mode = t < 4.8 ? 0 : t < 8.2 ? 1 : 2;
    out.push(traceSample(Number(t.toFixed(2)), mode));
  }
  return out;
}

function makeSamples(): TelemetrySample[] {
  const out: TelemetrySample[] = [];
  for (let t = 0; t <= 20.001; t += 0.5) {
    out.push(telemetrySample(Number(t.toFixed(2))));
  }
  return out;
}

// ── resolveGuidanceTimeline (pure) ──────────────────────────────────

describe("resolveGuidanceTimeline — effective-summary primary path", () => {
  it("slices a 3-segment program by the backend's activation windows", () => {
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
      flightTimeS: 20,
    });
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);

    expect(r.hasRun).toBe(true);
    expect(r.source).toBe("authored");
    expect(r.totalFlightTimeS).toBe(20);
    expect(r.segments).toHaveLength(3);

    const [s0, s1, s2] = r.segments;
    expect(s0!.tStart).toBe(0);
    expect(s0!.tEnd).toBe(4.8);
    expect(s0!.durationS).toBeCloseTo(4.8);
    expect(s0!.activated).toBe(true);
    expect(s0!.isTerminal).toBe(false);

    expect(s1!.tStart).toBe(4.8);
    expect(s1!.tEnd).toBe(8.2);

    // Terminal segment: open window clamps to the run horizon.
    expect(s2!.tStart).toBe(8.2);
    expect(s2!.tEnd).toBe(20);
    expect(s2!.isTerminal).toBe(true);

    // Trace slices cover their window only (t ∈ [tStart, tEnd]).
    expect(s0!.traceSlice.every((s) => s.t >= 0 && s.t <= 4.8)).toBe(true);
    expect(s1!.traceSlice.every((s) => s.t >= 4.8 && s.t <= 8.2)).toBe(true);
    expect(s2!.traceSlice.every((s) => s.t >= 8.2 && s.t <= 20)).toBe(true);
    expect(s2!.traceSlice.length).toBeGreaterThan(0);
    // Telemetry slices too.
    expect(s1!.telemetrySlice.every((s) => s.t >= 4.8 && s.t <= 8.2)).toBe(
      true,
    );
  });

  it("marks a never-reached segment as not activated (honest gap)", () => {
    const eff: GuidanceProgramEffective = {
      source: "authored",
      segments: [
        { ...THREE_SEG_EFFECTIVE.segments[0]!, exited_at_s: null },
        {
          ...THREE_SEG_EFFECTIVE.segments[1]!,
          activated_at_s: null,
          exited_at_s: null,
        },
        {
          ...THREE_SEG_EFFECTIVE.segments[2]!,
          activated_at_s: null,
          exited_at_s: null,
        },
      ],
    };
    const d = dataset({
      trace: makeTrace().filter((s) => s.guidance.mode === 0),
      samples: makeSamples(),
      effective: eff,
      flightTimeS: 20,
      reliable: false,
    });
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);
    expect(r.runFailed).toBe(true);
    expect(r.segments[1]!.activated).toBe(false);
    expect(r.segments[1]!.tStart).toBeNull();
    expect(r.segments[1]!.traceSlice).toHaveLength(0);
    expect(r.segments[2]!.activated).toBe(false);
  });

  it("refuses stale timings when the run's law ids no longer match the draft (Rule #73)", () => {
    const editedProgram: GuidancePhase[] = [
      { lawId: "cruise", guard: "burnout", guardValue: null },
      { lawId: "boost-alt-hold", guard: "time_since_start", guardValue: 8 },
      { lawId: "pn", guard: "manual", guardValue: null },
    ];
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    const r = resolveGuidanceTimeline(editedProgram, d);
    expect(r.segments.every((s) => s.tStart === null)).toBe(true);
    expect(r.segments.every((s) => s.traceSlice.length === 0)).toBe(true);
  });
});

describe("resolveGuidanceTimeline — no-run + empty states", () => {
  it("no run → hasRun=false, all tStart null, authored chips still listed", () => {
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, null);
    expect(r.hasRun).toBe(false);
    expect(r.source).toBeNull();
    expect(r.totalFlightTimeS).toBeNull();
    expect(r.segments).toHaveLength(3);
    expect(r.segments.every((s) => s.tStart === null && !s.activated)).toBe(
      true,
    );
    expect(r.segments.every((s) => s.traceSlice.length === 0)).toBe(true);
  });

  it("no program + no run → empty segment list", () => {
    const r = resolveGuidanceTimeline([], null);
    expect(r.segments).toHaveLength(0);
    expect(r.hasRun).toBe(false);
  });

  it("no authored program + effective present → synthesizes from runtime truth", () => {
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    const r = resolveGuidanceTimeline([], d);
    expect(r.segments).toHaveLength(3);
    expect(r.segments[2]!.lawId).toBe("pn");
    expect(r.segments[2]!.tStart).toBe(8.2);
  });

  it("single-segment program spans the full flight", () => {
    const program: GuidancePhase[] = [
      { lawId: "pn", guard: "manual", guardValue: null },
    ];
    const eff: GuidanceProgramEffective = {
      source: "single_law_default",
      segments: [
        {
          index: 0,
          law_id: "pn",
          guard: "manual",
          guard_value: null,
          activated_at_s: 0,
          activated_at_flight_phase: 3,
          exited_at_s: null,
          exited_at_flight_phase: null,
        },
      ],
    };
    const d = dataset({
      trace: makeTrace().map((s) => ({
        ...s,
        guidance: { ...s.guidance, mode: 0 },
      })),
      samples: makeSamples(),
      effective: eff,
      flightTimeS: 20,
    });
    const r = resolveGuidanceTimeline(program, d);
    expect(r.segments).toHaveLength(1);
    expect(r.segments[0]!.tStart).toBe(0);
    expect(r.segments[0]!.tEnd).toBe(20);
    expect(r.segments[0]!.isTerminal).toBe(true);
    expect(r.source).toBe("single_law_default");
  });
});

describe("resolveGuidanceTimeline — legacy mode-transition fallback", () => {
  it("parses guidance.mode transitions when no effective summary exists", () => {
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: null,
      flightTimeS: 20,
    });
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);
    expect(r.source).toBeNull();
    const [s0, s1, s2] = r.segments;
    // mode 0 → [0, 4.8); first mode-1 tick at t=5.0 (0.5 s grid).
    expect(s0!.tStart).toBe(0);
    expect(s0!.tEnd).toBe(5); // first t with mode 1 on the 0.5 grid
    expect(s1!.tStart).toBe(5);
    expect(s1!.tEnd).toBe(8.5);
    expect(s2!.tStart).toBe(8.5);
    expect(s2!.tEnd).toBe(20);
    expect(s2!.activated).toBe(true);
  });
});

describe("resolveGuidanceTimeline — determinism (Rule #20)", () => {
  it("same inputs → deep-equal outputs across calls", () => {
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    const a = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);
    const b = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);
    expect(a).toEqual(b);
  });
});

describe("defaultSelectedIndex", () => {
  it("prefers the last activated PN-family segment", () => {
    const d = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, d);
    expect(defaultSelectedIndex(r)).toBe(2);
  });

  it("falls back to 0 when no PN segment was activated", () => {
    const r = resolveGuidanceTimeline(THREE_SEG_PROGRAM, null);
    expect(defaultSelectedIndex(r)).toBe(0);
  });
});

describe("useGuidanceTimeline composable", () => {
  it("re-clamps selection when the program shrinks", async () => {
    const program = ref<GuidancePhase[] | undefined>(THREE_SEG_PROGRAM);
    const traj = ref<TelemetryDataset | null>(
      dataset({
        trace: makeTrace(),
        samples: makeSamples(),
        effective: THREE_SEG_EFFECTIVE,
      }),
    );
    const tl = useGuidanceTimeline(program, traj);
    expect(tl.selectedIndex.value).toBe(2); // PN terminal default
    expect(tl.selectedSegment.value?.lawId).toBe("pn");

    program.value = [{ lawId: "pn", guard: "manual", guardValue: null }];
    await nextTick();
    expect(tl.selectedIndex.value).toBeLessThan(1 + 1);
    expect(tl.selectedSegment.value).not.toBeNull();
  });

  it("reacts to a run landing (hasRun flips true)", async () => {
    const program = ref<GuidancePhase[] | undefined>(THREE_SEG_PROGRAM);
    const traj = ref<TelemetryDataset | null>(null);
    const tl = useGuidanceTimeline(program, traj);
    expect(tl.timeline.value.hasRun).toBe(false);
    expect(tl.selectedIndex.value).toBe(0);

    traj.value = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    await nextTick();
    expect(tl.timeline.value.hasRun).toBe(true);
    // Selection re-defaults to the activated PN terminal segment.
    expect(tl.selectedIndex.value).toBe(2);
  });

  it("respects an explicit operator pick across a run landing", async () => {
    const program = ref<GuidancePhase[] | undefined>(THREE_SEG_PROGRAM);
    const traj = ref<TelemetryDataset | null>(null);
    const tl = useGuidanceTimeline(program, traj);
    tl.select(1);
    expect(tl.selectedIndex.value).toBe(1);

    traj.value = dataset({
      trace: makeTrace(),
      samples: makeSamples(),
      effective: THREE_SEG_EFFECTIVE,
    });
    await nextTick();
    // Pinned pick survives the run landing (no surprise jump).
    expect(tl.selectedIndex.value).toBe(1);
  });
});
