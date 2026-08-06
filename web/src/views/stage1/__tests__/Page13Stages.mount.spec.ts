// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.7.5.24 — First component-mount test in the JIHAD codebase.
//
// Pre-J-R7.7.5.24 every Page13 spec in `web/src/views/stage1/__tests__/`
// was a *source-text grep* (read the .vue file from disk, regex over
// the string). The audit (Rule #5) called this out as a "Mission
// Journey Test = zero" gap: no test actually mounted the component,
// exercised its DOM, or asserted that user interactions wired through
// to the store.
//
// This spec installs `@vue/test-utils` + `jsdom` and mounts
// `Page13Stages.vue` for real:
//
//   1. Renders with `useVehicleStore` providing the draft.
//   2. Default state: 1 booster stage card, "Add stage" enabled,
//      canard panel NOT rendered, propulsion composer pane present.
//   3. Operator clicks "Add stage" → store grows to 2 stages →
//      second card renders with the auto-generated "Sustainer" name.
//   4. Operator clicks "Canard" on stage 1 → setFinLocation auto-
//      seeds `canardGeom` → canard panel renders with 6 inputs.
//   5. Operator types into canard root chord input → patchCanardField
//      writes to `vehicle.draft.stages[0].canardGeom.root_chord_m`.
//   6. Operator clicks the trash icon on stage 2 → removeStage
//      → store shrinks back to 1 stage.
//   7. Move up/down arrows reorder via moveStage + reindex.
//
// This is the canonical pattern for the rest of the wizard pages
// (Page10Entry, Page11MissionClass, ...) to follow when their first
// mount specs land.
//
// @req SR-MISSION-JOURNEY-001 Rule #5
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page13Stages from "@/views/stage1/Page13Stages.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { makeFreshStage } from "@/types/vehicle";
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
  // J-R7.RULE94.BLANK Phase C (2026-06-07) — pre-fix Page13Stages ran a
  // watchEffect that silently inserted `[makeFreshStage(1)]` on the first
  // mount of a blank wizard. Post-fix the operator must click "Add first
  // stage" explicitly. The existing test suite covers add / remove / move
  // / patch handlers + the propulsion composer; this seed keeps that
  // scope working by inserting the first stage directly via the public
  // store API. A dedicated `empty state` describe below pins the new
  // blank-draft contract.
  //
  // Rule #23 — the seed factory matches what the post-fix
  // `addFirstStage()` helper inside the page calls (`makeFreshStage(1)`),
  // so the post-condition matches the pre-fix watchEffect bootstrap.
  const vehicle = useVehicleStore();
  vehicle.update({ stages: [makeFreshStage(1)] });
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function mountPage(opts: { signed?: boolean } = {}): VueWrapper {
  const w = mount(Page13Stages, {
    global: {
      provide: { wizardSigned: ref(opts.signed ?? false) },
      // Stub heavy children so the test stays focused on Page13 itself.
      // `WizardFooter` makes async route calls; `PropulsionComposerPane`
      // mounts its own debounced API client. Their integration is
      // covered by separate specs.
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="wizard-footer-stub" />',
          props: ["canContinue"],
        },
        PropulsionComposerPane: {
          name: "PropulsionComposerPane",
          template: '<div data-testid="propulsion-composer-stub" />',
          props: ["initialStages", "initialPayloadMassKg"],
          emits: ["update:stages", "previewState"],
        },
        // J-CAT-DOMAIN-SPLIT — the propulsion-only catalog panel makes
        // an async fetchAeroStatus call on mount; stubbing it keeps the
        // test focused on Page13 wiring (panel itself is covered by
        // catalog_data_status_panel.spec.ts).
        CatalogDataStatusPanel: {
          name: "CatalogDataStatusPanel",
          template:
            '<div data-testid="catalog-status-stub" :data-kinds="(kinds||[]).join(\',\')" />',
          props: ["cloneSource", "kinds"],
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

// ---------------------------------------------------------------------------
// 1. Initial render — default state
// ---------------------------------------------------------------------------
describe("Page13Stages.vue — component mount (Rule #5 founding spec)", () => {
  // J-R7.RULE94.BLANK Phase C — pre-fix this test verified the watchEffect
  // bootstrap; post-fix the bootstrap is gone (the operator clicks "Add
  // first stage" explicitly). The `beforeEach` above seeds the SAME
  // factory (`makeFreshStage(1)`) the post-fix `addFirstStage()` calls,
  // so the body renders. A separate `empty state` describe block below
  // pins the blank-draft contract.
  it("renders one booster card when the stages array is populated (operator already added first stage)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.stages).toHaveLength(1);
    expect(vehicle.draft.stages[0].name).toBe("Booster");
    expect(vehicle.draft.stages[0].finLocation).toBe("tail");
    expect(vehicle.draft.stages[0].canardGeom).toBeUndefined();
    // DOM check: heading + at least one stage card present.
    expect(wrapper.text()).toContain("Stages.");
    expect(wrapper.text()).toContain("ST 01");
  });

  it("renders propulsion composer + footer stubs", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    // J-R7.11.0 added `data-testid="page13-propulsion-composer"` on the
    // `<PropulsionComposerPane>` usage; that fallthrough attr OVERRIDES the
    // stub's own `data-testid`, so the live composer testid (not the stub's)
    // is what surfaces. Assert the composer + its section + the footer stub.
    expect(
      wrapper.find('[data-testid="page13-propulsion-composer"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="wizard-footer-stub"]').exists()).toBe(
      true,
    );
    // Section testid from the Vue template.
    expect(
      wrapper
        .find('[data-testid="page13-propulsion-composer-section"]')
        .exists(),
    ).toBe(true);
    expect(
      wrapper
        .get('[data-testid="page13-propulsion-composer-section"]')
        .classes(),
    ).toEqual(
      expect.arrayContaining(["min-w-0", "max-w-full", "overflow-x-hidden"]),
    );
    expect(
      wrapper.get('[data-testid="page13-stages-edit-fieldset"]').classes(),
    ).toEqual(
      expect.arrayContaining(["min-w-0", "max-w-full", "overflow-x-hidden"]),
    );
  });

  it("does not render separation controls for a single-stage vehicle", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      missionClass: "single-stage",
      stages: [makeFreshStage(1)],
    });

    wrapper = mountPage();
    await flush(wrapper);

    expect(
      wrapper.find('[data-testid="stage-0-separation-delay"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="stage-0-separation-summary"]').exists()).toBe(false);
    expect(wrapper.find("#stage-0-sep").exists()).toBe(false);
  });

  it("shows physical separation topology without logical timing", async () => {
    const vehicle = useVehicleStore();
    const booster = makeFreshStage(1);
    booster.separationMode = "cold";
    vehicle.update({
      missionClass: "two-stage",
      stages: [booster, makeFreshStage(2)],
    });

    wrapper = mountPage();
    await flush(wrapper);

    const card = wrapper.get('[data-testid="stage-0-separation-summary"]');
    expect(card.text()).toContain("Stage separation");
    expect(card.text()).toContain("Vehicle config");
    expect(wrapper.find("#stage-0-sep").exists()).toBe(false);
    expect(
      wrapper.get<HTMLSelectElement>('[data-testid="stage-0-separation-mode"]')
        .element.value,
    ).toBe("cold");
    expect(wrapper.find("#stage-1-sep").exists()).toBe(false);
    expect(wrapper.text()).toContain("No separation time is stored in Vehicle Design");
  });

  it("renders the localized long subtitle instead of the raw subtitleLong key", async () => {
    wrapper = mountPage();
    await flush(wrapper);

    expect(wrapper.text()).toContain("Define each stage's propulsion");
    expect(wrapper.text()).not.toContain("stage1.page13.subtitleLong");

    wrapper.unmount();
    wrapper = null;
    useI18n().setLocale("ar");
    wrapper = mountPage();
    await flush(wrapper);

    expect(wrapper.text()).toContain("حَدِّد دَفع كلّ مرحلة");
    expect(wrapper.text()).not.toContain("stage1.page13.subtitleLong");
  });

  it("canard panel is NOT rendered on default tail layout", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    expect(wrapper.find('[data-testid="stage-0-canard-panel"]').exists()).toBe(
      false,
    );
  });

  // ---------------------------------------------------------------------
  // 2. Add stage interaction
  // ---------------------------------------------------------------------
  it('clicking "Add stage" grows the store from 1 → 2 stages', async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // J-R7.7.5.x — "Add stage" is gated on a multi-stage mission class
    // (count lives on Page 1.1, stages on Page 1.3 — the two pages don't
    // fight). Set it so the button is visible + enabled (canAddStage).
    vehicle.update({ missionClass: "multi-stage" });
    await flush(wrapper);
    expect(vehicle.draft.stages).toHaveLength(1);
    const addBtn = wrapper.find('[data-testid="add-stage-button"]');
    expect(addBtn.exists()).toBe(true);
    expect(addBtn.attributes("disabled")).toBeUndefined();
    await addBtn.trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages).toHaveLength(2);
    expect(vehicle.draft.stages[1].name).toBe("Sustainer");
    expect(vehicle.draft.stages[1].finLocation).toBe("tail");
    // DOM: second card rendered. Name lives on an <input value=...>
    // so it's an attribute, not a text node — assert via the input.
    expect(wrapper.text()).toContain("ST 02");
    const nameInputs = wrapper.findAll<HTMLInputElement>('input[type="text"]');
    const inputValues = nameInputs.map((i) => i.element.value);
    expect(inputValues).toContain("Sustainer");
  });

  // ---------------------------------------------------------------------
  // 3. Fin-location switch + canard auto-seed
  // ---------------------------------------------------------------------
  it("clicking Canard auto-seeds canardGeom and renders the canard panel", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Pre-seed the frame so freshCanardGeom has non-zero refs.
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
    });
    await flush(wrapper);
    const canardBtn = wrapper.find(
      '[data-testid="stage-0-fin-location-canard"]',
    );
    expect(canardBtn.exists()).toBe(true);
    await canardBtn.trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages[0].finLocation).toBe("canard");
    const cg = vehicle.draft.stages[0].canardGeom;
    expect(cg).toBeTruthy();
    expect(cg!.root_chord_m).toBeGreaterThan(0);
    expect(cg!.span_m).toBeGreaterThan(0);
    expect(cg!.sweep_deg).toBe(25);
    // DOM: panel + 6 input testids visible.
    expect(wrapper.find('[data-testid="stage-0-canard-panel"]').exists()).toBe(
      true,
    );
    for (const field of [
      "root_chord",
      "tip_chord",
      "span",
      "sweep",
      "thickness",
      "position",
    ]) {
      expect(
        wrapper.find(`[data-testid="stage-0-canard-${field}"]`).exists(),
      ).toBe(true);
    }
  });

  it("shows one continuous fin set across canard and tail configurations", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      missionClass: "two-stage",
      stages: [
        {
          ...makeFreshStage(1),
          name: "Booster",
          finLocation: "canard",
          finSetId: "warhead_control_fins",
        },
        {
          ...makeFreshStage(2),
          name: "Warhead",
          finLocation: "tail",
          finSetId: "warhead_control_fins",
        },
      ],
    });

    wrapper = mountPage();
    await flush(wrapper);

    const summary = wrapper.find('[data-testid="shared-fin-set-summary"]');
    expect(summary.exists()).toBe(true);
    expect(summary.text()).toContain("warhead_control_fins");
    expect(summary.text()).toContain("Booster · Canard");
    expect(summary.text()).toContain("Warhead · Tail");
    expect(summary.text()).toContain("one physical set");

    const secondId = wrapper.find<HTMLInputElement>(
      '[data-testid="stage-1-fin-set-id"]',
    );
    await secondId.setValue("separate tail set");
    await secondId.trigger("change");
    await flush(wrapper);
    expect(vehicle.draft.stages[1].finSetId).toBe("separate_tail_set");
    expect(
      wrapper.find('[data-testid="shared-fin-set-summary"]').exists(),
    ).toBe(false);
  });

  it("typing into root chord input updates the store via patchCanardField", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
    });
    await wrapper
      .find('[data-testid="stage-0-fin-location-canard"]')
      .trigger("click");
    await flush(wrapper);
    const rootInput = wrapper.find<HTMLInputElement>(
      '[data-testid="stage-0-canard-root_chord"]',
    );
    // Set value + dispatch 'input' so v-on:input fires the handler.
    await rootInput.setValue("0.123");
    await flush(wrapper);
    expect(vehicle.draft.stages[0].canardGeom!.root_chord_m).toBeCloseTo(
      0.123,
      6,
    );
  });

  it("toggling tail → canard → tail preserves canardGeom on the draft", async () => {
    // Defensive: the wizard's setFinLocation keeps the dimensions when
    // the operator toggles back so they're not lost on accidental
    // double-click. The canard panel becomes hidden but the data
    // survives (only the active layout governs runtime / signed YAML).
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      frame: {
        length_m: 1.5,
        diameter_m: 0.155,
        finenessRatio: 9.677,
        wallThicknessMm: 3.0,
      },
    });
    await wrapper
      .find('[data-testid="stage-0-fin-location-canard"]')
      .trigger("click");
    await flush(wrapper);
    const seeded = vehicle.draft.stages[0].canardGeom;
    expect(seeded).toBeTruthy();
    await wrapper
      .find('[data-testid="stage-0-fin-location-tail"]')
      .trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages[0].finLocation).toBe("tail");
    expect(vehicle.draft.stages[0].canardGeom).toEqual(seeded);
    expect(wrapper.find('[data-testid="stage-0-canard-panel"]').exists()).toBe(
      false,
    );
  });

  // ---------------------------------------------------------------------
  // 4. Remove + move
  // ---------------------------------------------------------------------
  it("removeStage shrinks the store when above the mission-class floor", async () => {
    // J-R7.31.30 — `canRemoveStage` enforces the canonical mission-class
    // floor: multi-stage = 3 stages minimum. "Add stage" itself requires
    // multi-stage (canAddStage), so the only way to exercise removal is to
    // grow ABOVE the floor (1 → 4) and remove back to it (4 → 3). The old
    // "shrink back to 1" assertion is impossible under the floor rules.
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({ missionClass: "multi-stage" }); // floor 3 + unlocks Add
    await flush(wrapper);
    for (let i = 0; i < 3; i++) {
      await wrapper.find('[data-testid="add-stage-button"]').trigger("click");
      await flush(wrapper);
    }
    expect(vehicle.draft.stages).toHaveLength(4);
    // Count (4) > floor (3) ⇒ removal is allowed. Click the last (non-
    // booster) stage's trash; it must be enabled.
    const trashBtns = wrapper.findAll('button[aria-label*="Remove"]');
    expect(trashBtns.length).toBe(4);
    const lastTrash = trashBtns[trashBtns.length - 1];
    expect(lastTrash.attributes("disabled")).toBeUndefined();
    await lastTrash.trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages).toHaveLength(3);
  });

  it("move-up arrow swaps two stages and reindexes", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({ missionClass: "multi-stage" }); // unlock "Add stage"
    await flush(wrapper);
    await wrapper.find('[data-testid="add-stage-button"]').trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages.map((s) => s.name)).toEqual([
      "Booster",
      "Sustainer",
    ]);
    expect(vehicle.draft.stages.map((s) => s.index)).toEqual([1, 2]);
    // The Sustainer's "Move up" button.
    const upBtns = wrapper.findAll('button[aria-label*="up"]');
    const sustainerUp = upBtns.find((b) =>
      b.attributes("aria-label")?.includes("Sustainer"),
    );
    expect(sustainerUp).toBeTruthy();
    await sustainerUp!.trigger("click");
    await flush(wrapper);
    // Names swapped, indexes reassigned via reindex.
    expect(vehicle.draft.stages.map((s) => s.name)).toEqual([
      "Sustainer",
      "Booster",
    ]);
    expect(vehicle.draft.stages.map((s) => s.index)).toEqual([1, 2]);
  });

  it("wizardSigned disables editing with a visible read-only notice but no dimming", async () => {
    wrapper = mountPage({ signed: true });
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({ missionClass: "multi-stage" });
    await flush(wrapper);

    const fieldset = wrapper.find(
      '[data-testid="page13-stages-edit-fieldset"]',
    );
    expect(fieldset.attributes("disabled")).toBeDefined();
    expect(fieldset.attributes("class") ?? "").not.toContain("opacity-");
    expect(fieldset.attributes("class") ?? "").toContain("outline-warning");
    const notice = wrapper.find('[data-testid="page13-readonly-notice"]');
    expect(notice.exists()).toBe(true);
    expect(notice.text()).toContain("Read-only");

    await wrapper.find('[data-testid="add-stage-button"]').trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages).toHaveLength(1);

    await wrapper
      .find('[data-testid="stage-0-fin-location-canard"]')
      .trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.stages[0].finLocation).toBe("tail");
    expect(vehicle.draft.stages[0].canardGeom).toBeUndefined();
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE94.BLANK Phase C — empty state on blank stages array
// ---------------------------------------------------------------------------
describe("Page13Stages.vue — Rule #94 BLANK empty state (no silent first stage)", () => {
  function mountBlank(): VueWrapper {
    // Skip the beforeEach seed — explicitly clear stages so the page
    // mounts in its empty-state branch.
    const vehicle = useVehicleStore();
    vehicle.update({ stages: [] });
    return mountPage();
  }

  it("mounts on an empty stages array with the empty state visible + no silent first-stage insert", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.stages).toHaveLength(0);
    expect(
      wrapperLocal.find('[data-testid="stages-empty-state"]').exists(),
    ).toBe(true);
    expect(
      wrapperLocal.find('[data-testid="stages-add-first-button"]').exists(),
    ).toBe(true);
    // Stage cards must be absent — no fake `Booster` row in the DOM.
    expect(wrapperLocal.text()).not.toContain("ST 01");
    expect(wrapperLocal.text()).not.toContain("Ignition and separation timeline");
    wrapperLocal.unmount();
  });

  it('clicking the "Add first stage" button writes makeFreshStage(1) + reveals the stage card', async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    await wrapperLocal
      .find('[data-testid="stages-add-first-button"]')
      .trigger("click");
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.stages).toHaveLength(1);
    expect(vehicle.draft.stages[0].name).toBe("Booster");
    expect(wrapperLocal.text()).toContain("ST 01");
    wrapperLocal.unmount();
  });
});

