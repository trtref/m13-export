// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 6 -- PreviewCharts renderer contract.

import { flushPromises, mount } from "@vue/test-utils";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import PreviewCharts from "@/components/preview/PreviewCharts.vue";
import { CachedTrajectorySource } from "@/lib/preview/cachedTrajectorySource";
import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/PreviewCharts.vue"),
  "utf-8",
);

const react = vi.fn(
  async (
    _el: HTMLElement,
    _traces: unknown[],
    _layout: Record<string, unknown>,
    _config?: unknown,
  ) => undefined,
);
const purge = vi.fn();

vi.mock("@/lib/plotly-loader", () => ({
  loadPlotly: vi.fn(async () => ({
    react,
    purge,
  })),
}));

function sample(overrides: Partial<TelemetrySample>): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "preflight",
    ...overrides,
  };
}

function dataset(): TelemetryDataset {
  const samples = [
    sample({
      t: 0,
      alt: 0,
      north_m: 0,
      east_m: 0,
      g: 6,
      q: 100,
      mach: 0.2,
      pitch: 30,
      roll: 0,
      yaw: 0,
      alpha: 0,
      omega_body: [0, 0.1, 0.2],
      fin_deflections: [Math.PI / 180, -Math.PI / 90],
      forces_body: [100, 0, -50],
    }),
    sample({
      t: 1,
      alt: 200,
      north_m: 1000,
      east_m: 0,
      g: 8,
      q: 5000,
      mach: 0.8,
      pitch: 20,
      roll: 1,
      yaw: -2,
      alpha: Math.PI / 18,
      omega_body: [1, 1.1, 1.2],
      fin_deflections: [Math.PI / 60, -Math.PI / 45],
      forces_body: [1000, 200, -100],
      any_saturated: true,
      phase: "boost",
    }),
    sample({
      t: 2,
      alt: 350,
      north_m: 3200,
      east_m: 0,
      g: 1.5,
      q: 2500,
      mach: 0.5,
      pitch: -20,
      roll: 2,
      yaw: -10,
      alpha: Math.PI / 9,
      omega_body: [2, 2.1, 2.2],
      fin_deflections: [Math.PI / 36, -Math.PI / 30],
      forces_body: [50, 0, -20],
      phase: "coast",
    }),
  ];
  return {
    samples,
    gncTrace: null,
    meta: {
      durationSec: 2,
      apogee_m: 350,
      apogeeIndex: 2,
      max_q_pa: 500,
      maxQIndex: 1,
      maxG: 1,
      reliable: true,
      unreliableReason: null,
      flight_time_s: 2,
      dtHistorySec: 1,
      impactEvent: {
        kind: "horizon",
        t_s: 2,
        altitude_m: 350,
        reason: null,
      },
      minAltitudeM: 0,
      missDistanceM: null,
      missVerticalM: null,
      missMetricKind: null,
      missIntercepted: null,
      missHit: null,
      missPhysicalHit: null,
      missTofMet: null,
      terminalVelocityMps: null,
      terminalVelocityMet: null,
      launchSite: { lat: 0, lon: 0, alt: 0 },
      impactSite: { lat: 0, lon: 0, alt: 0 },
      stageEventIndices: [],
    } as TelemetryDataset["meta"],
  };
}

function datasetWithoutAttitudeSamples(): TelemetryDataset {
  return {
    ...dataset(),
    samples: [
      sample({ t: 0, alt: 0, q: 100 }),
      sample({ t: 1, alt: 200, q: 500, phase: "boost" }),
      sample({ t: 2, alt: 350, q: 250, phase: "coast" }),
    ],
  };
}

afterEach(() => {
  react.mockClear();
  purge.mockClear();
});

