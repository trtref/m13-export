// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/verify/__tests__/run_envelope_charts.spec.ts
//
// J-GNC-SURFACE Work D (part 1) — mount test for the zero-backend
// engineering envelope charts (drag polar / V-n / Q-α), Rule #16 + #36.
import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import { useSimStore } from "@/stores/useSimStore";
import type { TelemetryDataset } from "@/lib/mock-telemetry";

const plotlyMocks = {
  react: vi.fn<(...a: unknown[]) => Promise<void>>(async () => undefined),
  purge: vi.fn<(...a: unknown[]) => void>(() => undefined),
};
let RunEnvelopeCharts: Component;

beforeEach(async () => {
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => plotlyMocks),
  }));
  RunEnvelopeCharts = (await import("../RunEnvelopeCharts.vue")).default;
  setActivePinia(createPinia());
  plotlyMocks.react.mockClear();
});

function dataset(withAero: boolean): TelemetryDataset {
  const samples = [0, 1, 2, 3].map((i) => ({
    t: i,
    alt: 1000 + i * 200,
    speed: 200 + i * 40,
    vz: 0,
    g: 1 + i * 0.8,
    q: 3000 + i * 500,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "coast" as const,
    ...(withAero
      ? { CA: 0.3 + i * 0.01, CN: 0.2 + i * 0.05, alpha: 0.02 + i * 0.01 }
      : {}),
  }));
  return {
    samples,
    gncTrace: null,
    meta: { durationSec: 3 } as unknown as TelemetryDataset["meta"],
  };
}

describe("RunEnvelopeCharts", () => {
  it("draws drag-polar / V-n / Q-α when aero coefficients are present", async () => {
    const sim = useSimStore();
    sim.telemetry = dataset(true);
    const wrapper = mount(RunEnvelopeCharts);
    await flushPromises();
    expect(wrapper.find('[data-testid="run-envelope-charts"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="envelope-drag-polar"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="envelope-vn"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="envelope-qalpha"]').exists()).toBe(true);
  });

  it("still shows the V-n diagram but hides drag-polar/Q-α when aero coeffs are absent (Rule #36)", async () => {
    const sim = useSimStore();
    sim.telemetry = dataset(false); // speed + g present, but no CA/CN/alpha
    const wrapper = mount(RunEnvelopeCharts);
    await flushPromises();
    // V-n only needs speed + g ⇒ still drawn.
    expect(wrapper.find('[data-testid="envelope-vn"]').exists()).toBe(true);
    // Drag polar + Q-α need aero coeffs ⇒ self-hidden.
    expect(wrapper.find('[data-testid="envelope-drag-polar"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="envelope-qalpha"]').exists()).toBe(false);
  });

  it("hides entirely with no telemetry (Rule #36)", async () => {
    const sim = useSimStore();
    sim.telemetry = null;
    const wrapper = mount(RunEnvelopeCharts);
    await flushPromises();
    expect(wrapper.find('[data-testid="run-envelope-charts"]').exists()).toBe(false);
  });
});
