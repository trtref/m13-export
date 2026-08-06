// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncAlertHierarchy from "@/components/gnc/GncAlertHierarchy.vue";
import { MESSAGES } from "@/i18n/messages";
import type { GncAlert } from "@/lib/gncAlertHierarchy";

const alerts: GncAlert[] = [
  {
    id: "alert-unreliable",
    severity: "failure",
    code: "unreliable",
    message: "unreliable result: non_finite",
    value: null,
    limit: null,
    unit: null,
    source: "RunResponse.reliable",
    timeS: null,
  },
  {
    id: "alert-envelope-max_q",
    severity: "violation",
    code: "envelope:max_q",
    message: "envelope breach: max_q",
    value: 41000,
    limit: 40000,
    unit: "Pa",
    source: "RunResponse.envelope",
    timeS: null,
  },
  {
    id: "alert-warning-0-rule-18",
    severity: "advisory",
    code: "rule-18",
    message: "controller diverges from recommendation",
    value: null,
    limit: null,
    unit: null,
    source: "RunResponse.warnings (rule-18)",
    timeS: 3.25,
  },
];

describe("GncAlertHierarchy", () => {
  it("renders each alert with a TEXT severity label (never colour alone)", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const labels = wrapper
      .findAll('[data-testid="gnc-alert-severity-label"]')
      .map((n) => n.text());
    expect(labels).toEqual(["Failure", "Violation", "Advisory"]);
  });

  it("exposes severity, code and count via data hooks", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    expect(wrapper.get('[data-testid="gnc-alert-count"]').text()).toBe("3");
    const rows = wrapper.findAll("[data-alert-id]");
    expect(rows.map((r) => r.attributes("data-severity"))).toEqual([
      "failure",
      "violation",
      "advisory",
    ]);
  });

  it("shows the value / limit / unit so a breach is explainable", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const envelopeRow = wrapper.get('[data-alert-id="alert-envelope-max_q"]');
    const value = envelopeRow.get('[data-testid="gnc-alert-value"]').text();
    expect(value).toContain("41000");
    expect(value).toContain("Pa");
    expect(value).toContain("40000");
  });

  it("shows the source for every alert", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const sources = wrapper
      .findAll('[data-testid="gnc-alert-source"]')
      .map((n) => n.text());
    expect(sources[0]).toContain("RunResponse.reliable");
    expect(sources[1]).toContain("RunResponse.envelope");
  });

  it("shows the time only when the alert carries one", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    expect(
      wrapper
        .get('[data-alert-id="alert-warning-0-rule-18"]')
        .get('[data-testid="gnc-alert-time"]')
        .text(),
    ).toContain("3.250");
    expect(
      wrapper
        .get('[data-alert-id="alert-unreliable"]')
        .find('[data-testid="gnc-alert-time"]')
        .exists(),
    ).toBe(false);
  });

  it("renders the empty notice when there are no alerts", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts: [] } });
    expect(wrapper.find('[data-testid="gnc-alert-empty"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="gnc-alert-list"]').exists()).toBe(false);
  });

  it("preserves the complete hierarchy while omitting duplicate inspector chrome", () => {
    const wrapper = mount(GncAlertHierarchy, {
      props: { alerts, embedded: true },
    });
    const hierarchy = wrapper.get('[data-testid="gnc-alert-hierarchy"]');
    expect(hierarchy.attributes("data-presentation")).toBe("embedded");
    expect(hierarchy.find("header").exists()).toBe(false);
    expect(hierarchy.findAll("[data-alert-id]")).toHaveLength(alerts.length);
    expect(
      hierarchy.get('[data-alert-id="alert-envelope-max_q"]').text(),
    ).toContain("41000");
  });

  it("keeps the EN/AR alertHierarchy catalogue subtree in exact parity", () => {
    const leaf = (value: unknown, prefix = ""): string[] =>
      typeof value !== "object" || value === null
        ? [prefix]
        : Object.entries(value as Record<string, unknown>).flatMap(([k, v]) =>
            leaf(v, prefix ? `${prefix}.${k}` : k),
          );
    const en = (MESSAGES.en.gncLiveLab as Record<string, unknown>)
      .alertHierarchy;
    const ar = (MESSAGES.ar.gncLiveLab as Record<string, unknown>)
      .alertHierarchy;
    expect(leaf(ar).sort()).toEqual(leaf(en).sort());
  });

  it("emits alertActivate when an alert row is clicked (§5.8 verdict→evidence)", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const advisoryRow = wrapper.get(
      '[data-alert-id="alert-warning-0-rule-18"]',
    );
    advisoryRow.trigger("click");
    expect(wrapper.emitted("alertActivate")).toBeTruthy();
    expect(wrapper.emitted("alertActivate")![0][0]).toMatchObject({
      id: "alert-warning-0-rule-18",
      timeS: 3.25,
    });
  });

  it("makes alerts with timeS keyboard-activatable (accessibility)", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const advisoryRow = wrapper.get(
      '[data-alert-id="alert-warning-0-rule-18"]',
    );
    expect(advisoryRow.attributes("role")).toBe("button");
    expect(advisoryRow.attributes("tabindex")).toBe("0");
    advisoryRow.trigger("keydown.enter");
    expect(wrapper.emitted("alertActivate")).toHaveLength(1);
  });

  it("alerts without timeS are not styled as clickable buttons", () => {
    const wrapper = mount(GncAlertHierarchy, { props: { alerts } });
    const unreliableRow = wrapper.get('[data-alert-id="alert-unreliable"]');
    expect(unreliableRow.attributes("role")).toBeUndefined();
    expect(unreliableRow.attributes("tabindex")).toBeUndefined();
  });
});
