// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import type { SeekerReport } from "@/api/sim";
import SeekerFovEnvelopeVisualizer from "@/components/gnc/SeekerFovEnvelopeVisualizer.vue";

const RUN_REPORT: SeekerReport = {
  kind: "IR",
  measurements_total: 120,
  locked_ticks: 92,
  lock_acquired_time_s: 1.25,
  lock_lost_time_s: 8.75,
  lock_duration_s: 7.5,
  max_range_during_lock_m: 4321.125,
  min_range_during_lock_m: 125.5,
  peak_snr_db: 24.625,
  final_snr_db: 12.125,
  final_los_rate_dps_norm: 0.125,
  lost_of_lock_count: 1,
  primary_fail_reason: "SnrTooLow",
  target_position_ned: [1000, 0, 0],
  target_velocity_ned: [0, 0, 0],
  atmospheric_attenuation_db: 1.75,
  per_band_snr_db: { mwir: 18.25 },
};

describe("SeekerFovEnvelopeVisualizer", () => {
  it("renders a compact honest OFF state without geometry", () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer);
    expect(
      wrapper
        .get('[data-testid="seeker-envelope-visualizer"]')
        .attributes("data-state"),
    ).toBe("off");
    expect(
      wrapper.find('[data-testid="seeker-envelope-geometry"]').exists(),
    ).toBe(false);
    expect(
      wrapper.get('[data-testid="seeker-envelope-empty"]').text(),
    ).toContain("off");
  });

  it("renders true physical boundaries and source-tagged server defaults", () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: {
        enabled: true,
        config: {
          kind: "IR",
          fov_half_angle_rad: Math.PI / 6,
          max_range_m: 5_000,
          snr_threshold_db: 10,
        },
      },
    });
    expect(
      wrapper
        .get('[data-testid="seeker-envelope-visualizer"]')
        .attributes("data-state"),
    ).toBe("ready");
    expect(wrapper.get('[data-boundary="range"]').attributes("d")).toBeTruthy();
    expect(wrapper.get('[data-boundary="snr"]').attributes("d")).toBeTruthy();
    expect(wrapper.text()).toContain("5.000 km");
    expect(wrapper.text()).toContain("1.778 km");
    expect(wrapper.text()).toContain("server default");
    expect(
      wrapper.get(".seeker-envelope-layout").classes(),
    ).not.toContain("lg:grid-cols-[minmax(0,1.15fr)_minmax(15rem,.85fr)]");
    expect(
      wrapper.get('[data-testid="seeker-envelope-visualizer"]').classes(),
    ).toContain("seeker-envelope-container");
  });

  it("legend buttons focus geometry locally without emitting config mutations", async () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: { enabled: true, config: { kind: "IR" } },
    });
    const button = wrapper.get('[data-testid="seeker-focus-snr"]');
    expect(button.attributes("aria-pressed")).toBe("false");
    await button.trigger("click");
    expect(button.attributes("aria-pressed")).toBe("true");
    expect(wrapper.emitted("update:config")).toBeUndefined();
  });

  it("keeps local visual focus available in read-only mode without editing config", async () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: { enabled: true, readOnly: true, config: { kind: "IR" } },
    });
    const focus = wrapper.get('[data-testid="seeker-focus-range"]');
    expect((focus.element as HTMLButtonElement).disabled).toBe(false);
    await focus.trigger("click");
    expect(focus.attributes("aria-pressed")).toBe("true");
    expect(wrapper.emitted("update:config")).toBeUndefined();
    expect(wrapper.text()).toContain("Hard maximum range");
  });

  it("draws instantaneous FOV inside a separate mechanical gimbal sweep", () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: {
        enabled: true,
        config: {
          kind: "Optical",
          is_gimballed: true,
          gimbal_az_limit_rad: 1,
          gimbal_el_limit_rad: 0.5,
        },
      },
    });
    expect(wrapper.text()).toContain("FOV half-angle");
    expect(wrapper.find('[data-boundary="gimbal-sweep"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("lock still requires");
  });

  it("shows exact latest-run evidence and does not derive a verdict", () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: {
        enabled: true,
        config: { kind: "IR" },
        runReport: RUN_REPORT,
      },
    });
    const evidence = wrapper.get('[data-testid="seeker-run-evidence"]');
    expect(evidence.text()).toContain("latest current run");
    expect(evidence.text()).toContain("92 / 120");
    expect(evidence.text()).toContain("SnrTooLow");
    expect(evidence.text()).toContain("1.750000 dB");
    expect(evidence.text()).toContain("18.250000 dB");
    expect(evidence.text()).toContain("No pass/fail verdict is derived");
    expect(evidence.text()).not.toContain("Accuracy pass");
    expect(evidence.get("dl").classes()).toContain("seeker-evidence-grid");
    expect(evidence.get("dl").classes()).not.toContain("xl:grid-cols-4");
  });

  it("does not present backend 0/0 lock ranges as a physical interval when never locked", () => {
    const wrapper = mount(SeekerFovEnvelopeVisualizer, {
      props: {
        enabled: true,
        config: { kind: "IR" },
        runReport: {
          ...RUN_REPORT,
          locked_ticks: 0,
          min_range_during_lock_m: 0,
          max_range_during_lock_m: 0,
        },
      },
    });
    expect(wrapper.get('[data-testid="seeker-run-evidence"]').text()).toContain(
      "Never locked · —",
    );
  });
});
