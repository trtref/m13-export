// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R31-Page12-a11y (2026-05-24) — Rule #15 root-cause regression guard
// for the "input ↔ live-feedback output" a11y pattern on Page 1.2.
//
// Gap #3 closure (Rule #31 deep inspection): pre-fix, `<input
// id="frame-wall">` had no `aria-describedby` link to the visible
// bending-stiffness verdict or the I = ×10⁻⁸ m⁴ readout. Screen
// readers heard "Wall thickness, 2 millimetres" and stopped there —
// the operator on assistive tech missed the verdict entirely.
//
// Post-fix, the input names both downstream readouts via
// `aria-describedby`, the verdict carries `role="status"` +
// `aria-live="polite"` so it re-announces on change, and
// `aria-invalid` flips true when the verdict ratio crosses into the
// Critical band (< 0.4× ref).
//
// This spec locks the pattern so future edits cannot silently
// regress the a11y contract. Same Page13Stages.mount.spec.ts pattern:
// jsdom + @vue/test-utils, no Playwright runtime needed.
//
// @req SR-DSN-A11Y-LIVE-FEEDBACK-001 Rule #15 a11y pattern reference
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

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
  useVehicleStore().update({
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
});

function mountPage(): VueWrapper {
  return mount(Page12Frame, {
    global: {
      // Stub the wizard chrome so the test stays focused on Page12 itself.
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="wizard-footer-stub" />',
          props: ["pages", "canContinue"],
        },
        WizardPageHeader: {
          name: "WizardPageHeader",
          template: '<div data-testid="wizard-header-stub"><slot /></div>',
          props: ["page", "title"],
        },
      },
    },
  });
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick();
  await w.vm.$nextTick();
}

function setWall(vehicle: ReturnType<typeof useVehicleStore>, mm: number) {
  vehicle.update({
    frame: {
      length_m: vehicle.draft.frame?.length_m ?? 1.0,
      diameter_m: vehicle.draft.frame?.diameter_m ?? 0.13,
      finenessRatio: 1.0 / 0.13,
      wallThicknessMm: mm,
    },
  });
}

// ---------------------------------------------------------------------------
// Test cases
// ---------------------------------------------------------------------------
describe("Page12Frame.vue — a11y live-feedback contract (Gap #3 closure)", () => {
  it("wall input has aria-describedby naming both downstream readouts", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>("#frame-wall");
    expect(input.exists()).toBe(true);
    const describedBy = input.attributes("aria-describedby") ?? "";
    // Order doesn't matter; both ids must be present so SR readout
    // chains verdict → numeric inertia after the value spoken.
    expect(describedBy).toContain("wall-verdict-status");
    expect(describedBy).toContain("wall-inertia-readout");
  });

  it("wall-verdict element has role=status + aria-live=polite + aria-atomic", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const verdict = wrapper.find('[data-testid="wall-verdict"]');
    expect(verdict.exists()).toBe(true);
    expect(verdict.attributes("id")).toBe("wall-verdict-status");
    expect(verdict.attributes("role")).toBe("status");
    expect(verdict.attributes("aria-live")).toBe("polite");
    // aria-atomic ensures the whole "Bending stiffness: ..." line is
    // re-announced, not just the diffed token.
    expect(verdict.attributes("aria-atomic")).toBe("true");
  });

  it("inertia readout carries the id named by the input aria-describedby", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    // Default seed frame yields a positive inertia, so the readout
    // is in the DOM.
    const readout = wrapper.find("#wall-inertia-readout");
    expect(readout.exists()).toBe(true);
    // Sanity: the readout actually carries the "×10⁻⁸ m⁴" suffix that
    // the screen-reader users will hear chained after the verdict.
    expect(readout.text()).toContain("×10⁻⁸");
  });

  it("aria-invalid is false for physically valid wall geometry", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>("#frame-wall");
    // Default seed is 2 mm on a 130 mm OD, below the 65 mm radius.
    const invalid = input.attributes("aria-invalid");
    // Vue serialises false booleans as the literal string "false" when
    // bound via `:aria-invalid` — accept both forms (absent / "false").
    expect(invalid === undefined || invalid === "false").toBe(true);
  });

  it("a thin but physically valid wall is not mislabeled structurally invalid", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const vehicle = useVehicleStore();
    // Thinness alone cannot establish failure without qualified loads,
    // material, shell buckling, joints, and openings.
    setWall(vehicle, 0.5);
    await flush(wrapper);
    const input = wrapper.find<HTMLInputElement>("#frame-wall");
    expect(input.attributes("aria-invalid")).toBe("false");
    const verdict = wrapper.find('[data-testid="wall-verdict"]');
    expect(verdict.text()).toContain("Relative value");
    expect(wrapper.find('[data-testid="wall-structural-advisory"]').text())
      .toContain("no safety margin");
  });

  it("wall input label is correctly associated via for/id (legacy a11y baseline)", async () => {
    wrapper = mountPage();
    await flush(wrapper);
    const label = wrapper.find('label[for="frame-wall"]');
    expect(label.exists()).toBe(true);
    expect(label.text()).toContain("Wall thickness");
    const input = wrapper.find("#frame-wall");
    expect(input.exists()).toBe(true);
  });
});
