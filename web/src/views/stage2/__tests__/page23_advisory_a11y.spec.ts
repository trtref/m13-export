// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-LAUNCH-ADVISORY-A11Y (Finding #13) — vitest mount suite pinning the
// accessibility contract of the Page 2.3 vertical-only launcher advisory.
//
// Founding instance: audit finding — the vertical-only attitude advisory
// (`data-testid="vertical-only-attitude-advisory"`, Rule #41 closure)
// carried `role="status"` but was MISSING the paired `aria-live="polite"`
// that every one of its six sibling status banners on the same page
// declares. A `role="status"` region has an implicit polite live-region
// semantic, but the explicit attribute is what the sibling banners use, so
// the omission is an inconsistency a screen-reader user could feel: the
// advisory might not be announced the same way its siblings are.
//
// The advisory renders when BOTH:
//   * the selected launcher archetype is vertical-by-design
//     (canister_vls / silo / tower), AND
//   * the current elevation is below 90° (the operator typed a non-
//     vertical angle the vertical hardware cannot honour at the rail).
//
// @req SR-LAUNCH-UI-001 Rule #41 Rule #59 Rule #94
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed, ref } from "vue";

import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from "@/composables/useDraftDiff";

vi.mock("@/components/wizard/launchers/LaunchPlatformPreviewRail.vue", () => ({
  default: {
    name: "LaunchPlatformPreviewRail",
    template: '<div data-testid="rail-stub" />',
    props: ["compact"],
  },
}));

vi.mock("@/api/launchers", () => ({
  fetchLauncherList: vi.fn(() => Promise.resolve({ archetypes: [] })),
}));

import Page23LaunchSetup from "@/views/stage2/Page23LaunchSetup.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { freshLaunchModeSpec } from "@/types/simulationScenario";
import { replaceLauncherConfig } from "@/composers/launcherTypeTransition";
import type { LauncherArchetype } from "@/types/rocket";

let wrapper: VueWrapper | null = null;

function makeDiffStub(): DraftDiffHandle {
  const empty = new Set<FieldPath>();
  return {
    modifiedPaths: computed(() => empty),
    hasModifications: computed(() => false),
    count: computed(() => 0),
    diffOf: () => null as DiffEntry | null,
    pathsUnder: () => empty,
    pathsUnderAny: () => empty,
    buildRevertPatch: () => null,
    buildRevertPatchForPrefix: () => null,
    buildRevertPatchForPrefixes: () => null,
    ignorePrefixes: [],
  };
}

function mountPage(archetype: LauncherArchetype, elevationDeg: number) {
  const mission = useSimulationScenarioStore();
  mission.update({
    launchSetup: {
      elevation_deg: elevationDeg,
      azimuth_mode: "manual",
      azimuth_deg: 90,
      window_start: null,
      window_end: null,
    },
    launchMode: replaceLauncherConfig(freshLaunchModeSpec(), archetype, null),
  });

  return mount(Page23LaunchSetup, {
    global: {
      provide: {
        draftDiff: makeDiffStub(),
        applyRevert: vi.fn(),
        liveDraft: computed(() => mission.draft) as unknown,
        wizardSigned: ref(false),
      },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template:
            '<div data-testid="footer-stub" :data-can-continue="String(canContinue)" />',
          props: ["pages", "canContinue"],
        },
        BaseLauncherForm: {
          name: "BaseLauncherForm",
          template: '<div data-testid="base-form-stub" />',
          props: ["archetype"],
        },
        LauncherTypePicker: {
          name: "LauncherTypePicker",
          template: '<div data-testid="picker-stub" />',
          props: ["selected", "disabled", "disabledTooltip"],
          emits: ["select"],
        },
      },
    },
  });
}

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom no-op */
  }
  vi.clearAllMocks();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

describe("Page 2.3 — vertical-only advisory accessibility (Finding #13)", () => {
  it("1. advisory renders for a vertical-only launcher with sub-vertical elevation", async () => {
    wrapper = mountPage("silo", 35);
    await wrapper.vm.$nextTick();

    const advisory = wrapper.find(
      '[data-testid="vertical-only-attitude-advisory"]',
    );
    expect(advisory.exists()).toBe(true);
  });

  it('2. advisory carries BOTH role="status" and aria-live="polite" (sibling parity)', async () => {
    wrapper = mountPage("silo", 35);
    await wrapper.vm.$nextTick();

    const advisory = wrapper.find(
      '[data-testid="vertical-only-attitude-advisory"]',
    );
    expect(advisory.attributes("role")).toBe("status");
    expect(advisory.attributes("aria-live")).toBe("polite");
  });

  it("3. advisory is hidden when the elevation is already vertical (90°)", async () => {
    wrapper = mountPage("silo", 90);
    await wrapper.vm.$nextTick();

    const advisory = wrapper.find(
      '[data-testid="vertical-only-attitude-advisory"]',
    );
    expect(advisory.exists()).toBe(false);
  });

  it("4. continue stays blocked until the selected launcher owns its config", async () => {
    wrapper = mountPage("silo", 90);
    await wrapper.vm.$nextTick();
    const footer = () => wrapper!.find('[data-testid="footer-stub"]');
    expect(footer().attributes("data-can-continue")).toBe("false");

    const mission = useSimulationScenarioStore();
    mission.update({
      launchMode: replaceLauncherConfig(mission.draft.launchMode!, "silo", {}),
    });
    await wrapper.vm.$nextTick();

    expect(footer().attributes("data-can-continue")).toBe("true");
  });
});
