// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/gnc_terminal_sensor_charts.spec.ts
//
// J-GNC-SURFACE Work A + C — mount tests for the two new Live-Lab chart
// pages: `terminal` (guidance / CPA curves) and `sensor` (measured-vs-
// truth overlays). Both draw ONLY from fields already on the wire
// (GncGuidanceTraceOut / GncNavTraceOut), so these tests drive the panel
// through the store's documented states and assert the DOM + the Plotly
// react() payloads reflect each honestly (Rule #16 reach + Rule #36
// self-hide + Rule #59 test-the-tester).
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import {
  emptyGncGuidanceTrace,
  type GncGuidanceTrace,
  type GncNavTrace,
  type GncTraceSample,
  type TelemetryDataset,
} from "@/lib/mock-telemetry";

const plotlyMocks = {
  react: vi.fn<(...args: unknown[]) => Promise<void>>(async () => undefined),
  purge: vi.fn<(...args: unknown[]) => void>(() => undefined),
};
const plotlyReact = plotlyMocks.react;
let GncLiveComparisonPanel: Component;

function guidance(p: Partial<GncGuidanceTrace> = {}): GncGuidanceTrace {
  return {
    ...emptyGncGuidanceTrace(),
    mode: 0,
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
    ...p,
  };
}

function nav(p: Partial<GncNavTrace> = {}): GncNavTrace {
  return {
    pos_ned: [0, 0, 0],
    vel_ned: [0, 0, 0],
    quat: [1, 0, 0, 0],
    omega_body: [0, 0, 0],
    accel_body: [0, 0, 0],
    has_accel_body: false,
    mass: 100,
    thrust: 0,
    alt: 0,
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
    ...p,
  };
}

function traceSample(
  t: number,
  g: GncGuidanceTrace,
  n: GncNavTrace,
): GncTraceSample {
  return {
    tick: Math.round(t * 100),
    t,
    flight_phase: 12,
    nav_fired: true,
    guidance_fired: true,
    control_fired: true,
    allocation_fired: true,
    tick_us: 0,
    keep_running: true,
    sat_flag: false,
    allocator_saturation_available: true,
    allocator_saturated: false,
    nav: n,
    guidance: g,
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
      fin_cmd: [0.01, -0.01, 0.02, -0.02],
      tvc_gimbal: [],
      rcs_pulse_count: 0,
      rcs_pulse_l1: 0,
    },
    actual: {
      fin_deflections: [0.01, -0.01, 0.02, -0.02],
      fin_pos_saturated: [false, false, false, false],
      fin_rate_saturated: [false, false, false, false],
      any_saturated: false,
      motor_anomaly: false,
      mach: 1.0,
      dynamic_pressure: 1000,
      alpha: 0,
      beta: 0,
      CA: 0.3,
      CN: 0.2,
      CM: -0.01,
      forces_body: [0, 0, 0],
      moments_body: [0, 0, 0],
      has_hinge_moment: false,
      hinge_moment_per_fin_Nm: [0, 0, 0, 0],
    },
  };
}

function makeDataset(
  gncTrace: GncTraceSample[] | null,
  metaExtra: Record<string, unknown> = {},
): TelemetryDataset {
  const samples = gncTrace
    ? gncTrace.map((s) => ({
        t: s.t,
        alt: 1000,
        speed: 300,
        vz: 0,
        g: 1,
        q: 1000,
        thrust: 0,
        pitch: 0,
        roll: 0,
        yaw: 0,
        lat: 0,
        lon: 0,
        north_m: s.t * 100,
        east_m: 0,
        phase: "terminal" as const,
      }))
    : [
        {
          t: 0,
          alt: 1000,
          speed: 300,
          vz: 0,
          g: 1,
          q: 1000,
          thrust: 0,
          pitch: 0,
          roll: 0,
          yaw: 0,
          lat: 0,
          lon: 0,
          north_m: 0,
          east_m: 0,
          phase: "terminal" as const,
        },
      ];
  return {
    samples,
    gncTrace,
    meta: {
      durationSec: 5,
      apogee_m: 1000,
      max_q_pa: 1000,
      maxG: 1,
      flight_time_s: 5,
      impact_alt_m: 0,
      history_min_dt: 0.05,
      missDistanceM: 3,
      missHit: true,
      impactEvent: null,
      final_speed_m_s: null,
      success_terminal_speed: null,
      final_target_pose: null,
      guidanceProgramEffective: null,
      ...metaExtra,
    } as unknown as TelemetryDataset["meta"],
  };
}

