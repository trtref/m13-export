// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import GncSubsystemHealthChain from "@/components/gnc/GncSubsystemHealthChain.vue";
import { MESSAGES } from "@/i18n/messages";
import { useI18n } from "@/i18n/useI18n";
import type { SubsystemHealthReportLite } from "@/lib/mock-telemetry";

function report(
  overrides: Partial<SubsystemHealthReportLite> = {},
): SubsystemHealthReportLite {
  return {
    source: "derived_from_gnc_trace",
    nodes: [
      {
        subsystem: "sensors",
        status: "failed",
        reason_code: "sensor_not_accepting",
        reason_text: "gps 0/10 accepted",
        source: "gnc_trace.nav.gps",
        sample_time_s: 1,
        causal_role: "confirmed_cause",
        linked_chart_id: "nav-health",
      },
      {
        subsystem: "navigation",
        status: "degraded",
        reason_code: "estimator_degraded",
        reason_text: "estimator health peak=degraded; innovation rejections=9",
        source: "gnc_trace.nav.health",
        sample_time_s: 2,
        causal_role: "candidate_cause",
        linked_chart_id: "nav-health",
        navigation_usable: true,
        navigation_state_valid: true,
        navigation_failure_reason: 0,
        navigation_failure_reason_name: "none",
        first_invalid_time_s: null,
        last_valid_time_s: 2,
        measurement_time_reference_s: 2,
        measurement_freshness: [],
      },
      {
        subsystem: "guidance",
        status: "warning",
        reason_code: "los_rejections",
        reason_text: "LOS-filter rejections=3",
        source: "gnc_trace.guidance.los_filter_rejections",
        sample_time_s: 3,
        causal_role: "symptom",
        linked_chart_id: "los-rejections",
      },
      {
        subsystem: "control",
        status: "degraded",
        reason_code: "control_saturation_sustained",
        reason_text: "saturated 12/40 ticks; still saturated at last tick",
        source: "gnc_trace.control.saturated",
        sample_time_s: 4.5,
        causal_role: "symptom",
        linked_chart_id: "control",
      },
      {
        subsystem: "allocation",
        status: "ok",
        reason_code: "allocation_nominal",
        reason_text: "no saturation across 40 allocation cycles",
        source: "gnc_trace.allocator_saturated",
        sample_time_s: null,
        causal_role: "not_isolated",
        linked_chart_id: "actuator-trace",
      },
      {
        subsystem: "actuation",
        status: "unavailable",
        reason_code: "no_actuation",
        reason_text: "No physical actuator evidence on the trace.",
        source: "gnc_trace.actual.any_saturated",
        sample_time_s: null,
        causal_role: "not_isolated",
        linked_chart_id: "fins",
      },
    ],
    ...overrides,
  };
}

