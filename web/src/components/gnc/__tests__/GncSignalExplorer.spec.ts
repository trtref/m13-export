// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Mount suite for the GNC Live Lab "Explore" surface. Pins the user journey:
//   1. discovered signals render, grouped, with a no-selection hint;
//   2. selecting a signal draws a time-series (Plotly.react, lines);
//   3. XY mode plots one signal against another (markers);
//   4. an empty dataset shows the honest no-data state, never a plot;
//   5. the selection cap is enforced.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";

// Plotly stub installed before the component module loads (jsdom has no
// canvas/WebGL). `react` records the last {data, layout} on the host.
const plotlyStub = vi.hoisted(() => {
  const react = vi.fn(
    async (el: Record<string, unknown>, data: unknown, layout: unknown) => {
      el.__data = data;
      el.__layout = layout;
    },
  );
  const purge = vi.fn();
  const resize = vi.fn(async () => undefined);
  return { react, purge, Plots: { resize } };
});

vi.mock("@/lib/plotly-loader", () => ({
  loadPlotly: vi.fn(async () => plotlyStub),
}));

import GncSignalExplorer from "@/components/gnc/GncSignalExplorer.vue";
import type { TelemetryDataset } from "@/lib/mock-telemetry";

function dataset(
  samples: Array<Record<string, unknown>> = [
    { t: 0, alt: 0, alpha: 0.1, q: 100 },
    { t: 0.1, alt: 10, alpha: 0.12, q: 110 },
    { t: 0.2, alt: 20, alpha: 0.15, q: 120 },
  ],
): TelemetryDataset {
  return {
    samples,
    gncTrace: null,
    meta: { durationSec: 0.2 },
  } as unknown as TelemetryDataset;
}

function lastReactData(): unknown[] {
  const call = plotlyStub.react.mock.calls.at(-1);
  return (call?.[1] as unknown[]) ?? [];
}

let wrapper: VueWrapper | null = null;

function mountExplorer(
  current: TelemetryDataset | null,
  reference: TelemetryDataset | null = null,
): VueWrapper {
  wrapper = mount(GncSignalExplorer, { props: { current, reference } });
  return wrapper;
}

beforeEach(() => {
  plotlyStub.react.mockClear();
  plotlyStub.purge.mockClear();
});

describe("GncSignalExplorer — discovery", () => {
  it("renders discovered signals and a no-selection hint, drawing nothing yet", async () => {
    const w = mountExplorer(dataset());
    await flushPromises();
    expect(w.find('[data-signal="sample:alt"]').exists()).toBe(true);
    expect(w.find('[data-signal="sample:alpha"]').exists()).toBe(true);
    expect(w.find('[data-testid="explore-hint-noselection"]').exists()).toBe(
      true,
    );
    expect(plotlyStub.react).not.toHaveBeenCalled();
  });

  it("shows the honest no-data state for an empty dataset", async () => {
    const w = mountExplorer(null, null);
    await flushPromises();
    expect(w.find('[data-testid="explore-plot-host"]').isVisible()).toBe(false);
    expect(w.text()).toContain("Run a simulation");
    expect(plotlyStub.react).not.toHaveBeenCalled();
  });
});

describe("GncSignalExplorer — time series", () => {
  it("draws a line trace when a signal is selected", async () => {
    const w = mountExplorer(dataset());
    await flushPromises();

    await w.find('[data-signal="sample:alt"]').trigger("click");
    await flushPromises();

    expect(plotlyStub.react).toHaveBeenCalled();
    const data = lastReactData() as Array<Record<string, unknown>>;
    expect(data).toHaveLength(1);
    expect(data[0].mode).toBe("lines");
    // Chip reflects the selection.
    expect(w.find('[data-chip="sample:alt"]').exists()).toBe(true);
  });

  it("overlays the reference run as a second (dashed) trace", async () => {
    const w = mountExplorer(dataset(), dataset());
    await flushPromises();
    await w.find('[data-signal="sample:alt"]').trigger("click");
    await flushPromises();
    const data = lastReactData();
    expect(data).toHaveLength(2);
  });

  it("enforces the selection cap", async () => {
    // Build a dataset rich enough to exceed the cap of 8.
    const rich = dataset([
      {
        t: 0,
        alt: 1,
        alpha: 0.1,
        q: 100,
        pitch: 1,
        roll: 2,
        yaw: 3,
        mach: 0.5,
        speed: 200,
        vz: 5,
        thrust: 1000,
      },
    ]);
    const w = mountExplorer(rich);
    await flushPromises();
    const buttons = w.findAll("[data-signal]");
    for (const btn of buttons) await btn.trigger("click");
    await flushPromises();
    expect(w.find('[data-testid="explore-cap-note"]').exists()).toBe(true);
    expect(w.findAll("[data-chip]")).toHaveLength(8);
  });
});

describe("GncSignalExplorer — XY mode", () => {
  it("plots one signal against another as markers", async () => {
    const w = mountExplorer(dataset());
    await flushPromises();

    await w.find('[data-testid="explore-mode-xy"]').trigger("click");
    await w.find('[data-testid="explore-x-select"]').setValue("sample:alt");
    await w.find('[data-signal="sample:alpha"]').trigger("click");
    await flushPromises();

    expect(plotlyStub.react).toHaveBeenCalled();
    const data = lastReactData() as Array<Record<string, unknown>>;
    expect(data[0].mode).toBe("markers");
  });

  it("shows the choose-X hint before an X axis is picked", async () => {
    const w = mountExplorer(dataset());
    await flushPromises();
    await w.find('[data-testid="explore-mode-xy"]').trigger("click");
    await flushPromises();
    expect(w.find('[data-testid="explore-hint-nox"]').exists()).toBe(true);
  });
});
