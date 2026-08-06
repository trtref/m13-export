/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// R7.PAGE28-RESERVE-CLAMP — Page 2.7 (Constraints) Reserves envelope clamp.
//
// The Reserves (minFuelRemainingPct / minBatteryV / max_temp_c) are advisory
// operational-record fields (ui_orphan: persisted to the mission.yaml contract,
// never a post-launch command — Rule #36). The old reserve field was bounded [0, 50],
// but `minBatteryV` had no upper bound and `max_temp_c` had NO clamp at all
// (`parseFloat || 0`), so a typo (1e9 V, -9999 °C) was saved verbatim into the
// contract. This locks the sane physical envelopes the page now enforces
// (Rule #32 spirit extended to the operational record): battery [0, 100] V,
// temperature [-100, 300] °C (signed — cold-soak environments are legitimate).
//
// @req SR-MIS-001 Rule #31 Rule #32 Rule #36
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page28Constraints from "@/views/stage2/Page28Constraints.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { freshSimulationScenarioConstraints } from "@/types/simulationScenario";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

type Cfg = {
  minBatteryV: number;
  max_temp_c: number;
  minFuelRemainingPct: number;
};

function cfg(mission: ReturnType<typeof useSimulationScenarioStore>): Cfg {
  return mission.draft.constraints as unknown as Cfg;
}

function mountUnsigned(
  mission: ReturnType<typeof useSimulationScenarioStore>,
): VueWrapper {
  // Author constraints first so the form renders, then mount unsigned (editable).
  mission.update({
    constraints: freshSimulationScenarioConstraints() as unknown as Record<
      string,
      unknown
    >,
  });
  wrapper = mount(Page28Constraints, {
    global: {
      provide: { wizardSigned: ref(false) },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="footer-stub" />',
          props: ["pages", "canContinue"],
        },
      },
    },
  });
  return wrapper;
}

// DOM input order: [0] maxRange [1] maxAltitude [2] lateralBound [3] maxG
// [4] maxQ [5] minFuelRemaining [6] minBattery [7] maxTemp [8] no-fly checkbox.
const MIN_BATTERY = 6;
const MAX_TEMP = 7;

describe("Page 2.7 Reserves envelope clamp (R7.PAGE28-RESERVE-CLAMP)", () => {
  it("clamps minBatteryV to its upper cap (100 V)", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MIN_BATTERY].setValue("500");
    expect(cfg(mission).minBatteryV).toBe(100);
  });

  it("floors minBatteryV at 0 (no negative battery voltage)", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MIN_BATTERY].setValue("-5");
    expect(cfg(mission).minBatteryV).toBe(0);
  });

  it("keeps an in-range minBatteryV verbatim", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MIN_BATTERY].setValue("22.2");
    expect(cfg(mission).minBatteryV).toBe(22.2);
  });

  it("allows a legitimate negative max_temp_c (cold-soak environment)", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MAX_TEMP].setValue("-50");
    expect(cfg(mission).max_temp_c).toBe(-50);
  });

  it("clamps max_temp_c to its floor (-100 °C) and ceiling (300 °C)", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MAX_TEMP].setValue("-9999");
    expect(cfg(mission).max_temp_c).toBe(-100);
    await w.findAll("input")[MAX_TEMP].setValue("9999");
    expect(cfg(mission).max_temp_c).toBe(300);
  });

  it("keeps an in-range max_temp_c verbatim", async () => {
    const mission = useSimulationScenarioStore();
    const w = mountUnsigned(mission);
    await w.findAll("input")[MAX_TEMP].setValue("80");
    expect(cfg(mission).max_temp_c).toBe(80);
  });
});
