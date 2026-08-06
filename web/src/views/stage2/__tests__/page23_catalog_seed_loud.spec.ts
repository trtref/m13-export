// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-LAUNCH-CATALOG-SEED-LOUD (2026-06-30) — fault-injection suite for the
// Page 2.3 LOCKED CATALOG REFERENCE seed path.
//
// Founding defect: when the page mounts under a catalog reference and the
// `propertiesFor(sourceRocketId)` fetch FAILED (404 / network blip /
// deleted rocket), the `onMounted` call swallowed the rejection with no
// `.catch` (Rule #13 silent swallow), the `watchEffect` seed branch could
// never distinguish "loading" from "failed" so it deferred forever, and
// the template (`<div v-if="setup">` with no `v-else`) rendered NOTHING,
// permanently. The operator saw a blank page with no clue why.
//
// Root-cause fix: tri-state `catalogLoadState` (idle/loading/loaded/failed)
// + bounded timeout escape + family-default fallback that ALWAYS seeds
// once the fetch resolves or times out + a visible amber banner naming
// the failure + a `v-else` loading placeholder. The page is never blank.
//
// This suite pins (Rule #13: every exception path needs a fault test):
//   1. FAILED fetch → catalogSeedFailed banner appears + family default
//      is written (page is NOT blank).
//   2. FAILED fetch → launchSetup is non-null (seed fired despite failure).
//   3. The fetch outcome is captured (no silent swallow): the rejecting
//      propertiesFor propagates to catalogLoadState=failed.
//   4. LOADING window → the `v-else` loading placeholder renders while
//      launchSetup is still null (no blank frame).
//   5. A settled fetch (reject then tick) eventually seeds + clears the
//      loading placeholder (terminal state, not stuck).
//
// @req Rule #13 Rule #15 Rule #29 Rule #59
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { computed, reactive, ref } from "vue";

// ── Module mocks (must run before the SFC import resolves) ──────────────
// The SFC imports `useScenarioStore` + `useRocketStore` at module top
// level, so we stub them here. `propertiesFor` is the controllable fault
// injection point: the test flips `rejectNext` to drive the FAILED arm.
//
// NOTE on unwrapping: a real Pinia store AUTO-UNWRAPS its refs when
// accessed on the store object (e.g. `store.currentScenarioMeta`
// returns the value, not the ref wrapper). To mirror that, we wrap the
// store object itself in `reactive(...)` so nested refs unwrap on read
// — exactly as Pinia does. Wrapping the inner values in `ref()` would
// leave `store.currentScenarioMeta` returning the ref (buggy, and what
// produced `id = '[object Object]'` in an earlier iteration).
const rejectNext = ref(false);
const neverResolve = ref(false);
const catalogElevationDeg = ref(42);
const cachedRecords: Record<string, unknown> = {};

// Plain reactive state holders so the scenario meta + rocket cache can
// be mutated per-test without re-declaring the mock factory.
const scenarioMeta = ref<{ sourceRocketId: string } | null>({
  sourceRocketId: "ghost-rocket-404",
});

vi.mock("@/stores/useScenarioStore", () => ({
  useScenarioStore: () =>
    reactive({
      // `reactive` unwraps `ref` on access — mirrors Pinia behaviour.
      get currentScenarioMeta() {
        return scenarioMeta.value;
      },
    }),
}));

// J-TEST-ISOLATION — `onMounted` also calls `loadLauncherValidation`
// which hits the real `GET /api/launchers`. Stub the launcher API so the
// mount test never touches the network (the catalog-seed path under test
// does NOT depend on the launcher registry).
vi.mock("@/api/launchers", () => ({
  fetchLauncherList: vi.fn(() => Promise.resolve({ archetypes: [] })),
}));

vi.mock("@/components/wizard/launchers/LaunchPlatformPreviewRail.vue", () => ({
  default: {
    name: "LaunchPlatformPreviewRail",
    template: '<div data-testid="rail-stub" />',
    props: ["compact"],
  },
}));

