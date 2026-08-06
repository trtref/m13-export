/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.PAGE27-SIGNED — Page 2.6 (Environment) signed/frozen visual + read-only
// guard (Rule #31 category 6: "input looks alive but is read-only").
//
// Page 2.6 was the lone Stage-2 authoring page still missing the
// MissionWizardLayout `wizardSigned` contract after the J-R7.76 sweep (Pages
// 2.3 / 2.5 / 2.6 already had it). On a signed draft its atmosphere isa/custom
// toggle, surface temp/pressure/humidity inputs, and wind-layer add/remove/edit
// stayed visually editable, and only the store `update()` guard (J-R7.53)
// silently dropped the edit — the global "signed and frozen" banner contradicted
// live-looking controls. When signed, the page must now:
//   (a) disable every physics-mutation control (toggle radios, surface inputs,
//       all wind inputs, add/remove buttons); the local Advanced provenance
//       disclosure remains inspectable and cannot mutate the mission;
//   (b) bail the single `patch()` mutation chokepoint (handler bail, not just
//       the disabled attribute) + skip the environment-seed watchEffect so a
//       frozen draft is never mutated and never gets a fresh environment.
//
// Mirrors Page 2.5's `page25_signed_frozen.spec.ts` (Rule #23) — the store
// guard is the backstop; this is the operator-visible affordance.
//
// @req SR-MIS-001 SR-AER-WIND-001 Rule #16 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page27Environment from "@/views/stage2/Page27Environment.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import {
  SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS,
  freshSimulationScenarioEnvironment,
} from "@/types/simulationScenario";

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

type Env = {
  atmosphere: "isa" | "custom";
  surface_temp_c: number;
  windLayers: unknown[];
};

function env(mission: ReturnType<typeof useSimulationScenarioStore>): Env {
  return mission.draft.environment as unknown as Env;
}

function seedCustom(mission: ReturnType<typeof useSimulationScenarioStore>): void {
  // Custom mode so the surface inputs are enabled-but-for-signed (ISA mode
  // disables them independently — we want to isolate the signed gate).
  mission.update({
    environment: {
      ...freshSimulationScenarioEnvironment(),
      atmosphere: "custom",
      windLayers: SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS.map((layer) => ({ ...layer })),
    } as unknown as Record<string, unknown>,
  });
}

