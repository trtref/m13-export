// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.76 — Page 2.5 (Target details) signed/frozen visual + read-only guard
// (Rule #31 category 6: "input looks alive but is read-only").
//
// Page 2.5 was the lone Stage-2 authoring page that did NOT honour the
// MissionWizardLayout `wizardSigned` contract: its inputs/buttons stayed
// visually editable on a signed draft and only the store `update()` guard
// (J-R7.53) silently dropped the edit. When signed, the page must now:
//   (a) disable every input/button (lat/lon/alt/facility/radius/cep/tot for a
//       stationary target; vehicle + motion buttons for a moving target);
//   (b) bail its mutation handlers (`patchStationary`/`patchMoving`/…) and the
//       target-bootstrap `watchEffect` so a frozen draft is never mutated and
//       never gets a fresh `target` written.
//
// Mirrors Page 2.3's `page23_signed_frozen.spec.ts` (Rule #23) — the store
// guard is the backstop; this is the operator-visible affordance.
//
// @req SR-GUI-WIRE-001 Rule #16 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page25TargetDetails from "@/views/stage2/Page25TargetDetails.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import type { MovingTargetSpec, StationaryTargetSpec } from "@/types/simulationScenario";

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

function mountPage(signed: boolean, locked?: boolean): VueWrapper {
  wrapper = mount(Page25TargetDetails, {
    global: {
      // MissionWizardLayout provides this via provide('wizardSigned', ...).
      provide: {
        wizardSigned: ref(signed),
        ...(locked !== undefined ? { wizardLocked: ref(locked) } : {}),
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

const STATIONARY: StationaryTargetSpec = {
  type: "stationary",
  lat_deg: 10,
  lon_deg: 20,
  alt_m: 0,
  facility: "bridge",
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
};

const MOVING: MovingTargetSpec = {
  type: "moving",
  vehicle: "aircraft",
  initial_lat_deg: 10,
  initial_lon_deg: 20,
  initial_alt_m: 5000,
  speed_mps: 250,
  heading_deg: 90,
  maneuverability_g: 4,
  maneuver_g: 0,
  maneuver_dir: "right",
  maneuver_kind: "constant",
  maneuver_freq_rad_s: 0,
};

function seedStationary(mission: ReturnType<typeof useSimulationScenarioStore>): void {
  // Author before the page treats it as signed so the form renders.
  mission.update({ targetType: "stationary", target: { ...STATIONARY } });
}

function seedMoving(mission: ReturnType<typeof useSimulationScenarioStore>): void {
  mission.update({ targetType: "moving", target: { ...MOVING } });
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

describe("Page 2.5 signed/frozen read-only (J-R7.76, Rule #31 category 6)", () => {
  it("disables every stationary input when signed", async () => {
    seedStationary(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(7); // lat/lon/alt/facility/radius/cep/tot
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(true);
    }
  });

  it("leaves the stationary inputs editable when not signed", async () => {
    seedStationary(useSimulationScenarioStore());
    const w = mountPage(false);
    await flush(w);
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(7);
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(false);
    }
  });

  it("patchStationary is a no-op while signed (handler bail, not just the store guard)", async () => {
    const mission = useSimulationScenarioStore();
    seedStationary(mission);
    const w = mountPage(true);
    await flush(w);
    // Force an input event on the (disabled) latitude field; the handler must
    // bail on isSigned even though the store is not itself signed in this test.
    await w.findAll("input")[0].setValue("99");
    const t = mission.draft.target as StationaryTargetSpec;
    expect(t.lat_deg).toBe(10); // unchanged
  });

  it("does not bootstrap a target on a signed draft (watchEffect bails)", async () => {
    const mission = useSimulationScenarioStore();
    // targetType set but target left null + signed ⇒ the bootstrap must not run.
    mission.update({ targetType: "stationary" });
    const w = mountPage(true);
    await flush(w);
    expect(mission.draft.target).toBeNull();
  });

  it("does not bootstrap a target on a locked catalog reference and shows a missing state", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary" });
    const w = mountPage(false, true);
    await flush(w);
    expect(mission.draft.target).toBeNull();
    expect(w.find('[data-testid="target-details-missing"]').exists()).toBe(
      true,
    );
    expect(w.text()).not.toContain("0/0/0");
  });

  it("catalog-reference lock keeps stationary target fields readable while blocking edits", async () => {
    const mission = useSimulationScenarioStore();
    seedStationary(mission);
    const w = mountPage(false, true);
    await flush(w);

    expect(mission.signedAt).toBeNull();
    expect(
      w.find('[data-testid="target-details-readonly-notice"]').exists(),
    ).toBe(true);
    const surface = w.find('[data-testid="target-details-readonly-surface"]');
    expect(surface.classes()).toContain("outline-warning/35");

    const lat = w.find<HTMLInputElement>("#target-lat");
    expect(lat.element.disabled).toBe(true);
    expect(lat.element.value).toBe("10");
    expect(lat.classes().join(" ")).not.toContain("opacity-50");
    expect(lat.classes()).toContain("disabled:opacity-100");
    expect(lat.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );

    const facility = w.find<HTMLInputElement>("#target-facility");
    expect(facility.element.disabled).toBe(true);
    expect(facility.element.value).toBe("bridge");
    expect(facility.classes().join(" ")).not.toContain("opacity-50");
    expect(facility.classes()).toContain("disabled:opacity-100");

    lat.element.value = "33";
    await lat.trigger("input");
    const target = mission.draft.target as StationaryTargetSpec;
    expect(target.lat_deg).toBe(10);
  });

  it("bootstraps the target when NOT signed (control — proves the bail is the cause)", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary" });
    const w = mountPage(false);
    await flush(w);
    expect(mission.draft.target?.type).toBe("stationary");
  });

  it("disables the moving vehicle + motion buttons when signed", async () => {
    seedMoving(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    // Exclude the J-MIS.4.3 sandbox PageDiffPanel's own controls (toggle /
    // reset / per-field revert): those are diff-affordances that are
    // deliberately NOT gated by the signed flag (the operator may still
    // inspect/revert), so this assertion targets the target-form buttons.
    const buttons = w
      .findAll("button")
      .filter(
        (b) => !(b.attributes("data-testid") ?? "").startsWith("page-diff"),
      );
    expect(buttons.length).toBeGreaterThanOrEqual(4); // 4 vehicle + 2 turn-dir
    for (const btn of buttons) {
      expect((btn.element as HTMLButtonElement).disabled).toBe(true);
    }
    // And the numeric moving inputs too.
    for (const input of w.findAll("input")) {
      expect((input.element as HTMLInputElement).disabled).toBe(true);
    }
  });
});
