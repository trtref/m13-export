// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import GncMomentInspector from "@/components/gnc/GncMomentInspector.vue";
import type {
  MomentInspectorSnapshot,
  MomentMetricKey,
} from "@/composables/useGncLinkedChartCursor";
import type {
  GncMomentExplanation,
  GncMomentLimitContext,
} from "@/lib/gncMomentExplanation";
import { useI18n } from "@/i18n/useI18n";

const inspectorSource = readFileSync(
  resolve(process.cwd(), "src/components/gnc/GncMomentInspector.vue"),
  "utf8",
);

const metricKeys: MomentMetricKey[] = [
  "horizontalRange",
  "altitude",
  "speed",
  "gLoad",
  "heading",
  "pitch",
  "mach",
  "dynamicPressure",
  "finDeflection",
];

function snapshot(): MomentInspectorSnapshot {
  return {
    selectedTimeS: 4.44,
    currentSampleTimeS: 4.52,
    referenceSampleTimeS: 4.48,
    phase: "terminal",
    guidanceLaw: "terminal-apn",
    rows: metricKeys.map((key, index) => ({
      key,
      current: 10 + index,
      reference: 10 + index + 0.0001,
      delta: index === 0 ? -0.0001 : -1,
      unit: key === "speed" ? "m/s" : "m",
      decimals: 2,
    })),
  };
}

function explanation(
  limits: Partial<Record<MomentMetricKey, GncMomentLimitContext>> = {},
): GncMomentExplanation {
  const contexts = [
    {
      key: "altitude" as const,
      chartId: "range-altitude" as const,
      unit: "m",
      decimals: 1,
      before: { timeS: 3.5, value: 100 },
      pinned: { timeS: 4.52, value: 125 },
      after: { timeS: 5.75, value: 150 },
      signedRatePerS: 22.222,
      limit: limits.altitude ?? ({ kind: "none" } as const),
      disclosure: "published-sample" as const,
    },
    {
      key: "gLoad" as const,
      chartId: "accel" as const,
      unit: "g",
      decimals: 2,
      before: { timeS: 3.5, value: 2 },
      pinned: { timeS: 4.52, value: 3.25 },
      after: { timeS: 5.75, value: 4 },
      signedRatePerS: 0.89,
      limit:
        limits.gLoad ??
        ({
          kind: "configured",
          configuredValue: 8,
          remainingMargin: 4.75,
          violated: false,
          violationReason: null,
          fullRatePeakValue: 7.5,
          fullRatePeakTimeS: 4.7,
        } as const),
      disclosure: "published-sample" as const,
    },
    {
      key: "dynamicPressure" as const,
      chartId: "environment" as const,
      unit: "kPa",
      decimals: 2,
      before: { timeS: 3.5, value: 20 },
      pinned: { timeS: 4.52, value: 32.4 },
      after: { timeS: 5.75, value: 30 },
      signedRatePerS: 4.44,
      limit: limits.dynamicPressure ?? ({ kind: "disabled" } as const),
      disclosure: "published-sample" as const,
    },
    {
      key: "finDeflection" as const,
      chartId: "fins" as const,
      unit: "deg",
      decimals: 2,
      before: { timeS: 3.5, value: 2 },
      pinned: { timeS: 4.52, value: 4.98 },
      after: null,
      signedRatePerS: null,
      limit: limits.finDeflection ?? ({ kind: "missing" } as const),
      disclosure: "published-max-fin-magnitude" as const,
    },
  ];
  return {
    selectedSampleIndex: 4,
    selectedSampleTimeS: 4.52,
    phase: {
      kind: "first-published",
      currentPhase: "coast",
      adjacentPhase: "boost",
    },
    metrics: contexts,
  };
}