/** Select a chart page directly and inspect only that page's draws. */
async function gotoPage(
  wrapper: ReturnType<typeof mount>,
  page: "terminal" | "sensor",
): Promise<void> {
  await flushPromises();
  const chartsButton = wrapper.find('[data-testid="gnc-display-charts"]');
  if (chartsButton.attributes("aria-pressed") !== "true") {
    await chartsButton.trigger("click");
    await flushPromises();
  }
  plotlyReact.mockClear();
  await wrapper.find(`[data-testid="gnc-chart-tab-${page}"]`).trigger("click");
  await flushPromises();
  await wrapper.vm.$nextTick();
  await flushPromises();
}

function reactedTraceNames(): string[] {
  return plotlyReact.mock.calls.flatMap((call) => {
    const traces = call[1] as Array<{ name?: string }>;
    return Array.isArray(traces)
      ? traces.map((tr) => tr?.name ?? "").filter(Boolean)
      : [];
  });
}

function noSeriesCount(): number {
  return plotlyReact.mock.calls.filter((call) => {
    const traces = call[1] as unknown[];
    const layout = call[2] as { annotations?: Array<{ text?: string }> };
    return (
      Array.isArray(traces) &&
      traces.length === 0 &&
      (layout.annotations?.some((a) => a.text === "No trace series") ?? false)
    );
  }).length;
}

beforeEach(async () => {
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => plotlyMocks),
  }));
  vi.doMock("@/api/mcap", () => ({
    listArchives: vi.fn(async () => ({ archives: [] })),
    getArchive: vi.fn(async () => ({})),
    fetchAllRecords: vi.fn(async () => []),
  }));
  GncLiveComparisonPanel = (await import("../GncLiveComparisonPanel.vue"))
    .default;
  setActivePinia(createPinia());
  plotlyReact.mockClear();
  plotlyMocks.purge.mockClear();
});

