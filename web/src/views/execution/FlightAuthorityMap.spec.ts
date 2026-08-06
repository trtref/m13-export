// @vitest-environment jsdom
// CATEGORY: design_only
import { mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useI18n } from "@/i18n/useI18n";
import FlightAuthorityMap from "./FlightAuthorityMap.vue";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  useI18n().setLocale("en");
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
  useI18n().setLocale("en");
});

describe("FlightAuthorityMap Phase 0B authority truth", () => {
  it("renders v2 as contained while routing real mission authoring to GCS", () => {
    wrapper = mount(FlightAuthorityMap, { props: { gncBound: true } });

    const map = wrapper.get('[data-testid="flight-authority-map"]');
    expect(map.text()).toContain("Vehicle Design");
    expect(map.text()).toContain("Simulation Scenario");
    expect(map.text()).toContain("Does not cross into flight");
    expect(map.text()).toContain("FlightGncPackage");
    expect(map.text()).toContain("FlightExecution v2 · historical only");
    expect(map.text()).toContain("FlightEventPlan → JBEB");
    expect(map.text()).toContain("Discrete event intent only");
    expect(map.text()).toContain("Execution v2 release transfer blocked");
    expect(map.text()).toContain("OperationalMission · GCS later");
    expect(map.text()).toContain("No simulation-to-mission promotion");
    expect(map.text()).toContain("FlightExecution v2 rejected");
    expect(map.text()).toContain("Vehicle/Scenario rejected");
    expect(map.text()).toContain("BoardEventBindingPackage");
    expect(map.text()).not.toContain("Compiled · needs signature");
    expect(map.text()).not.toContain("Currently accepted board payload types");
  });

  it("keeps signed GNC active without treating it as release completion", () => {
    wrapper = mount(FlightAuthorityMap, { props: { gncBound: true } });
    const map = wrapper.get('[data-testid="flight-authority-map"]');

    expect(map.text()).toContain("Bound");
    expect(map.text()).toContain("FlightGncPackage");
    expect(map.text()).toContain("board-event bindings");
  });

  it("renders the same contained authority surface in Arabic and RTL", async () => {
    useI18n().setLocale("ar");
    wrapper = mount(FlightAuthorityMap);
    await wrapper.vm.$nextTick();

    const map = wrapper.get('[data-testid="flight-authority-map"]');
    expect(map.attributes("dir")).toBe("rtl");
    expect(map.text()).toContain("ما الذي يصل إلى البوردة");
    expect(map.text()).toContain("FlightExecution v2 · تاريخي فقط");
    expect(map.text()).toContain("OperationalMission · لاحقاً في GCS");
    expect(map.text()).toContain("FlightEventPlan → JBEB");
  });
});