describe("PreviewCharts", () => {
  it("uses the existing lazy Plotly boundary instead of adding a new chart dependency", () => {
    expect(SRC).toMatch(/from\s+['"]@\/lib\/plotly-loader['"]/);
    expect(SRC).not.toMatch(/uplot|uPlot/u);
  });

  it("mounts the five trajectory chart panels, including rocket speed", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset(), {
      label: "fixture-run",
    });
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });

    await flushPromises();

    expect(wrapper.find('[data-testid="preview-charts"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("fixture-run");
    expect(
      wrapper.find('[data-testid="preview-chart-panel-speed"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="preview-chart-panel-omega"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="preview-chart-panel-aoa"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="preview-chart-panel-altitude"]').exists(),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="preview-chart-panel-dynamic-pressure"]')
        .exists(),
    ).toBe(true);
    expect(react).toHaveBeenCalledTimes(5);

    wrapper.unmount();
  });

  it("renders a dense mini variant for in-scene overlays", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset(), {
      label: "fixture-run",
    });
    const wrapper = mount(PreviewCharts, {
      props: {
        source,
        currentTimeS: 1,
        height: 72,
        compact: true,
        variant: "mini",
      },
      attachTo: document.body,
    });

    await flushPromises();

    const root = wrapper.find('[data-testid="preview-charts"]');
    expect(root.attributes("data-variant")).toBe("mini");
    expect(wrapper.text()).toContain("Curves");
    expect(wrapper.text()).toContain("fixture-run");

    const altitudeCall = callForPanel("altitude");
    expect(altitudeCall.layout.height).toBe(72);
    expect(altitudeCall.layout.margin).toMatchObject({
      l: 26,
      r: 6,
      t: 4,
      b: 16,
      pad: 0,
    });
    expect(altitudeCall.layout.showlegend).toBe(false);
    expect(altitudeCall.layout.xaxis).toMatchObject({
      showticklabels: false,
      fixedrange: true,
    });
    expect(altitudeCall.layout.yaxis).toMatchObject({
      showticklabels: false,
      fixedrange: true,
    });
    expect(altitudeCall.layout.shapes).toEqual([]);
    expect(altitudeCall.traces[0].type).toBe("scatter");
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-altitude"]')
        .attributes("data-cursor-fraction"),
    ).toBe("0.500000");

    wrapper.unmount();
  });

  it("keeps the mini overlay from re-rendering Plotly on every playback tick", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset());
    const wrapper = mount(PreviewCharts, {
      props: {
        source,
        currentTimeS: 0.5,
        height: 72,
        compact: true,
        variant: "mini",
      },
      attachTo: document.body,
    });

    await flushPromises();
    expect(react).toHaveBeenCalledTimes(5);

    react.mockClear();
    await wrapper.setProps({ currentTimeS: 1.5 });
    await flushPromises();

    expect(react).not.toHaveBeenCalled();
    expect(
      wrapper.find('[data-testid="preview-chart-current-altitude"]').text(),
    ).toBe("275 m");
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-altitude"]')
        .attributes("data-cursor-fraction"),
    ).toBe("0.750000");

    wrapper.unmount();
  });

  it("sends omega, AoA, altitude, and q traces to Plotly", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset());
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });

    await flushPromises();

    const omegaCall = callForPanel("omega");
    expect(omegaCall.traces.map((t) => t.name)).toEqual(["p", "q", "r"]);
    expect(omegaCall.traces[0].y).toEqual([0, 1, 2]);

    const aoaCall = callForPanel("aoa");
    expect(aoaCall.traces[0].y).toEqual([0, 10, 20]);

    const altitudeCall = callForPanel("altitude");
    expect(altitudeCall.traces[0].y).toEqual([0, 200, 350]);

    const qCall = callForPanel("dynamic-pressure");
    expect(qCall.traces[0].y).toEqual([100, 5000, 2500]);

    wrapper.unmount();
  });

  it("renders flight data charts instead of the simple trajectory set when requested", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset(), {
      label: "fixture-flight-run",
    });
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1, chartSet: "flight" },
      attachTo: document.body,
    });

    await flushPromises();

    const root = wrapper.find('[data-testid="preview-charts"]');
    expect(root.attributes("data-chart-set")).toBe("flight");
    expect(wrapper.text()).toContain("Flight data");
    expect(
      wrapper
        .find('[data-testid="preview-chart-panel-flight-path-range"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="preview-chart-panel-altitude"]').exists(),
    ).toBe(false);
    expect(react).toHaveBeenCalledTimes(7);

    const pathCall = callForPanel("flight-path-range");
    expect(pathCall.traces[0].x).toEqual([0, 1, 3.2]);
    expect(pathCall.traces[0].y).toEqual([0, 0.2, 0.35000000000000003]);
    expect(pathCall.layout.xaxis?.title).toMatchObject({
      text: "range (km)",
    });
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-flight-path-range"]')
        .attributes("data-cursor-axis"),
    ).toBe("range");
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-flight-path-range"]')
        .attributes("data-cursor-fraction"),
    ).toBe("0.312500");

    const gCall = callForPanel("flight-gload");
    expect(gCall.traces[0].y).toEqual([6, 8, 1.5]);
    expect(
      wrapper.find('[data-testid="preview-chart-current-flight-gload"]').text(),
    ).toBe("8.00 g");

    const attitudeCall = callForPanel("flight-attitude");
    expect(attitudeCall.traces.map((t) => t.name)).toEqual([
      "pitch",
      "roll",
      "yaw",
    ]);
    expect(attitudeCall.traces[0].y).toEqual([30, 20, -20]);
    expect(
      wrapper
        .find('[data-testid="preview-chart-current-flight-attitude"]')
        .text(),
    ).toBe("20.0 / 1.0 / -2.0 deg");

    const ratesCall = callForPanel("flight-body-rates");
    expect(ratesCall.traces.map((t) => t.name)).toEqual(["p", "q", "r"]);
    expect(ratesCall.traces[0].y).toEqual([0, 1, 2]);

    const finCall = callForPanel("flight-fin-deflections");
    expect(finCall.traces.map((t) => t.name)).toEqual(["fin 1", "fin 2"]);
    expect(valueAt(finCall.traces[0].y, 1)).toBeCloseTo(3);
    expect(valueAt(finCall.traces[1].y, 1)).toBeCloseTo(-4);
    expect(
      wrapper
        .find('[data-testid="preview-chart-current-flight-fin-deflections"]')
        .text(),
    ).toBe("max 4.0 deg SAT");

    const envelopeCall = callForPanel("flight-envelope");
    expect(envelopeCall.traces.map((t) => t.name)).toEqual(["Mach", "q"]);
    expect(envelopeCall.traces[0].y).toEqual([0.2, 0.8, 0.5]);
    expect(envelopeCall.traces[1].y).toEqual([0.1, 5, 2.5]);
    expect(envelopeCall.traces[1].yaxis).toBe("y2");
    expect(envelopeCall.layout.yaxis2?.title).toMatchObject({
      text: "q (kPa)",
    });

    const loadsCall = callForPanel("flight-body-loads");
    expect(loadsCall.traces.map((t) => t.name)).toEqual(["Fx", "Fy", "Fz"]);
    expect(loadsCall.traces[0].y).toEqual([0.1, 1, 0.05]);
    expect(
      wrapper
        .find('[data-testid="preview-chart-current-flight-body-loads"]')
        .text(),
    ).toBe("|F| 1.02 kN");

    wrapper.unmount();
  });

  it("does not fabricate missing range or body force flight data", async () => {
    const flightless = {
      ...dataset(),
      samples: dataset().samples.map((sourceSample) => {
        const { forces_body, north_m, east_m, ...rest } = sourceSample;
        void forces_body;
        void north_m;
        void east_m;
        return rest;
      }),
    };
    const source = CachedTrajectorySource.fromDataset(flightless);
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1, chartSet: "flight" },
      attachTo: document.body,
    });

    await flushPromises();

    expect(
      wrapper
        .find('[data-testid="preview-chart-current-flight-path-range"]')
        .text(),
    ).toBe("no range");
    expect(
      wrapper
        .find('[data-testid="preview-chart-current-flight-body-loads"]')
        .text(),
    ).toBe("no body forces");
    expect(callForPanel("flight-path-range").traces[0].x).toEqual([
      null,
      null,
      null,
    ]);
    expect(callForPanel("flight-body-loads").traces.map((t) => t.y)).toEqual([
      [null, null, null],
      [null, null, null],
      [null, null, null],
    ]);

    wrapper.unmount();
  });

  it("does not fabricate missing omega or AoA samples", async () => {
    const source = CachedTrajectorySource.fromDataset(
      datasetWithoutAttitudeSamples(),
    );
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });

    await flushPromises();

    expect(
      wrapper.find('[data-testid="preview-chart-current-omega"]').text(),
    ).toBe("no rate samples");
    expect(
      wrapper.find('[data-testid="preview-chart-current-aoa"]').text(),
    ).toBe("no AoA samples");
    expect(callForPanel("omega").traces.map((t) => t.y)).toEqual([
      [null, null, null],
      [null, null, null],
      [null, null, null],
    ]);
    expect(callForPanel("aoa").traces[0].y).toEqual([null, null, null]);

    wrapper.unmount();
  });

  it("updates the lightweight timeline cursor without re-rendering Plotly", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset());
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 0.5 },
      attachTo: document.body,
    });
    await flushPromises();

    expect(callForPanel("altitude").layout.shapes).toEqual([]);
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-altitude"]')
        .attributes("data-cursor-axis"),
    ).toBe("time");
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-altitude"]')
        .attributes("data-cursor-fraction"),
    ).toBe("0.250000");

    react.mockClear();
    await wrapper.setProps({ currentTimeS: 1.5 });
    await flushPromises();

    expect(react).not.toHaveBeenCalled();
    expect(
      wrapper
        .find('[data-testid="preview-chart-cursor-altitude"]')
        .attributes("data-cursor-fraction"),
    ).toBe("0.750000");

    wrapper.unmount();
  });

  it("purges Plotly handles on unmount", async () => {
    const source = CachedTrajectorySource.fromDataset(dataset());
    const wrapper = mount(PreviewCharts, {
      props: { source, currentTimeS: 1 },
      attachTo: document.body,
    });
    await flushPromises();

    wrapper.unmount();

    expect(purge).toHaveBeenCalledTimes(5);
  });
});