function mountPage(
  signed: boolean,
  opts: { canonicalSigned?: boolean } = {},
): VueWrapper {
  if (signed && (opts.canonicalSigned ?? true)) {
    useSimulationScenarioStore().signedAt = "2026-01-01T00:00:00.000Z";
  }
  wrapper = mount(Page27Environment, {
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

describe("Page 2.6 signed/frozen read-only (J-R7.PAGE27-SIGNED, Rule #31 category 6)", () => {
  it("disables every input + button when signed (custom mode)", async () => {
    seedCustom(useSimulationScenarioStore());
    const w = mountPage(true);
    await flush(w);
    // 3 surface inputs + 12 wind inputs (4 default layers × 3) = 15.
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThanOrEqual(15);
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(true);
    }
    // Physical mutation buttons are disabled. The Advanced button is a local
    // read-only provenance disclosure and deliberately remains inspectable.
    const buttons = w
      .findAll("button")
      .filter((button) => button.attributes("data-readonly-disclosure") !== "true");
    expect(buttons.length).toBeGreaterThanOrEqual(7);
    for (const btn of buttons) {
      expect((btn.element as HTMLButtonElement).disabled).toBe(true);
    }
    expect(
      (
        w.find('[data-testid="atmosphere-advanced-toggle"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });

  it("leaves the controls editable when not signed (custom mode)", async () => {
    seedCustom(useSimulationScenarioStore());
    const w = mountPage(false);
    await flush(w);
    for (const input of w.findAll("input")) {
      expect((input.element as HTMLInputElement).disabled).toBe(false);
    }
    // The atmosphere radios + add-layer are enabled when unsigned (the remove
    // buttons disable only at 1 layer, and this fixture enables 4 layers).
    for (const radio of w.findAll('[role="radio"]')) {
      expect((radio.element as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it("patch() is a no-op while signed (handler bail, not just the disabled attribute)", async () => {
    const mission = useSimulationScenarioStore();
    seedCustom(mission);
    const w = mountPage(true);
    await flush(w);
    // Force an input event on the (disabled) surface-temp field; the @input
    // handler must bail on isSigned even though the store is not itself signed.
    await w.findAll("input")[0].setValue("42");
    expect(env(mission).surface_temp_c).toBe(15); // default, unchanged
  });

  it("does not add a wind layer while signed (addLayer routes through the bail)", async () => {
    const mission = useSimulationScenarioStore();
    seedCustom(mission);
    const before = env(mission).windLayers.length;
    const w = mountPage(true);
    await flush(w);
    // The add-layer button is the last <button> on the page.
    const buttons = w.findAll("button");
    await buttons[buttons.length - 1].trigger("click");
    expect(env(mission).windLayers.length).toBe(before);
  });

  it("does not switch the atmosphere toggle while signed", async () => {
    const mission = useSimulationScenarioStore();
    seedCustom(mission);
    const w = mountPage(true);
    await flush(w);
    // The first radio is "ISA standard"; clicking it on a custom-mode draft
    // would flip atmosphere → 'isa' if the bail were absent.
    await w.findAll('[role="radio"]')[0].trigger("click");
    expect(env(mission).atmosphere).toBe("custom"); // unchanged
  });

  it("catalog-reference lock keeps environment values readable while blocking edits", async () => {
    const mission = useSimulationScenarioStore();
    seedCustom(mission);
    const w = mountPage(true, { canonicalSigned: false });
    await flush(w);

    expect(mission.signedAt).toBeNull();
    expect(w.find('[data-testid="environment-readonly-notice"]').exists()).toBe(
      true,
    );
    const surface = w.find('[data-testid="environment-readonly-surface"]');
    expect(surface.classes()).toContain("outline-warning/35");

    const temp = w.find<HTMLInputElement>("#env-surface-temp");
    expect(temp.element.disabled).toBe(true);
    expect(temp.element.value).toBe("15");
    expect(temp.classes().join(" ")).not.toContain("opacity-40");
    expect(temp.classes()).toContain("disabled:opacity-100");
    expect(temp.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );

    const custom = w.findAll('[role="radio"]')[1].element as HTMLElement;
    expect(custom.className).toContain("cursor-not-allowed");
    expect(custom.className).toContain("ring-accent/50");
    expect(custom.className).not.toContain("grayscale");

    temp.element.value = "42";
    await temp.trigger("input");
    expect(env(mission).surface_temp_c).toBe(15);
  });

  it("keeps the emphasized glow off signed/disabled atmosphere choices", async () => {
    const mission = useSimulationScenarioStore();
    seedCustom(mission);

    const editable = mountPage(false);
    await flush(editable);
    const editableCustom = editable.findAll('[role="radio"]')[1]
      .element as HTMLElement;
    expect(editableCustom.className).toContain("ring-2");
    expect(editableCustom.className).toContain("ring-accent/50");
    expect(editableCustom.className).toContain("0_0_28px");
    editable.unmount();
    wrapper = null;

    const signed = mountPage(true);
    await flush(signed);
    // J-CAT-LOCKED-SELECT — the SELECTED button stays visibly selected when
    // signed/locked (calm locked-accent) so the operator can still see which
    // model is active; only the EMPHASIZED glow (full ring-accent/50 +
    // 0_0_28px shadow) is suppressed.
    const signedCustom = signed.findAll('[role="radio"]')[1]
      .element as HTMLElement;
    expect(signedCustom.className).toContain("cursor-not-allowed");
    expect(signedCustom.className).toContain("shadow-none");
    // Selection cue survives the lock: NOT greyed, accent border retained.
    expect(signedCustom.className).not.toContain("grayscale");
    expect(signedCustom.className).toContain("border-accent/70");
    // …but the full emphasized glow is gone.
    expect(signedCustom.className).not.toContain("ring-accent/50");
    expect(signedCustom.className).not.toContain("0_0_28px");
    // The UNSELECTED disabled button (ISA, index 0) still greys out.
    const signedIsa = signed.findAll('[role="radio"]')[0]
      .element as HTMLElement;
    expect(signedIsa.className).toContain("grayscale");
    expect(signedIsa.className).toContain("cursor-not-allowed");
  });

  it("does not seed a fresh environment on a signed draft (watchEffect bails)", async () => {
    const mission = useSimulationScenarioStore();
    // environment left null + signed ⇒ the seed effect must not run.
    expect(mission.draft.environment).toBeNull();
    const w = mountPage(true);
    await flush(w);
    expect(mission.draft.environment).toBeNull();
  });

  it("still RENDERS the page (not a blank pane) when signed with a null environment", async () => {
    // Regression for the blank-page bug: a signed/locked mission whose draft
    // has no authored `environment` block bailed the seed watchEffect, leaving
    // `env` null and the whole `v-if="env"` template unrendered. The `env`
    // computed now falls back to the default environment for DISPLAY (read-only,
    // never written to the frozen store), so the operator sees the surface with
    // disabled controls instead of nothing (Rule #103 mode-invariant surface).
    const mission = useSimulationScenarioStore();
    expect(mission.draft.environment).toBeNull();
    const w = mountPage(true);
    await flush(w);
    // The store stays frozen (no write) …
    expect(mission.draft.environment).toBeNull();
    // … but the page body renders with disabled controls (the point is it is
    // NOT blank; wind remains opt-in and may have zero authored layers).
    expect(
      w.find('[data-testid="environment-readonly-surface"]').exists(),
    ).toBe(true);
    const inputs = w.findAll("input");
    expect(inputs.length).toBeGreaterThan(0);
    for (const input of inputs) {
      expect((input.element as HTMLInputElement).disabled).toBe(true);
    }
  });

  it("renders a PRE-J-ENV-MSIS legacy environment (missing atmosphere-profile fields) without crashing", async () => {
    // Regression for the live blank-page TypeError: a persisted draft authored
    // before J-ENV-MSIS lacks `atmosphereProfileId`. The `env` computed merges
    // the active defaults under the stored object, so the legacy shape renders
    // and stored surface/wind values still win.
    const mission = useSimulationScenarioStore();
    mission.update({
      environment: {
        atmosphere: "custom",
        surface_temp_c: 33,
        surface_pressure_hpa: 990,
        humidityPct: 70,
        windLayers: [{ altitude_m: 0, speed_mps: 5, heading_deg: 180 }],
        // deliberately no atmosphereProfileId (or obsolete inert copies)
      } as unknown as Record<string, unknown>,
    });
    const w = mountPage(false);
    await flush(w);
    // Page rendered (not blank) with the atmosphere fact row present.
    expect(
      w.find('[data-testid="environment-readonly-surface"]').exists(),
    ).toBe(true);
    // Stored legacy values win over the merged defaults.
    const temp = w.find<HTMLInputElement>("#env-surface-temp");
    expect(temp.exists()).toBe(true);
    expect(temp.element.value).toBe("33");
  });

  it("seeds the environment when NOT signed (control — proves the bail is the cause)", async () => {
    const mission = useSimulationScenarioStore();
    expect(mission.draft.environment).toBeNull();
    const w = mountPage(false);
    await flush(w);
    expect(mission.draft.environment).not.toBeNull();
  });
});
