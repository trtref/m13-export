// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import GncNavigationValidityEvidence from "@/components/gnc/GncNavigationValidityEvidence.vue";
import { useI18n } from "@/i18n/useI18n";
import type { NavigationSubsystemNodeHealthLite } from "@/lib/mock-telemetry";

function node(
  overrides: Partial<NavigationSubsystemNodeHealthLite> = {},
): NavigationSubsystemNodeHealthLite {
  return {
    subsystem: "navigation",
    status: "failed",
    reason_code: "estimator_failed",
    reason_text: "failed",
    source: "gnc_trace.nav",
    sample_time_s: 12.25,
    causal_role: "candidate_cause",
    linked_chart_id: "nav-health",
    navigation_usable: false,
    navigation_state_valid: false,
    navigation_failure_reason: 10,
    navigation_failure_reason_name: "invalid_barometer_measurement",
    first_invalid_time_s: 12.25,
    last_valid_time_s: 11.75,
    measurement_time_reference_s: 12.5,
    measurement_freshness: [
      {
        sensor: "gps",
        supported: true,
        last_accepted_time_s: 12,
        age_s: 0.5,
        last_status: 1,
      },
      {
        sensor: "imu",
        supported: true,
        last_accepted_time_s: 12.45,
        age_s: 0.05,
        last_status: 3,
      },
      {
        sensor: "baro",
        supported: true,
        last_accepted_time_s: null,
        age_s: null,
        last_status: 2,
      },
      {
        sensor: "mag",
        supported: false,
        last_accepted_time_s: null,
        age_s: null,
        last_status: 5,
      },
    ],
    ...overrides,
  };
}

describe("GncNavigationValidityEvidence", () => {
  beforeEach(() => useI18n().setLocale("en"));
  afterEach(() => useI18n().setLocale("en"));

  it("shows the invalid verdict, backend reason identity, causal times, and all sensor evidence", () => {
    const wrapper = mount(GncNavigationValidityEvidence, {
      props: { node: node() },
    });

    const evidence = wrapper.get(
      '[data-testid="gnc-navigation-validity-evidence"]',
    );
    expect(evidence.attributes("data-verdict")).toBe("invalid");
    expect(evidence.attributes("role")).toBe("alert");
    expect(evidence.classes()).toContain("shrink-0");
    expect(wrapper.get('[data-testid="gnc-nav-state-valid"]').text()).toBe(
      "false",
    );
    expect(
      wrapper.get('[data-testid="gnc-nav-failure-reason"]').text(),
    ).toContain("10·invalid_barometer_measurement");
    const reasonToken = wrapper.get("[data-reason-token]");
    expect(reasonToken.attributes("data-reason-token")).toBe(
      "invalid_barometer_measurement",
    );
    expect(reasonToken.classes()).not.toContain("break-all");
    expect(reasonToken.findAll("wbr")).toHaveLength(2);
    expect(wrapper.get('[data-testid="gnc-nav-invalid-since"]').text()).toBe(
      "t=12.250 s",
    );
    expect(wrapper.get('[data-testid="gnc-nav-last-valid"]').text()).toBe(
      "t=11.750 s",
    );
    expect(wrapper.findAll("[data-sensor]")).toHaveLength(4);
    expect(wrapper.get('[data-sensor="gps"]').text()).toContain("0.500 s");
    expect(wrapper.get('[data-sensor="imu"]').text()).toContain("12.450");
    expect(
      wrapper
        .get('[data-sensor="baro"] [data-sensor-state="never-accepted"]')
        .text(),
    ).toBe("never accepted");
    expect(
      wrapper
        .get('[data-sensor="mag"] [data-sensor-state="unsupported"]')
        .text(),
    ).toBe("unsupported");
    expect(wrapper.get('[data-sensor="mag"]').text()).toContain("5");
  });

  it("renders a restrained valid state without inventing an invalid onset", () => {
    const wrapper = mount(GncNavigationValidityEvidence, {
      props: {
        node: node({
          status: "ok",
          navigation_usable: true,
          navigation_state_valid: true,
          navigation_failure_reason: 0,
          navigation_failure_reason_name: "none",
          first_invalid_time_s: null,
          last_valid_time_s: 12.5,
        }),
      },
    });

    const evidence = wrapper.get(
      '[data-testid="gnc-navigation-validity-evidence"]',
    );
    expect(evidence.attributes("data-verdict")).toBe("valid");
    expect(evidence.attributes("role")).toBe("status");
    expect(wrapper.get('[data-testid="gnc-nav-invalid-since"]').text()).toBe(
      "unavailable",
    );
    expect(wrapper.get('[data-testid="gnc-nav-last-valid"]').text()).toBe(
      "t=12.500 s",
    );
  });

  it("keeps unavailable evidence explicit and remains RTL-safe at narrow widths", async () => {
    useI18n().setLocale("ar");
    const wrapper = mount(GncNavigationValidityEvidence, {
      props: { node: null },
    });
    await wrapper.vm.$nextTick();

    const evidence = wrapper.get(
      '[data-testid="gnc-navigation-validity-evidence"]',
    );
    expect(document.documentElement.dir).toBe("rtl");
    expect(evidence.attributes("data-verdict")).toBe("unavailable");
    expect(evidence.text()).toContain("غير متاح");
    expect(evidence.text()).not.toContain("unknown");
    expect(evidence.text()).not.toContain("t=— s");
    expect(wrapper.get('[data-testid="gnc-nav-failure-reason"]').text()).toBe(
      "غير متاح",
    );
    expect(wrapper.get('[data-testid="gnc-nav-invalid-since"]').text()).toBe(
      "غير متاح",
    );
    expect(wrapper.find(".uppercase").exists()).toBe(false);
    expect(wrapper.findAll("[data-sensor]")).toHaveLength(4);
    expect(wrapper.find(".overflow-hidden").exists()).toBe(true);
    const sensorRail = wrapper.get(
      '[data-layout-contract="horizontal-sensor-evidence"]',
    );
    expect(sensorRail.classes()).toContain("overflow-x-auto");
    expect(sensorRail.findAll("[data-sensor]")).toHaveLength(4);
    expect(sensorRail.get('[data-sensor="gps"]').classes()).toContain(
      "min-w-[11.5rem]",
    );
  });
});
