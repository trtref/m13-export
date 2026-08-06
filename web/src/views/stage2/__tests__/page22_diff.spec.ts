// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.2 Launch site — J-MIS.4.3 Stage-2 ModifiedBadge wiring (batch A).
//
// Rule #31 cat 9 (mount-test / handler-execution proof): the 8-layer reach
// trace can read "green" while a handler crashes at runtime (e.g. the
// `structuredClone`-on-a-Proxy footgun). Source-text + vue-tsc never see that.
// This spec MOUNTS Page 2.2 with a Pinia + the same injection contract the
// MissionWizardLayout provides (`draftDiff` = mission draft vs the per-rocket
// recommended_mission baseline, `applyRevert` = mission.update) and proves:
//   (a) the page mounts without a runtime error,
//   (b) PageDiffPanel is wired into the page (it self-hides without a baseline,
//       so we assert the component instance, mirroring page32_diff), and
//   (c) the launchSite ModifiedBadge actually CONSUMES the injected handle
//       (its amber dot renders when diffOf() reports a change).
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

import Page22LaunchSite from "@/views/stage2/Page22LaunchSite.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useI18n } from "@/i18n/useI18n";

// ── DraftDiffHandle stub ────────────────────────────────────────────────
//
// Reports `launchSite.lat_deg` as the one modified path. Implements exactly the
// methods the page's badge + panel call and fills the rest of the interface so
// the stub type-checks as a complete handle.
const FIELD_PATH = "launchSite.lat_deg";
const FIELD_DIFF: DiffEntry = { before: 0, after: 28.6 };
const REVERT_PATCH = { launchSite: { lat_deg: 0 } };

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>([FIELD_PATH]);
  const matches = (prefix: string) => prefix === "launchSite" || prefix === "";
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

function mountPage(opts: { locked?: boolean } = {}): {
  wrapper: VueWrapper;
  applyRevert: ReturnType<typeof vi.fn>;
} {
  const applyRevert = vi.fn();
  const w = mount(Page22LaunchSite, {
    global: {
      provide: {
        draftDiff: makeDiffStub(),
        applyRevert,
        wizardSigned: ref(false),
        ...(opts.locked !== undefined
          ? { wizardLocked: ref(opts.locked) }
          : {}),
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
  useI18n().setLocale("en");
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
});

// ── Tests ───────────────────────────────────────────────────────────────
describe("Page 2.2 Launch site — J-MIS.4.3 diff wiring (Rule #31 cat 9)", () => {
  it("mounts without a runtime error and wires PageDiffPanel + ModifiedBadge", async () => {
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    expect(wrapper.exists()).toBe(true);
    // The page seeds `launchSite` on mount, so the v-if body renders.
    expect(wrapper.find("h2").text()).toContain("Launch site");
    // PageDiffPanel self-hides when no baseline is present, so assert the
    // component instance is wired in rather than its rendered <aside>.
    expect(wrapper.findComponent(PageDiffPanel).exists()).toBe(true);
    expect(wrapper.findComponent(ModifiedBadge).exists()).toBe(true);
  });

  it("launchSite ModifiedBadge consumes the injected draftDiff handle", async () => {
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    // diffOf('launchSite.lat_deg') → a DiffEntry, so the badge's amber dot
    // renders. This proves the injected handle is consumed AND the badge's
    // modified-render branch (aria computeds + tooltip slot) executes clean.
    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="launchSite.lat_deg"]',
    );
    expect(dot.exists()).toBe(true);
  });

  it("catalog-reference lock leaves missing launch site visible without zero-coordinate bootstrap", async () => {
    const mission = useSimulationScenarioStore();
    expect(mission.draft.launchSite).toBeNull();
    const m = mountPage({ locked: true });
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    expect(mission.draft.launchSite).toBeNull();
    expect(wrapper.find('[data-testid="launch-site-missing"]').exists()).toBe(
      true,
    );
    expect(wrapper.text()).not.toContain("Custom site");
    expect(wrapper.text()).not.toContain("0/0/0");
  });

  it("catalog-reference lock keeps launch-site data readable while blocking edits", async () => {
    const mission = useSimulationScenarioStore();
    mission.update({
      launchSite: {
        country: "YE",
        siteName: "Sanaa",
        lat_deg: 15.3694,
        lon_deg: 44.191,
        alt_m: 2250,
      },
    });

    const m = mountPage({ locked: true });
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    const notice = wrapper.find('[data-testid="launch-site-readonly-notice"]');
    const surface = wrapper.find('[data-testid="launch-site-readonly-surface"]');
    expect(notice.exists()).toBe(true);
    expect(surface.attributes("disabled")).toBeDefined();
    expect(surface.classes()).toContain("outline-warning/35");
    expect(surface.classes().join(" ")).not.toContain("opacity-60");

    const siteName = wrapper.find<HTMLInputElement>("#site-name");
    expect(siteName.element.value).toBe("Sanaa");
    expect(siteName.classes().join(" ")).not.toContain("opacity-60");
    expect(siteName.classes().join(" ")).not.toContain("opacity-50");
    expect(siteName.classes()).toContain("disabled:opacity-100");
    expect(siteName.classes()).toContain(
      "disabled:[-webkit-text-fill-color:var(--color-text-primary)]",
    );
    siteName.element.value = "Aden";
    await siteName.trigger("input");
    expect(mission.draft.launchSite?.siteName).toBe("Sanaa");

    const aden = wrapper
      .findAll("button")
      .find((button) => button.text().includes("Aden"));
    expect(aden, "Aden preset button rendered").toBeTruthy();
    await aden!.trigger("click");
    expect(mission.draft.launchSite?.siteName).toBe("Sanaa");
  });

  it("localizes Yemen preset labels in Arabic while preserving stored canonical siteName", async () => {
    useI18n().setLocale("ar");
    const mission = useSimulationScenarioStore();
    const m = mountPage();
    wrapper = m.wrapper;
    await wrapper.vm.$nextTick();
    await wrapper.vm.$nextTick();

    const text = wrapper.text();
    expect(text).toContain("صنعاء");
    expect(text).toContain("عدن");
    expect(text).toContain("مأرب");
    expect(text).toContain("اليمن");
    expect(text).not.toContain("Sanaa");
    expect(text).not.toContain("Aden");
    expect(text).not.toContain("Marib");

    const sanaa = wrapper
      .findAll("button")
      .find((b) => b.text().includes("صنعاء"));
    expect(sanaa, "Sanaa preset button rendered in Arabic").toBeTruthy();
    await sanaa!.trigger("click");
    expect(mission.draft.launchSite?.siteName).toBe("Sanaa");
  });
});
