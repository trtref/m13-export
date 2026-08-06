// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/guidance-analysis/__tests__/PnSegmentView.spec.ts
//
// GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase D — the PN segment view binds
// real trace data (Rule #36), passes the sim-trace overlay into the LOS
// chart (Rule #34 labelled approximation), degrades honestly without
// LOS data, and wires the what-if button to the existing preview API.
import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import PnSegmentView from "../PnSegmentView.vue";
import LosRateChart from "@/components/guidance/LosRateChart.vue";
import { previewPn } from "@/api/controlsPreview";
import type { ResolvedSegment } from "@/composables/useGuidanceTimeline";
import type { GncTraceSample } from "@/lib/mock-telemetry";

vi.mock("@/api/controlsPreview", () => ({
  previewPn: vi.fn().mockResolvedValue({
    miss_distance_pred_m: 1.8,
    accel_cmd_mps2: 42,
    accel_in_saturation: false,
    time_to_go_s: 5.2,
  }),
}));

function pnTraceSample(t: number, losRate: number): GncTraceSample {
  return {
    t,
    guidance: {
      mode: 0,
      accel_cmd_ned: [0, 0, 30],
      has_accel_cmd: true,
      los_los_rate: [losRate, 0, 0],
      has_los_los_rate: true,
      time_to_go: 10 - t,
      has_time_to_go: true,
      has_min_range: true,
      min_range_m: 2000 - t * 150,
      has_opn_diagnostics: true,
      opn_t_go: 10 - t,
      opn_closing_speed: 150 + t,
      opn_zem: [0, 0, 0],
      is_augmented_pn: false,
    },
  } as unknown as GncTraceSample;
}

function segment(traceSlice: GncTraceSample[]): ResolvedSegment {
  return {
    index: 1,
    lawId: "pn",
    guard: "manual",
    guardValue: null,
    tStart: 8,
    tEnd: 18,
    durationS: 10,
    isTerminal: true,
    activated: true,
    traceSlice,
    telemetrySlice: [],
  };
}

describe("PnSegmentView", () => {
  it("passes the sim-trace LOS points into the LOS chart (relative time base)", () => {
    const trace = [8, 9, 10, 11].map((t) => pnTraceSample(t, 0.1 + 0.01 * t));
    const wrapper = mount(PnSegmentView, {
      props: { segment: segment(trace), pnGain: 4 },
    });
    const chart = wrapper.findComponent(LosRateChart);
    expect(chart.exists()).toBe(true);
    const pts = chart.props("tracePoints") as { t: number; losRate: number }[];
    expect(pts).toHaveLength(4);
    expect(pts[0].t).toBeCloseTo(0);
    expect(pts[3].t).toBeCloseTo(3);
    expect(chart.props("N")).toBe(4);
    // Range at activation = first has_min_range sample (sim truth)
    expect(
      wrapper.get('[data-testid="pn-range-activation"]').text(),
    ).toContain("800 m");
  });

  it("shows the honest LOS-unavailable notice when the trace has no LOS data", () => {
    const bare = [
      {
        t: 8,
        guidance: {
          mode: 0,
          has_accel_cmd: false,
          has_los_los_rate: false,
          has_time_to_go: false,
          has_min_range: false,
          has_opn_diagnostics: false,
        },
      } as unknown as GncTraceSample,
    ];
    const wrapper = mount(PnSegmentView, {
      props: { segment: segment(bare) },
    });
    expect(wrapper.find('[data-testid="pn-los-unavailable"]').exists()).toBe(
      true,
    );
    expect(wrapper.findComponent(LosRateChart).exists()).toBe(false);
    // The what-if preview needs trace data — button disabled
    expect(
      wrapper.get('[data-testid="pn-preview-button"]').attributes("disabled"),
    ).toBeDefined();
  });

  it("calls the existing PN preview backend with segment-derived inputs", async () => {
    const trace = [8, 9, 10].map((t) => pnTraceSample(t, 0.2));
    const wrapper = mount(PnSegmentView, {
      props: { segment: segment(trace), pnGain: 3, accelCmdMax: 60 },
    });
    await wrapper.get('[data-testid="pn-preview-button"]').trigger("click");
    await flushPromises();
    expect(previewPn).toHaveBeenCalledWith({
      N: 3,
      range_m: 800, // 2000 - 8*150
      closing_velocity_mps: 158, // 150 + 8
      los_rate_rad_s: 0.2,
      accel_cmd_max_mps2: 60,
    });
    expect(
      wrapper.get('[data-testid="pn-preview-result"]').text(),
    ).toContain("1.8");
  });

  it("shows the run miss distance when provided", () => {
    const trace = [8, 9].map((t) => pnTraceSample(t, 0.2));
    const wrapper = mount(PnSegmentView, {
      props: { segment: segment(trace), missDistanceM: 2.7 },
    });
    expect(wrapper.get('[data-testid="pn-miss"]').text()).toContain("2.70 m");
  });
});
