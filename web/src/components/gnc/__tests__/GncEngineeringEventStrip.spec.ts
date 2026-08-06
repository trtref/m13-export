// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncEngineeringEventStrip from "@/components/gnc/GncEngineeringEventStrip.vue";
import { MESSAGES } from "@/i18n/messages";
import { useI18n } from "@/i18n/useI18n";
import type { GncEngineeringEvent } from "@/lib/gncEngineeringEvents";

const events: GncEngineeringEvent[] = [
  {
    id: "peak-g",
    kind: "peak-g",
    category: "landmark",
    domain: "landmark",
    timeS: 1.25,
    chartId: "accel",
    chartPage: "overview",
    provenance: "backend-peak-nearest-published",
    value: 8.4,
    unit: "g",
    decimals: 2,
    currentSampleTimeS: 1.25,
    run: "current",
    runIdentity: "run-current-1234567890",
    timeBasis: "simulation_elapsed",
    sourceDisclosure:
      "Backend full-rate peak anchored to the nearest published sample.",
  },
  {
    id: "max-altitude-difference",
    kind: "max-altitude-difference",
    category: "difference",
    domain: "comparison",
    timeS: 2.8,
    chartId: "range-altitude",
    chartPage: "overview",
    provenance: "nearest-time-no-interpolation",
    value: -50,
    unit: "m",
    decimals: 1,
    currentSampleTimeS: 2.8,
    referenceSampleTimeS: 3.1,
    run: "current",
    runIdentity: "run-current-1234567890",
    timeBasis: "simulation_elapsed",
    sourceDisclosure:
      "Current/reference nearest-time comparison without interpolation.",
  },
  {
    id: "phase-transition-2-boost-coast",
    kind: "phase-transition",
    category: "transition",
    domain: "flight_phase",
    timeS: 3,
    chartId: "accel",
    chartPage: "overview",
    provenance: "published-phase",
    value: null,
    unit: null,
    decimals: 0,
    fromPhase: "boost",
    toPhase: "coast",
    run: "current",
    runIdentity: "run-current-1234567890",
    timeBasis: "simulation_elapsed",
    sourceDisclosure: "Published flight-phase category on this sample.",
  },
];

function leafPaths(value: unknown, prefix = ""): string[] {
  if (typeof value !== "object" || value === null) return [prefix];
  return Object.entries(value).flatMap(([key, child]) =>
    leafPaths(child, prefix ? `${prefix}.${key}` : key),
  );
}