function callForPanel(kind: string): {
  traces: Array<{
    name?: string;
    type?: string;
    x?: unknown;
    y?: unknown;
    yaxis?: string;
    line?: Record<string, unknown>;
  }>;
  layout: {
    height?: number;
    margin?: Record<string, unknown>;
    shapes?: Array<Record<string, unknown>>;
    showlegend?: boolean;
    xaxis?: Record<string, unknown>;
    yaxis?: Record<string, unknown>;
    yaxis2?: Record<string, unknown>;
  };
} {
  const call = react.mock.calls.find(([el]) => {
    return (el as HTMLElement).dataset.testid === `preview-chart-plot-${kind}`;
  });
  if (!call) throw new Error(`missing Plotly call for ${kind}`);
  return {
    traces: call[1] as unknown as Array<{
      name?: string;
      type?: string;
      x?: unknown;
      y?: unknown;
      yaxis?: string;
      line?: Record<string, unknown>;
    }>,
    layout: call[2] as unknown as {
      height?: number;
      margin?: Record<string, unknown>;
      shapes?: Array<Record<string, unknown>>;
      showlegend?: boolean;
      xaxis?: Record<string, unknown>;
      yaxis?: Record<string, unknown>;
      yaxis2?: Record<string, unknown>;
    },
  };
}

function valueAt(values: unknown, index: number): number {
  if (!Array.isArray(values)) throw new Error("expected trace y array");
  const value = values[index];
  if (typeof value !== "number") throw new Error("expected numeric trace y");
  return value;
}
