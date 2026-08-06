// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import LaunchPlatformPoseVisualizer from "@/components/mission/LaunchPlatformPoseVisualizer.vue";
import { useI18n } from "@/i18n/useI18n";
import { freshLaunchModeSpec } from "@/types/simulationScenario";

describe("LaunchPlatformPoseVisualizer", () => {
  beforeEach(() => {
    useI18n().setLocale("en");
  });

  it("renders the air identity, all distinct vectors, and truthful source labels", () => {
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: {
        launchMode: {
          ...freshLaunchModeSpec(),
          mode: "air",
          carrier_heading_deg: 42,
          carrier_pitch_deg: 6,
          carrier_bank_deg: -12,
        },
      },
    });

    expect(wrapper.text()).toContain("Air carrier release");
    expect(wrapper.text()).toContain(
      "Derived from this draft · C++ run authoritative",
    );
    expect(wrapper.findAll('[data-testid^="launch-pose-arrow-"]')).toHaveLength(
      4,
    );
    expect(
      wrapper.get('[data-testid="launch-pose-arrow-platform"]').classes(),
    ).toContain("vector-platform");
    expect(
      wrapper.get('[data-testid="launch-pose-arrow-impulse"]').classes(),
    ).toContain("vector-impulse");
    expect(
      wrapper.get('[data-testid="launch-pose-arrow-resultant"]').classes(),
    ).toContain("vector-resultant");
    expect(
      wrapper.get('[data-testid="launch-pose-arrow-nose"]').classes(),
    ).toContain("vector-nose");
  });

  it("updates immediately from the same launch-mode prop", async () => {
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: {
        launchMode: {
          ...freshLaunchModeSpec(),
          mode: "ship",
          vessel_speed_mps: 0,
          canister_eject_velocity_mps: 30,
        },
      },
    });
    expect(wrapper.text()).toContain("30.0 m/s");

    await wrapper.setProps({
      launchMode: {
        ...freshLaunchModeSpec(),
        mode: "ship",
        vessel_heading_deg: 90,
        vessel_speed_mps: 12,
        canister_eject_velocity_mps: 0,
        launcher_elevation_deg: 0,
      },
    });

    expect(
      wrapper.get('[data-testid="launch-pose-live-summary"]').text(),
    ).toContain("90.0");
    expect(wrapper.text()).toContain("12.0 m/s");
  });

  it("uses native keyboard buttons and locks vector selection without mutation or emits", async () => {
    const launchMode = {
      ...freshLaunchModeSpec(),
      mode: "air" as const,
      release_separation_mps: 7,
    };
    const snapshot = structuredClone(launchMode);
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: { launchMode },
    });
    const impulse = wrapper.get('[data-testid="launch-pose-vector-impulse"]');

    expect(impulse.element.tagName).toBe("BUTTON");
    expect(impulse.attributes("type")).toBe("button");
    await impulse.trigger("focus");
    expect(
      wrapper.get('[data-testid="launch-pose-vector-detail"]').text(),
    ).toContain("Separation impulse");
    await impulse.trigger("click");
    expect(impulse.attributes("aria-pressed")).toBe("true");
    expect(launchMode).toEqual(snapshot);
    expect(wrapper.emitted("update:launchMode")).toBeUndefined();
  });

  it("keeps local view selection interactive and exposes a polite live summary", async () => {
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: {
        launchMode: { ...freshLaunchModeSpec(), mode: "ship" },
        readOnly: true,
      },
    });
    const profile = wrapper.get('[data-testid="launch-pose-view-profile"]');
    await profile.trigger("click");

    expect(profile.attributes("aria-pressed")).toBe("true");
    expect(
      wrapper
        .get('[data-testid="launch-pose-live-summary"]')
        .attributes("aria-live"),
    ).toBe("polite");
    expect(
      wrapper
        .get('[data-testid="launch-pose-schematic"]')
        .attributes("aria-label"),
    ).toMatch(/NED/i);
  });

  it("states the C++ authority and non-ground flight-board arming boundary nearby", () => {
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: { launchMode: { ...freshLaunchModeSpec(), mode: "air" } },
    });

    expect(wrapper.text()).toMatch(/not telemetry/i);
    expect(wrapper.text()).toMatch(/C\+\+ run remains authoritative/i);
    expect(
      wrapper.get('[data-testid="launch-pose-board-disclosure"]').text(),
    ).toMatch(/Non-ground flight-board missions currently refuse to arm/i);
  });

  it("does not render an active air/ship director for the ground default", () => {
    const wrapper = mount(LaunchPlatformPoseVisualizer, {
      props: { launchMode: freshLaunchModeSpec() },
    });
    expect(
      wrapper.find('[data-testid="launch-platform-pose-visualizer"]').exists(),
    ).toBe(false);
  });
});
