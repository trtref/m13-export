// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/verify/__tests__/run_report_history_workb.spec.ts
//
// J-GNC-SURFACE Work B — mount tests for the revived RunReportPanels
// (now surfacing miss / success / launcher + engine + RCS diagnostics)
// and the new RunHistoryCharts. Both were on the wire but never rendered;
// these lock the reach (Rule #16) + honest self-hide (Rule #36).
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import { useSimStore } from "@/stores/useSimStore";
import type { RunVerdict } from "@/types/sim";
import type { TelemetryDataset } from "@/lib/mock-telemetry";

const plotlyMocks = {
  react: vi.fn<(...a: unknown[]) => Promise<void>>(async () => undefined),
  purge: vi.fn<(...a: unknown[]) => void>(() => undefined),
};
let RunReportPanels: Component;
let RunHistoryCharts: Component;

function verdict(over: Partial<RunVerdict> = {}): RunVerdict {
  return {
    status: "pass",
    startedAt: null,
    ...over,
  } as unknown as RunVerdict;
}

beforeEach(async () => {
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => plotlyMocks),
  }));
  RunReportPanels = (await import("../RunReportPanels.vue")).default;
  RunHistoryCharts = (await import("../RunHistoryCharts.vue")).default;
  setActivePinia(createPinia());
  plotlyMocks.react.mockClear();
});

describe("RunReportPanels — Work B sidecar reach", () => {
  it("renders miss / success / launcher sections when the sidecars are present", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      miss: {
        metric_kind: "cpa",
        intercepted: true,
        miss_distance_m: 2.4,
        miss_vertical_m: -0.5,
        time_of_cpa_s: 12.1,
        min_range_m: 2.4,
        success_radius_m: 5,
        hit: true,
        target_radius_m: 3,
        physical_hit: true,
        success_tof_s: 30,
        tof_met: true,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
      success: {
        min_terminal_velocity_mps: 200,
        terminal_velocity_mps: 240,
        terminal_velocity_met: true,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
      launcher: {
        exit_velocity_mps: 28,
        tip_off_omega_rad_s: 0.05,
        initial_dispersion_cep_m: 1.2,
        release_time_s: 0.42,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(wrapper.find('[data-testid="report-miss"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="report-success"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="report-launcher"]').exists()).toBe(true);
  });

  it("hides miss / success / launcher when their sidecars are null (Rule #36)", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // Present an envelope report so the panel container renders at all.
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      envelope: {
        violated: false,
        peak_q_pa: 1000,
        max_q_pa_configured: 5000,
        peak_range_m: 1,
        peak_altitude_m: 1,
        peak_lateral_m: 0,
        violation_reason: "",
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
      miss: null,
      success: null,
      launcher: null,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(wrapper.find('[data-testid="report-miss"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="report-success"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="report-launcher"]').exists()).toBe(
      false,
    );
    // But the envelope section (existing behaviour) still renders.
    expect(wrapper.find('[data-testid="report-envelope"]').exists()).toBe(true);
  });

  it("renders active-stage TPS provenance beside ablation values", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      ablation: {
        stage_index: 1,
        material: "carbon-carbon",
        nose_radius_m: 0.02,
        tps_thickness_mm: 5,
        final_mass_loss_kg: 0.004,
        final_recession_m: 0.0002,
        final_cg_shift_x_m: -0.00001,
        fraction_remaining: 0.96,
        burn_through: false,
      },
    });
    const wrapper = mount(RunReportPanels);
    await wrapper
      .get('[data-testid="report-ablation"] button')
      .trigger("click");

    expect(wrapper.get('[data-testid="ablation-stage-index"]').text()).toBe(
      "2",
    );
    expect(wrapper.get('[data-testid="ablation-material"]').text()).toContain(
      "Carbon-carbon",
    );
    expect(wrapper.get('[data-testid="ablation-thickness"]').text()).toBe(
      "5.00 mm",
    );
    expect(wrapper.get('[data-testid="ablation-nose-radius"]').text()).toBe(
      "0.020 m",
    );
  });
});

function dataset(): TelemetryDataset {
  const samples = [0, 1, 2, 3].map((i) => ({
    t: i,
    alt: 1000 + i * 500,
    speed: 300,
    vz: 10,
    g: 1,
    q: 2000 - i * 100,
    thrust: i < 2 ? 50000 : 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 30 + i * 0.01,
    lon: 31 + i * 0.01,
    mass_flow: i < 2 ? 5 : 0,
    alpha: 0.05 - i * 0.01,
    beta: 0.01,
    density: 1.2 - i * 0.1,
    temperature: 288 - i * 5,
    speed_of_sound: 340 - i * 2,
    phase: "boost" as const,
  }));
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: 3,
      apogee_m: 2500,
      max_q_pa: 2000,
      maxG: 1,
      flight_time_s: 3,
      impact_alt_m: 0,
      history_min_dt: 1,
    } as unknown as TelemetryDataset["meta"],
  };
}

describe("RunHistoryCharts — Work B history reach", () => {
  it("renders the propulsion / Q-α / atmosphere / ground-track charts from telemetry", async () => {
    const sim = useSimStore();
    sim.telemetry = dataset();
    const wrapper = mount(RunHistoryCharts);
    await flushPromises();
    expect(wrapper.find('[data-testid="run-history-charts"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="history-propulsion"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="history-qalpha"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="history-atmosphere"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="history-track"]').exists()).toBe(true);
    // Plotly react was invoked for the present charts.
    expect(plotlyMocks.react.mock.calls.length).toBeGreaterThanOrEqual(4);
  });

  it("hides entirely when there is no telemetry (Rule #36)", async () => {
    const sim = useSimStore();
    sim.telemetry = null;
    const wrapper = mount(RunHistoryCharts);
    await flushPromises();
    expect(wrapper.find('[data-testid="run-history-charts"]').exists()).toBe(
      false,
    );
  });
});