vi.mock("@/stores/useRocketStore", () => ({
  useRocketStore: () =>
    reactive({
      // reactive so `store.propertiesById[id]` unwraps like Pinia does.
      propertiesById: reactive(cachedRecords),
      selectedId: ref(null),
      propertiesFor: vi.fn((id: string) => {
        if (rejectNext.value) {
          return Promise.reject(new Error(`not a known rocket id: ${id}`));
        }
        if (neverResolve.value) {
          // Intentionally never resolves — exercises the timeout escape hatch.
          return new Promise(() => {});
        }
        const record = {
          recommended_mission: {
            launch: {
              elevation_deg: catalogElevationDeg.value,
              azimuth_deg: 123,
              aiming_azimuth_offset_deg: 0.202296,
            },
          },
        };
        cachedRecords[id] = record;
        return Promise.resolve(record);
      }),
    }),
}));

import Page23LaunchSetup from "@/views/stage2/Page23LaunchSetup.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import type { LaunchSetupSpec } from "@/types/simulationScenario";

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
  rejectNext.value = false;
  neverResolve.value = false;
  catalogElevationDeg.value = 42;
  // Clear the shared reactive cache between tests (delete keys, keep ref).
  for (const k of Object.keys(cachedRecords)) {
    delete cachedRecords[k];
  }
  vi.useFakeTimers();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.useRealTimers();
});

async function flush(): Promise<void> {
  // Order matters under fake timers: the rejected/resolved Promise
  // microtasks must drain BEFORE the catalogSeedFailed computed re-runs,
  // and the bounded-timeout `setTimeout` must also advance so the escape
  // hatch can fire. We alternate microtask drains (`await Promise`) with
  // timer drains (`vi.runAllTimersAsync`) in a small loop until both
  // queues settle, then let Vue flush its render queue.
  for (let i = 0; i < 8; i += 1) {
    // Drain microtasks (Promise.then/.catch from propertiesFor).
    for (let j = 0; j < 5; j += 1) {
      await Promise.resolve();
    }
    await vi.runAllTimersAsync();
  }
  await wrapper!.vm.$nextTick();
  await wrapper!.vm.$nextTick();
}

