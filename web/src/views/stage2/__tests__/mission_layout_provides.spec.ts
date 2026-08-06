// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.4.2 (Rule #31 cat-9 — provide/handler execution proof). The Mission
// wizard layout shares ONE useDraftDiff handle + a decoupled applyRevert applier
// with every Stage 2 page via provide('draftDiff') / provide('applyRevert')
// (mirrors GncWizardLayout, Rule #23). A source-text test cannot see a runtime
// provide failure (a throwing composable, a structuredClone-on-proxy footgun,
// an undefined deref in setup); only a mount can. This pins:
//   * the layout mounts without throwing (every setup statement executes), and
//   * a descendant in the router-view slot can inject BOTH handles + the
//     pre-existing wizardSigned guard — i.e. the provides actually ran, the
//     contract `<ModifiedBadge>`/`<PageDiffPanel>` rely on (cat-9).
//
// vue-router is mocked (the layout only reads route.meta); the right rail is set
// to 'none' so the Cesium globe never instantiates in jsdom. `@/api/simulationScenarios` is
// mocked so onMounted's `ensureCreated()` stays offline + deterministic
// (Rule #20). `cloneSource` resolves to null (fresh vehicle store + cleared
// localStorage), so `useMissionBaseline` takes the scratch path — no network.
//
// @req SR-DSN-SANDBOX-BASELINE-001 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, inject } from "vue";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

vi.mock("vue-router", () => ({
  useRoute: () => ({
    // rightRail 'none' ⇒ the right <aside> (Cesium globe / launcher viewer) is
    // not rendered, so jsdom never touches Cesium. The provides under test run
    // in setup regardless of the rail mode.
    meta: { title: "Mission type", rightRail: "none" },
    path: "/stage/mission/mission-type",
    fullPath: "/stage/mission/mission-type",
    name: "stage.mission.mission-type",
    params: {},
    query: {},
    hash: "",
  }),
}));

// Keep the store's create/patch offline + deterministic (Rule #20) — onMounted
// calls `ensureCreated()` which would otherwise POST to /api/simulationScenarios.
vi.mock("@/api/simulationScenarios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/simulationScenarios")>();
  return {
    ...actual,
    createSimulationScenario: vi.fn().mockResolvedValue({ id: "x", version: 1 }),
    patchSimulationScenarioDraft: vi.fn().mockResolvedValue({ version: 2 }),
    getSimulationScenario: vi.fn(),
  };
});

// Mock the heavy 3D rail children at MODULE level so the layout's static
// `import` of them never pulls in Cesium / `useGraphicsSettings` (which calls
// `canvas.getContext` — unimplemented in jsdom). The rail is 'none' here so
// neither renders anyway; this just stops the import-time side-effect noise.
vi.mock("@/components/cesium/MissionMap.vue", () => ({
  default: {
    name: "MissionMap",
    template: '<div data-testid="mission-map-stub" />',
  },
}));
vi.mock("@/components/wizard/launchers/LaunchPlatformPreviewRail.vue", () => ({
  default: { name: "LaunchPlatformPreviewRail", template: "<div />" },
}));

import MissionWizardLayout from "@/views/stage2/MissionWizardLayout.vue";
import * as simulationScenariosApi from "@/api/simulationScenarios";
import type { DraftDiffHandle } from "@/composables/useDraftDiff";
import { useI18n } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";

// Probe rendered where <router-view> sits — proves the layout's provides ran by
// injecting the handles from inside the layout's own descendant tree (cat-9).
const RouterViewProbe = defineComponent({
  name: "RouterViewProbe",
  setup() {
    const draftDiff = inject<DraftDiffHandle | null>("draftDiff", null);
    const applyRevert = inject<((p: Record<string, unknown>) => void) | null>(
      "applyRevert",
      null,
    );
    const wizardSigned = inject("wizardSigned", null);
    const wizardLocked = inject("wizardLocked", null);
    return {
      // A real DraftDiffHandle exposes a `count` ComputedRef<number> — assert
      // the shape, not just truthiness, so a stray non-null value can't pass.
      hasDiff: draftDiff !== null && typeof draftDiff.count?.value === "number",
      hasRevert: typeof applyRevert === "function",
      hasSigned: wizardSigned !== null,
      hasLocked: wizardLocked !== null,
    };
  },
  template:
    '<div data-testid="probe" :data-has-diff="hasDiff" :data-has-revert="hasRevert" :data-has-signed="hasSigned" :data-has-locked="hasLocked" />',
});