describe("GncSubsystemHealthChain", () => {
  const { setLocale } = useI18n();

  beforeEach(() => setLocale("en"));
  afterEach(() => setLocale("en"));

  it("groups nodes by authoritative causal role without promoting candidates or symptoms", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    expect(
      wrapper
        .get('[data-diagnosis-group="confirmed"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["sensors"]);
    expect(
      wrapper
        .get('[data-diagnosis-group="candidate"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["navigation"]);
    expect(
      wrapper
        .get('[data-diagnosis-group="effects"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["guidance", "control"]);
    expect(
      wrapper
        .get('[data-diagnosis-group="clear"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["allocation"]);
    expect(
      wrapper
        .get('[data-diagnosis-group="unavailable"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["actuation"]);
  });

  it("keeps abnormal not-isolated evidence in its own conservative group", () => {
    const value = report();
    value.nodes[1] = {
      ...value.nodes[1]!,
      causal_role: "not_isolated",
      reason_code: "estimator_never_nominal",
    };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    expect(
      wrapper
        .get('[data-diagnosis-group="unisolated"]')
        .get('[data-subsystem="navigation"]')
        .attributes("data-causal-role"),
    ).toBe("not_isolated");
  });

  it("uses localized layer wording while keeping raw prose and provenance in details", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    const control = wrapper.get('[data-subsystem="control"]');
    expect(control.get('[data-testid="gnc-subsystem-summary"]').text()).toBe(
      "Controller demand limited",
    );
    expect(
      control.get('[data-testid="gnc-subsystem-details"]').text(),
    ).toContain("saturated 12/40 ticks");
    expect(
      control.get('[data-testid="gnc-subsystem-details"]').text(),
    ).toContain("gnc_trace.control.saturated");
  });

  // The header tally used to name only causes / effects / clear, so an abnormal
  // finding the backend refused to isolate was rendered below while appearing
  // in no counter above — the summary understated the run.
  it("counts unisolated findings so every rendered group is in the tally", () => {
    const value = report();
    value.nodes[1] = {
      ...value.nodes[1]!,
      causal_role: "not_isolated",
      reason_code: "estimator_never_nominal",
    };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });

    // The group renders …
    expect(
      wrapper
        .get('[data-diagnosis-group="unisolated"]')
        .findAll("[data-subsystem]")
        .map((node) => node.attributes("data-subsystem")),
    ).toEqual(["navigation"]);
    // … and is now named in the header.
    expect(
      wrapper.get('[data-testid="gnc-subsystem-count-unisolated"]').text(),
    ).toBe("1 unisolated");
    // It is NOT double-counted as a cause: only the confirmed sensors node.
    expect(
      wrapper.get('[data-testid="gnc-subsystem-count-causes"]').text(),
    ).toBe("1 cause");
  });

  it("omits the unisolated counter entirely when the group is empty", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    expect(wrapper.find('[data-diagnosis-group="unisolated"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="gnc-subsystem-count-unisolated"]').exists(),
    ).toBe(false);
  });

  it("uses locale-correct count forms and Latin-only heading typography", async () => {
    const value = report();
    value.nodes = value.nodes.filter((node) => node.subsystem !== "guidance");
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    expect(
      wrapper.get('[data-testid="gnc-subsystem-count-effects"]').text(),
    ).toBe("1 effect");
    expect(
      wrapper.get('[data-testid="gnc-subsystem-group-title"]').classes(),
    ).toEqual(expect.arrayContaining(["uppercase", "tracking-[0.1em]"]));

    setLocale("ar");
    await wrapper.vm.$nextTick();
    expect(
      wrapper.get('[data-testid="gnc-subsystem-count-effects"]').text(),
    ).toBe("أثر واحد");
    for (const title of wrapper.findAll(
      '[data-testid="gnc-subsystem-group-title"]',
    )) {
      expect(title.classes()).toEqual(
        expect.arrayContaining(["normal-case", "tracking-normal"]),
      );
      expect(title.classes()).not.toContain("uppercase");
      expect(title.classes()).not.toContain("tracking-[0.1em]");
    }
  });

  it("gives the finding summary a full two-line row below status metadata", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    const sensor = wrapper.get('[data-subsystem="sensors"] article');
    const summary = sensor.get('[data-testid="gnc-subsystem-summary"]');
    expect(summary.classes()).toEqual(
      expect.arrayContaining(["w-full", "line-clamp-2", "text-xs"]),
    );
    expect(
      (summary.element.previousElementSibling as HTMLElement)?.dataset.testid,
    ).toBe("gnc-subsystem-finding-meta");
  });

  it("shows textual status/role and emits the full node with exact onset", async () => {
    const value = report();
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const nav = wrapper.get('[data-subsystem="navigation"]');
    expect(nav.get('[data-testid="gnc-subsystem-status-label"]').text()).toBe(
      "Degraded",
    );
    expect(nav.get('[data-testid="gnc-subsystem-causal-role"]').text()).toBe(
      "Candidate cause",
    );
    expect(nav.get('[data-testid="gnc-subsystem-onset"]').text()).toContain(
      "2.000",
    );
    await nav
      .get('[data-testid="gnc-subsystem-open-evidence"]')
      .trigger("click");
    expect(wrapper.emitted("showEvidence")?.[0]).toEqual([value.nodes[1]]);
  });

  // J-GNC-UI-05 §5.9 — the onset was previously a static <span>: the rail
  // stated "onset t=4.701 s" while no chart carried a mark at that instant, so
  // the screen's own question could not be answered from the plots.
  it("makes every published onset an actionable control that pins the shared cursor", async () => {
    const value = report();
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const onsets = wrapper.findAll('[data-testid="gnc-subsystem-onset"]');
    // One per abnormal node carrying a time: sensors/navigation/guidance/control
    expect(onsets).toHaveLength(4);
    expect(onsets.every((btn) => btn.element.tagName === "BUTTON")).toBe(true);

    await wrapper
      .get('[data-subsystem="navigation"] [data-testid="gnc-subsystem-onset"]')
      .trigger("click");
    expect(wrapper.emitted("pinTime")?.[0]).toEqual([
      { timeS: 2, node: value.nodes[1] },
    ]);
  });

  it("pins the exact published onset, not the rendered 3-dp text", async () => {
    const value = report();
    value.nodes[1] = { ...value.nodes[1]!, sample_time_s: 4.7009999 };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const onset = wrapper.get(
      '[data-subsystem="navigation"] [data-testid="gnc-subsystem-onset"]',
    );
    expect(onset.text()).toContain("4.701");
    await onset.trigger("click");
    expect(
      (wrapper.emitted("pinTime")?.[0]?.[0] as { timeS: number }).timeS,
    ).toBe(4.7009999);
  });

  it("marks the finding whose onset the charts are currently showing", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report(), cursorTimeS: 2 },
    });
    const nav = wrapper.get(
      '[data-subsystem="navigation"] [data-testid="gnc-subsystem-onset"]',
    );
    const sensors = wrapper.get(
      '[data-subsystem="sensors"] [data-testid="gnc-subsystem-onset"]',
    );
    expect(nav.attributes("aria-pressed")).toBe("true");
    expect(sensors.attributes("aria-pressed")).toBe("false");
  });

  // A neighbouring onset must not light up: the operator asked for ONE instant.
  it("does not mark a near-miss cursor as the selected onset", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report(), cursorTimeS: 2.0001 },
    });
    expect(
      wrapper
        .findAll('[data-testid="gnc-subsystem-onset"]')
        .every((btn) => btn.attributes("aria-pressed") === "false"),
    ).toBe(true);
  });

  it("names the subsystem and the instant in the onset's accessible label", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    const label = wrapper
      .get('[data-subsystem="control"] [data-testid="gnc-subsystem-onset"]')
      .attributes("aria-label");
    expect(label).toContain("Control");
    expect(label).toContain("4.500");
  });

  // A finding with no linked chart still exposes its instant — before this the
  // onset was unreachable for such a node (no evidence button either).
  it("keeps the onset reachable when the finding has no linked chart", async () => {
    const value = report();
    value.nodes[1] = { ...value.nodes[1]!, linked_chart_id: null };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const nav = wrapper.get('[data-subsystem="navigation"]');
    expect(
      nav.find('[data-testid="gnc-subsystem-open-evidence"]').exists(),
    ).toBe(false);
    await nav.get('[data-testid="gnc-subsystem-onset"]').trigger("click");
    expect(wrapper.emitted("pinTime")).toHaveLength(1);
  });

  it("renders no onset control for a timeless finding", () => {
    const value = report();
    value.nodes = [{ ...value.nodes[1]!, sample_time_s: null }];
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    expect(wrapper.find('[data-testid="gnc-subsystem-onset"]').exists()).toBe(
      false,
    );
  });

  it("uses a vertical evidence spine and compact clear/unavailable tiers", () => {
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: report() },
    });
    expect(
      wrapper
        .findAll("ol")
        .every((list) => list.classes().includes("relative")),
    ).toBe(true);
    expect(wrapper.html()).not.toContain("lg:flex-row");
    expect(wrapper.get('[data-diagnosis-group="clear"]').element.tagName).toBe(
      "DIV",
    );
    expect(
      wrapper.get('[data-testid="gnc-subsystem-unavailable-disclosure"]')
        .element.tagName,
    ).toBe("DETAILS");
  });

  it("shows the open-loop notice and keeps unavailable evidence explicit", () => {
    const openLoop: SubsystemHealthReportLite = {
      source: "no_closed_loop_trace",
      nodes: report().nodes.map((node) => ({
        ...node,
        status: "unavailable",
        reason_code: "no_closed_loop_trace",
        causal_role: "not_isolated",
      })),
    };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: openLoop },
    });
    expect(
      wrapper.find('[data-testid="gnc-subsystem-health-openloop"]').exists(),
    ).toBe(true);
    expect(wrapper.findAll('[data-status="unavailable"]')).toHaveLength(6);
  });

  it("renders navigation-inhibited branches as downstream effects, never clear", () => {
    const value = report();
    value.nodes[2] = {
      ...value.nodes[2]!,
      status: "inhibited",
      reason_code: "guidance_inhibited_by_navigation",
      reason_text:
        "navigation became blocking at t=5s; guidance did not execute",
      sample_time_s: 5,
      causal_role: "symptom",
      inhibited_by: "navigation",
      navigation_state_valid: false,
      navigation_failure_reason: 9,
    };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const guidance = wrapper.get('[data-subsystem="guidance"]');

    expect(guidance.attributes("data-status")).toBe("inhibited");
    expect(
      guidance.get('[data-testid="gnc-subsystem-status-label"]').text(),
    ).toBe("Inhibited");
    expect(
      guidance.get('[data-testid="gnc-subsystem-inhibited-by"]').text(),
    ).toBe("Navigation");
    expect(
      wrapper
        .get('[data-diagnosis-group="clear"]')
        .find('[data-subsystem="guidance"]')
        .exists(),
    ).toBe(false);
  });

  it("shows state validity, numeric failure reason, and measurement ages", () => {
    const value = report();
    const prior = value.nodes[1]!;
    if (prior.subsystem !== "navigation")
      throw new Error("expected navigation node");
    value.nodes[1] = {
      ...prior,
      status: "failed",
      reason_code: "estimator_failed",
      navigation_usable: false,
      navigation_state_valid: false,
      navigation_failure_reason: 10,
      navigation_failure_reason_name: "invalid_barometer_measurement",
      first_invalid_time_s: 9,
      last_valid_time_s: 8.5,
      measurement_time_reference_s: 10,
      measurement_freshness: [
        {
          sensor: "gps",
          supported: true,
          last_accepted_time_s: 8.5,
          age_s: 1.5,
          last_status: 1,
        },
        {
          sensor: "mag",
          supported: false,
          last_accepted_time_s: null,
          age_s: null,
          last_status: 5,
        },
      ],
    };
    const wrapper = mount(GncSubsystemHealthChain, {
      props: { report: value },
    });
    const nav = wrapper.get('[data-subsystem="navigation"]');

    expect(
      nav.get('[data-testid="gnc-subsystem-nav-state-valid"]').text(),
    ).toBe("false");
    expect(
      nav.get('[data-testid="gnc-subsystem-nav-failure-reason"]').text(),
    ).toBe("10");
    const freshness = nav.get(
      '[data-testid="gnc-subsystem-measurement-freshness"]',
    );
    expect(freshness.text()).toContain("last accepted/propagated t=8.500000 s");
    expect(freshness.text()).toContain("age 1.500000 s");
    expect(freshness.text()).toContain("Magnetometer: unsupported");
  });

  it("keeps the EN/AR subsystemHealth catalogue subtree in exact parity", () => {
    const leaf = (value: unknown, prefix = ""): string[] =>
      typeof value !== "object" || value === null
        ? [prefix]
        : Object.entries(value as Record<string, unknown>).flatMap(
            ([key, item]) => leaf(item, prefix ? `${prefix}.${key}` : key),
          );
    const en = (MESSAGES.en.gncLiveLab as Record<string, unknown>)
      .subsystemHealth;
    const ar = (MESSAGES.ar.gncLiveLab as Record<string, unknown>)
      .subsystemHealth;
    expect(leaf(ar).sort()).toEqual(leaf(en).sort());
  });
});
