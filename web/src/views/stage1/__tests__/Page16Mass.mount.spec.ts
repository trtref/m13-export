// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-STAGE1-MOUNT-16 (2026-06-03 afternoon) — Rule #31 الفِئَة 9 (handler-
// execution proof) for Page16Mass.vue. Founding pattern reference:
// `Page13Stages.mount.spec.ts` (J-R7.7.5.24) + `Page12Frame.mount.spec.ts`
// (J-STAGE1-MOUNT-12, same session as this file). The 3 pre-existing
// Page 1.6 specs (page16_a11y + page16_diff_integration +
// page16_mass_perstage) are all source-text grep — they read the .vue
// file as a string and regex over the template. None of them mount +
// click + assert that operator input wires through to `useVehicleStore`.
//
// This file closes the F33 (static-test blind spot) risk for Page 1.6 by
// actually mounting the component and exercising every interactive
// handler in both single-stage and multi-stage modes:
//
//   1. Default render: rocket-level massProperties bootstraps via
//      watchEffect (single-stage path, default 12.5/11.1 kg).
//   2. Wet/dry mass input typing updates the legacy single-blob field.
//   3. CG input typing updates cg_x_m AND sets cgAuthored=true
//      (Rule #31 Gap #4 — Page 1.2's auto-scale must respect this).
//   4. Inertia input updates the per-component value at the same anchor.
//   5. Multi-stage: switching to two-stage triggers the StageTabPicker
//      + the active-stage tab seeds defaults independently.
//   6. Multi-stage stage 0 (booster) input ALSO mirrors to rocket-level
//      massProperties (Phase E mirror contract).
//   7. Multi-stage stage 1+ (sustainer) input updates per-stage ONLY
//      (does NOT touch rocket-level — Phase F deferred).
//   8. Signed-draft guard: signing the draft disables every input.
//   9. Bootstrap watchEffect respects signed-draft guard (Rule #11
//      invariant — no defaults appear on a frozen draft).
//
// Stubs: `WizardFooter` + `PageDiffPanel` (depend on layout context).
// `StageTabPicker` kept live (small + critical for the multi-stage
// switching tests). `ModifiedBadge` kept live (catches F33 in the
// badge wrappers).
//
// @req SR-DSN-MULTISTAGE-MASS-001 Rule #31 الفِئَة 9 + Rule #5
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import Page16Mass from "@/views/stage1/Page16Mass.vue";
import MassPropertiesEvolution from "@/components/vehicle/MassPropertiesEvolution.vue";
import { extractPropulsionFromStage } from "@/composers/draftToDesignSpec";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { makeFreshStage } from "@/types/vehicle";
import type { StagePropulsionSpec, StageSpec } from "@/types/vehicle";
import { useI18n } from "@/i18n/useI18n";

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  // J-R7.RULE94.BLANK Phase C (2026-06-07) — pre-fix Page16Mass ran a
  // watchEffect that silently wrote `defaultStageMass(0)` to the
  // `massProperties` field on first mount of a blank wizard. Post-fix
  // the operator must click "Add mass properties" explicitly (Rule #94
  // condition #1). This seed keeps the existing test suite focused on
  // its actual subject (live input handlers + per-stage tabs + signed
  // guard) by writing the SAME shape the pre-fix watchEffect wrote.
  // A dedicated `empty state` describe block below pins the new
  // blank-draft contract.
  //
  // The seed values mirror `defaultStageMass(0)` for a default 1m body
  // (LEGACY_DEFAULT_WET_KG=12.5, _DRY_KG=11.1) — kept inline here so
  // the test does not depend on the page's private helper.
  const vehicle = useVehicleStore();
  vehicle.update({
    massProperties: {
      // FALLBACK_BODY_LENGTH_M = 1.0 → cg_x_m = 1.0 * (DEFAULT_WET_CG_RATIO ≈ 0.55).
      // The inertia array is the [Ixx, Iyy, Izz] diagonal only (3 elements).
      wet: { mass_kg: 12.5, cg_x_m: 0.55, inertia_kgm2: [0.05, 1.4, 1.4] },
      dry: { mass_kg: 11.1, cg_x_m: 0.5, inertia_kgm2: [0.04, 1.1, 1.1] },
    },
  });
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
  useI18n().setLocale("en");
});

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function mountPage(): VueWrapper {
  const w = mount(Page16Mass, {
    global: {
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="wizard-footer-stub" />',
          props: ["pages", "canContinue"],
        },
        PageDiffPanel: {
          name: "PageDiffPanel",
          template: '<div data-testid="page-diff-panel-stub" />',
          props: ["pagePrefix", "title"],
        },
      },
    },
  });
  return w;
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