function mountPage(): VueWrapper {
  const mission = useSimulationScenarioStore();
  wrapper = mount(Page23LaunchSetup, {
    global: {
      provide: {
        wizardSigned: ref(false),
        liveDraft: computed(() => mission.draft) as unknown,
      },
      stubs: {
        WizardFooter: {
          name: "WizardFooter",
          template: '<div data-testid="footer-stub" />',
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
        LaunchPlatformPreviewRail: {
          name: "LaunchPlatformPreviewRail",
          template: '<div data-testid="rail-stub" />',
          props: ["compact"],
        },
        PageDiffPanel: {
          name: "PageDiffPanel",
          template: '<div data-testid="diff-stub" />',
          props: ["pagePrefix", "title"],
        },
        ModifiedBadge: {
          name: "ModifiedBadge",
          template: "<div><slot /></div>",
          props: ["fieldPath", "label", "formatter"],
        },
      },
    },
  });
  return wrapper;
}

describe("Page 2.3 — catalog seed fail-loud (J-LAUNCH-CATALOG-SEED-LOUD)", () => {
  it("1. FAILED fetch surfaces the amber banner (not a blank page)", async () => {
    rejectNext.value = true;
    const w = mountPage();
    await flush();

    const banner = w.find('[data-testid="launch-catalog-seed-failed-banner"]');
    expect(banner.exists()).toBe(true);
    expect(banner.attributes("role")).toBe("alert");
    // The banner names the failure honestly — the operator is told the
    // shown values are family defaults, not catalog truth (Rule #13).
    expect(banner.text()).toMatch(/family defaults|افتِراضات العائلَة/i);
  });

  it("2. FAILED fetch still seeds a family default so launchSetup is non-null", async () => {
    rejectNext.value = true;
    mountPage();
    await flush();

    const mission = useSimulationScenarioStore();
    // The page must NOT be blank: launchSetup was seeded despite the
    // failed fetch (the whole point of the fix).
    expect(mission.draft.launchSetup).not.toBeNull();
    const setup = mission.draft.launchSetup as LaunchSetupSpec;
    expect(Number.isFinite(setup.elevation_deg)).toBe(true);
    expect(setup.elevation_deg).toBeGreaterThanOrEqual(1);
    expect(setup.elevation_deg).toBeLessThanOrEqual(90);
  });

  it("3. the rejecting propertiesFor propagates (no silent swallow)", async () => {
    rejectNext.value = true;
    const w = mountPage();
    await flush();

    // Pre-fix the rejection vanished with no `.catch` and the page stayed
    // blank forever. Now the catalogSeedFailed banner proves the rejection
    // was captured into catalogLoadState and surfaced visibly.
    expect(
      w.find('[data-testid="launch-catalog-seed-failed-banner"]').exists(),
    ).toBe(true);
    // And the loading placeholder must be GONE (terminal state, not stuck).
    expect(w.find('[data-testid="launch-catalog-seed-loading"]').exists()).toBe(
      false,
    );
  });

  it("4. LOADING window shows the loading placeholder while launchSetup is null", async () => {
    neverResolve.value = true;
    const w = mountPage();
    // Flush microtasks only — do NOT advance timers yet, so we observe the
    // loading window before the timeout escape fires.
    await w.vm.$nextTick();
    await w.vm.$nextTick();

    const placeholder = w.find('[data-testid="launch-catalog-seed-loading"]');
    expect(placeholder.exists()).toBe(true);
    // The page is NOT blank during the bounded wait — there is a v-else.
    expect(placeholder.text().length).toBeGreaterThan(0);
  });

  it("5. a hung fetch eventually escapes via the timeout + seeds the default", async () => {
    neverResolve.value = true;
    const w = mountPage();
    // Advance fake timers past CATALOG_SEED_TIMEOUT_MS (8000ms) so the
    // escape hatch flips catalogLoadState to "failed" → the seed runs.
    vi.advanceTimersByTime(9000);
    await flush();

    const mission = useSimulationScenarioStore();
    // The page escaped the hung fetch and is no longer blank.
    expect(mission.draft.launchSetup).not.toBeNull();
    // The amber banner is shown (timeout → treated as failure → honest).
    expect(
      w.find('[data-testid="launch-catalog-seed-failed-banner"]').exists(),
    ).toBe(true);
    // Loading placeholder is gone — terminal state.
    expect(w.find('[data-testid="launch-catalog-seed-loading"]').exists()).toBe(
      false,
    );
  });

  it("6. a SUCCESSFUL fetch seeds the catalog launch values and shows no false alarm", async () => {
    // Sanity guard: the honest banner must only fire on failure, not on
    // the happy path. The catalog azimuth is deliberately non-default
    // (123°, not the family fallback 90°) so the test proves the
    // catalog-reference seed is the source, not a shadow default.
    mountPage();
    await flush();

    const mission = useSimulationScenarioStore();
    expect(mission.draft.launchSetup).not.toBeNull();
    const setup = mission.draft.launchSetup as LaunchSetupSpec;
    // The catalog's verified values are preferred over family defaults.
    expect(setup.elevation_deg).toBe(42);
    expect(setup.azimuth_deg).toBe(123);
    expect(setup.aiming_azimuth_offset_deg).toBeCloseTo(0.202296, 10);
    expect(
      wrapper!.find('[data-testid="launch-aiming-offset-input"]').exists(),
    ).toBe(true);
    expect(
      wrapper!.find('[data-testid="launch-heading-equation"]').text(),
    ).toContain("122.797704");
    expect(
      wrapper!
        .find('[data-testid="launch-catalog-seed-failed-banner"]')
        .exists(),
    ).toBe(false);
  });

  it("7. a level air-launch catalog cannot seed an invalid persisted setup", async () => {
    catalogElevationDeg.value = 0;
    mountPage();
    await flush();

    expect(useSimulationScenarioStore().draft.launchSetup?.elevation_deg).toBe(1);
  });
});
