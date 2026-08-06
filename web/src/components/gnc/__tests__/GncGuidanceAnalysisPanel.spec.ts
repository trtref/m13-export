// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncGuidanceAnalysisPanel.spec.ts
//
// GUIDANCE_ANALYSIS_COLOCATION_PLAN — mount tests for the rail panel:
// empty states, timeline chips, law→view routing, default PN selection
// (Rule #106 affordance-from-decision-surface + Rule #36 honest gaps).
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import GncGuidanceAnalysisPanel from "../GncGuidanceAnalysisPanel.vue";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import { useGncStore } from "@/stores/useGncStore";
import type {
  GncTraceSample,
  GuidanceProgramEffective,
  TelemetryDataset,
  TelemetrySample,
} from "@/lib/mock-telemetry";
import type { GuidancePhase, GuidanceSpec } from "@/types/gnc";

// ── compact fixtures (only the fields the panel actually reads) ─────

function traceSample(t: number, mode: number): GncTraceSample {
  return {
    t,
    guidance: {
      mode,
      accel_cmd_ned: [0, 0, 0],
      has_accel_cmd: false,
      quat_cmd: [1, 0, 0, 0],
      has_quat_cmd: false,
      los_los_rate: [0, 0, 0],
      has_los_los_rate: false,
      time_to_go: 0,
      has_time_to_go: false,
      has_min_range: false,
      min_range_m: 0,
      has_opn_diagnostics: false,
      opn_t_go: 0,
      opn_closing_speed: 0,
      opn_zem: [0, 0, 0],
      is_augmented_pn: false,
    },
  } as unknown as GncTraceSample;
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

const PROGRAM: GuidancePhase[] = [
  { lawId: "boost-alt-hold", guard: "time_since_start", guardValue: 8 },
  { lawId: "pn", guard: "manual", guardValue: null },
];

const EFFECTIVE: GuidanceProgramEffective = {
  source: "authored",
  segments: [
    {
      index: 0,
      law_id: "boost-alt-hold",
      guard: "time_since_start",
      guard_value: 8,
      activated_at_s: 0,
      activated_at_flight_phase: 3,
      exited_at_s: 8,
      exited_at_flight_phase: 5,
    },
    {
      index: 1,
      law_id: "pn",
      guard: "manual",
      guard_value: null,
      activated_at_s: 8,
      activated_at_flight_phase: 11,
      exited_at_s: null,
      exited_at_flight_phase: null,
    },
  ],
};

function dataset(opts: {
  effective?: GuidanceProgramEffective | null;
  trace?: GncTraceSample[] | null;
  samples?: TelemetrySample[];
  missDistanceM?: number | null;
}): TelemetryDataset {
  return {
    samples: opts.samples ?? [],
    gncTrace: opts.trace ?? null,
    meta: {
      durationSec: 20,
      maxG: 4.2,
      flight_time_s: 20,
      impactEvent: {
        kind: "ground_impact",
        t_s: 20,
        altitude_m: 0,
        reason: null,
      },
      missDistanceM: opts.missDistanceM ?? null,
      guidanceProgramEffective: opts.effective ?? null,
    },
  } as unknown as TelemetryDataset;
}

function makeRunFixture(): TelemetryDataset {
  const trace: GncTraceSample[] = [];
  const samples: TelemetrySample[] = [];
  for (let t = 0; t <= 20; t += 0.5) {
    trace.push(traceSample(t, t < 8 ? 6 : 0));
    samples.push(telemetrySample(t, 150 + t));
  }
  return dataset({
    effective: EFFECTIVE,
    trace,
    samples,
    missDistanceM: 2.7,
  });
}

function seedGuidance(gnc: ReturnType<typeof useGncStore>): void {
  gnc.draft.guidance = {
    pnGain: 4,
    program: PROGRAM,
  } as unknown as GuidanceSpec;
}

describe("GncGuidanceAnalysisPanel", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  it("shows the no-program empty state when the draft has no program", () => {
    const gnc = useGncStore();
    gnc.draft.guidance = null;
    const wrapper = mount(GncGuidanceAnalysisPanel);
    expect(
      wrapper.find('[data-testid="guidance-analysis-no-program"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="guidance-analysis-timeline"]').exists(),
    ).toBe(false);
  });

  it("renders chips + awaiting-run copy for an authored program without a run", () => {
    const gnc = useGncStore();
    seedGuidance(gnc);
    const wrapper = mount(GncGuidanceAnalysisPanel);
    const chips = wrapper.findAll(
      '[data-testid="guidance-analysis-segment-chip"]',
    );
    expect(chips).toHaveLength(2);
    expect(chips[0].text()).toContain("boost-alt-hold");
    expect(chips[1].text()).toContain("pn");
    expect(
      wrapper.find('[data-testid="guidance-analysis-awaiting-run"]').exists(),
    ).toBe(true);
  });

  it("defaults to the PN segment after a run and routes to the PN view", async () => {
    const gnc = useGncStore();
    const lab = useGncLiveComparison();
    seedGuidance(gnc);
    lab.currentTrajectory = makeRunFixture();
    const wrapper = mount(GncGuidanceAnalysisPanel);
    await nextTick();
    const chips = wrapper.findAll(
      '[data-testid="guidance-analysis-segment-chip"]',
    );
    expect(chips[1].attributes("aria-pressed")).toBe("true");
    expect(wrapper.find('[data-testid="pn-segment-view"]').exists()).toBe(true);
    // Activation windows show on the chips (Rule #36 — measured, not authored)
    expect(chips[0].text()).toContain("0.0s");
    expect(chips[0].text()).toContain("8.0s");
  });

  it("routes to the alt-hold view when the operator picks segment 1", async () => {
    const gnc = useGncStore();
    const lab = useGncLiveComparison();
    seedGuidance(gnc);
    lab.currentTrajectory = makeRunFixture();
    const wrapper = mount(GncGuidanceAnalysisPanel);
    await nextTick();
    await wrapper
      .findAll('[data-testid="guidance-analysis-segment-chip"]')[0]
      .trigger("click");
    expect(
      wrapper.find('[data-testid="alt-hold-segment-view"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="pn-segment-view"]').exists()).toBe(
      false,
    );
  });

  it("shows the run summary footer with the run miss distance", async () => {
    const gnc = useGncStore();
    const lab = useGncLiveComparison();
    seedGuidance(gnc);
    lab.currentTrajectory = makeRunFixture();
    const wrapper = mount(GncGuidanceAnalysisPanel);
    await nextTick();
    const footer = wrapper.find('[data-testid="segment-summary-footer"]');
    expect(footer.exists()).toBe(true);
    expect(footer.find('[data-testid="footer-miss"]').text()).toContain(
      "2.70 m",
    );
  });

  it("shows the no-trace notice when the run carries no gncTrace", async () => {
    const gnc = useGncStore();
    const lab = useGncLiveComparison();
    seedGuidance(gnc);
    lab.currentTrajectory = dataset({ effective: EFFECTIVE, trace: null });
    const wrapper = mount(GncGuidanceAnalysisPanel);
    await nextTick();
    expect(
      wrapper.find('[data-testid="guidance-analysis-no-trace"]').exists(),
    ).toBe(true);
  });
});