describe("Work A — terminal-guidance page", () => {
  it("draws LOS-rate / ZEM / t_go / closing / R_min from OPN+LOS diagnostics", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    const trace = [0, 1, 2, 3].map((i) =>
      traceSample(
        i,
        guidance({
          has_los_los_rate: true,
          los_los_rate: [0.05 - i * 0.01, 0.02, 0],
          has_time_to_go: true,
          time_to_go: 4 - i,
          has_opn_diagnostics: true,
          opn_zem: [10 - i * 2, 3, 0],
          opn_closing_speed: 800 - i * 5,
          has_min_range: true,
          min_range_m: 5000 - i * 1000,
        }),
        nav(),
      ),
    );
    lab.currentTrajectory = makeDataset(trace);
    await flushPromises();

    await gotoPage(wrapper, "terminal");
    const names = reactedTraceNames();
    expect(names).toContain("cur ‖ZEM‖");
    expect(names).toContain("cur λ̇ N");
    expect(names).toContain("cur t_go");
    expect(names).toContain("cur V_c");
    expect(names).toContain("cur R_min");
  });

  it("self-hides ZEM/closing to a no-series state when OPN diagnostics are absent (Rule #36)", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    const trace = [0, 1, 2].map((i) =>
      traceSample(i, guidance({ has_opn_diagnostics: false }), nav()),
    );
    lab.currentTrajectory = makeDataset(trace);
    await flushPromises();

    await gotoPage(wrapper, "terminal");
    // ZEM + t_go + closing + R_min + LOS-rate all lack their has_* flags,
    // so each paints the honest "No trace series" state.
    expect(noSeriesCount()).toBeGreaterThanOrEqual(4);
    expect(reactedTraceNames()).not.toContain("cur ‖ZEM‖");
  });

  it("APN/PN badge reflects the run's is_augmented_pn flag (Rule #56)", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset([
      traceSample(0, guidance({ is_augmented_pn: true }), nav()),
    ]);
    await flushPromises();
    await gotoPage(wrapper, "terminal");
    expect(wrapper.find('[data-testid="gnc-terminal-pn-badge"]').text()).toBe(
      "APN",
    );

    lab.currentTrajectory = makeDataset([
      traceSample(0, guidance({ is_augmented_pn: false }), nav()),
    ]);
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-terminal-pn-badge"]').text()).toBe(
      "PN",
    );
  });

  it("draws the guidance-program Gantt from the effective-program summary", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset([traceSample(0, guidance({}), nav())], {
      guidanceProgramEffective: {
        source: "authored",
        segments: [
          {
            index: 0,
            law_id: "pn",
            guard: "on_launch",
            guard_value: null,
            activated_at_s: 0,
            activated_at_flight_phase: 1,
            exited_at_s: 3,
            exited_at_flight_phase: 12,
          },
          {
            index: 1,
            law_id: "opn",
            guard: "time_to_go_below",
            guard_value: 2,
            activated_at_s: 3,
            activated_at_flight_phase: 12,
            exited_at_s: null,
            exited_at_flight_phase: null,
          },
        ],
      },
    });
    await flushPromises();
    await gotoPage(wrapper, "terminal");
    const barCalls = plotlyReact.mock.calls.filter((call) => {
      const traces = call[1] as Array<{ type?: string; orientation?: string }>;
      return traces?.some(
        (tr) => tr?.type === "bar" && tr?.orientation === "h",
      );
    });
    expect(barCalls.length).toBeGreaterThanOrEqual(1);
  });
});

describe("Work C — sensor measured-vs-truth page", () => {
  it("overlays measured vs truth seeker LOS rate", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    const trace = [0, 1, 2, 3].map((i) =>
      traceSample(
        i,
        guidance({ has_los_los_rate: true, los_los_rate: [0.05, 0.02, 0] }),
        nav({
          has_los_rate_meas: true,
          los_rate_meas_ned: [0.06 + i * 0.005, 0.019, 0],
        }),
      ),
    );
    lab.currentTrajectory = makeDataset(trace);
    await flushPromises();

    await gotoPage(wrapper, "sensor");
    const names = reactedTraceNames();
    expect(names).toContain("measured ‖λ̇‖");
    expect(names).toContain("truth ‖λ̇‖");
  });

  it("draws actuator command-vs-measured + seeker gate when present", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    const trace = [0, 1, 2].map((i) =>
      traceSample(
        i,
        guidance({}),
        nav({
          has_actuator_positions: true,
          actuator_positions: [0.009, -0.011, 0.02, -0.019],
          seeker_gated: i === 2,
        }),
      ),
    );
    lab.currentTrajectory = makeDataset(trace);
    await flushPromises();

    await gotoPage(wrapper, "sensor");
    const names = reactedTraceNames();
    expect(names).toContain("cmd δ1");
    expect(names).toContain("meas δ1");
    expect(names).toContain("seeker gated");
  });

  it("self-hides the seeker-LOS overlay when measured LOS is absent (Rule #36)", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    const trace = [0, 1, 2].map((i) =>
      traceSample(i, guidance({}), nav({ has_los_rate_meas: false })),
    );
    lab.currentTrajectory = makeDataset(trace);
    await flushPromises();

    await gotoPage(wrapper, "sensor");
    expect(reactedTraceNames()).not.toContain("measured ‖λ̇‖");
    expect(noSeriesCount()).toBeGreaterThanOrEqual(1);
  });
});