let wrapper: VueWrapper | null = null;

function mountLayout(): VueWrapper {
  return mount(MissionWizardLayout, {
    global: {
      stubs: {
        MissionWizardNav: {
          name: "MissionWizardNav",
          template: '<div data-testid="mission-nav-stub" />',
        },
        // MissionMap + LaunchPlatformPreviewRail are module-mocked above.
        "router-view": RouterViewProbe,
      },
    },
  });
}

async function flush(w: VueWrapper) {
  await flushPromises();
  await w.vm.$nextTick();
}

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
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
  useI18n().setLocale("en");
});

describe("MissionWizardLayout → diff/baseline/applyRevert provides (J-MIS.4.2, Rule #31 cat-9)", () => {
  it("mounts without throwing (every setup statement executes)", async () => {
    expect(() => {
      wrapper = mountLayout();
    }).not.toThrow();
    await flush(wrapper!);
    expect(wrapper!.find('[data-testid="probe"]').exists()).toBe(true);
  });

  it("provides draftDiff + applyRevert to its descendants (cat-9 proof)", async () => {
    wrapper = mountLayout();
    await flush(wrapper);
    const probe = wrapper.find('[data-testid="probe"]');
    expect(probe.exists()).toBe(true);
    // Both Sandbox-Mode handles reached the router-view descendant — i.e. the
    // layout's `provide('draftDiff')` + `provide('applyRevert')` executed.
    expect(probe.attributes("data-has-diff")).toBe("true");
    expect(probe.attributes("data-has-revert")).toBe("true");
    // The pre-existing signed-guard provide still works (additive, not replaced).
    expect(probe.attributes("data-has-signed")).toBe("true");
    expect(probe.attributes("data-has-locked")).toBe("true");
  });

  it("renders a localized mission-type title without mixing raw English + translated stage label", async () => {
    useI18n().setLocale("ar");
    useSimulationScenarioStore().draft.missionType = "intercept";

    wrapper = mountLayout();
    await flush(wrapper);

    const title = wrapper.find("h1").text();
    expect(title).toBe("اعتراض");
    expect(title).not.toContain("intercept");
    expect(title).not.toContain("المهمة");
  });

  it("rehydrates an existing mission record on entry so signed missions stay frozen after returning from GNC", async () => {
    const mission = useSimulationScenarioStore();
    mission.serverId = "mission-signed-id";
    mission.signedAt = null;
    vi.mocked(simulationScenariosApi.getSimulationScenario).mockResolvedValueOnce({
      id: "mission-signed-id",
      ownerActor: "operator",
      draft: { ...freshSimulationScenarioDraft(), missionType: "intercept" },
      version: 7,
      signedAt: "2026-07-05T00:00:00.000Z",
      signedBy: "operator",
      signedHash: "signed-hash",
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    wrapper = mountLayout();
    await flush(wrapper);

    expect(simulationScenariosApi.getSimulationScenario).toHaveBeenCalledWith("mission-signed-id");
    expect(mission.signedAt).toBe("2026-07-05T00:00:00.000Z");
    expect(wrapper.find('[data-testid="mission-signed-banner"]').exists()).toBe(
      true,
    );
  });

  it("renders a clone-to-edit action in the signed banner and wires it to the store action", async () => {
    const mission = useSimulationScenarioStore();
    mission.signedAt = "2026-07-05T00:00:00.000Z";
    mission.serverId = "mission-signed-id";
    const cloneSpy = vi.spyOn(mission, "cloneToEdit");

    wrapper = mountLayout();
    await flush(wrapper);

    const button = wrapper.find('[data-testid="mission-clone-to-edit-button"]');
    expect(button.exists()).toBe(true);
    await button.trigger("click");
    expect(cloneSpy).toHaveBeenCalledTimes(1);
  });
});
