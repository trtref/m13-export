// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0

import { beforeEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import Page29Success from "@/views/stage2/Page29Success.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";

function mountPage() {
  return mount(Page29Success, {
    global: {
      stubs: {
        WizardFooter: true,
        ModifiedBadge: { template: "<div><slot /></div>" },
        PageDiffPanel: true,
      },
    },
  });
}

describe("Page 2.8 success and recovery", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  it("authors success and recovery data without post-launch stop controls", async () => {
    const wrapper = mountPage();
    expect(wrapper.text().toLowerCase()).not.toContain("abort");
    expect(wrapper.findAll('input[type="number"]')).toHaveLength(7);
    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(1);
  });

  it("clamps success thresholds to their declared domains", async () => {
    const mission = useSimulationScenarioStore();
    const inputs = mountPage().findAll('input[type="number"]');
    await inputs[0].setValue("9999999999");
    await inputs[2].setValue("-50");
    await inputs[3].setValue("500");

    const success = mission.draft.success as {
      success: {
        miss_distance_m: number;
        min_terminal_velocity_mps: number;
        minFuelRemainingPct: number;
      };
    };
    expect(success.success.miss_distance_m).toBe(1_000_000);
    expect(success.success.min_terminal_velocity_mps).toBe(0);
    expect(success.success.minFuelRemainingPct).toBe(100);
  });

  it("clamps recovery coordinates and radius", async () => {
    const mission = useSimulationScenarioStore();
    const inputs = mountPage().findAll('input[type="number"]');
    await inputs[4].setValue("9999");
    await inputs[5].setValue("-9999");
    await inputs[6].setValue("1e12");

    const success = mission.draft.success as {
      recoveryZone: { lat_deg: number; lon_deg: number; radius_m: number };
    };
    expect(success.recoveryZone).toEqual({
      lat_deg: 90,
      lon_deg: -180,
      radius_m: 1_000_000,
    });
  });
});
