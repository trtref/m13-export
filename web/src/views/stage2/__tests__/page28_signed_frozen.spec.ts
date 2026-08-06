/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.PAGE28-SIGNED — Page 2.7 (Constraints & safety) signed/frozen visual +
// read-only guard (Rule #31 category 6: "input looks alive but is read-only").
//
// Page 2.7 had the same Category-6 gap Page 2.6 had (closed in R7.PAGE27-SIGNED):
// it did NOT inject the MissionWizardLayout `provide('wizardSigned')` contract
// (siblings 2.3 / 2.5 / 2.6 / 2.7 honour it). On a SIGNED draft its geofence
// inputs (range / altitude / lateral), structural limits (max-G / max-Q),
// reserve inputs (fuel / battery / temp), and the no-fly-zones toggle stayed
// visually editable and only the store `update()` guard (J-R7.53) silently
// dropped the edit. When signed, the page must now:
//   (a) disable every control (8 number inputs + 1 checkbox);
//   (b) bail the single `patch()` mutation chokepoint (patchGeo routes through
//       it too) + skip the constraints-seed watchEffect so a frozen draft is
//       never mutated and never gets fresh constraints.
//
// Mirrors Page 2.6's `page27_signed_frozen.spec.ts` (Rule #23) — the store
// guard is the backstop; this is the operator-visible affordance.
//
// @req SR-MIS-001 Rule #16 Rule #23 Rule #31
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
  geofence: {
    max_range_km: number;
    max_altitude_m: number;
    lateral_bound_km: number;
  };
  maxG: number;
  max_q_pa: number;
  noFlyZonesEnabled: boolean;
};

function cfg(mission: ReturnType<typeof useSimulationScenarioStore>): Cfg {
  return mission.draft.constraints as unknown as Cfg;
}

function seedConstraints(mission: ReturnType<typeof useSimulationScenarioStore>): void {
  // Author before the page treats it as signed so the form renders.
  mission.update({
    constraints: freshSimulationScenarioConstraints() as unknown as Record<
      string,
      unknown
    >,
  });
}

function mountPage(
  signed: boolean,
  opts: { canonicalSigned?: boolean } = {},
): VueWrapper {
  if (signed && (opts.canonicalSigned ?? true)) {
    useSimulationScenarioStore().signedAt = "2026-01-01T00:00:00.000Z";
  }
  wrapper = mount(Page28Constraints, {
    global: {
      // MissionWizardLayout provides this via provide('wizardSigned', ...).
      provide: { wizardSigned: ref(signed) },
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

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

// DOM input order: [0] maxRange [1] maxAltitude [2] lateralBound [3] maxG
// [4] maxQ [5] minFuelRemaining [6] minBattery [7] maxTemp [8] no-fly checkbox.

describe("Page 2.7 signed/frozen read-only (J-R7.PAGE28-SIGNED, Rule #31 category 6)", () => {
  it("disables every input + checkbox when signed", async () => {
    seedConstraints(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(9); // 8 number + 1 checkbox
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(true);
    }
  });

  it("leaves every control editable when not signed", async () => {
    seedConstraints(useSimulationScenarioStore());
    const w = mountPage(false);
    await flush(w);
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(9);
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(false);
    }
  });

  it("patch() is a no-op while signed (handler bail, not just the disabled attribute)", async () => {
    const mission = useSimulationScenarioStore();
    seedConstraints(mission);
    const w = mountPage(true);
    await flush(w);
    // Force an input event on the (disabled) max-G field; the @input handler
    // must bail on isSigned even though the store is not itself signed here.
    await w.findAll("input")[3].setValue("99");
    expect(cfg(mission).maxG).toBe(0); // default (disabled), unchanged
  });

  it("patchGeo() is a no-op while signed (geofence routes through the same bail)", async () => {
    const mission = useSimulationScenarioStore();
    seedConstraints(mission);
    const w = mountPage(true);
    await flush(w);
    await w.findAll("input")[0].setValue("999"); // max range
    expect(cfg(mission).geofence.max_range_km).toBe(0); // default (disabled), unchanged
  });

  it("does not toggle the no-fly checkbox while signed", async () => {
    const mission = useSimulationScenarioStore();
    seedConstraints(mission);
    const w = mountPage(true);
    await flush(w);
    const checkbox = w.find('input[type="checkbox"]');
    await checkbox.setValue(true);
    expect(cfg(mission).noFlyZonesEnabled).toBe(false); // unchanged
  });

  it("catalog-reference lock keeps constraints readable while blocking edits", async () => {
    const mission = useSimulationScenarioStore();
    seedConstraints(mission);
    const w = mountPage(true, { canonicalSigned: false });
    await flush(w);

    expect(mission.signedAt).toBeNull();
    expect(w.find('[data-testid="constraints-readonly-notice"]').exists()).toBe(
      true,
    );
    const surface = w.find('[data-testid="constraints-readonly-surface"]');
    expect(surface.classes()).toContain("outline-warning/35");

    const shell = w.find('[data-testid="constraints-max-range-shell"]');
    expect(shell.classes().join(" ")).not.toContain("opacity-50");
    expect(shell.classes().join(" ")).not.toContain("grayscale");

    const maxRange = w.find<HTMLInputElement>("#cons-max-range");
    expect(maxRange.element.disabled).toBe(true);
    expect(maxRange.classes()).toContain("disabled:opacity-100");
    expect(maxRange.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );
    maxRange.element.value = "999";
    await maxRange.trigger("input");
    expect(cfg(mission).geofence.max_range_km).toBe(0);
  });

  it("keeps the field glow off signed/disabled constraint controls", async () => {
    const mission = useSimulationScenarioStore();
    seedConstraints(mission);

    const editable = mountPage(false);
    await flush(editable);
    const editableShell = editable.find(
      '[data-testid="constraints-max-range-shell"]',
    );
    expect(editableShell.classes()).toContain("focus-within:ring-2");
    expect(editableShell.attributes("class")).toContain("0_0_24px");
    editable.unmount();
    wrapper = null;

    const signed = mountPage(true);
    await flush(signed);
    const signedShell = signed.find(
      '[data-testid="constraints-max-range-shell"]',
    );
    expect(signedShell.classes()).toContain("opacity-50");
    expect(signedShell.classes()).toContain("grayscale");
    expect(signedShell.classes()).toContain("shadow-none");
    expect(signedShell.attributes("class")).not.toContain("0_0_24px");
  });

  it("does not seed fresh constraints on a signed draft (watchEffect bails)", async () => {
    const mission = useSimulationScenarioStore();
    // constraints left null + signed ⇒ the seed effect must not run.
    expect(mission.draft.constraints).toBeNull();
    const w = mountPage(true);
    await flush(w);
    expect(mission.draft.constraints).toBeNull();
  });

  it("seeds the constraints when NOT signed (control — proves the bail is the cause)", async () => {
    const mission = useSimulationScenarioStore();
    expect(mission.draft.constraints).toBeNull();
    const w = mountPage(false);
    await flush(w);
    expect(mission.draft.constraints).not.toBeNull();
  });
});
