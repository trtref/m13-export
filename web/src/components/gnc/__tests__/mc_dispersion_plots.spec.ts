// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/mc_dispersion_plots.spec.ts
//
// J-REPORT-DISP Work A — mount test for the Monte-Carlo dispersion
// visuals (scatter + CEP ellipse + radial histogram + stats table).
// Rule #16 (consumer reach) + #36 (self-hide, no fabricated data) +
// #57 (adversarial null/NaN impacts) + #59 (test the surface).
import { mount, flushPromises } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import type { MonteCarloResponse } from "@/api/sim";

const plotlyMocks = {
  react: vi.fn<(...a: unknown[]) => Promise<void>>(async () => undefined),
  purge: vi.fn<(...a: unknown[]) => void>(() => undefined),
};
let McDispersionPlots: Component;

beforeEach(async () => {
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => plotlyMocks),
  }));
  McDispersionPlots = (await import("../McDispersionPlots.vue")).default;
  plotlyMocks.react.mockClear();
});

function result(
  overrides: Partial<MonteCarloResponse> = {},
): MonteCarloResponse {
  return {
    n_runs: 30,
    n_valid: 30,
    n_unreliable: 0,
    base_seed: 42,
    noise_sources_configured: ["navigation_sensors"],
    miss_mean_m: 5.4,
    miss_std_m: 2.1,
    miss_cep_m: 4.8,
    miss_radial_p50_m: 4.8,
    miss_radial_p50_ci_low_m: 3.2,
    miss_radial_p50_ci_high_m: 6.5,
    miss_cep_bivariate_m: 3.9,
    impact_xy_m: [],
    miss_min_m: 1.1,
    miss_max_m: 12.3,
    per_run_miss_m: [],
    per_run_reliable: [],
    intercept_rate: 0.95,
    noise_configured: true,
    note: null,
    sampling_advisory: null,
    dispersions_applied: ["wind", "mass"],
    warnings: [],
    ...overrides,
  };
}

// A realistic scattered impact cloud (n=8) around a small bias, so both
// the scatter + ellipse + histogram have enough data.
function scatteredImpacts(): {
  impact_xy_m: (number[] | null)[];
  per_run_miss_m: (number | null)[];
} {
  const impacts: [number, number][] = [
    [1, 2],
    [-1, 3],
    [2, -1],
    [-2, -2],
    [0, 1],
    [3, 0],
    [-1, -1],
    [1, -2],
  ];
  return {
    impact_xy_m: impacts.map(([n, e]) => [n, e]),
    per_run_miss_m: impacts.map(([n, e]) => Math.hypot(n, e)),
  };
}

describe("McDispersionPlots — full data", () => {
  it("renders scatter + histogram + stats table when impacts + misses are present", async () => {
    const data = scatteredImpacts();
    const w = mount(McDispersionPlots, {
      props: { result: result(data) },
    });
    await flushPromises();
    expect(w.find('[data-testid="mc-dispersion-plots"]').exists()).toBe(true);
    expect(w.find('[data-testid="mc-dispersion-scatter"]').exists()).toBe(true);
    expect(w.find('[data-testid="mc-dispersion-histogram"]').exists()).toBe(
      true,
    );
    expect(w.find('[data-testid="mc-dispersion-stats"]').exists()).toBe(true);
    // Three stat rows: radial + east + north.
    expect(w.find('[data-stat-row="radial"]').exists()).toBe(true);
    expect(w.find('[data-stat-row="east"]').exists()).toBe(true);
    expect(w.find('[data-stat-row="north"]').exists()).toBe(true);
    // Plotly drew both the scatter and the histogram.
    expect(plotlyMocks.react).toHaveBeenCalled();
  });

  it("Rule #94 surface tag present", async () => {
    const w = mount(McDispersionPlots, {
      props: { result: result(scatteredImpacts()) },
    });
    await flushPromises();
    expect(w.find('[data-rule94-surface="mc-dispersion"]').exists()).toBe(true);
  });
});

