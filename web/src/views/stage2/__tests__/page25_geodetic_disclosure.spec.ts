// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// GEODETIC_TARGET_ECEF_MASTER_PLAN §1.4 / step 4 — Page 2.5 now renders the
// catalog's DERIVED geodetic target (seeded server-side from the relative
// capability range) instead of the old "geodetic targeting is a future release"
// dead-end. This spec proves:
//   (a) a locked catalog-reference stationary target shows the
//       "derived from the catalog capability range" disclosure;
//   (b) a user-authored stationary target does NOT (the operator owns it);
//   (c) the no-target message no longer claims geodetic targeting is unbuilt —
//       it honestly explains the coordinate is derived once a launch site exists.
//
// @req SR-GUI-WIRE-001 Rule #16 Rule #31
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page25TargetDetails from "@/views/stage2/Page25TargetDetails.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import type { ScenarioKind } from "@/types/scenario";
import type { StationaryTargetSpec } from "@/types/simulationScenario";

const SEEDED: StationaryTargetSpec = {
  type: "stationary",
  lat_deg: 15.396,
  lon_deg: 44.191,
  alt_m: 2250,
  facility: "",
  radius_m: 100,
  cep_m: 2.82,
  tot_s: null,
};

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

function mountPage(kind: ScenarioKind | null): VueWrapper {
  if (kind !== null) {
    useScenarioStore().currentScenarioMode = kind;
  }
  wrapper = mount(Page25TargetDetails, {
    global: {
      provide: {
        wizardSigned: ref(kind === "catalog-reference"),
        wizardLocked: ref(kind === "catalog-reference"),
      },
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

describe("Page 2.5 — derived geodetic target disclosure", () => {
  it("shows the derived disclosure for a locked catalog-reference target", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary", target: { ...SEEDED } });
    mission.draft.targetPose = {
      position_ned: [3000, 0, 0],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    };
    const w = mountPage("catalog-reference");
    await w.vm.$nextTick();

    expect(w.find('[data-testid="target-details-derived"]').exists()).toBe(true);
    expect(w.find('[data-testid="target-details-derived"]').text()).toContain(
      "derived from the catalog capability range",
    );
    // The old "missing input / future release" dead-end is gone.
    expect(w.find('[data-testid="target-details-missing"]').exists()).toBe(false);
  });

  it("does NOT show the disclosure for a user-authored target", async () => {
    useSimulationScenarioStore().update({ targetType: "stationary", target: { ...SEEDED } });
    const w = mountPage("user-saved");
    await w.vm.$nextTick();

    expect(w.find('[data-testid="target-details-derived"]').exists()).toBe(false);
  });

  it("explains the relative-range / launch-site case when no target exists", async () => {
    // targetType set but no target (e.g. a relative catalog target with no
    // launch site → no seed). The message must NOT claim geodetic is unbuilt.
    const store = useSimulationScenarioStore();
    store.update({ targetType: "stationary" });
    // Clear the bootstrap's default target so the no-target branch renders.
    store.draft.target = null;
    const w = mountPage("catalog-reference");
    await w.vm.$nextTick();

    const missing = w.find('[data-testid="target-details-missing"]');
    expect(missing.exists()).toBe(true);
    expect(missing.text()).toContain("launch site");
    expect(missing.text()).not.toContain("future release");
  });
});
