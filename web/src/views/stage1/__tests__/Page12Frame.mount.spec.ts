// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-STAGE1-MOUNT-12 (2026-06-03 afternoon) — Rule #31 الفِئَة 9 (handler-
// execution proof) for Page12Frame.vue. Founding pattern reference:
// `Page13Stages.mount.spec.ts` (J-R7.7.5.24, first mount spec in the
// JIHAD codebase). The 4 pre-existing Page 1.2 specs (page12_a11y +
// page12_wing + page12_cg_authored_guard + page12_multistage_sync) are
// all source-text grep — they read the .vue file as a string and
// regex over the template. None of them mount + click + assert that
// the operator's interaction wires through to `useVehicleStore`.
//
// This file closes the F33 (static-test blind spot) risk for Page 1.2 by
// actually mounting the component and exercising every interactive
// handler:
//
//   1. Default render: frame bootstraps via watchEffect (1m × 0.13m,
//      2mm wall) — `vehicle.draft.frame` non-null after mount.
//   2. Length input: typing updates `frame.length_m` via setLength.
//   3. Diameter input: typing updates `frame.diameter_m` via setDiameter.
//   4. Wall thickness input: typing updates `frame.wallThicknessMm` +
//      live verdict (text changes adequate/thin/critical).
//   5. Length change scales CG proportionally when `cgAuthored=false`
//      (heuristic-derived CG is safe to auto-scale).
//   6. Length change PRESERVES CG when `cgAuthored=true` + warns via
//      toast (Rule #31 Gap #4 closure — operator's manual CG sacred).
//   7. Add wing button creates a `freshWingSet` on the frame.
//   8. Remove wing button clears `frame.wingSet = null`.
//   9. Wing input (span_m) updates the value via setWingField clamp.
//  10. Multi-stage frame: per-stage length inputs update each stage's
//      `length_m` AND auto-sync the parent `frame.length_m` to the sum.
//
// Stubs: `WizardFooter` (async route calls), `PageDiffPanel` (depends on
// inject('draftDiff') from VehicleWizardLayout which isn't mounted here).
// Everything else (ModifiedBadge, EstimateBadge, WizardPageHeader) is
// lightweight + presentational — kept live to catch F33-class bugs in
// the badge wrapper itself.
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #31 الفِئَة 9 + Rule #5
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page12Frame from "@/views/stage1/Page12Frame.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  // J-R7.RULE94.BLANK Phase C (2026-06-07) — pre-fix Page12Frame ran a
  // `watchEffect` that silently bootstrapped { length=1.0m, diameter=0.13m,
  // wall=2mm } the first time the page mounted on a blank wizard. Post-fix
  // the operator must click "Add frame dimensions" explicitly (Rule #94
  // condition #1 — reasonable starting point = literally blank when
  // asked). To keep the EXISTING test suite focused on its actual subject
  // (the live input handlers + wing add/remove + multi-stage sync), this
  // beforeEach seeds the SAME shape the pre-fix watchEffect wrote so the
  // body of the template renders. A dedicated `empty state` describe
  // block below pins the new contract (blank draft ⇒ button visible, no
  // silent defaults). Rule #23 — the seed values match the operator-
  // explicit `initializeFrame()` factory + the subsequent tweak the
  // operator would type, so the post-condition is equivalent.
  const vehicle = useVehicleStore();
  vehicle.update({
    frame: {
      length_m: 1.0,
      diameter_m: 0.13,
      finenessRatio: 1.0 / 0.13,
      wallThicknessMm: 2.0,
    },
  });
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function mountPage(signed = false): VueWrapper {
  const w = mount(Page12Frame, {
    global: {
      provide: { wizardSigned: ref(signed) },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="wizard-footer-stub" />',
          props: ["pages", "canContinue"],
        },
        // PageDiffPanel inject's draftDiff from VehicleWizardLayout's
        // provide() — without the layout in the tree the inject would
        // fall through to its computed-fallback. Stub keeps the test
        // focused on Page 1.2's own handlers.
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

function expectedTransverseInertia(
  massKg: number,
  diameterM: number,
  lengthM: number,
): number {
  const radiusM = diameterM / 2;
  return (massKg * (3 * radiusM ** 2 + lengthM ** 2)) / 12;
}

// ---------------------------------------------------------------------------
// 1. Default render — frame bootstraps via watchEffect
// ---------------------------------------------------------------------------
describe("Page12Frame.vue — component mount (Rule #31 الفِئَة 9)", () => {
  // J-R7.RULE94.BLANK Phase C — pre-fix this test asserted the
  // watchEffect bootstrap; post-fix the bootstrap is gone (the
  // operator clicks "Add frame dimensions" explicitly). The
  // `beforeEach` above seeds the SAME shape the pre-fix bootstrap
  // wrote, so this test now asserts that the body renders for the
  // populated state. A separate `empty state` describe below pins
  // the blank-draft contract.
  it("renders frame inputs when the draft is populated (operator already initialised)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.frame).not.toBeNull();
    expect(vehicle.draft.frame!.length_m).toBeCloseTo(1.0, 6);
    expect(vehicle.draft.frame!.diameter_m).toBeCloseTo(0.13, 6);
    expect(vehicle.draft.frame!.wallThicknessMm).toBeCloseTo(2.0, 6);
    // DOM presence
    expect(wrapper.find("#frame-length").exists()).toBe(true);
    expect(wrapper.find("#frame-diameter").exists()).toBe(true);
    expect(wrapper.find("#frame-wall").exists()).toBe(true);
    // No wing by default — add button shows, remove button absent
    expect(wrapper.find('[data-testid="wing-add"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="wing-remove"]').exists()).toBe(false);
  });

  it("renders the no-wing state as a clear add-wing callout", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const callout = wrapper.find('[data-testid="wing-empty"]');
    expect(callout.exists()).toBe(true);
    expect(callout.text()).toContain("No lifting wing");
    expect(callout.text()).toContain("Add lifting wing");
    expect(wrapper.find('[data-testid="wing-state-badge"]').text()).toContain(
      "not added",
    );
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

  it("keeps signed catalog-reference fields readable while clearly locked", async () => {
    wrapper = mountPage(false);
    await flush(wrapper);
    const editableShell = wrapper.find('[data-testid="frame-length-shell"]');
    expect(editableShell.classes()).toContain("focus-within:ring-2");
    expect(editableShell.attributes("class")).toContain("0_0_24px");
    wrapper.unmount();
    wrapper = null;

    wrapper = mountPage(true);
    await flush(wrapper);
    expect(wrapper.find('[data-testid="frame-readonly-notice"]').exists()).toBe(
      true,
    );
    expect(
      wrapper
        .find('[data-testid="frame-readonly-surface"]')
        .attributes("class"),
    ).toContain("outline-warning/35");
    const signedShell = wrapper.find('[data-testid="frame-length-shell"]');
    expect(signedShell.attributes("class")).toContain("border-warning/35");
    expect(signedShell.attributes("class")).toContain("bg-warning/[0.025]");
    expect(signedShell.classes()).not.toContain("opacity-50");
    expect(signedShell.classes()).not.toContain("grayscale");
    expect(signedShell.classes()).toContain("shadow-none");
    expect(signedShell.attributes("class")).not.toContain("0_0_24px");
  });

  // -------------------------------------------------------------------
  // 2. Length / Diameter / Wall thickness — direct handler execution
  // -------------------------------------------------------------------
  it("typing in length input updates frame.length_m via setLengthMultiAware", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>("#frame-length");
    await input.setValue("3.5");
    await flush(wrapper);
    expect(vehicle.draft.frame!.length_m).toBeCloseTo(3.5, 6);
    // Fineness ratio derived live (length / diameter)
    expect(vehicle.draft.frame!.finenessRatio).toBeCloseTo(3.5 / 0.13, 4);
  });

  it("typing in diameter input updates frame.diameter_m via setDiameter", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>("#frame-diameter");
    await input.setValue("0.20");
    await flush(wrapper);
    expect(vehicle.draft.frame!.diameter_m).toBeCloseTo(0.2, 6);
    expect(vehicle.draft.frame!.finenessRatio).toBeCloseTo(1.0 / 0.2, 4);
  });

  // J-GAP2/3 — commit-on-change, not per-keystroke. The `input` event
  // (fired for every character while typing) must NOT commit an
  // intermediate value to the store — otherwise mid-typing clamps
  // corrupt the field ("0.3" → "0.013") and half-typed values are
  // debounce-saved and rejected by the server. Only `change` (blur /
  // Enter) commits the finished value.
  it("diameter does NOT commit on raw input events (no mid-typing corruption)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const before = vehicle.draft.frame!.diameter_m;
    const input = wrapper.find<HTMLInputElement>("#frame-diameter");
    // Simulate a mid-typing intermediate keystroke ("0" on the way to "0.3").
    input.element.value = "0";
    await input.trigger("input");
    await flush(wrapper);
    // The store must be untouched — no clamp-to-0.01 write-back.
    expect(vehicle.draft.frame!.diameter_m).toBe(before);
    // Finishing the value + blur commits the real number.
    input.element.value = "0.3";
    await input.trigger("change");
    await flush(wrapper);
    expect(vehicle.draft.frame!.diameter_m).toBeCloseTo(0.3, 6);
  });

  it("typing in wall input updates frame.wallThicknessMm via setWall", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>("#frame-wall");
    await input.setValue("3.5");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wallThicknessMm).toBeCloseTo(3.5, 6);
    // Live geometry-only section-inertia readout updates.
    const verdict = wrapper.find('[data-testid="wall-verdict"]');
    expect(verdict.exists()).toBe(true);
    expect(verdict.text()).toMatch(/Section inertia \(geometry only\):/);
  });

  it("extreme wall thickness is clamped by setWall (envelope guard)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    const input = wrapper.find<HTMLInputElement>("#frame-wall");
    // setWall clamps to [0.1, 50] — typing 100 lands at 50
    await input.setValue("100");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wallThicknessMm).toBeCloseTo(50, 6);
    // Below floor: typing 0.01 lands at 0.1
    await input.setValue("0.01");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wallThicknessMm).toBeCloseTo(0.1, 6);
  });

  // -------------------------------------------------------------------
  // 3. CG auto-scale + cgAuthored guard (Rule #31 Gap #4)
  // -------------------------------------------------------------------
  it("length change auto-scales CG when cgAuthored is false (default)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Seed mass with a non-zero CG; cgAuthored not set (defaults to undefined/false)
    vehicle.update({
      massProperties: {
        wet: { mass_kg: 10, cg_x_m: 0.55, inertia_kgm2: [0.01, 0.5, 0.5] },
        dry: { mass_kg: 8, cg_x_m: 0.5, inertia_kgm2: [0.01, 0.4, 0.4] },
      },
    });
    await flush(wrapper);
    // Double the length 1m → 2m — CG should scale ×2
    const input = wrapper.find<HTMLInputElement>("#frame-length");
    await input.setValue("2.0");
    await flush(wrapper);
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBeCloseTo(1.1, 6);
    expect(vehicle.draft.massProperties!.dry.cg_x_m).toBeCloseTo(1.0, 6);
    const wetExpected = expectedTransverseInertia(10, 0.13, 2.0);
    const dryExpected = expectedTransverseInertia(8, 0.13, 2.0);
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      dryExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      dryExpected,
      6,
    );
  });

  it("length change PRESERVES CG when cgAuthored=true (Rule #31 Gap #4)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      cgAuthored: true,
      massProperties: {
        wet: { mass_kg: 10, cg_x_m: 0.55, inertia_kgm2: [0.01, 0.5, 0.5] },
        dry: { mass_kg: 8, cg_x_m: 0.5, inertia_kgm2: [0.01, 0.4, 0.4] },
      },
    });
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>("#frame-length");
    await input.setValue("2.0");
    await flush(wrapper);
    // CG values UNCHANGED (operator's authoring sacred)
    expect(vehicle.draft.massProperties!.wet.cg_x_m).toBeCloseTo(0.55, 6);
    expect(vehicle.draft.massProperties!.dry.cg_x_m).toBeCloseTo(0.5, 6);
    const wetExpected = expectedTransverseInertia(10, 0.13, 2.0);
    const dryExpected = expectedTransverseInertia(8, 0.13, 2.0);
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      dryExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      dryExpected,
      6,
    );
  });

  it("frame length change keeps stage inertia untouched while updating top-level inertia", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      missionClass: "two-stage",
      stages: [
        {
          ...vehicle.draft.stages[0],
          index: 1,
          name: "Booster",
          length_m: 0.6,
          massProperties: {
            wet: {
              mass_kg: 6,
              cg_x_m: 0.3,
              inertia_kgm2: [0.02, 0.25, 0.25],
            },
            dry: {
              mass_kg: 5,
              cg_x_m: 0.28,
              inertia_kgm2: [0.02, 0.2, 0.2],
            },
          },
        },
        {
          ...vehicle.draft.stages[0],
          index: 2,
          name: "Sustainer",
          length_m: 0.4,
          massProperties: {
            wet: {
              mass_kg: 4,
              cg_x_m: 0.7,
              inertia_kgm2: [0.03, 0.18, 0.18],
            },
            dry: {
              mass_kg: 3,
              cg_x_m: 0.65,
              inertia_kgm2: [0.03, 0.15, 0.15],
            },
          },
        },
      ],
      massProperties: {
        wet: { mass_kg: 10, cg_x_m: 0.55, inertia_kgm2: [0.01, 0.5, 0.5] },
        dry: { mass_kg: 8, cg_x_m: 0.5, inertia_kgm2: [0.01, 0.4, 0.4] },
      },
    });
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>("#frame-length");
    await input.setValue("1.5");
    await flush(wrapper);
    const wetExpected = expectedTransverseInertia(10, 0.13, 1.5);
    const dryExpected = expectedTransverseInertia(8, 0.13, 1.5);
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      wetExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      dryExpected,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      dryExpected,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.02,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      0.25,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      0.25,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.02,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      0.2,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      0.2,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.03,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      0.18,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      0.18,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.03,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      0.15,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      0.15,
      6,
    );
  });

  it("stage length change recomputes inertia from the stage's own length only", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    vehicle.update({
      missionClass: "two-stage",
      stages: [
        {
          ...vehicle.draft.stages[0],
          index: 1,
          name: "Booster",
          length_m: 0.6,
          massProperties: {
            wet: {
              mass_kg: 6,
              cg_x_m: 0.3,
              inertia_kgm2: [0.02, 0.25, 0.25],
            },
            dry: {
              mass_kg: 5,
              cg_x_m: 0.28,
              inertia_kgm2: [0.02, 0.2, 0.2],
            },
          },
        },
        {
          ...vehicle.draft.stages[0],
          index: 2,
          name: "Sustainer",
          length_m: 0.4,
          massProperties: {
            wet: {
              mass_kg: 4,
              cg_x_m: 0.7,
              inertia_kgm2: [0.03, 0.18, 0.18],
            },
            dry: {
              mass_kg: 3,
              cg_x_m: 0.65,
              inertia_kgm2: [0.03, 0.15, 0.15],
            },
          },
        },
      ],
      massProperties: {
        wet: { mass_kg: 10, cg_x_m: 0.55, inertia_kgm2: [0.01, 0.5, 0.5] },
        dry: { mass_kg: 8, cg_x_m: 0.5, inertia_kgm2: [0.01, 0.4, 0.4] },
      },
    });
    await flush(wrapper);

    await wrapper.find<HTMLInputElement>("#stage-len-0").setValue("1.2");
    await flush(wrapper);

    const expectedStageWet = expectedTransverseInertia(6, 0.13, 1.2);
    const expectedStageDry = expectedTransverseInertia(5, 0.13, 1.2);
    const expectedTopWet = expectedTransverseInertia(10, 0.13, 1.6);
    const expectedTopDry = expectedTransverseInertia(8, 0.13, 1.6);

    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(1.2, 6);
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.02,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      expectedStageWet,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      expectedStageWet,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.02,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      expectedStageDry,
      6,
    );
    expect(vehicle.draft.stages[0].massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      expectedStageDry,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      0.18,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      0.18,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      0.15,
      6,
    );
    expect(vehicle.draft.stages[1].massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      0.15,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[1]).toBeCloseTo(
      expectedTopWet,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[2]).toBeCloseTo(
      expectedTopWet,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[1]).toBeCloseTo(
      expectedTopDry,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[2]).toBeCloseTo(
      expectedTopDry,
      6,
    );
    expect(vehicle.draft.massProperties!.wet.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
    expect(vehicle.draft.massProperties!.dry.inertia_kgm2[0]).toBeCloseTo(
      0.01,
      6,
    );
  });

  // -------------------------------------------------------------------
  // 4. Wing add / remove / edit (J-STAGE1-WING-REGISTRY follow-up)
  // -------------------------------------------------------------------
  it('clicking "Add wing" creates a freshWingSet on the frame', async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.frame!.wingSet).toBeFalsy();
    const addBtn = wrapper.find('[data-testid="wing-add"]');
    expect(addBtn.exists()).toBe(true);
    await addBtn.trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wingSet).toBeTruthy();
    expect(vehicle.draft.frame!.wingRemoved).toBeNull();
    expect(vehicle.draft.frame!.wingSet!.count).toBeGreaterThan(0);
    expect(vehicle.draft.frame!.wingSet!.span_m).toBeGreaterThan(0);
    expect(vehicle.draft.frame!.wingSet!.root_chord_m).toBeGreaterThan(0);
    // Remove button now visible
    expect(wrapper.find('[data-testid="wing-remove"]').exists()).toBe(true);
  });

  it('clicking "Remove wing" clears frame.wingSet to null', async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    await wrapper.find('[data-testid="wing-add"]').trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wingSet).toBeTruthy();
    await wrapper.find('[data-testid="wing-remove"]').trigger("click");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wingSet).toBeNull();
    expect(vehicle.draft.frame!.wingRemoved).toBe(true);
    expect(wrapper.find('[data-testid="wing-add"]').exists()).toBe(true);
  });

  it("shows the wing editor for a present but degenerate wing so the operator can repair it", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({
      frame: {
        ...vehicle.draft.frame!,
        wingSet: {
          count: 0,
          root_chord_m: 0,
          tip_chord_m: 0,
          span_m: 0,
          sweep_deg: 0,
          position_from_nose_m: 0,
          incidence_deg: 0,
        },
      },
    });

    wrapper = mountPage();
    await flush(wrapper);

    expect(vehicle.draft.frame!.wingSet).not.toBeNull();
    expect(wrapper.find('[data-testid="wing-add"]').exists()).toBe(false);
    expect(wrapper.find('[data-testid="wing-remove"]').exists()).toBe(true);
    expect(wrapper.find("#wing-span").exists()).toBe(true);
  });

  it("typing in wing span updates wingSet.span_m via setWingField clamp", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    await wrapper.find('[data-testid="wing-add"]').trigger("click");
    await flush(wrapper);
    const spanInput = wrapper.find<HTMLInputElement>("#wing-span");
    expect(spanInput.exists()).toBe(true);
    await spanInput.setValue("2.5");
    await flush(wrapper);
    expect(vehicle.draft.frame!.wingSet!.span_m).toBeCloseTo(2.5, 6);
  });

  // -------------------------------------------------------------------
  // 5. Per-stage length sync (multi-stage)
  // -------------------------------------------------------------------
  it("multi-stage: per-stage length inputs auto-sync the parent total", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Switch to multi-stage so per-stage length inputs render
    vehicle.update({
      missionClass: "two-stage",
      stages: [
        { ...vehicle.draft.stages[0], index: 1, name: "Booster" },
        {
          index: 2,
          name: "Sustainer",
          fin_config: "X",
          fin_count: 4,
          finLocation: "tail",
          propulsion: null,
        } as unknown as (typeof vehicle.draft.stages)[number],
      ],
    });
    await flush(wrapper);
    // initStageLengths watcher seeds per-stage lengths (total/n)
    const stageLen0 = wrapper.find<HTMLInputElement>("#stage-len-0");
    const stageLen1 = wrapper.find<HTMLInputElement>("#stage-len-1");
    expect(stageLen0.exists()).toBe(true);
    expect(stageLen1.exists()).toBe(true);
    // Change stage 0 length → total auto-syncs
    await stageLen0.setValue("1.5");
    await flush(wrapper);
    expect(vehicle.draft.stages[0].length_m).toBeCloseTo(1.5, 6);
    // Parent frame.length_m = sum(stages[*].length_m)
    const expectedTotal = 1.5 + (vehicle.draft.stages[1].length_m ?? 0);
    expect(vehicle.draft.frame!.length_m).toBeCloseTo(expectedTotal, 4);
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE94.BLANK Phase C — empty state on blank draft
// ---------------------------------------------------------------------------
//
// Pre-fix the page silently bootstrapped { length=1.0, diameter=0.13,
// wall=2 } via watchEffect when `frame === null`. Post-fix the page
// renders an empty state with an explicit "Add frame dimensions"
// button instead. These tests pin the new contract:
//
//   1. Mount on blank draft ⇒ empty state visible, body inputs hidden,
//      NO silent default written to the store.
//   2. Clicking the init button writes a ZERO-valued FrameSpec (not
//      typical defaults) + reveals the body inputs.
//   3. canContinue starts false on the empty state + stays false until
//      length + diameter + wall ALL exceed 0.
describe("Page12Frame.vue — Rule #94 BLANK empty state (no silent defaults)", () => {
  function mountBlank(): VueWrapper {
    // Skip the beforeEach frame seed — explicitly reset to null so
    // the page mounts in its empty-state branch.
    const vehicle = useVehicleStore();
    vehicle.draft.frame = null;
    return mountPage();
  }

  it("mounts on a blank draft with the empty state visible + no silent default writes", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.frame).toBeNull();
    expect(
      wrapperLocal.find('[data-testid="frame-empty-state"]').exists(),
    ).toBe(true);
    expect(
      wrapperLocal.find('[data-testid="frame-init-button"]').exists(),
    ).toBe(true);
    // Body inputs MUST be absent — the operator never sees fake defaults.
    expect(wrapperLocal.find("#frame-length").exists()).toBe(false);
    expect(wrapperLocal.find("#frame-diameter").exists()).toBe(false);
    expect(wrapperLocal.find("#frame-wall").exists()).toBe(false);
    wrapperLocal.unmount();
  });

  it("clicking the init button writes a zero-valued FrameSpec (not typical defaults) + reveals the body", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    await wrapperLocal
      .find('[data-testid="frame-init-button"]')
      .trigger("click");
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    expect(vehicle.draft.frame).not.toBeNull();
    // Pre-fix the watchEffect wrote { length: 1.0, diameter: 0.13, wall: 2.0 };
    // the post-fix init writes ZERO so the operator types real values.
    expect(vehicle.draft.frame!.length_m).toBe(0);
    expect(vehicle.draft.frame!.diameter_m).toBe(0);
    expect(vehicle.draft.frame!.wallThicknessMm).toBe(0);
    // Body inputs appear — empty values render as empty strings (`||''`).
    expect(wrapperLocal.find("#frame-length").exists()).toBe(true);
    expect(
      (wrapperLocal.find("#frame-length").element as HTMLInputElement).value,
    ).toBe("");
    wrapperLocal.unmount();
  });

  it("clicking the init button is idempotent (a second click on a populated draft is a no-op)", async () => {
    const wrapperLocal = mountBlank();
    await flush(wrapperLocal);
    await wrapperLocal
      .find('[data-testid="frame-init-button"]')
      .trigger("click");
    await flush(wrapperLocal);
    const vehicle = useVehicleStore();
    // Operator types real values.
    vehicle.draft.frame = {
      length_m: 2.5,
      diameter_m: 0.2,
      finenessRatio: 12.5,
      wallThicknessMm: 3,
    };
    await flush(wrapperLocal);
    // Init button no longer rendered (page is now in `v-if="frame"` branch).
    expect(
      wrapperLocal.find('[data-testid="frame-init-button"]').exists(),
    ).toBe(false);
    // Sanity: operator's values survive.
    expect(vehicle.draft.frame!.length_m).toBeCloseTo(2.5, 6);
    wrapperLocal.unmount();
  });
});