describe("GncMomentInspector — responsive engineering readout", () => {
  it("keeps the desktop table and provides nine no-scroll stacked mobile metrics", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration — g-load over time",
        layout: "focus",
      },
    });

    const table = wrapper.find('[data-testid="gnc-moment-table"]');
    expect(table.classes()).toEqual(
      expect.arrayContaining(["hidden", "sm:block"]),
    );
    expect(table.find("table").classes()).toContain("min-w-[560px]");

    const stacked = wrapper.find('[data-testid="gnc-moment-stacked"]');
    expect(stacked.classes()).toContain("sm:hidden");
    expect(stacked.classes()).not.toContain("overflow-x-auto");
    const metrics = stacked.findAll("[data-mobile-moment-metric]");
    expect(metrics).toHaveLength(9);
    for (const metric of metrics) {
      expect(metric.findAll("dt")).toHaveLength(4);
      expect(metric.findAll("dd")).toHaveLength(4);
    }
  });

  it("anchors selected event identity, source, domain, and evidence chart to the pinned moment", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Program timeline",
        eventContext: {
          id: "current-guidance-mode-7.375",
          kind: "guidance-mode-transition",
          category: "transition",
          domain: "guidance_mode",
          timeS: 7.375,
          chartId: "program-timeline",
          chartPage: "terminal",
          provenance: "guidance-program-effective",
          value: null,
          unit: null,
          decimals: 0,
          fromMode: "midcourse-pn",
          toMode: "terminal-apn",
          run: "current",
          runIdentity: "request-hash-current",
          timeBasis: "simulation_elapsed",
          sourceDisclosure: "Backend effective guidance-program activation.",
        },
      },
    });
    const context = wrapper.find('[data-testid="gnc-moment-event-context"]');
    expect(context.attributes("data-event-id")).toBe(
      "current-guidance-mode-7.375",
    );
    expect(context.attributes("data-event-chart")).toBe("program-timeline");
    expect(context.text()).toContain("Guidance mode");
    expect(context.text()).toContain("request-hash-current");
    expect(context.text()).toContain(
      "Backend effective guidance-program activation.",
    );
  });

  it("shows the complete source identity on a dedicated wrapping line", () => {
    const sourceTitle = "Acceleration — g-load over time";
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle,
      },
    });

    const source = wrapper.find('[data-testid="gnc-moment-source"]');
    expect(source.text()).toContain(sourceTitle);
    expect(source.classes()).toEqual(
      expect.arrayContaining(["order-last", "w-full", "break-words"]),
    );
    expect(source.classes()).not.toContain("truncate");
  });

  it("normalizes a delta that rounds to negative zero", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
      },
    });

    const rangeRow = wrapper.find(
      '[data-mobile-moment-metric="horizontalRange"]',
    );
    expect(rangeRow.find("[data-mobile-moment-delta]").text()).toBe("0.00");
    expect(wrapper.text()).not.toContain("-0.00");
  });

  it("shows Why this moment only for a pinned explanation and keeps the existing table", async () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: false,
        sourceTitle: "Acceleration",
        explanation: explanation(),
      },
    });
    expect(
      wrapper.find('[data-testid="gnc-moment-explanation"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="gnc-moment-table"]').exists()).toBe(
      true,
    );

    await wrapper.setProps({ pinned: true });
    expect(
      wrapper.find('[data-testid="gnc-moment-explanation"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="gnc-moment-release"]').exists()).toBe(
      true,
    );
    expect(
      wrapper
        .find('[data-testid="gnc-moment-explanation"]')
        .attributes("data-explanation-layout"),
    ).toBe("responsive");
  });

  it("uses an explicit container-safe compact layout without viewport grid promotion", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
        explanation: explanation(),
        explanationLayout: "compact",
        compactHeader: true,
      },
    });
    const region = wrapper.find('[data-testid="gnc-moment-explanation"]');
    expect(region.attributes("data-explanation-layout")).toBe("compact");
    const rows = region.findAll(".gnc-moment-context-row");
    expect(rows).toHaveLength(4);
    for (const row of rows) {
      expect(row.classes().some((name) => name.includes("sm:grid-cols"))).toBe(
        false,
      );
      expect(row.find(".gnc-moment-context-sequence").classes()).toContain(
        "grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_minmax(0,1fr)]",
      );
      expect(row.find(".gnc-moment-context-rate").exists()).toBe(true);
      expect(row.find(".gnc-moment-context-action").exists()).toBe(true);
      expect(row.find(".gnc-moment-context-limit").exists()).toBe(true);
    }
    const header = wrapper.find("header");
    expect(header.find("h4").classes()).toContain("sr-only");
    expect(header.find('[data-testid="gnc-moment-state"]').exists()).toBe(
      false,
    );
    expect(header.find('[data-testid="gnc-moment-release"]').exists()).toBe(
      true,
    );
    expect(header.find('[data-testid="gnc-moment-source"]').exists()).toBe(
      true,
    );
  });

  it("promotes the responsive layout with inspector container width, not viewport width", () => {
    expect(inspectorSource).toContain("@container (min-width: 620px)");
    expect(inspectorSource).toContain(
      '.gnc-moment-context-container[data-explanation-layout="responsive"]',
    );
    expect(inspectorSource).not.toContain("sm:grid-cols-[minmax(7rem");
  });

  it("renders exact before/pinned/after values, actual timestamps, signed rate, and limit provenance", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
        explanation: explanation(),
      },
    });
    expect(
      wrapper.find('[data-testid="gnc-moment-phase-context"]').text(),
    ).toContain("first published Coast sample after Boost");
    const g = wrapper.find('[data-explanation-metric="gLoad"]');
    expect(g.text()).toContain("2.00");
    expect(g.text()).toContain("3.25");
    expect(g.text()).toContain("4.00");
    expect(g.text()).toContain("3.500 s");
    expect(g.text()).toContain("4.520 s");
    expect(g.text()).toContain("5.750 s");
    expect(g.text()).toContain("+0.89");
    expect(g.text()).toContain("Configured limit 8.00 g");
    expect(g.text()).toContain("signed remaining margin +4.75 g");
    expect(g.text()).toContain("Backend-authored limit for this run");
    expect(g.text()).toContain(
      "Separate backend full-rate peak: 7.50 g at 4.700 s",
    );
  });

  it("renders disabled, missing, no-numeric-limit, and unavailable-rate states honestly", () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
        explanation: explanation(),
      },
    });
    expect(
      wrapper.find('[data-explanation-metric="dynamicPressure"]').text(),
    ).toContain("Limit disabled for this run");
    expect(
      wrapper.find('[data-explanation-metric="finDeflection"]').text(),
    ).toContain("No authored limit in this run result");
    expect(
      wrapper.find('[data-explanation-metric="altitude"]').text(),
    ).toContain("No authored numeric limit");
    expect(
      wrapper.find('[data-explanation-metric="finDeflection"]').text(),
    ).toContain("Not available");
  });

  it("shows violation status only when the backend sidecar publishes it", () => {
    const normal = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
        explanation: explanation(),
      },
    });
    expect(
      normal.find('[data-testid="gnc-moment-backend-violation"]').exists(),
    ).toBe(false);

    const violatedExplanation = explanation({
      dynamicPressure: {
        kind: "configured",
        configuredValue: 40,
        remainingMargin: -2.4,
        violated: true,
        violationReason: "max_q",
        fullRatePeakValue: 42.4,
        fullRatePeakTimeS: null,
      },
    });
    const violated = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Flight envelope",
        explanation: violatedExplanation,
      },
    });
    const status = violated.find(
      '[data-testid="gnc-moment-backend-violation"]',
    );
    expect(status.text()).toContain(
      "Backend recorded violation: maximum dynamic pressure",
    );
  });

  it("emits one semantic evidence event from a native button and exposes collapse state", async () => {
    const wrapper = mount(GncMomentInspector, {
      props: {
        snapshot: snapshot(),
        pinned: true,
        sourceTitle: "Acceleration",
        explanation: explanation(),
      },
    });
    const evidence = wrapper.find('[data-evidence-chart="environment"]');
    expect(evidence.element.tagName).toBe("BUTTON");
    expect(evidence.attributes("aria-label")).toContain("Dynamic pressure");
    await evidence.trigger("click");
    expect(wrapper.emitted("showEvidence")).toStrictEqual([["environment"]]);

    const toggle = wrapper.find(
      '[data-testid="gnc-moment-explanation-toggle"]',
    );
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(toggle.attributes("aria-controls")).toBe(
      "gnc-moment-explanation-metrics",
    );
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("false");
  });

  it("renders the explanation and published phase context in Arabic", () => {
    const { setLocale } = useI18n();
    setLocale("ar");
    try {
      const wrapper = mount(GncMomentInspector, {
        props: {
          snapshot: snapshot(),
          pinned: true,
          sourceTitle: "التسارع",
          explanation: explanation(),
        },
      });
      expect(wrapper.find("#gnc-moment-explanation-title").text()).toBe(
        "لماذا تهم هذه اللحظة",
      );
      expect(
        wrapper.find('[data-testid="gnc-moment-phase-context"]').text(),
      ).toContain("أول عينة منشورة من طور التحليق الحر بعد الدفع");
      expect(
        wrapper
          .find('[data-evidence-chart="environment"]')
          .attributes("aria-label"),
      ).toContain("الضغط الديناميكي");
    } finally {
      setLocale("en");
    }
  });
});
