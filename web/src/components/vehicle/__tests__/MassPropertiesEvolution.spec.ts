// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";

import MassPropertiesEvolution from "@/components/vehicle/MassPropertiesEvolution.vue";
import { useI18n } from "@/i18n/useI18n";
import type { MassPropertiesSpec } from "@/types/vehicle";

function anchors(
  wetMass = 20,
  dryMass = 10,
  wetCg = 4,
  dryCg = 2,
): MassPropertiesSpec {
  return {
    wet: {
      mass_kg: wetMass,
      cg_x_m: wetCg,
      inertia_kgm2: [0.8, 4, 5],
    },
    dry: {
      mass_kg: dryMass,
      cg_x_m: dryCg,
      inertia_kgm2: [0.4, 2, 3],
    },
  };
}

function mountEvolution(overrides: Record<string, unknown> = {}) {
  return mount(MassPropertiesEvolution, {
    props: {
      massProperties: anchors(),
      stageIdentity: "0:1:Booster",
      stageName: "Booster",
      stageNumber: 1,
      bodyLengthM: 8,
      burnDurationS: 10,
      unpowered: false,
      ...overrides,
    },
  });
}

describe("MassPropertiesEvolution", () => {
  beforeEach(() => {
    useI18n().setLocale("en");
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({
        matches: false,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
  });

  afterEach(() => vi.unstubAllGlobals());

  it("scrubs the cutaway, exact readout, and both chart cursors together", async () => {
    const authored = anchors();
    const snapshot = structuredClone(authored);
    const wrapper = mountEvolution({ massProperties: authored });

    await wrapper.get('[data-testid="mass-evolution-scrubber"]').setValue("5");

    expect(wrapper.attributes("data-progress")).toBe("0.5000");
    expect(
      wrapper.get('[data-testid="mass-evolution-readout"]').text(),
    ).toContain("15.00");
    expect(
      wrapper.get('[data-testid="mass-evolution-readout"]').text(),
    ).toContain("3.000");
    expect(
      wrapper
        .get('[data-testid="mass-evolution-propellant"]')
        .attributes("width"),
    ).toBe("159");
    expect(
      wrapper
        .get('[data-testid="mass-evolution-current-cg"]')
        .attributes("transform"),
    ).toContain("462.50");
    expect(
      wrapper.get('[data-testid="mass-evolution-controls"]').text(),
    ).toContain("5.00 / 10.00 s");
    expect(
      wrapper.get('[data-testid="mass-evolution-mass-cg-chart"]').html(),
    ).toContain('x1="390"');
    expect(
      wrapper.get('[data-testid="mass-evolution-inertia-chart"]').html(),
    ).toContain('x1="390"');
    expect(authored).toEqual(snapshot);
    expect(wrapper.emitted("update:massProperties")).toBeUndefined();
  });

  it("resets to Wet when the active-stage identity changes", async () => {
    const wrapper = mountEvolution();
    await wrapper.get('[data-testid="mass-evolution-scrubber"]').setValue("8");
    expect(wrapper.attributes("data-progress")).toBe("0.8000");

    await wrapper.setProps({
      stageIdentity: "1:2:Sustainer",
      stageName: "Sustainer",
      stageNumber: 2,
      massProperties: anchors(7, 4, 1.8, 1.5),
    });

    expect(wrapper.attributes("data-progress")).toBe("0.0000");
    expect(
      wrapper.get('[data-testid="mass-evolution-stage"]').text(),
    ).toContain("Sustainer");
    expect(
      wrapper.get('[data-testid="mass-evolution-readout"]').text(),
    ).toContain("7.00");
  });

  it("uses normalized progress when no trustworthy duration exists", async () => {
    const wrapper = mountEvolution({ burnDurationS: null });
    const slider = wrapper.get('[data-testid="mass-evolution-scrubber"]');

    expect(slider.attributes("max")).toBe("100");
    expect(wrapper.attributes("data-state")).toBe("normalized");
    expect(
      wrapper.get('[data-testid="mass-evolution-disclosure"]').text(),
    ).toContain("0–100%");

    await slider.setValue("25");
    expect(
      wrapper.get('[data-testid="mass-evolution-controls"]').text(),
    ).toContain("25%");
    expect(
      wrapper.get('[data-testid="mass-evolution-readout"]').text(),
    ).toContain("17.50");
  });

  it("does not animate a fake burn for an unpowered stage", () => {
    const wrapper = mountEvolution({
      unpowered: true,
      burnDurationS: null,
      massProperties: anchors(10, 10, 2, 2),
    });

    expect(wrapper.attributes("data-state")).toBe("unpowered");
    expect(
      wrapper.get('[data-testid="mass-evolution-play"]').attributes(),
    ).toHaveProperty("disabled");
    expect(
      wrapper.get('[data-testid="mass-evolution-scrubber"]').attributes(),
    ).toHaveProperty("disabled");
    expect(
      wrapper.get('[data-testid="mass-evolution-disclosure"]').text(),
    ).toContain("no depletion");
  });

  it("honours reduced motion while retaining manual scrub access", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({
        matches: true,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    const wrapper = mountEvolution();
    await wrapper.vm.$nextTick();

    expect(
      wrapper.get('[data-testid="mass-evolution-play"]').attributes(),
    ).toHaveProperty("disabled");
    expect(
      wrapper
        .get('[data-testid="mass-evolution-scrubber"]')
        .attributes("disabled"),
    ).toBeUndefined();
    await wrapper.get('[data-testid="mass-evolution-scrubber"]').setValue("2");
    expect(wrapper.attributes("data-progress")).toBe("0.2000");
  });

  it("plays, pauses, restarts from Dry, and cancels the frame on unmount", async () => {
    const callbacks: FrameRequestCallback[] = [];
    const raf = vi.fn((next: FrameRequestCallback) => {
      callbacks.push(next);
      return 42;
    });
    const cancel = vi.fn();
    vi.stubGlobal("requestAnimationFrame", raf);
    vi.stubGlobal("cancelAnimationFrame", cancel);
    const wrapper = mountEvolution();
    const play = wrapper.get('[data-testid="mass-evolution-play"]');

    await play.trigger("click");
    expect(play.attributes("aria-label")).toBe(
      "Pause Wet to Dry design projection",
    );
    expect(raf).toHaveBeenCalledOnce();
    callbacks[0]?.(1000);
    callbacks[1]?.(2000);
    await wrapper.vm.$nextTick();
    expect(Number(wrapper.attributes("data-progress"))).toBeGreaterThan(0);

    await play.trigger("click");
    expect(cancel).toHaveBeenCalledWith(42);
    await wrapper.get('[data-testid="mass-evolution-scrubber"]').setValue("10");
    await play.trigger("click");
    expect(wrapper.attributes("data-progress")).toBe("0.0000");
    wrapper.unmount();
    expect(cancel).toHaveBeenCalled();
  });

  it("fails visually safe for non-finite authored values", () => {
    const malformed = anchors();
    malformed.wet.cg_x_m = Number.NaN;
    malformed.dry.inertia_kgm2[2] = Number.POSITIVE_INFINITY;
    const wrapper = mountEvolution({ massProperties: malformed });

    expect(wrapper.attributes("data-state")).toBe("invalid");
    expect(wrapper.html()).not.toContain("NaN");
    expect(wrapper.html()).not.toContain("Infinity");
    expect(
      wrapper.get('[data-testid="mass-evolution-play"]').attributes(),
    ).toHaveProperty("disabled");
  });

  it("keeps physical plots LTR in Arabic", () => {
    useI18n().setLocale("ar");
    const wrapper = mountEvolution();

    expect(
      wrapper.get('[data-testid="mass-evolution-cutaway"]').attributes("dir"),
    ).toBe("ltr");
    expect(
      wrapper
        .get('[data-testid="mass-evolution-mass-cg-chart"]')
        .attributes("dir"),
    ).toBe("ltr");
    expect(
      wrapper
        .get('[data-testid="mass-evolution-inertia-chart"]')
        .attributes("dir"),
    ).toBe("ltr");
    expect(
      wrapper.get('[data-testid="mass-evolution-stage"]').text(),
    ).toContain("المرحلة");
  });
});