describe("GncEngineeringEventStrip", () => {
  it("shows count/categories and filters the compact ribbon", async () => {
    const wrapper = mount(GncEngineeringEventStrip, {
      props: { events, activeEventId: "peak-g" },
    });
    expect(
      wrapper.find('[data-testid="gnc-engineering-event-count"]').text(),
    ).toBe("3");
    expect(wrapper.findAll("[data-event-id]")).toHaveLength(3);
    expect(
      wrapper.find('[data-event-id="peak-g"]').attributes("aria-pressed"),
    ).toBe("true");
    expect(
      wrapper.find('[data-event-id="peak-g"]').attributes("aria-current"),
    ).toBe("true");
    expect(
      wrapper
        .find('[data-event-id="max-altitude-difference"]')
        .attributes("aria-pressed"),
    ).toBe("false");

    const differenceFilter = wrapper.find(
      '[data-testid="gnc-engineering-filter-difference"]',
    );
    await differenceFilter.trigger("click");
    expect(differenceFilter.attributes("aria-pressed")).toBe("true");
    expect(wrapper.findAll("[data-event-id]")).toHaveLength(1);
    expect(
      wrapper.find("[data-event-id]").attributes("data-event-category"),
    ).toBe("difference");
  });

  it("collapses accessibly and shows the honest empty state only when expanded", async () => {
    const wrapper = mount(GncEngineeringEventStrip, { props: { events: [] } });
    const toggle = wrapper.find(
      '[data-testid="gnc-engineering-events-toggle"]',
    );
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(
      wrapper.find('[data-testid="gnc-engineering-events-empty"]').exists(),
    ).toBe(true);

    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(
      wrapper.find('[data-testid="gnc-engineering-events-region"]').exists(),
    ).toBe(false);
  });

  it("keeps essential provenance and independent sample times visible", () => {
    const wrapper = mount(GncEngineeringEventStrip, { props: { events } });
    const difference = wrapper.find(
      '[data-event-id="max-altitude-difference"]',
    );
    expect(difference.text()).toContain(
      "Nearest-time sample comparison; no interpolation.",
    );
    expect(difference.text()).toContain("2.800");
    expect(difference.text()).toContain("3.100");
    const peak = wrapper.find('[data-event-id="peak-g"]');
    expect(peak.text()).toContain("backend full-rate peak");
    expect(peak.attributes("aria-label")).toContain("Peak G");
    expect(peak.attributes("data-run-identity")).toBe(
      "run-current-1234567890",
    );
    expect(peak.attributes("data-time-basis")).toBe("simulation_elapsed");
    expect(peak.text()).toContain("run-current-1234567890");
    expect(peak.element.tagName).toBe("BUTTON");
  });

  it("keeps flight phase, guidance mode, control mode, and limit domains distinct", () => {
    const domainEvents: GncEngineeringEvent[] = [
      events[2]!,
      {
        ...events[2]!,
        id: "guidance",
        kind: "guidance-mode-transition",
        domain: "guidance_mode",
        fromMode: "midcourse-pn",
        toMode: "terminal-apn",
      },
      {
        ...events[2]!,
        id: "control",
        kind: "control-mode-transition",
        domain: "control_mode",
        fromMode: "controller 1",
        toMode: "controller 2",
      },
      {
        ...events[0]!,
        id: "limit",
        kind: "limit-crossing",
        category: "transition",
        domain: "limit",
        limitName: "g-load",
      },
    ];
    const wrapper = mount(GncEngineeringEventStrip, {
      props: { events: domainEvents },
    });
    expect(
      wrapper
        .findAll("[data-event-domain]")
        .map((item) => item.attributes("data-event-domain")),
    ).toEqual(["flight_phase", "guidance_mode", "control_mode", "limit"]);
    expect(wrapper.find('[data-event-id="guidance"]').text()).toContain(
      "midcourse-pn → terminal-apn",
    );
  });

  it("uses a native button, does not select on hover, and emits once per click", async () => {
    const hoverWrapper = mount(GncEngineeringEventStrip, { props: { events } });
    const hoverEvent = hoverWrapper.find('[data-event-id="peak-g"]');
    expect(hoverEvent.element.tagName).toBe("BUTTON");
    await hoverEvent.trigger("mouseenter");
    expect(hoverWrapper.emitted("select")).toBeUndefined();
    await hoverEvent.trigger("click");
    expect(hoverWrapper.emitted("select")).toHaveLength(1);
  });

  it("discloses deterministically omitted transitions", () => {
    const wrapper = mount(GncEngineeringEventStrip, {
      props: { events, omittedTransitionCount: 4 },
    });
    expect(
      wrapper.find('[data-testid="gnc-engineering-events-omitted"]').text(),
    ).toContain("4");
  });

  it("keeps the engineering-event EN/AR catalogue subtree in exact parity", () => {
    const english = MESSAGES.en.gncLiveLab as Record<string, unknown>;
    const arabic = MESSAGES.ar.gncLiveLab as Record<string, unknown>;
    expect(leafPaths(arabic.engineeringEvents).sort()).toEqual(
      leafPaths(english.engineeringEvents).sort(),
    );
  });

  it("marks preset-emphasized event domains without reordering the timeline", () => {
    const wrapper = mount(GncEngineeringEventStrip, {
      props: { events, emphasizedDomains: ["comparison", "flight_phase"] },
    });
    // Time order is preserved (peak-g @1.25, comparison @2.8, phase @3).
    const rendered = wrapper
      .findAll("[data-event-id]")
      .map((node) => node.attributes("data-event-id"));
    expect(rendered).toEqual([
      "peak-g",
      "max-altitude-difference",
      "phase-transition-2-boost-coast",
    ]);
    // Only the emphasized-domain events carry the priority marker.
    expect(
      wrapper.find('[data-event-id="peak-g"]').attributes("data-emphasized"),
    ).toBeUndefined();
    expect(
      wrapper
        .find('[data-event-id="max-altitude-difference"]')
        .attributes("data-emphasized"),
    ).toBe("true");
    expect(
      wrapper
        .find('[data-event-id="phase-transition-2-boost-coast"]')
        .attributes("data-emphasized"),
    ).toBe("true");
    expect(
      wrapper.findAll('[data-testid="gnc-engineering-event-emphasis"]'),
    ).toHaveLength(2);
  });

  it("emphasizes nothing when the active preset lists no domains", () => {
    const wrapper = mount(GncEngineeringEventStrip, {
      props: { events },
    });
    expect(
      wrapper.findAll('[data-testid="gnc-engineering-event-emphasis"]'),
    ).toHaveLength(0);
  });

  it("localizes canonical phase IDs in Arabic text and accessible names", () => {
    const { setLocale } = useI18n();
    setLocale("ar");
    try {
      const wrapper = mount(GncEngineeringEventStrip, { props: { events } });
      const transition = wrapper.find(
        '[data-event-id="phase-transition-2-boost-coast"]',
      );
      expect(transition.text()).toContain("الدفع → التحليق الحر");
      expect(transition.text()).not.toContain("boost");
      expect(transition.attributes("aria-label")).toContain(
        "الدفع → التحليق الحر",
      );
      expect(transition.attributes("aria-label")).not.toContain("coast");
    } finally {
      setLocale("en");
    }
  });
});
