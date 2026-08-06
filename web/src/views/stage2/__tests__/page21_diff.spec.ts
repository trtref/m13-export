// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.1 Mission type — J-MIS.RESIDUAL.STAGE2-ENUM Stage-2 enum-page
// ModifiedBadge wiring closure.
//
// Sibling of page28_diff.spec.ts (J-MIS.4.3 batch A — the numeric pages). The
// enum pages (2.1 MissionType, 2.4 TargetType) were honestly out of scope of
// the original J-MIS.4 closure because they pick enums, not numeric knobs.
// J-MIS.RESIDUAL.STAGE2-ENUM closes that residual by reusing the same
// `<ModifiedBadge>` (which is generic over the value type — strings/enums
// included, Rule #23) + `<PageDiffPanel>` pattern.
//
// Rule #31 cat 9 (handler-execution proof): the 8-layer reach trace can read
// "green" while a handler crashes at runtime. This spec MOUNTS Page 2.1 with
// a Pinia + the MissionWizardLayout injection contract (`draftDiff` = mission
// draft vs the per-rocket recommended_mission baseline, `applyRevert` =
// mission.update, `wizardSigned`) and proves:
//   (a) the page mounts without a runtime error,
//   (b) PageDiffPanel is wired into the page (self-hides without a baseline),
//   (c) the missionType ModifiedBadge CONSUMES the injected handle (amber dot
//       renders on the currently-selected regime when diffOf() reports a
//       change relative to the rocket's recommended_mission.regime).
//
// @req SR-MIS-001 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed, ref } from "vue";
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from "@/composables/useDraftDiff";

import Page21MissionType from "@/views/stage2/Page21MissionType.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useRocketStore } from "@/stores/useRocketStore";

// ── DraftDiffHandle stub ────────────────────────────────────────────────
const FIELD_PATH = "missionType";
const FIELD_DIFF: DiffEntry = { before: "intercept", after: "ballistic" };
const REVERT_PATCH = { missionType: "intercept" };

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>([FIELD_PATH]);
  const matches = (prefix: string) => prefix === "missionType" || prefix === "";
  const diffOf = (path: FieldPath): DiffEntry | null =>
    path === FIELD_PATH ? FIELD_DIFF : null;
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => true),
    count: computed(() => modified.size),
    diffOf,
    pathsUnder: (prefix) => (matches(prefix) ? modified : new Set<FieldPath>()),
    pathsUnderAny: (prefixes) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (path) =>
      path === FIELD_PATH ? { ...REVERT_PATCH } : null,
    buildRevertPatchForPrefix: (prefix) =>
      matches(prefix) ? { ...REVERT_PATCH } : null,
    buildRevertPatchForPrefixes: (prefixes) =>
      prefixes.some(matches) ? { ...REVERT_PATCH } : null,
    ignorePrefixes: [],
  };
}

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null;

function mountPage(): {
  wrapper: VueWrapper;
  applyRevert: ReturnType<typeof vi.fn>;
} {
  const applyRevert = vi.fn();
  // Seed the store so the currently-selected mission type is `ballistic`
  // (the FIELD_DIFF.after value) — the badge renders on the SELECTED card,
  // so we need a non-null selection for the test to see it.
  const mission = useSimulationScenarioStore();
  mission.update({ missionType: "ballistic" });
  const w = mount(Page21MissionType, {
    global: {
      provide: {
        draftDiff: makeDiffStub(),
        applyRevert,
        wizardSigned: ref(false),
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
  return { wrapper: w, applyRevert };
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.spyOn(useRocketStore(), "ensureLoaded").mockResolvedValue([]);
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
});

// ── Tests ───────────────────────────────────────────────────────────────
describe("Page 2.1 Mission type — J-MIS.RESIDUAL.STAGE2-ENUM diff wiring (Rule #31 cat 9)", () => {
  it("mounts without a runtime error and wires PageDiffPanel + ModifiedBadge", async () => {
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    expect(wrapper.exists()).toBe(true);
    expect(wrapper.find("h2").text()).toContain("Mission type");
    expect(wrapper.findComponent(PageDiffPanel).exists()).toBe(true);
    expect(wrapper.findComponent(ModifiedBadge).exists()).toBe(true);
  });

  it("missionType ModifiedBadge consumes the injected draftDiff handle", async () => {
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="missionType"]',
    );
    expect(dot.exists()).toBe(true);
  });

  it("renders distinct mission geometry and updates the visual brief on selection", async () => {
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    for (const mt of [
      "ballistic",
      "glide",
      "cruise",
      "intercept",
      "data-collection",
    ]) {
      expect(
        wrapper.find(`[data-testid="mission-type-${mt}-geometry"]`).exists(),
      ).toBe(true);
    }

    await wrapper
      .find('[data-testid="mission-type-intercept"]')
      .trigger("click");
    await wrapper.vm.$nextTick();

    const brief = wrapper.find('[data-testid="mission-type-visual-brief"]');
    expect(brief.text()).toContain("Intercept");
    expect(brief.text()).toContain("PN / APN");
    expect(brief.text()).toContain("moving / stationary");
    expect(wrapper.find('[data-testid="mission-type-dossier"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="mission-type-phase-chain"]').text(),
    ).toContain("Lead pursuit");
    expect(
      wrapper.find('[data-testid="mission-type-selected-status"]').text(),
    ).toContain("Selected");
    expect(
      wrapper.find('[data-testid="mission-type-intercept-status"]').text(),
    ).toContain("Selected");
  });
});