// ---------------------------------------------------------------------------
// J-CAT-DOMAIN-SPLIT — propulsion catalog panel mounts with thrust_curve
//
// Pre-fix the thrust_curve CSV row lived under Page 1.5 (Aerodynamics)
// alongside 6 aero kinds — a §54-class UX taxonomy error: the operator
// authoring thrust + Isp on Page 1.3 had no signal that the catalog
// thrust trace had been loaded, and the aero page surfaced a row that
// had nothing to do with aerodynamic coefficients.
//
// Post-fix Page 1.3 mounts CatalogDataStatusPanel with
// `kinds=['thrust_curve']`; Page 1.5 mounts the same component with the
// 6 aero kinds. This spec pins the Page 1.3 side — the panel-filtering
// itself is covered by catalog_data_status_panel.spec.ts.
// ---------------------------------------------------------------------------
describe("Page13Stages.vue — J-CAT-DOMAIN-SPLIT propulsion catalog panel", () => {
  function enterCatalogReferenceMode(): void {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "sc-ref",
      name: "Catalog reference",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };
    // Catalog-reference always carries a catalog origin (hydration sets
    // library-clone). The panel now gates on that lineage (Rule #103), so the
    // realistic seed sets it explicitly.
    useVehicleStore().update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-07-05T00:00:00Z",
      },
    });
  }

  it('renders the propulsion catalog panel with kinds=["thrust_curve"]', async () => {
    enterCatalogReferenceMode();
    wrapper = mountPage();
    await flush(wrapper);
    const panel = wrapper.find(
      '[data-testid="page13-propulsion-catalog-panel"]',
    );
    expect(panel.exists()).toBe(true);
    // The stub mirrors its `kinds` prop into a `data-kinds` attribute
    // so we can assert Page 1.3 wired the propulsion-only filter.
    expect(panel.attributes("data-kinds")).toBe("thrust_curve");
  });

  it("does NOT surface any aero-coefficient kind on Page 1.3", async () => {
    enterCatalogReferenceMode();
    wrapper = mountPage();
    await flush(wrapper);
    const panel = wrapper.find(
      '[data-testid="page13-propulsion-catalog-panel"]',
    );
    const kinds = (panel.attributes("data-kinds") ?? "").split(",");
    // The 6 aero kinds owned by Page 1.5 must not leak into the
    // propulsion panel — anti-regression against the §54 mix.
    for (const aeroKind of [
      "aero_coeffs",
      "damping_coeffs",
      "roll_aero",
      "ca_3d_motor_on",
      "ca_3d_motor_off",
      "fin_deflection",
      "fin_deflection_drag",
      "launcher_support_caa",
    ]) {
      expect(kinds).not.toContain(aeroKind);
    }
  });

  it("surfaces catalog UI after fork (library-clone lineage) in every mode", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      source: "clone",
      cloneSource: "Qabthah1",
      physicsLineage: {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-07-05T00:00:00Z",
      },
    });

    wrapper = mountPage();
    await flush(wrapper);

    // Rule #103 — propulsion catalog readiness is a domain fact; a
    // library-clone fork surfaces it in every mode (not catalog-reference only).
    expect(
      wrapper.find('[data-testid="page13-propulsion-catalog-panel"]').exists(),
    ).toBe(true);
  });
});