describe("McDispersionPlots — Rule #36 self-hide + honest empty", () => {
  it("hides entirely when result is null", async () => {
    const w = mount(McDispersionPlots, { props: { result: null } });
    await flushPromises();
    expect(w.find('[data-testid="mc-dispersion-plots"]').exists()).toBe(false);
  });

  it("shows the honest empty note (no scatter/histogram) when there are no impacts and no misses", async () => {
    const w = mount(McDispersionPlots, {
      props: { result: result({ impact_xy_m: [], per_run_miss_m: [] }) },
    });
    await flushPromises();
    expect(w.find('[data-testid="mc-dispersion-plots"]').exists()).toBe(true);
    expect(w.find('[data-testid="mc-dispersion-empty"]').exists()).toBe(true);
    expect(w.find('[data-testid="mc-dispersion-scatter"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-testid="mc-dispersion-histogram"]').exists()).toBe(
      false,
    );
    expect(w.find('[data-testid="mc-dispersion-stats"]').exists()).toBe(false);
  });

  it("drops null / NaN impact entries but still plots the finite ones (Rule #57)", async () => {
    const w = mount(McDispersionPlots, {
      props: {
        result: result({
          impact_xy_m: [
            [1, 2],
            null, // open-loop trial
            [NaN, 3], // non-finite
            [-1, -1],
            [2, 1],
          ],
          per_run_miss_m: [Math.SQRT2, null, NaN, Math.SQRT2, Math.hypot(2, 1)],
        }),
      },
    });
    await flushPromises();
    // Scatter still renders (3 finite points).
    expect(w.find('[data-testid="mc-dispersion-scatter"]').exists()).toBe(true);
    // Radial stat row present with n=3 (the finite misses).
    const radialRow = w.find('[data-stat-row="radial"]');
    expect(radialRow.exists()).toBe(true);
    expect(radialRow.text()).toContain("3");
  });

  it("hides the histogram (but keeps stats) when all misses are identical (degenerate — Rule #36)", async () => {
    const w = mount(McDispersionPlots, {
      props: {
        result: result({
          impact_xy_m: [
            [3, 4],
            [3, 4],
            [3, 4],
          ],
          per_run_miss_m: [5, 5, 5], // zero range ⇒ histogram degenerate
        }),
      },
    });
    await flushPromises();
    // Histogram hidden (binWidth null on a degenerate range).
    expect(w.find('[data-testid="mc-dispersion-histogram"]').exists()).toBe(
      false,
    );
    // Stats still shown (mean/median well-defined).
    expect(w.find('[data-testid="mc-dispersion-stats"]').exists()).toBe(true);
  });
});

describe("McDispersionPlots — small-N advisory (Zarchan Ch.4)", () => {
  it("shows the small-N badge when n_valid < 20", async () => {
    const w = mount(McDispersionPlots, {
      props: { result: result({ ...scatteredImpacts(), n_valid: 8 }) },
    });
    await flushPromises();
    expect(w.find('[data-testid="mc-dispersion-small-n"]').exists()).toBe(true);
    expect(w.find('[data-testid="mc-dispersion-small-n"]').text()).toContain(
      "8",
    );
  });

  it("hides the small-N badge when n_valid >= 20", async () => {
    const w = mount(McDispersionPlots, {
      props: { result: result({ ...scatteredImpacts(), n_valid: 30 }) },
    });
    await flushPromises();
    expect(w.find('[data-testid="mc-dispersion-small-n"]').exists()).toBe(
      false,
    );
  });
});

describe("McDispersionPlots — i18n", () => {
  it("no raw mcDisp.* keys leak into the DOM", async () => {
    const w = mount(McDispersionPlots, {
      props: { result: result(scatteredImpacts()) },
    });
    await flushPromises();
    expect(w.text()).not.toMatch(/mcDisp\.\w+/);
  });
});
