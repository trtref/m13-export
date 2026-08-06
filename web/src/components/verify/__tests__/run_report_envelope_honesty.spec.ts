// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/verify/__tests__/run_report_envelope_honesty.spec.ts
//
// GAP-32 / GAP-33 — Stage-4 run-report honesty.
//
//   GAP-33: a 0 configured Q/g limit means envelope evaluation is DISABLED, not
//           that the limit is zero. The report used to print "0 Pa" / "0.0 g",
//           reading like a real (impossible-to-satisfy) limit next to a
//           201 kPa peak. It now prints "not set", AND the
//           achieved peak-Q is run through the C++ structural design-envelope
//           evaluator so a 402%-over-threshold run raises a Danger badge with
//           the true exceedance ratio.
//
//   GAP-32: the aero-table Mach clamp count was only visible once the Aero
//           section was expanded, so a 22,855-tick fidelity-degraded run read
//           as clean. A "fidelity degraded" badge now shows in the Aero header
//           without expanding.

import { mount, flushPromises } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Component } from "vue";

import { useSimStore } from "@/stores/useSimStore";
import type { RunVerdict } from "@/types/sim";

// The WASM Q-envelope evaluator is mocked so the design-envelope verdict is
// deterministic without loading the real core (mirrors the Page 1.9 tests).
// Danger verdict, 50 kPa design threshold, 201 kPa achieved ⇒ 402%.
vi.mock("@/composers/qEnvelope", () => ({
  evaluateQEnvelopeSync: vi.fn(() => ({
    max_q_pa: 201_000,
    q_threshold_pa: 50_000,
    margin_ratio: 50_000 / 201_000,
    verdict: 2, // QEnvelopeVerdict.Danger
    applied_class: 1,
  })),
  warmUpQEnvelope: vi.fn(() => Promise.resolve()),
  QEnvelopeVerdict: { Safe: 0, Marginal: 1, Danger: 2, NotEvaluated: 3 },
}));
vi.mock("@/composables/useStructuralClassPreference", () => ({
  useStructuralClassPreference: () => ({ value: 1 }),
}));

let RunReportPanels: Component;

function verdict(over: Partial<RunVerdict> = {}): RunVerdict {
  return {
    status: "pass",
    startedAt: null,
    ...over,
  } as unknown as RunVerdict;
}

beforeEach(async () => {
  vi.resetModules();
  RunReportPanels = (await import("../RunReportPanels.vue")).default;
  setActivePinia(createPinia());
});

describe("RunReportPanels — GAP-33 Q/g limit honesty", () => {
  it("renders 'not set' when the configured Q/g limit is 0 (disabled)", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      envelope: {
        violated: false,
        peak_q_pa: 201_000,
        max_q_pa_configured: 0, // DISABLED — not a 0 Pa limit
        peak_range_m: 1,
        peak_altitude_m: 1,
        peak_lateral_m: 0,
        violation_reason: "",
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      gLoad: {
        g_load_max_configured: 0, // DISABLED
        peak_g_load: 18.2,
        peak_time_s: 4,
        violated: false,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();

    const qLimit = wrapper.find('[data-testid="report-envelope-q-limit"]');
    expect(qLimit.exists()).toBe(true);
    expect(qLimit.text()).toContain("not set");
    expect(qLimit.text()).not.toContain("0 Pa");

    const gLimit = wrapper.find('[data-testid="report-gload-limit"]');
    expect(gLimit.exists()).toBe(true);
    expect(gLimit.text()).toContain("not set");
  });

  it("renders the real limit value when one is configured", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      envelope: {
        violated: true,
        peak_q_pa: 150_000,
        max_q_pa_configured: 100_000,
        peak_range_m: 1,
        peak_altitude_m: 1,
        peak_lateral_m: 0,
        violation_reason: "max_q",
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    const qLimit = wrapper.find('[data-testid="report-envelope-q-limit"]');
    expect(qLimit.text()).toContain("100000 Pa");
    expect(qLimit.text()).not.toContain("not set");
  });
});

describe("RunReportPanels — GAP-33 design-envelope exceedance raised", () => {
  it("raises a Danger breach badge with the 402% exceedance when the achieved peak-Q blows past the structural design envelope", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      envelope: {
        violated: false,
        peak_q_pa: 201_000,
        max_q_pa_configured: 0,
        peak_range_m: 1,
        peak_altitude_m: 1,
        peak_lateral_m: 0,
        violation_reason: "",
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises(); // let warmUpQEnvelope resolve → qCoreReady flips

    const breach = wrapper.find(
      '[data-testid="report-envelope-design-breach"]',
    );
    expect(breach.exists()).toBe(true);
    // The true exceedance ratio (201 kPa / 50 kPa = 402%) is surfaced.
    expect(breach.text()).toContain("402%");

    // The design threshold + ratio row renders in the expanded body.
    const design = wrapper.find('[data-testid="report-envelope-design"]');
    expect(design.exists()).toBe(true);
    expect(design.text()).toContain("50000 Pa");
    expect(design.text()).toContain("402%");
  });
});

describe("RunReportPanels — GAP-32 aero fidelity-degraded flag", () => {
  it("shows a 'fidelity degraded' badge without expanding when aero-table ticks were clamped", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      aero: {
        source: "catalog_csv",
        grid_mach_count: 10,
        grid_alpha_count: 5,
        user_ca_multiplier: 1.0,
        envelope_exceeded_count: 22_855,
        grid_mach_max: 2.55,
        fin_control_live: false,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();

    const badge = wrapper.find('[data-testid="report-aero-fidelity-degraded"]');
    expect(badge.exists()).toBe(true);
    expect(badge.text().toLowerCase()).toContain("fidelity degraded");
  });

  it("stays silent (no badge) on a clean run inside the aero envelope", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      aero: {
        source: "catalog_csv",
        grid_mach_count: 10,
        grid_alpha_count: 5,
        user_ca_multiplier: 1.0,
        envelope_exceeded_count: 0,
        grid_mach_max: 6.0,
        fin_control_live: false,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();
    expect(
      wrapper.find('[data-testid="report-aero-fidelity-degraded"]').exists(),
    ).toBe(false);
  });
});

describe("RunReportPanels — fin secondary-aero provenance", () => {
  it("shows live CAD and CH channels from the run response", async () => {
    const sim = useSimStore();
    sim.draft.verdict = verdict({
      aero: {
        source: "catalog_csv",
        grid_mach_count: 10,
        grid_alpha_count: 13,
        user_ca_multiplier: 1.0,
        envelope_exceeded_count: 0,
        fin_control_live: true,
        fin_drag_live: true,
        fin_hinge_moment_live: true,
        fin_drag_mach_count: 10,
        fin_drag_delta_count: 7,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
      } as any,
    });
    const wrapper = mount(RunReportPanels);
    await flushPromises();

    await wrapper.get('[data-testid="report-aero"] button').trigger("click");
    expect(
      wrapper.get('[data-testid="report-aero-fin-drag"]').text(),
    ).toContain("LIVE · 10×7");
    expect(
      wrapper.get('[data-testid="report-aero-hinge-load"]').text(),
    ).toContain("LIVE");
  });
});
