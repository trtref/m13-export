// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/verify/__tests__/run_report_stage_vacuum.spec.ts
//
// J-REPORT-DISP Work B — mount tests for the two NEW RunReportPanels
// sections: the per-stage propulsion timeline table + the vacuum-range
// analytical reference card. Both derive from telemetry already on the
// wire (Rule #16). These lock the honest self-hide (Rule #36), the
// multi-burn-only disclosure, the ESTIMATE badge (Rule #34), and the
// non-physical-range warning (Rule #38). Rule #59: the sections are new
// consumers of the pure helpers, so they get their own mount coverage
// beyond the helper unit tests.
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import { useSimStore } from "@/stores/useSimStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import type { RunVerdict } from "@/types/sim";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

let RunReportPanels: Component;

function verdict(over: Partial<RunVerdict> = {}): RunVerdict {
  return {
    status: "pass",
    startedAt: null,
    ...over,
  } as unknown as RunVerdict;
}

function sample(
  t: number,
  thrust: number,
  mass: number,
  speed: number,
): TelemetrySample {
  return {
    t,
    thrust,
    mass,
    speed,
    alt: 100 * t,
    vz: 10,
    g: 1,
    q: 1000,
    pitch: 45,
    roll: 0,
    yaw: 0,
    lat: 30,
    lon: 31,
    mass_flow: thrust > 0 ? 5 : 0,
    phase: "boost",
  } as TelemetrySample;
}

/** Two-burn (cold-staged) telemetry → 2 windows → stage table shows. */
function twoBurnDataset(): TelemetryDataset {
  const samples = [
    sample(0, 0, 200, 0),
    sample(1, 80000, 180, 150),
    sample(2, 80000, 160, 300),
    sample(3, 0, 150, 320), // burnout 1 (peak speed here)
    sample(4, 0, 150, 300), // coast
    sample(5, 40000, 140, 310),
    sample(6, 40000, 130, 330),
    sample(7, 0, 125, 300), // burnout 2
  ];
  return {
    samples,
    gncTrace: null,
    meta: { durationSec: 7 } as unknown as TelemetryDataset["meta"],
  };
}

/** Single-burn telemetry → 1 window → stage table hidden (noise). */
function singleBurnDataset(): TelemetryDataset {
  const samples = [
    sample(0, 0, 100, 0),
    sample(1, 50000, 95, 200),
    sample(2, 50000, 90, 320),
    sample(3, 0, 88, 300),
  ];
  return {
    samples,
    gncTrace: null,
    meta: { durationSec: 3 } as unknown as TelemetryDataset["meta"],
  };
}

function envelopeVerdict(peakRangeM: number): RunVerdict {
  return verdict({
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    envelope: {
      violated: false,
      peak_q_pa: 1000,
      max_q_pa_configured: 5000,
      peak_range_m: peakRangeM,
      peak_altitude_m: 5000,
      peak_lateral_m: 0,
      violation_reason: "",
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
    } as any,
  });
}

beforeEach(async () => {
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => ({
      react: vi.fn(async () => undefined),
      purge: vi.fn(() => undefined),
    })),
  }));
  RunReportPanels = (await import("../RunReportPanels.vue")).default;
  setActivePinia(createPinia());
});

describe("RunReportPanels — per-stage propulsion timeline (Work B)", () => {
  it("shows the stage table with one row per burn for a multi-burn run", async () => {
    const sim = useSimStore();
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = twoBurnDataset();
    const wrapper = mount(RunReportPanels);
    await flushPromises();

    const table = wrapper.find('[data-testid="report-stage-propulsion"]');
    expect(table.exists()).toBe(true);
    // Section starts collapsed → expand it.
    await table.find("button").trigger("click");
    const rows = wrapper.findAll('[data-testid="stage-propulsion-row"]');
    expect(rows.length).toBe(2);
    // Total propellant footer = (180−150) + (140−125) = 45 kg.
    const total = wrapper.find('[data-testid="stage-propulsion-total"]');
    expect(total.exists()).toBe(true);
    expect(total.text()).toContain("45.00");
  });

  it("hides the stage table for a single-burn run (no per-stage story)", async () => {
    const sim = useSimStore();
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = singleBurnDataset();
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(
      wrapper.find('[data-testid="report-stage-propulsion"]').exists(),
    ).toBe(false);
  });

  it("hides the stage table when there is no telemetry (Rule #36)", async () => {
    const sim = useSimStore();
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = null;
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(
      wrapper.find('[data-testid="report-stage-propulsion"]').exists(),
    ).toBe(false);
  });
});

describe("RunReportPanels — vacuum-range reference (Work B)", () => {
  it("renders the vacuum-range card with an ESTIMATE badge when speed is present", async () => {
    const sim = useSimStore();
    const mission = useSimulationScenarioStore();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    mission.draft.launchSetup = { elevation_deg: 45 } as any;
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = singleBurnDataset(); // peak speed 320 m/s
    const wrapper = mount(RunReportPanels);
    await flushPromises();

    const card = wrapper.find('[data-testid="report-vacuum-range"]');
    expect(card.exists()).toBe(true);
    // The ESTIMATE badge (Rule #34) is present in the header.
    expect(card.find('[data-testid="estimate-badge"]').exists()).toBe(true);
    // Expand and check the vacuum range value is populated (not "—").
    await card.find("button").trigger("click");
    const value = wrapper.find('[data-testid="vacuum-range-value"]');
    expect(value.exists()).toBe(true);
    expect(value.text()).not.toBe("—");
    // vacuum at 45° for v=320 → 320²/9.80665 ≈ 10440 m ≈ 10.44 km.
    expect(value.text()).toContain("km");
  });

  it("flags a non-physical achieved range that beats the vacuum bound (Rule #38)", async () => {
    const sim = useSimStore();
    const mission = useSimulationScenarioStore();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    mission.draft.launchSetup = { elevation_deg: 45 } as any;
    // peak speed 320 → vacuum ≈ 10.44 km; achieved 50 km is impossible.
    sim.draft.verdict = envelopeVerdict(50000);
    sim.telemetry = singleBurnDataset();
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    await wrapper
      .find('[data-testid="report-vacuum-range"] button')
      .trigger("click");
    expect(wrapper.find('[data-testid="vacuum-range-warning"]').exists()).toBe(
      true,
    );
  });

  it("still shows the card (max-range only) when launch elevation is absent (Rule #36)", async () => {
    const sim = useSimStore();
    const mission = useSimulationScenarioStore();
    mission.draft.launchSetup = null;
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = singleBurnDataset();
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    const card = wrapper.find('[data-testid="report-vacuum-range"]');
    expect(card.exists()).toBe(true);
    await card.find("button").trigger("click");
    // Elevation-dependent vacuum range shows "—" (honest), but the card
    // is still present because peak speed + max-range are known.
    const value = wrapper.find('[data-testid="vacuum-range-value"]');
    expect(value.text()).toBe("—");
  });

  it("hides the card entirely when there is no telemetry (Rule #36)", async () => {
    const sim = useSimStore();
    sim.draft.verdict = envelopeVerdict(1000);
    sim.telemetry = null;
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(wrapper.find('[data-testid="report-vacuum-range"]').exists()).toBe(
      false,
    );
  });
});
