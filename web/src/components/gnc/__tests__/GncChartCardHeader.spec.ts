// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import GncChartCardHeader from "@/components/gnc/GncChartCardHeader.vue";

describe("GncChartCardHeader", () => {
  it("keeps a compact engineering-contract disclosure beside the focus action", async () => {
    const wrapper = mount(GncChartCardHeader, {
      props: {
        chartId: "accel",
        title: "Acceleration",
        focusLabel: "Focus",
      },
    });
    const toggle = wrapper.find(
      '[data-testid="gnc-chart-contract-toggle-accel"]',
    );
    expect(toggle.exists()).toBe(true);
    expect(toggle.element.tagName).toBe("SUMMARY");
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-accel"]').exists(),
    ).toBe(true);

    await toggle.trigger("click");
    const disclosure = wrapper.find(
      '[data-testid="gnc-chart-contract-accel"]',
    );
    expect(disclosure.text()).toContain("published trajectory g-load");
    expect(disclosure.text()).toContain(
      "RunResponse.g_load.g_load_max_configured",
    );
    expect(disclosure.text()).toContain("prohibited");
  });

  it("discloses spatial axes without presenting them as temporal zoom axes", async () => {
    const wrapper = mount(GncChartCardHeader, {
      props: {
        chartId: "range-altitude",
        title: "Range versus altitude",
        focusLabel: "Focus",
      },
    });
    await wrapper
      .find('[data-testid="gnc-chart-contract-toggle-range-altitude"]')
      .trigger("click");
    const text = wrapper
      .find('[data-testid="gnc-chart-contract-range-altitude"]')
      .text();
    expect(text).toContain("horizontal range [km]");
    expect(text).toContain("altitude above launch [km]");
    expect(text).toContain("time is carried in customdata");
  });
});
