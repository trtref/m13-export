// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import type { TelemetryFrame } from "@/api/gcs";
import HudOverlay from "../HudOverlay.vue";

function frame(overrides: Partial<TelemetryFrame> = {}): TelemetryFrame {
  return {
    t: 1,
    alt: 500,
    speed: 999,
    vz: 10,
    g: 1,
    q: 20_000,
    thrust: 2_500,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 24.7,
    lon: 46.6,
    phase: "boost",
    ...overrides,
  };
}

describe("HudOverlay physical-truth telemetry", () => {
  it("renders authoritative Mach and converts non-default wire radians once", () => {
    const wrapper = mount(HudOverlay, {
      props: {
        frame: frame({
          speed: 3_430,
          speed_of_sound: 343,
          mach: 1.23,
          omega_body: [Math.PI / 6, -Math.PI / 4, Math.PI / 3],
          fin_deflections: [Math.PI / 36, -Math.PI / 18, Math.PI / 12, 0],
        }),
      },
    });

    const mach = wrapper.get('[aria-label="Mach number"]');
    expect(mach.text()).toContain("1.23");
    expect(mach.text()).not.toContain("10.00");
    expect(
      wrapper
        .get('[role="img"][aria-label^="Body rates:"]')
        .attributes("aria-label"),
    ).toContain("p=30, q=-45, r=60 deg/s");
    const fins = wrapper.get('[aria-label="Fin deflections"]').text();
    expect(fins).toContain("5.0°");
    expect(fins).toContain("-10.0°");
    expect(fins).toContain("15.0°");
    expect(
      wrapper.findAll('[data-testid="unavailable-hud-metric"]'),
    ).toHaveLength(0);
  });

  it("preserves valid physical zeros as available instrument readings", () => {
    const wrapper = mount(HudOverlay, {
      props: {
        frame: frame({
          mach: 0,
          omega_body: [0, 0, 0],
          fin_deflections: [0, 0, 0, 0],
        }),
      },
    });

    expect(wrapper.get('[aria-label="Mach number"]').text()).toContain("0.00");
    expect(
      wrapper
        .get('[role="img"][aria-label^="Body rates:"]')
        .attributes("aria-label"),
    ).toContain("p=0, q=0, r=0 deg/s");
    expect(wrapper.get('[aria-label="Fin deflections"]').text()).toContain(
      "0.0°",
    );
    expect(
      wrapper.findAll('[data-testid="unavailable-hud-metric"]'),
    ).toHaveLength(0);
  });

  it("discloses absent evidence instead of mounting plausible zero instruments", () => {
    const wrapper = mount(HudOverlay, { props: { frame: frame() } });
    const unavailable = wrapper.findAll(
      '[data-testid="unavailable-hud-metric"]',
    );

    expect(unavailable).toHaveLength(3);
    expect(unavailable.map((item) => item.attributes("data-metric"))).toEqual([
      "Mach",
      "Fin deflections",
      "Body rates",
    ]);
    expect(wrapper.find('[aria-label="Mach number"]').exists()).toBe(false);
    expect(
      wrapper.find('[role="img"][aria-label^="Body rates:"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[aria-label="Fin deflections"]').exists()).toBe(false);
    for (const item of unavailable) {
      expect(item.text()).toContain("Unavailable");
      expect(item.text()).toContain("Source:");
      expect(item.attributes("data-metric-state")).toBe("unavailable");
      expect(item.attributes("aria-label")).toContain("Unavailable");
    }

    const explicitNulls = mount(HudOverlay, {
      props: {
        frame: frame({
          mach: null,
          omega_body: null,
          fin_deflections: null,
        }),
      },
    });
    expect(
      explicitNulls.findAll('[data-testid="unavailable-hud-metric"]'),
    ).toHaveLength(3);
  });

  it("renders malformed, unsupported, and non-finite telemetry as unavailable", () => {
    const malformed = frame({
      mach: Number.POSITIVE_INFINITY,
      omega_body: [0.1, 0.2] as unknown as [number, number, number],
      fin_deflections: [0, Number.NaN, 0, 0],
    });
    const wrapper = mount(HudOverlay, { props: { frame: malformed } });

    expect(
      wrapper.findAll('[data-testid="unavailable-hud-metric"]'),
    ).toHaveLength(3);
    expect(wrapper.find('[aria-label="Mach number"]').exists()).toBe(false);
    expect(
      wrapper.find('[role="img"][aria-label^="Body rates:"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[aria-label="Fin deflections"]').exists()).toBe(false);
  });
});