function seedFrame(
  vehicle: ReturnType<typeof useVehicleStore>,
  length_m = 2.0,
) {
  vehicle.update({
    frame: {
      length_m,
      diameter_m: 0.155,
      finenessRatio: length_m / 0.155,
      wallThicknessMm: 3.0,
    },
  });
}

function catalogStage(
  index: number,
  dry: number,
  propellant: number,
): StageSpec {
  const stage = makeFreshStage(index);
  const propulsion: StagePropulsionSpec = {
    name: stage.name,
    kind: "solid",
    dry_mass_kg: dry,
    propellant_mass_kg: propellant,
    solid: { nominal_thrust_N: 8800 + index, isp_s: 252, burn_time_s: 6 },
  };
  stage.propulsion = propulsion;
  stage.massProperties = null;
  return stage;
}

// ---------------------------------------------------------------------------
// 1. Default render — rocket-level mass bootstrap
// ---------------------------------------------------------------------------
describe("Page16Mass.vue — component mount (Rule #31 الفِئَة 9)", () => {
  // J-R7.RULE94.BLANK Phase C — pre-fix this test verified the watchEffect
  // bootstrap; post-fix the bootstrap is gone (operator clicks "Add mass
  // properties" explicitly). The `beforeEach` above seeds the SAME shape
  // the pre-fix watchEffect wrote so the body renders. The new contract
  // is pinned in the `empty state` describe block below.
  it("renders mass inputs when massProperties is populated (operator already initialised)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.massProperties).not.toBeNull();
    // Default 12.5 / 11.1 kg (legacy single-stage defaults)
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBeCloseTo(12.5, 6);
    expect(vehicle.draft.massProperties!.dry.mass_kg).toBeCloseTo(11.1, 6);
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2).toHaveLength(3);
    // DOM presence
    expect(wrapper.find('[data-testid="wet-mass-input"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="dry-mass-input"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="wet-cg-input"]').exists()).toBe(true);
  });

  it("renders the wizard footer without the retired page diff panel", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    expect(wrapper.find('[data-testid="wizard-footer-stub"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="page-diff-panel-stub"]').exists()).toBe(
      false,
    );
  });

  it("renders the long Arabic subtitle instead of the raw subtitleLong key", async () => {
    useI18n().setLocale("ar");
    wrapper = mountPage();
    await flush(wrapper);

    expect(wrapper.text()).toContain("مراسي الكُتلَة الرطبة والجافّة");
    expect(wrapper.text()).not.toContain("stage1.page16.subtitleLong");
  });

  it("passes the active stage anchors, frame, and canonical realized burn into the visualizer", async () => {
    const vehicle = useVehicleStore();
    seedFrame(vehicle, 2.4);
    const stage = makeFreshStage(1);
    stage.name = "Non-default booster";
    stage.propulsion = {
      name: stage.name,
      kind: "solid",
      dry_mass_kg: 18,
      propellant_mass_kg: 7,
      solid: { nominal_thrust_N: 9000, isp_s: 250, burn_time_s: 6 },
    };
    vehicle.update({ stages: [stage] });

    wrapper = mountPage();
    await flush(wrapper);
    const visualizer = wrapper.findComponent(MassPropertiesEvolution);
    const expected = extractPropulsionFromStage(stage.propulsion, 7);

    expect(visualizer.exists()).toBe(true);
    expect(visualizer.props("stageName")).toBe("Non-default booster");
    expect(visualizer.props("bodyLengthM")).toBe(2.4);
    expect(visualizer.props("burnDurationS")).toBeCloseTo(
      expected!.burn_time_s,
      9,
    );
    expect(visualizer.props("massProperties").wet.mass_kg).toBe(25);
    expect(visualizer.props("massProperties").dry.mass_kg).toBe(18);
  });

  // -------------------------------------------------------------------
  // 2. Wet / dry mass + CG + inertia input handlers
  // -------------------------------------------------------------------
  // J-MASS-SINGLE-SOURCE (2026-06-28) — wet/dry mass are no longer
  // operator inputs on this page. They are read-only mirrors derived
  // from the active stage's propulsion (Page 1.3: dry + propellant).
  it("wet mass input is read-only and derives from the stage propulsion (dry + propellant)", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        {
          ...makeFreshStage(1),
          propulsion: {
            name: "Booster",
            kind: "solid",
            dry_mass_kg: 18,
            propellant_mass_kg: 7,
            solid: { nominal_thrust_N: 9000, isp_s: 250, burn_time_s: 6 },
          },
        },
      ],
    });
    wrapper = mountPage();
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="wet-mass-input"]',
    );
    expect(input.attributes("readonly")).toBeDefined();
    // Wet = dry (18) + propellant (7) = 25, overriding the seeded mirror.
    expect(input.element.value).toBe("25");
  });

  it("dry mass input is read-only and derives from the stage propulsion dry_mass_kg", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        {
          ...makeFreshStage(1),
          propulsion: {
            name: "Booster",
            kind: "solid",
            dry_mass_kg: 8,
            propellant_mass_kg: 3,
            solid: { nominal_thrust_N: 9000, isp_s: 250, burn_time_s: 6 },
          },
        },
      ],
    });
    wrapper = mountPage();
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="dry-mass-input"]',
    );
    expect(input.attributes("readonly")).toBeDefined();
    expect(input.element.value).toBe("8");
  });

  it("typing in wet CG input updates cg_x_m AND sets cgAuthored=true (Rule #31 Gap #4)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.cgAuthored).toBeFalsy();
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="wet-cg-input"]',
    );
    await input.setValue("0.75");
    await flush(wrapper);
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBeCloseTo(0.75, 6);
    // The cgAuthored flag flips on so Page 1.2's auto-scale knows
    // to PRESERVE this value when length changes.
    expect(vehicle.draft.cgAuthored).toBe(true);
  });

  // J-GAP3 — commit-on-change, not per-keystroke. A half-typed CG ("2"
  // on the way to "2.4") must NOT be committed to the store (and thus
  // debounce-saved + server-rejected) mid-typing. Only the finished
  // value on `change` (blur / Enter) commits.
  it("wet CG does NOT commit on raw input events (no mid-typing server rejection)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const before = vehicle.draft.massProperties!.wet.cg_x_m;
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="wet-cg-input"]',
    );
    // Intermediate keystroke "2" (on the way to "2.4").
    input.element.value = "2";
    await input.trigger("input");
    await flush(wrapper);
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBe(before);
    // Finished value + blur commits.
    input.element.value = "2.4";
    await input.trigger("change");
    await flush(wrapper);
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBeCloseTo(2.4, 6);
  });

  it("typing in dry inertia Iyy input updates inertia_kgm2[1]", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="dry-inertia-yy-input"]',
    );
    expect(input.exists()).toBe(true);
    await input.setValue("2.5");
    await flush(wrapper);
    // inertia_kgm2 is [xx, yy, zz] — yy is index 1
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      2.5,
      6,
    );
    // xx and zz untouched
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.04,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      1.1,
      6,
    );
  });

  // -------------------------------------------------------------------
  // 3. Multi-stage path — StageTabPicker + per-stage seeding
  // -------------------------------------------------------------------
  it("multi-stage: editing CG seeds per-stage massProperties with propulsion-derived mass", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    seedFrame(vehicle, 2.0);
    vehicle.setMissionClass("two-stage");
    await flush(wrapper);
    expect(vehicle.draft.stages).toHaveLength(2);
    // Mass is no longer an input here; editing CG persists the stage's
    // massProperties with mass derived from its propulsion (dry + prop).
    const cgInput = wrapper.find<HTMLInputElement>(
      '[data-testid="wet-cg-input"]',
    );
    await cgInput.setValue("0.40");
    await flush(wrapper);
    const mp0 = vehicle.draft.stages[0].massProperties!;
    expect(mp0).toBeTruthy();
    expect(mp0.wet.cg_x_m).toBeCloseTo(0.4, 6);
    const prop = vehicle.draft.stages[0].propulsion!;
    expect(mp0.dry.mass_kg).toBeCloseTo(prop.dry_mass_kg, 6);
    expect(mp0.wet.mass_kg).toBeCloseTo(
      prop.dry_mass_kg + prop.propellant_mass_kg,
      6,
    );
  });

  it("multi-stage catalog clone: stage propulsion masses unlock Aerodynamics without synthetic massProperties", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    seedFrame(vehicle, 3.6);
    vehicle.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_ph2_n",
      missionClass: "two-stage",
      stages: [catalogStage(1, 350, 400), catalogStage(2, 140, 90)],
    });
    await flush(wrapper);

    expect(vehicle.draft.stages.every((s) => s.massProperties === null)).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="stage-tab-0"]').attributes("data-authored"),
    ).toBe("true");
    expect(
      wrapper.find('[data-testid="stage-tab-1"]').attributes("data-authored"),
    ).toBe("true");
    expect(wrapper.find('[data-testid="stage-tab-0"]').text()).toContain(
      "Wet 750.0 kg",
    );
    expect(wrapper.find('[data-testid="stage-tab-1"]').text()).toContain(
      "Wet 230.0 kg",
    );
    expect(
      wrapper.findComponent({ name: "WizardFooter" }).props("canContinue"),
    ).toBe(true);
  });

  it("passive coast warhead treats zero propellant and equal wet/dry mass as complete", async () => {
    const vehicle = useVehicleStore();
    seedFrame(vehicle, 4.188);
    const booster = catalogStage(1, 199.584, 422.979);
    booster.role = "boost";
    booster.massProperties = {
      wet: {
        mass_kg: 622.563,
        cg_x_m: 2.458,
        inertia_kgm2: [13.11, 532.429, 532.428],
      },
      dry: {
        mass_kg: 199.584,
        cg_x_m: 2.029,
        inertia_kgm2: [5.289, 312.449, 312.449],
      },
    };
    const warhead = makeFreshStage(2);
    warhead.name = "warhead";
    warhead.role = "coast";
    warhead.propulsion = {
      name: "warhead",
      kind: "coast",
      dry_mass_kg: 107.217,
      propellant_mass_kg: 0,
    };
    warhead.massProperties = {
      wet: {
        mass_kg: 107.217,
        cg_x_m: 1.058,
        inertia_kgm2: [1.827, 13.738, 13.738],
      },
      dry: {
        mass_kg: 107.217,
        cg_x_m: 1.058,
        inertia_kgm2: [1.827, 13.738, 13.738],
      },
    };
    vehicle.update({
      source: "clone",
      cloneSource: "rocket_canard_warhead_raj",
      missionClass: "two-stage",
      stages: [booster, warhead],
    });

    wrapper = mountPage();
    await flush(wrapper);
    await wrapper.find('[data-testid="stage-tab-1"]').trigger("click");
    await flush(wrapper);

    expect(wrapper.find('[data-testid="propellant-warning"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="passive-stage-mass-note"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="stage-tab-1"]').attributes("data-authored"),
    ).toBe("true");
    expect(
      wrapper.findComponent({ name: "WizardFooter" }).props("canContinue"),
    ).toBe(true);
    expect(
      wrapper.find<HTMLInputElement>('[data-testid="wet-cg-input"]').element
        .value,
    ).toBe("1.058");
    expect(
      wrapper.find<HTMLInputElement>('[data-testid="wet-inertia-xx-input"]')
        .element.value,
    ).toBe("1.827");
  });

  it("multi-stage: booster (stage 0) CG edit mirrors to rocket-level massProperties", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    seedFrame(vehicle, 2.0);
    vehicle.setMissionClass("two-stage");
    await flush(wrapper);
    const cgInput = wrapper.find<HTMLInputElement>(
      '[data-testid="wet-cg-input"]',
    );
    await cgInput.setValue("0.42");
    await flush(wrapper);
    // Phase E mirror: booster's anchors also land on rocket-level so
    // legacy badges (WASM design estimator + Page 1.9 review snapshot)
    // see the same numbers.
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBeCloseTo(0.42, 6);
    expect(vehicle.draft.stages[0].massProperties!.wet.cg_x_m).toBeCloseTo(
      0.42,
      6,
    );
  });

  // J-STAGE1-CONSISTENCY.6 (2026-06-04) — Rule #36 / F30-adjacent
  // regression guard. Pre-fix `cgWarning` read directly from
  // `vehicle.draft.massProperties` (the rocket-level mirror = booster
  // for multi-stage), so when the operator switched to the sustainer
  // tab and authored a CG that exceeded body length the warning
  // never appeared — the operator broke the invariant in silence.
  // Post-fix `cgWarning` reads `mp.value` (the same tab-aware
  // computed the inputs use), so it follows the active tab.
  it("multi-stage: cgWarning follows active stage tab (Rule #36 fix)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Short body — easy to exceed with sustainer CG.
    seedFrame(vehicle, 0.5);
    vehicle.setMissionClass("two-stage");
    await flush(wrapper);

    // Booster (stage 0, active by default): set wet/dry CG WITHIN body
    // length. No warning expected.
    await wrapper
      .find<HTMLInputElement>('[data-testid="wet-cg-input"]')
      .setValue("0.30");
    await wrapper
      .find<HTMLInputElement>('[data-testid="dry-cg-input"]')
      .setValue("0.25");
    await flush(wrapper);
    expect(
      wrapper.find('[data-testid="cg-warning"]').exists(),
      "no warning while active tab (booster) CG within body length",
    ).toBe(false);

    // Switch to sustainer tab via the live StageTabPicker click.
    const sustainerTab = wrapper.find('[data-testid="stage-tab-1"]');
    expect(sustainerTab.exists(), "sustainer tab present in multi-stage").toBe(
      true,
    );
    await sustainerTab.trigger("click");
    await flush(wrapper);

    // Now author sustainer's wet CG to EXCEED body length (0.50 m).
    // Pre-fix: the warning would not appear because `cgWarning` read
    // booster's CG (0.30 m, well within). Post-fix: it reads
    // mp.value = stage 1's massProperties which now has wet.cg_x_m
    // > body length, so the banner renders.
    await wrapper
      .find<HTMLInputElement>('[data-testid="wet-cg-input"]')
      .setValue("0.90");
    await flush(wrapper);

    const banner = wrapper.find('[data-testid="cg-warning"]');
    expect(
      banner.exists(),
      "cgWarning must follow the active tab — sustainer CG > body length",
    ).toBe(true);
    expect(banner.text()).toContain("Wet CG");
    expect(banner.text()).toContain("0.900");
    expect(banner.text()).toContain("0.500");

    // Switch back to booster — sustainer's bad CG must NOT carry over
    // into the warning (proves the warning is tab-scoped both ways).
    await wrapper.find('[data-testid="stage-tab-0"]').trigger("click");
    await flush(wrapper);
    expect(
      wrapper.find('[data-testid="cg-warning"]').exists(),
      "switching back to booster (whose CG is within body length) hides the warning",
    ).toBe(false);
  });

  // -------------------------------------------------------------------
  // 4. Signed-draft guard (Rule #11 invariant + Rule #31 Gap C)
  // -------------------------------------------------------------------
  it("signed-draft: every mass input is disabled (a11y closure)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Fake signing by setting signedAt via the store's internal ref
    // (production path is signDraftServer; this test simulates the
    // resulting frozen state).
    (vehicle as unknown as { signedAt: string | null }).signedAt =
      "2026-06-03T12:00:00Z";
    await flush(wrapper);
    expect(wrapper.find('[data-testid="mass-readonly-notice"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="mass-readonly-surface"]').attributes("class"),
    ).toContain("outline-warning/35");
    const inputs = [
      '[data-testid="wet-mass-input"]',
      '[data-testid="dry-mass-input"]',
      '[data-testid="wet-cg-input"]',
      '[data-testid="dry-cg-input"]',
      '[data-testid="wet-inertia-xx-input"]',
      '[data-testid="dry-inertia-xx-input"]',
    ];
    for (const sel of inputs) {
      const input = wrapper.find<HTMLInputElement>(sel);
      expect(input.exists()).toBe(true);
      expect(input.attributes("disabled")).toBeDefined();
      expect(input.attributes("class")).toContain("disabled:border-warning/35");
      expect(input.attributes("class")).not.toMatch(/disabled:opacity-/);
    }
  });

  it("signed-draft + null massProperties: page mounts in empty state, init button is disabled (Rule #11)", async () => {
    // J-R7.RULE94.BLANK Phase C — pre-fix the test asserted the
    // watchEffect bootstrap respected the signed-draft guard. Post-fix
    // the watchEffect is gone, so the equivalent invariant is: a signed
    // draft with null massProperties mounts in the empty state, and the
    // init button is `:disabled="isSigned"`. The store invariant
    // (massProperties stays null until the operator explicitly acts)
    // is preserved.
    //
    // Note on order: the outer `beforeEach` seeds massProperties via
    // the public `update()` API. We MUST clear it BEFORE flipping
    // signedAt — once signedAt is truthy, `update()` early-returns and
    // the seed survives. Then we set signedAt directly to bypass the
    // guard (the test impersonates a "signed after seed" scenario).
    const vehicle = useVehicleStore();
    vehicle.update({ massProperties: null });
    (vehicle as unknown as { signedAt: string | null }).signedAt =
      "2026-06-03T12:00:00Z";
    wrapper = mountPage();
    await flush(wrapper);
    expect(vehicle.draft.massProperties).toBeNull();
    // Empty state visible.
    expect(wrapper.find('[data-testid="mass-empty-state"]').exists()).toBe(
      true,
    );
    // Init button disabled (signed-draft guard at the Vue layer +
    // belt-and-braces store-layer guard inside vehicle.update).
    const initBtn = wrapper.find<HTMLButtonElement>(
      '[data-testid="mass-init-button"]',
    );
    expect(initBtn.exists()).toBe(true);
    expect(initBtn.attributes("disabled")).toBeDefined();
  });

  // -------------------------------------------------------------------
  // 5. Live derived readouts (propellant fraction, cg shift)
  // -------------------------------------------------------------------
  it("propellant mass derives from the stage propulsion (wet - dry)", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      stages: [
        {
          ...makeFreshStage(1),
          propulsion: {
            name: "Booster",
            kind: "solid",
            dry_mass_kg: 12,
            propellant_mass_kg: 8,
            solid: { nominal_thrust_N: 9000, isp_s: 250, burn_time_s: 6 },
          },
        },
      ],
    });
    wrapper = mountPage();
    await flush(wrapper);
    // Derived wet (20) - dry (12) = 8.00 kg propellant shown in the KPI.
    expect(wrapper.text()).toContain("8.00");
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE94.BLANK Phase C — empty state on blank massProperties
// ---------------------------------------------------------------------------
describe("Page16Mass.vue — Rule #94 BLANK empty state (no silent defaults)", () => {
  function mountBlank(): VueWrapper {
    const vehicle = useVehicleStore();
    vehicle.draft.massProperties = null;
    return mountPage();
  }

  it("mounts on a blank draft with the empty state visible + no silent default writes", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.massProperties).toBeNull();
    expect(wrapperLocal.find('[data-testid="mass-empty-state"]').exists()).toBe(
      true,
    );
    expect(wrapperLocal.find('[data-testid="mass-init-button"]').exists()).toBe(
      true,
    );
    // Body inputs absent — no fake "12.5 kg" rendered before the operator authors.
    expect(wrapperLocal.find('[data-testid="wet-mass-input"]').exists()).toBe(
      false,
    );
    wrapperLocal.unmount();
  });

  it("clicking the init button writes defaultStageMass + reveals the body inputs", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    await wrapperLocal
      .find('[data-testid="mass-init-button"]')
      .trigger("click");
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.massProperties).not.toBeNull();
    expect(wrapperLocal.find('[data-testid="wet-mass-input"]').exists()).toBe(
      true,
    );
    // The factory writes the same defaultStageMass(0) the pre-fix
    // watchEffect used (legacy 12.5 / 11.1) — explicit operator intent
    // now writes those values instead of silent seeding.
    expect(vehicle.draft.massProperties!.wet.mass_kg).toBeCloseTo(12.5, 6);
    wrapperLocal.unmount();
  });
});
