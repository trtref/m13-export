// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1 / §6 (Phase 3, LIVE) — Stage 2.5
// Earth-model (integration-frame) selector. A PURE operator choice (§5.2): no
// `auto`, no range threshold, no curvature warning. This spec proves:
//   (a) the selector renders both frames; `ecef` is the system default
//       (null editable draft value is treated as ecef);
//   (b) clicking "Flat" writes integrationFrame='flat_ned' to the draft;
//   (c) Phase 3 removed the gate — `ecef` is now ENABLED + selectable, and
//       clicking it writes integrationFrame='ecef' to the draft;
//   (d) no range/curvature warning is rendered at any range (A4).
//
// @req SR-GUI-WIRE-001 Rule #16 Rule #31
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { ref } from "vue";

import Page25TargetDetails from "@/views/stage2/Page25TargetDetails.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";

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

function mountPage(): VueWrapper {
  wrapper = mount(Page25TargetDetails, {
    global: {
      provide: {
        wizardSigned: ref(false),
        wizardLocked: ref(false),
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

describe("Page 2.5 — Earth-model (integration-frame) selector", () => {
  it("renders both frames and defaults to ecef when the draft value is null", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary" });
    // Simulate a legacy draft with no explicit frame.
    mission.draft.integrationFrame = null;
    const w = mountPage();
    await w.vm.$nextTick();

    const selector = w.find('[data-testid="earth-model-selector"]');
    expect(selector.exists()).toBe(true);

    const flat = w.find('[data-testid="earth-model-flat_ned"]');
    const ecef = w.find('[data-testid="earth-model-ecef"]');
    expect(flat.exists()).toBe(true);
    expect(ecef.exists()).toBe(true);

    // null ⇒ ECEF is the rendered system default.
    expect(flat.attributes("aria-checked")).toBe("false");
    expect(ecef.attributes("aria-checked")).toBe("true");
  });

  it("writes integrationFrame='flat_ned' when Flat is clicked", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary" });
    mission.draft.integrationFrame = null;
    const w = mountPage();
    await w.vm.$nextTick();

    await w.find('[data-testid="earth-model-flat_ned"]').trigger("click");
    expect(mission.draft.integrationFrame).toBe("flat_ned");
  });

  it("ecef is selectable post-Phase-3: enabled, no 'unavailable' label, click writes 'ecef'", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary" });
    // Seed a SENTINEL (null) distinct from 'ecef', so the write is PROVABLE:
    // the draft only reaches 'ecef' if selectFrame actually fired (no
    // tautology from pre-seeding the expected post-condition).
    mission.draft.integrationFrame = null;
    const w = mountPage();
    await w.vm.$nextTick();

    const ecef = w.find('[data-testid="earth-model-ecef"]');
    // Phase 3 dropped the gate — ecef is enabled and carries no "not yet
    // available" affordance.
    expect(ecef.attributes("disabled")).toBeUndefined();
    expect(ecef.text()).not.toContain("not yet available");

    // Clicking ecef now writes the round-earth frame onto the draft.
    await ecef.trigger("click");
    expect(mission.draft.integrationFrame).toBe("ecef");
  });

  it("renders no range-limit / curvature warning for the Earth-model choice", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({ targetType: "stationary", integrationFrame: "flat_ned" });
    const w = mountPage();
    await w.vm.$nextTick();

    // A4 — the Earth-model choice never raises a range/curvature warning
    // (§5.2). Scope is INTENTIONALLY the selector section only: Page 2.5 has
    // legitimate UNRELATED warnings (e.g. the envelope-reach `exceedsReach`
    // amber advisory), so a page-wide "no warning" assertion would be wrong.
    // The run-side half of A4 — no FLAT_NED_RANGE_LIMIT_M constant + no
    // curvature/range key in the run payload at ANY range — is pinned in
    // py_glue/tests/test_integration_frame.py (test_no_flat_ned_range_limit_*
    // / test_apply_mission_draft_never_emits_frame_or_range_limit).
    // The real signal of a warning here is a `role="alert"` element or the
    // amber `border-warning` styling; the note itself is a plain hint.
    const selector = w.find('[data-testid="earth-model-selector"]');
    expect(selector.find('[role="alert"]').exists()).toBe(false);
    expect(selector.find(".border-warning").exists()).toBe(false);
  });
});
