// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GncSensitivityCard from "../GncSensitivityCard.vue";
import type { SensitivityReport } from "@/api/sensitivity";
import type { RunRequest } from "@/api/sim";

const runSensitivity =
  vi.fn<(...args: unknown[]) => Promise<SensitivityReport>>();

vi.mock("@/api/sensitivity", async () => {
  const actual =
    await vi.importActual<typeof import("@/api/sensitivity")>(
      "@/api/sensitivity",
    );
  return {
    ...actual,
    runSensitivity: (...args: unknown[]) => runSensitivity(...args),
  };
});

const ADDED_DIMENSIONS = {
  isp_sigma_pct: 20,
  burn_duration_sigma_pct: 15,
  cy_beta_sigma_pct: 50,
  cl_p_sigma_pct: 50,
  cn_r_sigma_pct: 50,
  cn_delta_sigma_pct: 50,
  cm_delta_sigma_pct: 50,
  cp_shift_sigma_m: 0.5,
  magnus_sigma_pct: 50,
  base_drag_sigma_pct: 50,
  compressibility_sigma_pct: 50,
  fin_effectiveness_sigma_pct: 50,
} as const;

function stubRequest(): RunRequest {
  return {
    preset: "qabthah1",
    dt: 0.005,
    duration: 30,
  } as RunRequest;
}

function stubReport(): SensitivityReport {
  return {
    baseline_miss_m: 1,
    n_dims_tested: 12,
    n_runs_per_dim: 15,
    total_trials: 181,
    dimensions: [],
    note: null,
    base_seed: 42,
  };
}

beforeEach(() => {
  runSensitivity.mockReset();
});

describe("GncSensitivityCard — complete 38-dimension surface", () => {
  it("renders the 12 added operator dimensions with exact server maxima", () => {
    const wrapper = mount(GncSensitivityCard, {
      props: { buildRequest: stubRequest },
    });

    expect(wrapper.findAll("[data-dim]")).toHaveLength(38);
    for (const [name, maximum] of Object.entries(ADDED_DIMENSIONS)) {
      const row = wrapper.find(`[data-dim="${name}"]`);
      expect(row.exists(), `missing sensitivity row ${name}`).toBe(true);
      expect(
        row.find(`[data-testid="sensitivity-input-${name}"]`).attributes("max"),
      ).toBe(String(maximum));
    }
  });

  it("forwards every added dimension through SensitivityRequest.dispersions", async () => {
    runSensitivity.mockResolvedValue(stubReport());
    const wrapper = mount(GncSensitivityCard, {
      props: { buildRequest: stubRequest },
    });

    for (const name of Object.keys(ADDED_DIMENSIONS)) {
      await wrapper
        .find(`[data-testid="sensitivity-toggle-${name}"]`)
        .setValue(true);
    }
    await wrapper.find('[data-testid="sensitivity-run"]').trigger("click");
    await flushPromises();

    expect(runSensitivity).toHaveBeenCalledTimes(1);
    const request = runSensitivity.mock.calls[0]?.[0] as {
      dispersions: Record<string, number>;
    };
    for (const name of Object.keys(ADDED_DIMENSIONS)) {
      expect(request.dispersions[name], `${name} was dropped`).toBeGreaterThan(
        0,
      );
    }
  });
});
