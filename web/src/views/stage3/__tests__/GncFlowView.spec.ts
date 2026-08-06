// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/views/stage3/__tests__/GncFlowView.spec.ts
//
// J-GNC-LIVE-LAB.2.A — Mount + contract tests for the GNC Flow View
// shell. Covers:
//
//   * The hero `<GncLiveComparisonPanel>` is mounted.
//   * `onMounted` kicks off `runReference()` AND wires the watchers.
//   * `buildCurrentRequest()` (the bridge from gnc.draft → RunRequest)
//     emits the correct backend ids from the live store + carries
//     `stop_on_ground_impact: true` (gap E parity with the reference).
//   * The cockpit shell renders the compact command strip, shortcut hint,
//     one floating section tool, and an uninterrupted flight canvas.
//   * The store is wired via `wireWatchers` with the production
//     debounce window (1 s default).
//
// Plotly is stubbed (same trick as the panel spec). The store's
// `runReference` is spied so we can assert the mount-kickoff without
// firing a real network call.

import {
  mount,
  shallowMount,
  flushPromises,
  enableAutoUnmount,
} from "@vue/test-utils";
import { setActivePinia, createPinia, disposePinia, type Pinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import GncFlowView from "../GncFlowView.vue";
import GncLiveComparisonPanel from "@/components/gnc/GncLiveComparisonPanel.vue";
import GncReviewCard from "@/components/gnc/GncReviewCard.vue";
import * as simApi from "@/api/sim";
import * as gncApi from "@/api/gnc";
import * as simulationScenariosApi from "@/api/simulationScenarios";
import * as parametersApi from "@/api/parameters";
import * as referenceTrajectoryApi from "@/api/referenceTrajectory";
import * as rocketsApi from "@/api/rockets";
import * as vehiclesApi from "@/api/vehicles";
import { freshGncDraft } from "@/types/gnc";
import { freshRcsConfig } from "@/types/components";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshVehicleDraft, makeFreshStage } from "@/types/vehicle";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import { useGncStore } from "@/stores/useGncStore";
import { useGainScheduleStore } from "@/stores/useGainScheduleStore";
// J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — exercises the helper that
// pairs seeker_override + target_pose, so the test needs the mission
// store to author engagement targets.
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useSimStore } from "@/stores/useSimStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useParametersStore } from "@/stores/useParametersStore";

const TEST_SCHEDULER_PARAMETERS: parametersApi.ParamSummary[] = [
  ["scheduler.nav_rate_hz", 100, [100, 100]],
  ["scheduler.control_rate_hz", 100, [100, 100]],
  ["scheduler.guidance_rate_hz", 100, [10, 200]],
  ["scheduler.telemetry_rate_hz", 50, [1, 200]],
  ["scheduler.health_rate_hz", 10, [1, 100]],
].map(([id, value, range]) => ({
  id: id as string,
  kind: "int",
  value: value as number,
  version: 0,
  dal: "B",
  reload: "warm",
  range: range as [number, number],
  unit: "Hz",
}));

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const gncServerHarness = vi.hoisted(() => {
  const state = {
    draft: {} as Record<string, unknown>,
    version: 1,
  };
  const wireClone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
  const fakeRecord = () => ({
    id: "test-gnc-draft-id",
    ownerActor: "operator",
    draft: wireClone(state.draft),
    version: state.version,
    signedAt: null,
    signedBy: null,
    signedHash: null,
    signMarginGate: null,
    createdAt: new Date().toISOString(),
    lastEditedAt: null,
  });
  return { state, wireClone, fakeRecord };
});

const flowRouterHarness = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
}));
// J-GNC-NAV-COLLAPSE — the work mode now lives in the route, so the view reads
// `useRoute()`. An empty `params` bag is the "no explicit mode" deep link, i.e.
// the view falls back to the operator view-model's default work mode.
const flowRouteHarness = vi.hoisted(() => ({
  name: "stage.gnc.live-lab",
  params: {} as Record<string, string>,
  query: {} as Record<string, string>,
}));
vi.mock("vue-router", async (importOriginal) => {
  const actual = await importOriginal<typeof import("vue-router")>();
  return {
    ...actual,
    useRouter: () => flowRouterHarness,
    useRoute: () => flowRouteHarness,
  };
});

// Plotly stub — the panel reaches the browser bundle through the local loader.
// Keep the loader boundary mocked: importing `plotly.js-dist-min` directly in
// jsdom initializes canvas, Worker and Blob code before the module mock can
// protect the test process.
const flowPlotlyHarness = vi.hoisted(() => {
  const react = vi.fn(
    async (element: object, data: unknown, layout: unknown) => {
      Object.assign(element, {
        data,
        layout,
        on() {
          return element;
        },
        removeAllListeners() {
          return element;
        },
      });
    },
  );
  return {
    react,
    relayout: vi.fn(async () => undefined),
    addTraces: vi.fn(async () => undefined),
    deleteTraces: vi.fn(async () => undefined),
    purge: vi.fn(() => undefined),
    Plots: { resize: vi.fn(async () => undefined) },
  };
});

vi.mock("@/lib/plotly-loader", () => ({
  loadPlotly: vi.fn(async () => flowPlotlyHarness),
}));

// Type-only imports can still cause Vite to resolve the package in some
// transforms, so retain the direct module guard as a second boundary.
vi.mock("plotly.js-dist-min", () => {
  return { default: flowPlotlyHarness, ...flowPlotlyHarness };
});

// Slice 2.B.4 — GncControlCard now imports `useDesignFeedback` (WASM)
// + `vehicleDraftToDesignSpec` + `getDefaultLaunchAngleDeg` for the
// stability filter wiring. Stub them so mounting GncFlowView (which
// hosts GncControlCard) doesn't try to spin up Emscripten in jsdom.
// Same stubs as in GncControlCard.spec.ts — kept duplicated rather
// than extracted so each test file is self-contained.
vi.mock("@/lib/wasm/useDesignFeedback", () => ({
  useDesignFeedback: () => ({
    staticMarginDry: { value: null },
    update: vi.fn(),
  }),
}));
vi.mock("@/composers/draftToDesignSpec", () => ({
  vehicleDraftToDesignSpec: () => null,
}));
// The mock covers every named export GncFlowView's child cards reach
// for on mount. GncGuidanceCard reads `getDefaultMissileSpeedMps` +
// `pickRangeLd` from this module (J-GNC-LIVE-LAB.GUIDANCE-EXPERT —
// glide L/D family-derived default + PN saturation badge input). The
// mock returns deterministic stand-ins so the Card paints without
// hitting the real family taxonomy + the test stays isolated.
// F-FE-1/2 — keep the auto-seed recommendation fetch deterministic + offline.
// Default stub returns null (no verified combo) so existing mount tests never
// hit the network; per-test overrides via `vi.mocked(...).mockResolvedValueOnce`.
// importOriginal preserves every other @/api/rockets export the view uses.
vi.mock("@/api/rockets", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/rockets")>();
  return { ...actual, fetchRecommendedGnc: vi.fn().mockResolvedValue(null) };
});

vi.mock("@/api/vehicles", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/vehicles")>();
  return {
    ...actual,
    getVehicle: vi.fn(),
    createVehicle: vi.fn(),
  };
});

vi.mock("@/api/simulationScenarios", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/simulationScenarios")>();
  return {
    ...actual,
    getSimulationScenario: vi.fn(),
    createSimulationScenario: vi.fn(),
  };
});

vi.mock("@/api/referenceTrajectory", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/api/referenceTrajectory")>();
  return {
    ...actual,
    fetchGeneratedReferenceTrajectory: vi
      .fn()
      .mockRejectedValue(new Error("no Mission reference in this test")),
  };
});

// J-R7.RULE70.RULE71.GNC — GncFlowView.vue::onMounted (line ~1886) now calls
// `gnc.ensureCreated()` so the GNC draft gets a server-side record for the
// OCC (optimistic concurrency control) flow. That method POSTs to
// `/gnc-config/drafts` via `@/api/gnc.createGncDraft`. Without this mock the
// mount under jsdom fires a real axios POST to 127.0.0.1:3000 → ECONNREFUSED
// → the entire GncFlowView spec cascades 52 failures. The mock mirrors the
// `gnc_occ.spec.ts` pattern: returns a stable `GncRecord` so the store's
// server-sync state hydrates cleanly without network. importOriginal keeps
// every type-only re-export (e.g. `TemplatesResponse`, `TemplateInfo`) intact
// for the source-text contract tests below that reference them.
vi.mock("@/api/gnc", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/gnc")>();
  return {
    ...actual,
    createGncDraft: vi.fn().mockImplementation(async (draft) => {
      gncServerHarness.state.draft = gncServerHarness.wireClone(
        draft as unknown as Record<string, unknown>,
      );
      return gncServerHarness.fakeRecord();
    }),
    getGncDraft: vi
      .fn()
      .mockImplementation(async () => gncServerHarness.fakeRecord()),
    patchGncDraft: vi.fn().mockImplementation(async (_id, draft) => {
      gncServerHarness.state.draft = gncServerHarness.wireClone(
        draft as unknown as Record<string, unknown>,
      );
      gncServerHarness.state.version += 1;
      return gncServerHarness.fakeRecord();
    }),
    signGncDraft: vi
      .fn()
      .mockImplementation(async () => gncServerHarness.fakeRecord()),
  };
});

vi.mock("@/composers/familyDesignProfile", () => ({
  getDefaultLaunchAngleDeg: () => 85,
  getDefaultMissileSpeedMps: () => 600,
  pickRangeLd: () => 3.0,
}));

// Every mount owns async onMounted work and every Pinia store owns cross-tab
// subscriptions/debounce timers. Replacing only the active Pinia does not
// dispose the previous one, so old GNC stores could consume a later test's
// rehydrate mock and overwrite its shared server harness. Unmount and dispose
// at the real test boundary to make lifecycle ordering deterministic.
enableAutoUnmount(afterEach);
let testPinia: Pinia | null = null;

beforeEach(() => {
  // Clear the persisted GNC draft — useGncStore.load() reads localStorage
  // (key `jihad.gnc.draft.v3`), so a control mutation by an earlier
  // test bleeds into the "empty draft" case otherwise. The vehicle
  // store has its own v3 key too, clear both defensively.
  if (typeof localStorage !== "undefined") localStorage.clear();
  testPinia = createPinia();
  setActivePinia(testPinia);
  gncServerHarness.state.draft = {};
  gncServerHarness.state.version = 1;
  flowRouterHarness.push.mockReset();
  flowRouterHarness.replace.mockReset();
  flowRouterHarness.replace.mockResolvedValue(undefined);
  vi.mocked(gncApi.createGncDraft).mockImplementation(async (draft) => {
    gncServerHarness.state.draft = gncServerHarness.wireClone(
      draft as unknown as Record<string, unknown>,
    );
    return gncServerHarness.fakeRecord();
  });
  vi.mocked(gncApi.getGncDraft).mockImplementation(async () =>
    gncServerHarness.fakeRecord(),
  );
  vi.mocked(gncApi.patchGncDraft).mockImplementation(async (_id, draft) => {
    gncServerHarness.state.draft = gncServerHarness.wireClone(
      draft as unknown as Record<string, unknown>,
    );
    gncServerHarness.state.version += 1;
    return gncServerHarness.fakeRecord();
  });
  vi.mocked(gncApi.signGncDraft).mockImplementation(async () =>
    gncServerHarness.fakeRecord(),
  );
  vi.mocked(
    referenceTrajectoryApi.fetchGeneratedReferenceTrajectory,
  ).mockRejectedValue(new Error("no Mission reference in this test"));
  // Stub the network so an unspied mount(GncFlowView) doesn't fire a
  // real POST /api/runs at jsdom (the kick-off `runReference` does
  // that on mount). Rule #36 honesty: we're NOT pretending the run
  // succeeded — we just keep the fetch out of the test process.
  vi.spyOn(simApi, "runSim").mockRejectedValue(
    new Error("test-isolated network"),
  );
  vi.spyOn(parametersApi, "getParametersInfo").mockResolvedValue({
    store_version: 0,
    record_count: TEST_SCHEDULER_PARAMETERS.length,
    flight_mode: false,
  });
  vi.spyOn(parametersApi, "listParameters").mockResolvedValue(
    TEST_SCHEDULER_PARAMETERS,
  );
  vi.spyOn(gncApi, "validateGncConfig").mockResolvedValue({
    valid: true,
    config: freshGncDraft(),
    errors: [],
    readiness: { isReady: true, gaps: [] },
  });
  // F-FE-1/2 — the recommended-combo fetch is a module-level vi.fn (mocked at
  // the top of the file). Reset its call log + restore the default null
  // resolution every test so the auto-seed call-count assertions are not
  // polluted by sibling mount tests that mount GncFlowView with a lineage
  // vehicle (those legitimately fire the fetch; the null resolution no-ops).
  vi.mocked(rocketsApi.fetchRecommendedGnc).mockReset();
  vi.mocked(rocketsApi.fetchRecommendedGnc).mockResolvedValue(null);
});

afterEach(() => {
  if (testPinia !== null) {
    disposePinia(testPinia);
    testPinia = null;
  }
});

// ── Source-text contract ────────────────────────────────────────────

describe("GncFlowView — source-text contract", () => {
  const src = readSrc("src/views/stage3/GncFlowView.vue");

  it("feeds current/reference flight horizons into pre-Run guidance reachability warnings", () => {
    expect(src).toContain("guidanceValidationContext");
    expect(src).toContain("lab.currentTrajectory?.meta.flight_time_s");
    expect(src).toContain("lab.missionReference?.path");
    expect(src).not.toContain("lab.referenceTrajectory?.meta.flight_time_s");
    expect(src).toContain('expectedFlightEndBasis: "closed_loop_current"');
    expect(src).toContain('expectedFlightEndBasis: "mission_reference"');
    expect(src).toContain("gnc.setValidationContext(context)");
    expect(src).toContain('data-testid="gnc-guidance-reachability-warning"');
  });

  it("Rule #70/#81 — drains the GNC autosave before authoritative rehydrate", () => {
    expect(src).toContain("const flushOk = await gnc.flush()");
    const prepareIndex = src.indexOf("await prepareEditableGncRunSource()");
    const rehydrateIndex = src.indexOf(
      "vehicle.rehydrateServerRecord()",
      prepareIndex,
    );
    expect(prepareIndex).toBeGreaterThan(-1);
    expect(rehydrateIndex).toBeGreaterThan(prepareIndex);
  });

  it("Rule #23 — hosts the existing GncLiveComparisonPanel as the flight canvas (no duplicate impl)", () => {
    expect(src).toMatch(
      /import GncLiveComparisonPanel from ["']@\/components\/gnc\/GncLiveComparisonPanel\.vue["']/,
    );
    const templateSource = src.slice(src.indexOf("<template>"));
    const comparisonHost = templateSource.match(
      /<GncLiveComparisonPanel\b[\s\S]*?\/>/,
    )?.[0];
    expect(comparisonHost).toBeDefined();
    expect(comparisonHost).toContain('chrome="canvas"');
    expect(comparisonHost).toContain(':active-work-mode="activeWorkMode"');
  });

  it("passes the active decision mode into the compact run-context line", () => {
    const templateSource = src.slice(src.indexOf("<template>"));
    const statusBarHost = templateSource.match(
      /<GncOperatorStatusBar\b[\s\S]*?>/,
    )?.[0];
    expect(statusBarHost).toBeDefined();
    expect(statusBarHost).toContain(':active-work-mode="activeWorkMode"');
  });

  it("passes only the latest current-run seeker report into the Seeker card", () => {
    expect(src).toMatch(
      /<GncSeekerCard[\s\S]{0,180}:run-report="lab\.currentRunResponse\?\.seeker \?\? null"/,
    );
    expect(src).toMatch(
      /watch\([\s\S]{0,100}\(\) => gnc\.draft\.seeker[\s\S]{0,160}lab\.invalidateCurrentResultForInputChange\(\)[\s\S]{0,100}flush: ["']sync["']/,
    );
  });

  it("wires the watchers on mount + defers the reference to an explicit operator button (J-GNC-REF-MANUAL)", () => {
    // J-GNC-REF-MANUAL — entering the GNC no longer auto-runs the naked-sim
    // reference. The watchers still wire on mount (so a post-confirm draft
    // edit re-runs the CURRENT trajectory), but the reference baseline is
    // generated ONLY by the operator's explicit "Generate reference" button
    // (`runReferenceNow`) in both modes.
    // F-FE-1/2 — onMounted is async (awaits maybeSeedRecommended).
    expect(src).toMatch(/onMounted\(async \(\) => \{/);
    expect(src).toMatch(
      /lab\.wireWatchers\([\s\S]{0,100}buildCurrentRequest,[\s\S]{0,100}1000,[\s\S]{0,100}prepareEditableGncRunSource/,
    );
    expect(src).toMatch(
      /function onConfirmSimSettings\(settings: GncSimSettings\): void \{/,
    );
    expect(src).toMatch(/lab\.confirmSimSettings\(settings\)/);
    // The confirm handler must NOT fire any reference run — the reference is
    // now manual (button-driven).
    expect(src).not.toMatch(
      /function onConfirmSimSettings[\s\S]{0,400}runReferenceWhenRunSourceReady\(\)/,
    );
    expect(src).not.toMatch(
      /function onConfirmSimSettings[\s\S]{0,400}runReferenceForCatalogAnalysis\(\)/,
    );
    // The operator-triggered run branches by mode.
    expect(src).toMatch(/async function runReferenceNow\(\): Promise<void> \{/);
    expect(src).toMatch(
      /async function runReferenceNow[\s\S]{0,300}await runReferenceForCatalogAnalysis\(\)/,
    );
    expect(src).toMatch(
      /async function runReferenceNow[\s\S]{0,300}await runReferenceWhenRunSourceReady\(\)/,
    );
    expect(src).toMatch(/function runReferenceWhenRunSourceReady/);
    expect(src).toMatch(/await ensureRunSourceReady\(\)/);
    expect(src).toMatch(/await gnc\.validate\(\)/);
    expect(src).toMatch(/async function runReferenceForCatalogAnalysis/);
    expect(src).toMatch(/await lab\.runCurrent\(buildCurrentRequest\(\), \{/);
    expect(src).toMatch(/await scenarioStore\.run\(\s*scenarioId,\s*\{/);
    // The locked-mode mount auto-confirms sim settings (so the Lab renders)
    // but does NOT run the reference — that waits for the button too.
    expect(src).toMatch(
      /if \(isCatalogWorkspaceLocked\.value\) \{[\s\S]{0,200}lab\.confirmSimSettings\(lab\.simSettings\);\s*\n\s*\}\n\}\);/,
    );
    // The explicit "Generate reference" button is wired to the handler.
    expect(src).toMatch(
      /data-testid="gnc-generate-reference"[\s\S]{0,120}@click="runReferenceNow"/,
    );
  });

  it("blocks Run and surfaces the authoritative guidance/controller mismatch", async () => {
    vi.mocked(gncApi.validateGncConfig).mockResolvedValueOnce({
      valid: false,
      config: freshGncDraft(),
      errors: [
        {
          loc: ["guidance", "program", "0", "lawId"],
          msg: "PN-biased cannot command Dynamic Inversion: angular_acceleration_body is required",
          type: "dispatch_drift.guidance_control_domain_incompatible",
        },
      ],
      readiness: { isReady: false, gaps: ["guidance"] },
    });
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    const run = wrapper.get('[data-testid="gnc-run-current-now"]');
    expect((run.element as HTMLButtonElement).disabled).toBe(true);
    const alert = wrapper.get('[data-testid="gnc-runtime-dispatch-error"]');
    expect(alert.text()).toContain("angular_acceleration_body");
    expect(alert.attributes("role")).toBe("alert");
    wrapper.unmount();
  });

  it("blocks Run for a persisted Adaptive L1 draft and explains design-time status", async () => {
    vi.mocked(gncApi.validateGncConfig).mockResolvedValueOnce({
      valid: false,
      config: freshGncDraft(),
      errors: [
        {
          loc: ["control", "backend"],
          msg: "Adaptive L1 is a SISO design-time tool, not an AutopilotBackend.",
          type: "dispatch_drift.control_backend_not_runnable",
        },
      ],
      readiness: { isReady: false, gaps: ["control"] },
    });
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(
      (
        wrapper.get('[data-testid="gnc-run-current-now"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(
      wrapper.get('[data-testid="gnc-runtime-dispatch-error"]').text(),
    ).toContain("design-time tool");
    wrapper.unmount();
  });

  it("J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — gate renders before the Lab in both modes (operational, not data)", () => {
    expect(src).toMatch(
      /import GncSimSettingsGate from ["']@\/components\/gnc\/GncSimSettingsGate\.vue["']/,
    );
    expect(src).toMatch(/<GncSimSettingsGate/);
    // J-GNC-CATALOG-BROWSE — the sim-settings gate is an OPERATIONAL control
    // (run config), not catalog data, so it is gated purely on whether the
    // operator has confirmed settings — NOT on isWizardLocked. Catalog mode
    // auto-confirms on mount (so the Lab renders) but the gate stays reopenable.
    expect(src).toMatch(
      /v-if="!lab\.simSettingsConfirmed \|\| !params\.loaded"/,
    );
    expect(src).toMatch(/@confirm="onConfirmSimSettings"/);
    // The whole Lab cockpit is the v-else branch.
    expect(src).toMatch(/v-else[\s\S]{0,160}data-testid="gnc-cockpit-shell"/);
  });

  it("J-CAT-SCEN.8 — provides wizardLocked and freezes authoring while keeping read-only inspection alive", () => {
    expect(src).toMatch(/import ScenarioModeBanner/);
    expect(src).toMatch(/useScenarioStore/);
    expect(src).toMatch(/const isCatalogWorkspaceLocked = computed/);
    expect(src).toMatch(/provide\("wizardLocked", isWizardLocked\)/);
    expect(src).toMatch(
      /isCatalogWorkspaceLocked\.value \|\| gnc\.signedAt !== null/,
    );
    expect(src).toMatch(/gnc\.setAuthoringLocked\(locked\)/);
    expect(src).toMatch(
      /<ScenarioModeBanner v-if="isCatalogWorkspaceLocked" \/>/,
    );
    expect(src).toMatch(/if \(isWizardLocked\.value\) return;/);
    expect(src).toContain('data-testid="gnc-fork-signed-to-edit"');
    // J-GNC-CATALOG-BROWSE — the reference-source picker is a BROWSE control:
    // it stays operational in catalog mode (only DATA editing is locked).
    expect(src).toMatch(/:open="pickerOpen"/);
    expect(src).toMatch(
      /:disabled="lab\.loadingReference"[\s\S]{0,180}data-testid="gnc-live-source-open-picker"/,
    );
    expect(src).toMatch(
      /data-testid="gnc-reopen-sim-settings"[\s\S]{0,80}@click="lab\.reopenSimSettings\(\)"/,
    );
    // J-GNC-NAV-COLLAPSE — Auto/Manual is an execution POLICY, not a view mode,
    // so it hangs off the Run button as a split-button menu instead of standing
    // alone in the command strip competing with the real navigation levels.
    expect(src).toMatch(/data-testid="gnc-run-split-button"/);
    expect(src).toMatch(
      /data-testid="gnc-run-mode-menu-trigger"[\s\S]{0,200}@click="runModeMenuOpen = !runModeMenuOpen"/,
    );
    expect(src).toMatch(
      /data-testid="gnc-run-mode-auto"[\s\S]{0,80}@click="setRunMode\(true\)"/,
    );
    expect(src).toMatch(
      /data-testid="gnc-run-mode-manual"[\s\S]{0,80}@click="setRunMode\(false\)"/,
    );
    expect(src).toMatch(
      /function setRunMode[\s\S]{0,160}lab\.setAutoRunCurrent\(auto\)/,
    );
    expect(src).toMatch(
      /data-testid="gnc-run-current-now"[\s\S]{0,80}@click="lab\.runPendingCurrent\(\)"/,
    );
    expect(src).toMatch(/data-testid="gnc-inspector-lock-fieldset"/);
    // J-CAT-LOCK-REVIEW-EXEMPT — every authoring / analysis section locks;
    // Review stays live because it has no direct catalog authoring inputs.
    expect(src).toMatch(/function inspectorFieldsetDisabled/);
    expect(src).toMatch(/OPERATIONAL_ANALYSIS_SECTIONS/);
    expect(src).toMatch(/"review"/);
    expect(src).toMatch(/"mc"/);
    expect(src).toMatch(/"sensitivity"/);
    expect(src).toMatch(/"faults"/);
    expect(src).toMatch(/:disabled="inspectorFieldsetDisabled\(section\.id\)"/);
    expect(src).toMatch(/:read-only="isWizardLocked"/);
    expect(src).toMatch(
      /<GncNavigationCard[\s\S]{0,140}:read-only="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncGuidanceCard[\s\S]{0,140}:read-only="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncSeekerCard[\s\S]{0,140}:read-only="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncControlCard[\s\S]{0,160}:read-only="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncAllocationCard[\s\S]{0,120}:read-only="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncMonteCarloPanel[\s\S]{0,160}:catalog-reference-locked="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncSensitivityCard[\s\S]{0,160}:catalog-reference-locked="isWizardLocked"/,
    );
    expect(src).toMatch(
      /<GncFaultInjectionPanel[\s\S]{0,160}:catalog-reference-locked="isWizardLocked"/,
    );
    expect(src).toContain('data-testid="gnc-inspector-readonly-notice"');
    expect(src).toContain("lockedOperationalInspectorBody");
    expect(src).toContain("disabled:opacity-100");
    expect(src).toContain('data-testid="gnc-fork-signed-to-edit"');
  });

  it("J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — operator settings reach the current run (dt/duration/integrator)", () => {
    expect(src).toMatch(/const s = lab\.simSettings/);
    expect(src).toMatch(/req\.dt = s\.dtS/);
    expect(src).toMatch(/req\.duration = s\.durationS/);
    expect(src).not.toContain("MIN_WIRE_DURATION_S");
    expect(src).not.toContain("ABSOLUTE_MIN_WIRE_DURATION_S");
    expect(src).toMatch(/req\.integrator = s\.integrator/);
  });

  it("Rule #16/#101 — signed scheduler rows are mandatory and reach every current RunRequest", () => {
    expect(src).toContain("await params.refresh()");
    expect(src).toContain(
      "req.scheduler_rates = resolveSignedSchedulerRates()",
    );
    expect(src).toContain("schedulerRatesFromParameterStore(params.get)");
    expect(src).not.toContain('params.get("scheduler.nav_rate_hz")?.value');
    expect(src).not.toContain("scheduler_rates = {");
  });

  it("J-FAULT.LIVE-LAB-WIRE — operational fault holders reach the current RunRequest", () => {
    expect(src).toMatch(
      /req\.actuator_faults = gnc\.draft\.allocation\?\.faults \?\? null/,
    );
    expect(src).toMatch(
      /req\.engine_faults = gnc\.draft\.engineFaults \?\? null/,
    );
    expect(src).toMatch(/req\.pogo_fault = gnc\.draft\.pogoFault \?\? null/);
    expect(src).toMatch(/req\.fcs_fault = gnc\.draft\.fcsFault \?\? null/);
    expect(src).toMatch(/req\.comms_fault = gnc\.draft\.commsFault \?\? null/);
    expect(src).toMatch(/req\.power_fault = gnc\.draft\.powerFault \?\? null/);
    expect(src).toMatch(
      /req\.environment_fault = gnc\.draft\.environmentFault \?\? null/,
    );
    expect(src).toMatch(
      /req\.recontact_fault = gnc\.draft\.recontactFault \?\? null/,
    );
    expect(src).toMatch(
      /req\.plume_impingement_fault = gnc\.draft\.plumeImpingementFault \?\? null/,
    );
    expect(src).toMatch(
      /req\.tumble_fault = gnc\.draft\.tumbleFault \?\? null/,
    );
    expect(src).toMatch(
      /req\.separation_fault = gnc\.draft\.separationFault \?\? null/,
    );
  });

  it("Rule #36 — buildCurrentRequest omits empty backend ids (no synthetic defaults)", () => {
    // Only forwards a field WHEN the draft carries it; otherwise the
    // server's Pydantic defaults handle the omission (bit-exact legacy).
    // Post-J-LIVELAB-SHARED-RUN-CONTEXT (2026-06-12): the preset (and
    // every nullable shared-context field) routes through the shared
    // composer's `ctx.preset`. The conditional pattern guarantees the
    // wire stays bit-exact with the legacy `if (vehicle.draft.cloneSource)`
    // shape (Rule #20).
    expect(src).toMatch(/if \(ctx\.preset\) req\.preset = ctx\.preset/);
    expect(src).toMatch(
      /if \(draft\.navigation\?\.backend\)\s+req\.navigation_backend = draft\.navigation\.backend/,
    );
    expect(src).toMatch(
      /if \(draft\.control\?\.backend\) req\.control_backend = draft\.control\.backend/,
    );
    expect(src).toMatch(
      /if \(draft\.allocation\?\.backend\)\s+req\.allocation_backend = draft\.allocation\.backend/,
    );
  });

  it("gap E parity — current run carries stop_on_ground_impact", () => {
    // Current trajectory MUST land at impact like the reference does;
    // otherwise the two end at different times + the chart is
    // visually misleading.
    expect(src).toMatch(/stop_on_ground_impact: true/);
  });

  it("single-viewport cockpit — compact command facts use accessible disclosures", () => {
    expect(src).toMatch(/data-testid="gnc-command-strip"/);
    expect(src).toMatch(
      /class="[^"]*gnc-command-strip[^"]*h-auto[^"]*overflow-visible[^"]*"[\s\S]{0,80}data-testid="gnc-command-strip"/,
    );
    expect(src).not.toMatch(/gnc-command-strip[^"\n]*lg:h-10/);
    expect(src).not.toMatch(/gnc-command-strip[^"\n]*overflow-x-auto/);
    expect(src).toMatch(
      /data-testid="gnc-command-status-rail"[\s\S]{0,260}data-testid="gnc-command-identity"/,
    );
    expect(src.indexOf('data-testid="gnc-command-status-rail"')).toBeLessThan(
      src.indexOf('data-testid="gnc-command-actions"'),
    );
    expect(src).toMatch(
      /data-testid="gnc-command-actions"[\s\S]{0,160}data-command-row="tools-popover"/,
    );
    expect(src).toMatch(/data-testid="gnc-command-actions-summary"/);
    expect(src).toMatch(/data-testid="gnc-command-actions-toggle"/);
    expect(src).toMatch(/data-testid="gnc-command-actions-menu"/);
    expect(src).toMatch(/data-actions-state=/);
    expect(src).toMatch(/aria-haspopup="dialog"/);
    expect(src).toMatch(/t\("gncLiveLab\.tools"\)/);
    expect(src).toMatch(/<template #navigation>[\s\S]{0,200}<GncWorkModeNav/);
    expect(src.indexOf('data-testid="gnc-command-strip"')).toBeLessThan(
      src.indexOf('data-testid="gnc-command-alerts"'),
    );
    expect(src).toMatch(
      /data-testid="gnc-command-alerts"[\s\S]{0,2400}data-testid="gnc-runtime-dispatch-error"/,
    );
    expect(src).not.toMatch(/gnc-command-actions-scroll/);
    expect(src).not.toMatch(/gnc-command-scroll-affordance/);
    expect(src).toMatch(/data-testid="gnc-command-identity"/);
    expect(src).toMatch(/data-testid="gnc-command-status-group"/);
    expect(src).toMatch(
      /data-testid="gnc-command-status-group"[\s\S]{0,260}<ScenarioModeBanner inline \/>/,
    );
    expect(src).toMatch(/data-testid="gnc-command-kpis"/);
    expect(src).toMatch(/data-layout-priority="canvas"/);
    expect(src).toMatch(/data-min-canvas-px="256"/);
    expect(src).toMatch(
      /class="inline-flex max-w-\[9rem\][^"]*"[\s\S]{0,100}data-rule-95-banner/,
    );
    const sourcePickerIndex = src.indexOf(
      'data-testid="gnc-live-source-open-picker"',
    );
    const sourcePickerEnd = src.indexOf("</button>", sourcePickerIndex);
    expect(sourcePickerIndex).toBeGreaterThan(-1);
    expect(src.slice(sourcePickerIndex, sourcePickerEnd)).toContain(
      't("gncLiveLab.sourceTelemetry")',
    );
    const simSettingsButtonIndex = src.indexOf(
      'data-testid="gnc-reopen-sim-settings"',
    );
    const simSettingsButtonEnd = src.indexOf(
      "</button>",
      simSettingsButtonIndex,
    );
    const simSettingsButtonSource = src.slice(
      simSettingsButtonIndex,
      simSettingsButtonEnd,
    );
    expect(simSettingsButtonSource).toContain(
      't("gncLiveLab.simSettingsButton")',
    );
    expect(simSettingsButtonSource).not.toContain("hidden sm:inline");
    expect(src).not.toMatch(
      /class="ms-auto flex shrink-0 items-center gap-2 text-3xs"/,
    );
    expect(src).toMatch(/data-testid="gnc-shortcut-hint"/);
    expect(src).toMatch(/data-testid="gnc-shortcut-button"/);
    expect(src).toMatch(/data-testid="gnc-open-review"/);
    expect(src).toMatch(/data-testid="gnc-canvas-stack"/);
    expect(src).toMatch(/data-testid="gnc-inspector-panel"/);
    expect(src).toMatch(/data-layout-policy="floating-overlay"/);
    expect(src).toMatch(/data-testid="gnc-inspector-drag-handle"/);
    expect(src).toMatch(/data-testid="gnc-inspector-resize-handle"/);
    expect(src).toMatch(/data-testid="gnc-inspector-minimize"/);
    expect(src).toMatch(/data-testid="gnc-inspector-maximize"/);
    expect(src).toMatch(/data-testid="gnc-inspector-close"/);
    expect(src).toMatch(/data-testid="gnc-flight-canvas"/);
    expect(src).toMatch(/data-testid="gnc-primary-evidence"/);
    expect(src).toMatch(/data-testid="gnc-work-mode-panel"/);
    expect(src).toMatch(/:data-primary-evidence-owner=/);
    expect(src).toMatch(/toggleSection\(shortcut\.section\)/);
    expect(src).toMatch(/data-inspector-state/);
    expect(src).toMatch(/const SECTION_SHORTCUTS = \[/);
    expect(src).toMatch(/event\.code/);
    expect(src).toMatch(/event\.repeat/);
    expect(src).toMatch(/keyboardEventComesFromEditableTarget/);
    expect(src).toMatch(/button, \[contenteditable/);
    expect(src).not.toMatch(/KeyEscape/);
    expect(src).toMatch(/dir="ltr"/);
    expect(src).toMatch(/:dir="localeDirection"/);
    expect(src).toMatch(/class="[^"]*gnc-inspector-panel[^"]*absolute[^"]*"/);
    expect(src).toMatch(/role="dialog"/);
    expect(src).not.toMatch(/aria-modal="true"/);
    expect(src).not.toMatch(/data-testid="gnc-mode-rail"/);
    expect(src).not.toMatch(/data-testid="gnc-mobile-section-launcher"/);
    expect(src).not.toMatch(/data-testid="gnc-inspector-dock"/);
    expect(src).not.toMatch(/data-state="dock-placeholder"/);
    expect(src).not.toMatch(/grid grid-cols-12/);
    expect(src).not.toMatch(/pl-\[26rem\]/);
  });

  it("bounds the floating window and gives its body explicit scroll ownership", () => {
    expect(src).toMatch(/function normalizedGeometry/);
    expect(src).toMatch(/FLOATING_MIN_WIDTH_PX/);
    expect(src).toMatch(/FLOATING_MIN_HEIGHT_PX/);
    expect(src).toMatch(/clampActiveInspector/);
    expect(src).toMatch(/data-testid="gnc-inspector-body"/);
    expect(src).toMatch(
      /class="[^"]*gnc-inspector-body[^"]*flex-1[^"]*overflow-y-auto[^"]*"/,
    );
    expect(src).toMatch(/max-height:\s*calc\(100% - 1\.25rem\)/);
    expect(src).toMatch(/scrollbar-width:\s*thin/);
  });

  it("keeps every mobile command and Tools action at a 44px touch target without changing desktop density", () => {
    const openingButton = (testId: string): string => {
      const testIdIndex = src.indexOf(`data-testid="${testId}"`);
      expect(testIdIndex).toBeGreaterThan(-1);
      const start = src.lastIndexOf("<button", testIdIndex);
      const end = src.indexOf(">", testIdIndex);
      return src.slice(start, end);
    };

    for (const testId of [
      "gnc-run-current-now",
      "gnc-run-mode-menu-trigger",
      "gnc-reopen-sim-settings",
      "gnc-design-envelope-open",
      "gnc-design-open-cinema",
      "gnc-generate-reference",
      "gnc-live-source-reset",
      "gnc-live-source-open-picker",
      "gnc-template-picker-button",
    ]) {
      expect(openingButton(testId)).toMatch(/\bh-11\b/);
    }
    expect(openingButton("gnc-template-item")).toMatch(/\bmin-h-11\b/);
    for (const testId of [
      "gnc-live-source-reset",
      "gnc-live-source-open-picker",
    ]) {
      expect(openingButton(testId)).toMatch(/\bw-11\b/);
    }
    expect(openingButton("gnc-run-current-now")).toContain("xl:h-auto");
    expect(openingButton("gnc-run-mode-menu-trigger")).toContain("xl:h-auto");
    expect(openingButton("gnc-reopen-sim-settings")).toContain("xl:h-8");
    expect(openingButton("gnc-live-source-open-picker")).toContain("xl:h-7");
  });

  it("keeps the floating tool legible without mouse-hover fade behavior", () => {
    expect(src).not.toMatch(/opacity-40/);
    expect(src).not.toMatch(/hover:opacity-100/);
    expect(src).not.toMatch(/focus-within:opacity-100/);
    expect(src).not.toMatch(/-translate-x-1/);
    expect(src).not.toMatch(/scale-\[0\.985\]/);
    expect(src).not.toMatch(/saturate-75/);
    expect(src).toMatch(/shadow-\[0_0_18px_rgba\(80,190,220,0\.55\)\]/);
  });

  it("persists versioned normal geometry while keeping one transient floating tool", () => {
    expect(src).toMatch(/FLOATING_STORAGE_PREFIX/);
    expect(src).toMatch(/jihad\.gnc\.floating-workbench\.v1\./);
    expect(src).toMatch(/normal-geometry/);
    expect(src).toMatch(/inspectorNormalGeometry/);
    expect(src).toMatch(/activeInspectorSection/);
    expect(src).toMatch(/openLabSections/);
    expect(src).toMatch(/:data-section="section\.id"/);
    expect(src).toMatch(/inspectorStyle/);
    expect(src).toMatch(/onInspectorDragStart/);
    expect(src).toMatch(/onInspectorResizeStart/);
    expect(src).toMatch(/inspectorWindowMode\.value === "maximized"/);
    expect(src).not.toMatch(/structuredClone/);
    expect(src).not.toMatch(/jihad\.gnc\.inspector\.positions/);
  });

  it("mounts GncControlCard (the first real card — slice 2.B.1)", () => {
    expect(src).toMatch(
      /import GncControlCard from ["']@\/components\/gnc\/GncControlCard\.vue["']/,
    );
    expect(src).toMatch(
      /<template v-else-if="section\.id === ["']control["']">[\s\S]{0,650}<GncControlCard[\s\S]{0,160}:read-only="isWizardLocked"/,
    );
  });

  it("mounts GncNavigationCard (slice 2.B.2)", () => {
    expect(src).toMatch(
      /import GncNavigationCard from ["']@\/components\/gnc\/GncNavigationCard\.vue["']/,
    );
    expect(src).toMatch(
      /<GncNavigationCard[\s\S]{0,120}v-else-if="section\.id === ["']nav["'][\s\S]{0,80}active/,
    );
  });

  it("mounts GncGuidanceCard (slice 2.B.5)", () => {
    expect(src).toMatch(
      /import GncGuidanceCard from ["']@\/components\/gnc\/GncGuidanceCard\.vue["']/,
    );
    expect(src).toMatch(
      /<template v-else-if="section\.id === ["']guidance["']">[\s\S]{0,900}<GncGuidanceCard[\s\S]{0,120}v-else[\s\S]{0,80}active/,
    );
  });

  it("mounts GncAllocationCard (slice 2.B.6)", () => {
    expect(src).toMatch(
      /import GncAllocationCard from ["']@\/components\/gnc\/GncAllocationCard\.vue["']/,
    );
    expect(src).toMatch(
      /<template v-else-if="section\.id === ["']allocation["']">[\s\S]{0,650}<GncAllocationCard[\s\S]{0,160}v-else[\s\S]{0,80}active/,
    );
  });

  it("mounts GncSensorsCard (slice 2.B.7)", () => {
    expect(src).toMatch(
      /import GncSensorsCard from ["']@\/components\/gnc\/GncSensorsCard\.vue["']/,
    );
    expect(src).toMatch(
      /<GncSensorsCard[\s\S]{0,120}v-if="section\.id === ["']sensors["'][\s\S]{0,120}:read-only="isWizardLocked"/,
    );
  });

  it("mounts GncSeekerCard (slice 2.B.8)", () => {
    expect(src).toMatch(
      /import GncSeekerCard from ["']@\/components\/gnc\/GncSeekerCard\.vue["']/,
    );
    expect(src).toMatch(
      /<GncSeekerCard[\s\S]{0,120}v-else-if="section\.id === ["']seeker["'][\s\S]{0,120}:read-only="isWizardLocked"/,
    );
  });

  it("mounts GncReviewCard (slice 3 — gap B sign-off closure)", () => {
    expect(src).toMatch(
      /import GncReviewCard from ["']@\/components\/gnc\/GncReviewCard\.vue["']/,
    );
    expect(src).toMatch(/<GncReviewCard[\s\S]{0,80}v-else[\s\S]{0,80}active/);
  });

  it("Rule #36 + J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — buildCurrentRequest defers (seeker_override, target_pose) to the shared composer", () => {
    // Post-J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE the seeker block routes
    // through `buildTargetPoseForRun` (Rule #23) so the seeker is
    // dropped when no target survives (the 422 fix). The old shape
    // (`req.seeker_override = draft.seeker.config` unconditionally)
    // would re-introduce the founding bug — assert the new shape
    // instead.
    // Post-J-LIVELAB-TARGET-POSE-DECOUPLE: seeker_override + losNoise
    // are still gated on the seeker master toggle, but they now read
    // through a `seekerEnabled` local instead of inlining
    // `draft.seeker?.enabled` on every `if`. The literal still appears
    // ONCE — at the local definition.
    expect(src).toMatch(
      /const seekerEnabled = draft\.seeker\?\.enabled === true/,
    );
    expect(src).toMatch(/if \(seekerEnabled\)/);
    expect(src).toMatch(/buildTargetPoseForRun\(\{/);
    expect(src).toMatch(/req\.seeker_override = seekerOverrideForRun/);
    expect(src).toMatch(/req\.target_pose = ctx\.target_pose/);
    // losNoise stays gated on targetPose existence (paired by the
    // server's _seeker_requires_target validator).
    expect(src).toMatch(/req\.seeker_los_noise = draft\.seeker\.losNoise/);
  });

  it("J-LIVELAB-TARGET-POSE-DECOUPLE — target_pose forwarding is NOT gated behind the seeker master toggle (PN/APN/optimal-PN home on it)", () => {
    // Founding fault (2026-06-12): operator engaged Qabthah1 (locked
    // catalog reference) with the catalog's `Ballistic→PN(N'=4)` guidance
    // program but the seeker master toggle on Stage 3.3b was off. The
    // entire (seeker, target_pose) pair was wrapped in a single
    // `if (draft.seeker?.enabled)` block, so target_pose was silently
    // skipped ⇒ server's PN saw no target ⇒ `λ̇ = 0` ⇒ Segment 2
    // collapsed to ballistic ⇒ apogee climbed to 2.56 km instead of the
    // catalog's verified 0.28 km flat-fire ATGM trajectory.
    //
    // Mirror the unconditional contract used by `useSimStore.startMockRun()`
    // and `useGncLiveComparison.buildReferenceRequestImpl()` (Rule #23 —
    // identical gate semantics across all three RunRequest builders).
    //
    // Structural assertion: the `req.target_pose = targetPose` assignment
    // must appear BEFORE the `if (seekerEnabled)` block, NOT inside it.
    // The marker comment must also be present so the disclosure stays
    // co-located with the structural decision (Rule #36).
    // Both decoupling markers must be present so the disclosure stays
    // co-located with the structural decision (Rule #36).
    expect(src).toMatch(/J-LIVELAB-TARGET-POSE-DECOUPLE/);
    expect(src).toMatch(/J-LIVELAB-SHARED-RUN-CONTEXT/);

    // Post-J-LIVELAB-SHARED-RUN-CONTEXT: target_pose flows through the
    // shared composer's ctx, then assigned conditionally — BEFORE the
    // seekerEnabled block. seeker_override stays INSIDE that block (it
    // IS a seeker-owned field).
    const idxTargetAssign = src.indexOf(
      "if (ctx.target_pose != null) req.target_pose = ctx.target_pose",
    );
    const idxSeekerEnabledIf = src.indexOf("if (seekerEnabled)");
    const idxSeekerOverrideAssign = src.indexOf(
      "req.seeker_override = seekerOverrideForRun",
    );

    expect(idxTargetAssign).toBeGreaterThan(0);
    // target_pose is OUTSIDE/BEFORE the seekerEnabled block.
    expect(idxTargetAssign).toBeLessThan(idxSeekerEnabledIf);
    // seeker_override stays INSIDE the seekerEnabled block (it IS a
    // seeker-owned field).
    expect(idxSeekerOverrideAssign).toBeGreaterThan(idxSeekerEnabledIf);
  });

  it("Rule #20 + Rule #13 — buildCurrentRequest forwards sensors verbatim ONLY when authored (null bit-exact passthrough)", () => {
    expect(src).toMatch(/if \(draft\.sensors\) req\.sensors = draft\.sensors/);
  });

  it("Rule #14 + Rule #18 — buildCurrentRequest forwards allocation_params.blender_q_{low,high}_pa ONLY when blended + lo<hi", () => {
    expect(src).toMatch(
      /req\.allocation_params = \{ blender_q_low_pa: lo, blender_q_high_pa: hi \}/,
    );
    expect(src).toMatch(/lo < hi/);
    expect(src).toMatch(/draft\.allocation\?\.backend === ["']blended["']/);
  });

  it("Rule #16 + J-GNC-FP — buildCurrentRequest forwards guidance_params.pn_gain ONLY when a PN-family law is in the program AND the gain is in Zarchan §8 bounds [2, 10]", () => {
    expect(src).toMatch(/req\.guidance_params = \{ pn_gain: gain \}/);
    // Bounds gate — drops outside-range to fall through to C++ default (Rule #13).
    expect(src).toMatch(/gain >= 2\s+&&\s+gain <= 10/);
    // J-GNC-FP — PN-family detection reads the PROGRAM's law ids
    // (`programLawIds`), not the removed per-phase buckets, and covers
    // all 4 ids the server's `_make_pn_config` consumes (pn / apn /
    // pn-biased / optimal-pn). J-CAT-ATMOSPHERE-MATCH added `pn-biased`
    // so the CATALOG program ([boost-alt-hold → pn-biased]) forwards pn_gain.
    expect(src).toMatch(
      /programLawIds\.has\(["']pn["']\)[\s\S]{0,40}programLawIds\.has\(["']apn["']\)[\s\S]{0,40}programLawIds\.has\(["']pn-biased["']\)[\s\S]{0,40}programLawIds\.has\(["']optimal-pn["']\)/,
    );
    // J-GNC-FP — the legacy 422-rejected field must NOT be emitted.
    expect(src).not.toMatch(/req\.guidance_per_phase =/);
    // The program wire is built from the shared SSOT converter.
    expect(src).toMatch(/req\.guidance_program = guidanceProgramWire/);
    expect(src).toMatch(/perPhaseToProgram\(/);
  });

  it("Rule #16 + Rule #83 — buildCurrentRequest forwards navigation_params (ekfQDiag/ekfRDiag only, NOT q/r)", () => {
    // The Navigation card writes through to gnc.draft.navigation.{ekfQDiag,
    // ekfRDiag}. buildCurrentRequest MUST forward THOSE (the run-wire
    // densities the C++ filter consumes), not the persist-side q/r
    // covariance diagonals — Rule #83 founding instance + the
    // `gnc_param_wireup.spec.ts` regression guard.
    expect(src).toMatch(
      /const navigationParams = buildNavigationParams\(draft\)/,
    );
    expect(src).toMatch(
      /if \(navigationParams\) req\.navigation_params = navigationParams/,
    );
    // The forbidden persist-wire fields must NEVER appear in buildCurrentRequest.
    expect(src).not.toMatch(/nav\.q\b/);
    expect(src).not.toMatch(/nav\.r\b/);
    expect(src).not.toMatch(/navigation\.q\b/);
    expect(src).not.toMatch(/navigation\.r\b/);
  });

  it("Rule #16 — buildCurrentRequest forwards control_params from gnc.draft.control", () => {
    // The Control card writes through to gnc.draft.control.{gains,
    // lqrQDiag, lqrRDiag}; buildCurrentRequest MUST forward those
    // values to /api/runs or the chart won't reflect the operator's
    // tuning (Rule #16 runtime-reach gap).
    expect(src).toMatch(/req\.control_params = params/);
    expect(src).toMatch(/params\.pid_kp = c\.gains\.kp/);
    expect(src).toMatch(/params\.lqr_q_diag = \[\.\.\.c\.lqrQDiag\]/);
    expect(src).toMatch(/params\.lqr_r_diag = \[\.\.\.c\.lqrRDiag\]/);
  });

  it("J-GNC-LIVELAB-PARITY — buildCurrentRequest forwards the GNC fields Stage 4 sends (accel gains + gain_schedule_enabled + mission_type)", () => {
    // These were silent dropouts vs useSimStore.startMockRun: the operator
    // tuned them in the Live Lab cards but the cyan run never received them.
    // Accel-path guidance gains (Rule #99) — guidance_params, no program gate.
    expect(src).toMatch(/gp\.k_alt_accel_mps2_per_m = g\.kAltAccelMps2PerM/);
    expect(src).toMatch(/gp\.k_vz_accel_mps2_per_mps = g\.kVzAccelMps2PerMps/);
    expect(src).toMatch(/gp\.k_gamma_accel = g\.kGammaAccel/);
    // Static⟷Schedule control mode — TOP-LEVEL. Explicit Static always reaches
    // the wire; Schedule additionally requires a table bound to the current
    // rocket/controller identity before true can be emitted.
    expect(src).toMatch(/req\.gain_schedule_enabled = false/);
    expect(src).toMatch(/req\.gain_schedule_enabled = true/);
    expect(src).toMatch(/gainSchedule\.isRunnableFor/);
    // Mission regime — TOP-LEVEL, honest omission on null.
    expect(src).toMatch(/req\.mission_type = mission\.draft\.missionType/);
    expect(src).toMatch(/mission\.draft\.missionType != null/);
  });

  it("J-GNC-LIVELAB-PHYSICS-PARITY — buildCurrentRequest forwards the trajectory-physics cluster Stage 4 sends (aero + thermal + environment + propulsion via the shared composer)", () => {
    // Pre-fix the cyan run dropped the entire environment / aero / thermal /
    // propulsion cluster vs useSimStore.startMockRun, so the operator tuned +
    // signed the GNC against a trajectory that ignored the authored wind / CA
    // multiplier / high-Mach / ablation / spin / liquid engine (F100/F101).
    // Always-present aero/thermal scalars forward unconditionally (composer
    // applies the Pydantic-default fallbacks → bit-exact for untouched drafts).
    expect(src).toMatch(
      /req\.enable_high_mach_corrections = ctx\.enable_high_mach_corrections/,
    );
    expect(src).toMatch(/req\.stabilization_mode = ctx\.stabilization_mode/);
    expect(src).toMatch(/req\.ca_multiplier = ctx\.ca_multiplier/);
    expect(src).toMatch(/req\.enable_ablation = ctx\.enable_ablation/);
    expect(src).toMatch(/req\.ablation_material = ctx\.ablation_material/);
    expect(src).toMatch(/req\.nose_radius_m = ctx\.nose_radius_m/);
    // Object + environment channels keep the omit-null convention.
    expect(src).toMatch(
      /if \(ctx\.aero_override != null\) req\.aero_override = ctx\.aero_override/,
    );
    expect(src).toMatch(/req\.propulsion_override = ctx\.propulsion_override/);
    expect(src).toMatch(
      /if \(ctx\.wind_profile\.length > 0\) req\.wind_profile = ctx\.wind_profile/,
    );
    expect(src).toMatch(
      /req\.surface_temperature_c = ctx\.surface_temperature_c/,
    );
    expect(src).toMatch(/req\.humidity_pct = ctx\.humidity_pct/);
  });

  it("J-GNC-LIVELAB-PHYSICS-PARITY — buildCurrentRequest adds CYAN-only qualification thresholds + validation context", () => {
    // Qualification thresholds + validation context mirror Stage 4 Verify so the SIGNED
    // cyan run evaluates the same structural / geofence envelope and surfaces
    // the same Rule #18 / Rule #16 warnings. Each 0 ⇒ disabled (bit-exact
    // omit). These read the MISSION CONSTRAINTS (Stage 2.7) — NOT the shared
    // composer — because the naked gray reference must remain threshold-free.
    expect(src).toMatch(/mission\.draft\.constraints as \{/);
    expect(src).toMatch(/if \(gLoadMax > 0\) req\.g_load_max = gLoadMax/);
    expect(src).toMatch(/if \(maxQPa > 0\) req\.max_q_pa = maxQPa/);
    expect(src).toMatch(
      /if \(geoRangeM > 0\) req\.geofence_max_range_m = geoRangeM/,
    );
    expect(src).toMatch(
      /if \(geoAltM > 0\) req\.geofence_max_altitude_m = geoAltM/,
    );
    expect(src).toMatch(
      /if \(geoLatM > 0\) req\.geofence_lateral_bound_m = geoLatM/,
    );
    expect(src).toMatch(/req\.vehicle_family = vehicle\.draft\.family/);
    expect(src).toMatch(
      /req\.vehicle_mission_class = vehicle\.draft\.missionClass/,
    );
  });

  it("J-GNC-LIVELAB-WIRE-GUARD — buildCurrentRequest forwards launch_longitude_deg + preset_source (real drops surfaced by the Rule #55 vue_function gate)", () => {
    // Both were dropped pre-fix despite Stage 4 forwarding them: longitude
    // (display-only geodetic anchor) + preset_source (Rule #80 provenance).
    // Conditional omit-null keeps untouched drafts bit-exact (Rule #20).
    expect(src).toMatch(
      /if \(ctx\.launch_longitude_deg != null\)\s*\n?\s*req\.launch_longitude_deg = ctx\.launch_longitude_deg/,
    );
    expect(src).toMatch(
      /if \(ctx\.preset_source != null\) req\.preset_source = ctx\.preset_source/,
    );
  });

  it("i18n — every string flows through t() (EN + AR catalogues populated)", () => {
    expect(src).toMatch(/t\(["']gncFlowView\.title["']\)/);
    expect(src).toMatch(/t\(["']gncFlowView\.subtitle["']\)/);
    expect(src).toMatch(/t\(["']gncFlowView\.inspector["']\)/);
    expect(src).toMatch(/t\(["']gncFlowView\.sectionSensors["']\)/);
    expect(src).toMatch(/t\(["']gncFlowView\.sectionReview["']\)/);
    const msgs = readSrc("src/i18n/messages.ts");
    expect(msgs).toMatch(/title: ["']Stage 3 — GNC Live Lab["']/);
    expect(msgs).toMatch(/title: ["']المرحلة 3 — مَختبر الـ GNC الحيّ["']/);
    expect(msgs).toMatch(/inspector: ["']Inspector["']/);
    expect(msgs).toMatch(/inspector: ["']المُفتِّش["']/);
  });
});

// ── Mount tests ────────────────────────────────────────────────────

describe("GncFlowView — mount: structure", () => {
  // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the Lab is now behind the
  // settings gate, so these structural assertions first confirm the
  // gate (the operator's "موافق") before the workbench/cards exist.
  it("renders the cockpit shell + mounts the comparison canvas (after confirming the gate)", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(wrapper.find('[data-testid="gnc-cockpit-shell"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="gnc-command-strip"]').exists()).toBe(
      true,
    );
    const commandStrip = wrapper.get('[data-testid="gnc-command-strip"]');
    const primaryActions = wrapper.get(
      '[data-testid="gnc-operator-primary-actions"]',
    );
    const commandIdentity = wrapper.get('[data-testid="gnc-command-identity"]');
    const commandStatusRail = wrapper.get(
      '[data-testid="gnc-command-status-rail"]',
    );
    const commandActionsRow = wrapper.get(
      '[data-testid="gnc-command-actions"]',
    );
    const commandActionsToggle = wrapper.get(
      '[data-testid="gnc-command-actions-toggle"]',
    );
    const commandActionsMenu = wrapper.get(
      '[data-testid="gnc-command-actions-menu"]',
    );
    const commandKpis = wrapper.get('[data-testid="gnc-command-kpis"]');
    const workbench = wrapper.get('[data-testid="gnc-workbench-grid"]');
    const physicalValidation = wrapper.get("[data-rule-95-banner]");
    expect(commandStrip.classes()).toContain("h-auto");
    expect(commandStrip.classes()).toContain("overflow-visible");
    expect(commandStrip.classes()).not.toContain("overflow-x-auto");
    expect(commandStatusRail.classes()).toContain("min-w-0");
    expect(commandIdentity.classes()).toContain("grid");
    expect(commandIdentity.classes()).toContain(
      "xl:grid-cols-[minmax(18rem,1fr)_minmax(22rem,1.15fr)_auto]",
    );
    expect(commandActionsRow.attributes("data-command-row")).toBe(
      "tools-popover",
    );
    expect(commandActionsRow.attributes("data-actions-state")).toBe(
      "collapsed",
    );
    expect(commandIdentity.classes()).toContain("min-w-0");
    expect(primaryActions.attributes("data-mobile-lane")).toBe("commands");
    expect(primaryActions.classes()).toEqual(
      expect.arrayContaining([
        "h-[52px]",
        "flex-nowrap",
        "col-span-2",
        "xl:col-span-1",
        "xl:h-12",
      ]),
    );
    expect(primaryActions.classes()).not.toContain("flex-wrap");
    const runModeControls = primaryActions.get(
      '[data-testid="gnc-run-mode-controls"]',
    );
    expect(runModeControls.classes()).toContain("flex-nowrap");
    expect(runModeControls.classes()).not.toContain("flex-wrap");
    for (const testId of [
      "gnc-identity-disclosure-toggle",
      "gnc-open-review",
      "gnc-run-split-button",
      "gnc-run-budget",
      "gnc-command-actions-toggle",
    ]) {
      expect(wrapper.get(`[data-testid="${testId}"]`).classes()).toContain(
        "h-11",
      );
    }
    for (const testId of [
      "gnc-identity-disclosure-toggle",
      "gnc-open-review",
      "gnc-run-current-now",
      "gnc-run-mode-menu-trigger",
      "gnc-run-budget",
      "gnc-command-actions-toggle",
    ]) {
      expect(
        wrapper.get(`[data-testid="${testId}"]`).attributes("aria-label"),
      ).toBeTruthy();
    }
    expect(commandKpis.classes()).toContain("min-w-0");
    expect(commandKpis.classes()).toContain("grid-cols-2");
    expect(commandKpis.classes()).toContain("sm:grid-cols-4");
    expect(commandKpis.classes()).not.toContain("hidden");
    expect(commandKpis.classes()).not.toContain("flex-1");
    expect(physicalValidation.classes()).toContain("inline-flex");
    expect(physicalValidation.classes()).not.toContain("hidden");
    expect(commandActionsToggle.attributes("aria-expanded")).toBe("false");
    expect(commandActionsToggle.attributes("aria-haspopup")).toBe("dialog");
    expect(commandActionsMenu.classes()).toContain("hidden");
    expect(commandActionsMenu.attributes("role")).toBe("dialog");
    expect(
      wrapper.get('[data-testid="gnc-command-actions-source-summary"]').text(),
    ).toBeTruthy();
    expect(
      wrapper.get('[data-testid="gnc-identity-disclosure"]')
        .element as HTMLDetailsElement,
    ).toHaveProperty("open", false);
    expect(workbench.attributes("data-layout-priority")).toBe("canvas");
    expect(workbench.attributes("data-min-canvas-px")).toBe("256");
    expect(workbench.classes()).toContain("min-h-64");
    expect(
      commandActionsMenu
        .find('[data-testid="gnc-live-source-picker"]')
        .exists(),
    ).toBe(true);
    expect(
      commandActionsMenu
        .find('[data-testid="gnc-design-envelope-open"]')
        .exists(),
    ).toBe(true);
    expect(
      commandActionsMenu.find('[data-testid="gnc-template-picker"]').exists(),
    ).toBe(true);
    expect(
      primaryActions.find('[data-testid="gnc-run-current-now"]').exists(),
    ).toBe(true);
    expect(
      primaryActions.find('[data-testid="gnc-run-mode-controls"]').exists(),
    ).toBe(true);
    expect(
      primaryActions.find('[data-testid="gnc-reopen-sim-settings"]').exists(),
    ).toBe(false);
    expect(
      commandActionsMenu
        .find('[data-testid="gnc-reopen-sim-settings"]')
        .exists(),
    ).toBe(true);
    expect(
      commandActionsMenu.find('[data-testid="gnc-run-current-now"]').exists(),
    ).toBe(false);
    expect(wrapper.findAll('[data-testid="gnc-run-current-now"]')).toHaveLength(
      1,
    );
    await commandActionsToggle.trigger("click");
    expect(commandActionsRow.attributes("data-actions-state")).toBe("expanded");
    expect(commandActionsToggle.attributes("aria-expanded")).toBe("true");
    expect(commandActionsMenu.classes()).toContain("grid");
    await commandActionsToggle.trigger("click");
    expect(commandActionsRow.attributes("data-actions-state")).toBe(
      "collapsed",
    );
    expect(
      commandActionsMenu
        .find('[data-testid="gnc-command-status-group"]')
        .exists(),
    ).toBe(false);
    expect(
      commandStrip.find('[data-testid="gnc-work-mode-nav"]').exists(),
    ).toBe(true);
    expect(
      commandStrip
        .find('[data-testid="gnc-identity-disclosure-toggle"]')
        .attributes("data-verdict-chip"),
    ).toBe("");
    expect(wrapper.find('[data-testid="gnc-mode-rail"]').exists()).toBe(false);
    expect(
      wrapper.find('[data-testid="gnc-mobile-section-launcher"]').exists(),
    ).toBe(false);
    const shortcutHint = wrapper.get('[data-testid="gnc-shortcut-hint"]');
    expect(shortcutHint.attributes("aria-label")).toBe("Settings shortcuts");
    expect(shortcutHint.classes()).toContain("absolute");
    const shortcutButtons = shortcutHint.findAll(
      '[data-testid="gnc-shortcut-button"]',
    );
    expect(shortcutButtons).toHaveLength(14);
    expect(
      shortcutButtons.map((item) => item.attributes("data-section")),
    ).toEqual([
      "sensors",
      "nav",
      "guidance",
      "seeker",
      "control",
      "allocation",
      "discrete-commands",
      "mc",
      "sensitivity",
      "margins",
      "saturation",
      "faults",
      "guidance-analysis",
      "params",
    ]);
    expect(shortcutHint.find('[data-section="review"]').exists()).toBe(false);
    expect(wrapper.get('[data-testid="gnc-open-review"]').text()).toContain(
      "Review & Sign",
    );
    expect(wrapper.get('[data-testid="gnc-canvas-stack"]').classes()).toContain(
      "min-w-0",
    );
    expect(shortcutHint.find('[data-section="sensors"]').exists()).toBe(true);
    expect(wrapper.find('[data-testid="gnc-canvas-stack"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="gnc-inspector-panel"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="gnc-flight-canvas"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-state="dock-placeholder"]').exists()).toBe(
      false,
    );
    expect(wrapper.findComponent(GncLiveComparisonPanel).exists()).toBe(true);
  });

  it("restores keyboard work-tab focus after route replacement settles", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const routeSettled = deferred<void>();
    flowRouterHarness.replace.mockReturnValueOnce(routeSettled.promise);
    const wrapper = mount(GncFlowView, { attachTo: document.body });
    await flushPromises();

    const readiness = wrapper.get(
      '[data-testid="gnc-work-mode-button"][data-mode="readiness"]',
    );
    (readiness.element as HTMLElement).focus();
    await readiness.trigger("keydown", { key: "ArrowRight" });
    expect(flowRouterHarness.replace).toHaveBeenCalledWith({
      name: "stage.gnc.live-lab",
      params: { mode: "compare" },
    });

    (document.activeElement as HTMLElement).blur();
    routeSettled.resolve();
    await flushPromises();

    expect(document.activeElement).toBe(
      wrapper.get('[data-mode="compare"]').element,
    );
  });

  it("closes Tools from a descendant with Escape, restores focus, and keeps Tools and Details exclusive", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView, { attachTo: document.body });
    await flushPromises();

    const tools = wrapper.get('[data-testid="gnc-command-actions-toggle"]');
    const toolsMenu = wrapper.get('[data-testid="gnc-command-actions-menu"]');
    const details = wrapper.get('[data-testid="gnc-identity-disclosure"]');

    await tools.trigger("click");
    const settings = toolsMenu.get('[data-testid="gnc-reopen-sim-settings"]');
    (settings.element as HTMLElement).focus();
    await settings.trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(tools.attributes("aria-expanded")).toBe("false");
    expect(toolsMenu.classes()).toContain("hidden");
    expect(document.activeElement).toBe(tools.element);

    (details.element as HTMLDetailsElement).open = true;
    await details.trigger("toggle");
    await flushPromises();
    expect((details.element as HTMLDetailsElement).open).toBe(true);

    await tools.trigger("click");
    await flushPromises();
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    expect(tools.attributes("aria-expanded")).toBe("true");

    (details.element as HTMLDetailsElement).open = true;
    await details.trigger("toggle");
    await flushPromises();
    expect((details.element as HTMLDetailsElement).open).toBe(true);
    expect(tools.attributes("aria-expanded")).toBe("false");
    expect(toolsMenu.classes()).toContain("hidden");
  });

  it("replaces Run current with the signed-vehicle review action for the exact provenance failure", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();
    lab.referenceError = null;
    lab.currentError = new Error(
      "signed vehicle provenance verification failed",
    );
    await flushPromises();

    expect(wrapper.find('[data-testid="gnc-run-current-now"]').exists()).toBe(
      false,
    );
    const review = wrapper.get('[data-testid="gnc-review-signed-vehicle"]');
    expect(review.text()).toContain("Review signed vehicle");
    expect(review.classes()).toEqual(
      expect.arrayContaining(["bg-accent", "text-graphite-deeper"]),
    );
    expect(review.classes()).not.toContain("bg-accent/10");
    // J-GNC-NAV-COLLAPSE — the run-mode policy hangs off the Run button, so it
    // leaves with it. Nothing the operator can set here changes a blocked run;
    // the only actionable step is reviewing the signed vehicle.
    expect(
      wrapper.find('[data-testid="gnc-run-mode-menu-trigger"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="gnc-run-mode-auto"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="gnc-reopen-sim-settings"]').exists(),
    ).toBe(true);
    expect(wrapper.get('[data-testid="gnc-run-budget"]').text()).toMatch(
      /\d+ runs/,
    );

    await review.trigger("click");
    expect(flowRouterHarness.push).toHaveBeenCalledWith({
      name: "stage.vehicle.review",
    });
  });

  it("keeps guidance reachability as one closed, keyboard-native additional-check disclosure", async () => {
    const lab = useGncLiveComparison();
    const gnc = useGncStore();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    gnc.lastValidation = {
      valid: true,
      config: freshGncDraft(),
      errors: [],
      warnings: [
        {
          loc: ["guidance", "program", "1"],
          msg: "Guidance phase 2 begins after the available flight horizon.",
          type: "reachability.guidance_phase_after_horizon",
        },
      ],
      readiness: { isReady: true, gaps: [] },
    };
    await flushPromises();

    const disclosure = wrapper.get(
      '[data-testid="gnc-guidance-reachability-disclosure"]',
    );
    expect((disclosure.element as HTMLDetailsElement).open).toBe(false);
    const toggle = disclosure.get(
      '[data-testid="gnc-guidance-reachability-toggle"]',
    );
    expect(toggle.element.tagName).toBe("SUMMARY");
    expect(toggle.text()).toContain("1 additional check");
    const warning = disclosure.get(
      '[data-testid="gnc-guidance-reachability-warning"]',
    );
    expect(warning.attributes("role")).toBe("status");
    expect(warning.text()).toContain("after the available flight horizon");

    await toggle.trigger("click");
    expect((disclosure.element as HTMLDetailsElement).open).toBe(true);
  });

  it("opens the Seeker floating tool from the visible shortcut fallback", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = shallowMount(GncFlowView);
    await flushPromises();

    const shortcut = wrapper.get(
      '[data-testid="gnc-shortcut-button"][data-section="seeker"]',
    );
    expect(shortcut.text()).toContain("K");
    expect(shortcut.text()).toContain("Seeker");
    await shortcut.trigger("click");

    const panel = wrapper.get(
      '[data-testid="gnc-inspector-panel"][data-section="seeker"]',
    );
    expect(panel.attributes("id")).toBe("gnc-inspector-panel-seeker");
    expect(panel.attributes("role")).toBe("dialog");
    expect(panel.attributes("data-layout-policy")).toBe("floating-overlay");
    expect(panel.classes()).toContain("absolute");
    expect(panel.find("gnc-seeker-card-stub").exists()).toBe(true);
  });

  it("uses physical category shortcuts and ignores repeats, modifiers, and editable targets", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = shallowMount(GncFlowView);
    await flushPromises();

    window.dispatchEvent(
      new KeyboardEvent("keydown", { code: "KeyN", bubbles: true }),
    );
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-section"),
    ).toBe("nav");

    window.dispatchEvent(
      new KeyboardEvent("keydown", {
        code: "KeyC",
        bubbles: true,
        repeat: true,
      }),
    );
    window.dispatchEvent(
      new KeyboardEvent("keydown", {
        code: "KeyC",
        bubbles: true,
        ctrlKey: true,
      }),
    );
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-section"),
    ).toBe("nav");

    const input = document.createElement("input");
    wrapper.element.appendChild(input);
    input.dispatchEvent(
      new KeyboardEvent("keydown", { code: "KeyC", bubbles: true }),
    );
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-section"),
    ).toBe("nav");

    window.dispatchEvent(
      new KeyboardEvent("keydown", { code: "KeyC", bubbles: true }),
    );
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-section"),
    ).toBe("control");
  });

  it("keeps Review & Sign out of shortcuts and opens the existing review card", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(
      wrapper
        .get('[data-testid="gnc-shortcut-hint"]')
        .find('[data-section="review"]')
        .exists(),
    ).toBe(false);
    await wrapper.get('[data-testid="gnc-open-review"]').trigger("click");
    await flushPromises();
    const reviewPanel = wrapper.get(
      '[data-testid="gnc-inspector-panel"][data-section="review"]',
    );
    expect(reviewPanel.findComponent(GncReviewCard).exists()).toBe(true);
  });

  it("loads the Mission-adopted reference into plots and runtime without opening an inspector", async () => {
    const generationSha256 = "a".repeat(64);
    const missionSolveRequestSha256 = "b".repeat(64);
    const sourceArtifactSha256 = "c".repeat(64);
    const runtimeAcceptance = {
      schema: "jih-m13-guidance-reference-runtime-acceptance.v1" as const,
      runtimeStatus: "accepted" as const,
      verificationScope: "software_sil" as const,
      hardwareValidationStatus: "hil_deferred" as const,
    };
    const component = {
      status: "available",
      source: "generation",
      samples: 2,
      consumer: "guidance",
      note: "fixture",
    };
    vi.mocked(
      referenceTrajectoryApi.fetchGeneratedReferenceTrajectory,
    ).mockResolvedValue({
      schema: "jih-m13-reference-trajectory.v1",
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "raj_v4_bl5t1",
      legacy_case: "BL5T1",
      source: {
        simulator: "Raj",
        legacy_root_name: "simulator_rajeh_v4",
        source_files: {},
        pitch_conversion: "generated",
        bearing_conversion: "generated",
        position_frame: "launch_ned",
      },
      guidance_params: {
        pitch_program_mode: "tabulated",
        pitch_program_schedule_s: [0, 1],
        pitch_program_schedule_deg: [64, 63],
        pitch_program_bearing_schedule_deg: [67.2, 67.3],
      },
      legacy_reference: {
        position_samples: [],
        burnout: [],
        guidance_event: [],
        zm_samples: [],
      },
      reference_package: {
        schema: "jih-m13-reference-package.v1",
        attitude_schedule: component,
        lateral_reference: {
          ...component,
          samples_data: [
            {
              time_s: 0,
              lateral_position_m: 0,
              lateral_velocity_m_s: 0,
            },
            {
              time_s: 1,
              lateral_position_m: -0.5,
              lateral_velocity_m_s: -1,
            },
          ],
          k_vz: 20,
          firing_azimuth_deg: 67.2,
          cross_track_sign: 1,
        },
        reference_path: {
          ...component,
          status: "not_generated_yet",
        },
        guidance_correction: {
          ...component,
          status: "not_generated_yet",
        },
        burnout_reference: {
          ...component,
          status: "not_generated_yet",
        },
        completeness: {
          ready_for_guidance_replay: true,
          ready_for_control_tuning_reference: false,
          available: ["attitude_schedule", "lateral_reference"],
          partial: [],
          missing: [
            "reference_path",
            "guidance_correction",
            "burnout_reference",
          ],
        },
      },
      artifact_sha256: sourceArtifactSha256,
      generation: {
        generation_artifact_sha256: generationSha256,
        source_artifact_sha256: sourceArtifactSha256,
        mission_solve_request_sha256: missionSolveRequestSha256,
        mode: "operational_mission_generation",
        status: "mission_reference_ready",
        guidance_reference_runtime_acceptance: runtimeAcceptance,
        acceptance: {
          status: "passed",
          overall_pass: true,
          display_tone: "green",
          checks: [],
          policy: "mission generation evidence",
          semantic_role: "operational_mission_generation_validity",
          qualification_status: "operational_self_validation",
          acceptance_eligible: true,
        },
      },
    } as never);
    const lab = useGncLiveComparison();
    const sync = vi
      .spyOn(lab, "syncMissionReference")
      .mockResolvedValue(undefined);
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const runCur = vi.spyOn(lab, "runCurrent").mockResolvedValue(undefined);
    const scenario = useScenarioStore();
    scenario.currentScenarioId = "scn-raj-adopted";
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "scn-raj-adopted",
      name: "Raj adopted Mission reference",
      notes: "",
      createdAt: "2026-07-31T00:00:00Z",
      updatedAt: "2026-07-31T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "rocket_canard_warhead_raj",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };
    const runScenario = vi.spyOn(scenario, "run").mockResolvedValue({
      scenarioId: "scn-raj-adopted",
      status: "dispatched",
      runId: "run-with-mission-reference",
      runResponse: {
        preset: "rocket_canard_warhead_raj",
      } as simApi.RunResponse,
    });
    const vehicle = useVehicleStore();
    vehicle.draft.source = "clone";
    vehicle.draft.cloneSource = "rocket_canard_warhead_raj";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "rocket_canard_warhead_raj",
      recordedAt: "2026-07-17T00:00:00Z",
    };
    const mission = useSimulationScenarioStore();
    mission.draft.trajectory = {
      activeGncReferenceHash: generationSha256,
      activeGncReferenceCaseId: "raj_v4_bl5t1",
      activeGncReferenceMissionSha256: missionSolveRequestSha256,
      activeGncReferenceRuntimeAcceptance: runtimeAcceptance,
      referenceTrajectoryCandidateHash: "d".repeat(64),
    };

    // Shallow mounting leaves every inspector card stubbed. Any runtime
    // hydration observed below therefore belongs to GncFlowView itself.
    const wrapper = shallowMount(GncFlowView);
    await flushPromises();

    expect(sync).toHaveBeenCalledWith({
      generationSha256,
      rocketId: "rocket_canard_warhead_raj",
      caseId: "raj_v4_bl5t1",
      missionSolveRequestSha256,
      runtimeAcceptance,
    });
    expect(sync).not.toHaveBeenCalledWith(
      expect.objectContaining({ generationSha256: "d".repeat(64) }),
    );
    const gnc = useGncStore();
    await vi.waitFor(() => {
      expect(
        referenceTrajectoryApi.fetchGeneratedReferenceTrajectory,
      ).toHaveBeenCalledWith(generationSha256);
    });
    await vi.waitFor(() => {
      expect(lab.missionReferenceError).toBeNull();
      expect(gnc.draft.guidanceReferencePackage).toMatchObject({
        artifactSha256: generationSha256,
        sourceArtifactSha256,
        missionSolveRequestSha256,
        appliedComponents: ["attitude_schedule", "lateral_reference"],
      });
    });
    expect(gnc.draft.frgParams).toMatchObject({
      boost_pitch_schedule_s: [0, 1],
      boost_lateral_schedule_s: [0, 1],
      boost_lateral_position_m: [0, -0.5],
    });
    expect(gnc.authoringLocked).toBe(true);
    mission.serverId = "mission-raj-adopted";
    vi.spyOn(mission, "rehydrateServerRecord").mockResolvedValue(true);

    await wrapper
      .find('[data-testid="gnc-generate-reference"]')
      .trigger("click");
    await flushPromises();
    expect(runRef).toHaveBeenCalledTimes(1);
    expect(runCur).toHaveBeenCalledTimes(1);
    const dispatchOptions = runCur.mock.calls[0]?.[1];
    expect(dispatchOptions).toMatchObject({
      identityKey: "catalog-scenario:scn-raj-adopted",
    });
    await dispatchOptions!.dispatch!(new AbortController().signal, {
      operationGroup: "gnc-mission-reference-test",
      responseProfile: "full",
    });
    expect(runScenario).toHaveBeenCalledWith(
      "scn-raj-adopted",
      expect.objectContaining({ missionId: "mission-raj-adopted" }),
      expect.objectContaining({
        operationGroup: "gnc-mission-reference-test",
        responseProfile: "full",
      }),
    );
  });

  it("ignores retired dock state and geometry when the floating workbench opens", async () => {
    // The floating shell has a new versioned schema. Retired dock/open keys
    // must neither auto-open a tool nor inject incompatible coordinates.
    localStorage.setItem(
      "jihad.gnc.inspector.open.v2",
      JSON.stringify({ sensors: false, saturation: true }),
    );
    localStorage.setItem(
      "jihad.gnc.inspector.positions",
      JSON.stringify({ sensors: { x: 18, y: 24 } }),
    );
    localStorage.setItem(
      "jihad.gnc.inspector.sizes",
      JSON.stringify({ sensors: { width: 360, height: 540 } }),
    );
    localStorage.setItem(
      "jihad.gnc.inspector.collapsed",
      JSON.stringify({ sensors: false }),
    );

    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(wrapper.find('[data-testid="gnc-cockpit-shell"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="gnc-inspector-panel"]').exists()).toBe(
      false,
    );
    await wrapper
      .get('[data-testid="gnc-shortcut-button"][data-section="saturation"]')
      .trigger("click");
    await flushPromises();
    const saturationPanel = wrapper.get(
      '[data-testid="gnc-inspector-panel"][data-section="saturation"]',
    );
    expect(saturationPanel.classes()).toContain("absolute");
    expect(saturationPanel.attributes("data-layout-policy")).toBe(
      "floating-overlay",
    );
    expect(saturationPanel.attributes("style")).not.toContain("left: 18px");
    expect(saturationPanel.attributes("style")).not.toContain("width: 360px");
  });

  it("renders catalog-reference GNC gaps and keeps inspectors inspectable (edit locked per-control)", async () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioId = "scn-gnc";
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "scn-gnc",
      name: "GNC reference",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "aim120_amraam_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: {
        ok: false,
        gaps: ["recommended_gnc.status is partial"],
      },
    };
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    // Canonical gap copy (i18n `messages.ts` "Partial: {field}. The catalog
    // marks this block incomplete…" — same string ScenarioModeBanner.spec
    // asserts). Pre-fix this checked a stale "Partial catalog input:" wording
    // that pre-dated the i18n migration (drift the sibling banner test caught
    // but this view test missed).
    expect(wrapper.text()).toContain("Partial: recommended GNC status");
    expect(wrapper.text()).toContain("recommended_gnc.status");
    await wrapper.find('[data-section="sensors"]').trigger("click");
    await flushPromises();
    const lockFieldset = wrapper.get(
      '[data-testid="gnc-inspector-lock-fieldset"]',
    );
    // J-GNC-READONLY-VIEW (Rule #103) — a locked catalog reference stays
    // INSPECTABLE: the wrapper fieldset must NOT be disabled (that also froze
    // the tab-nav + Advanced disclosure). The edit lock is per-control now.
    expect((lockFieldset.element as HTMLFieldSetElement).disabled).toBe(false);
    const notice = wrapper.get('[data-testid="gnc-inspector-readonly-notice"]');
    expect(notice.text()).toContain("Warning: catalog reference is read-only");
    expect(notice.classes()).toContain("border-amber-300/70");
    expect(notice.classes()).toContain("bg-amber-400/[0.12]");
    expect(lockFieldset.classes().join(" ")).toContain("disabled:opacity-100");

    await wrapper.find('[data-section="control"]').trigger("click");
    await flushPromises();
    const controlFieldset = wrapper.get(
      '[data-testid="gnc-inspector-lock-fieldset"]',
    );
    expect((controlFieldset.element as HTMLFieldSetElement).disabled).toBe(
      false,
    );

    await wrapper.find('[data-section="sensitivity"]').trigger("click");
    await flushPromises();
    const sensitivityFieldset = wrapper.get(
      'aside[data-section="sensitivity"] [data-testid="gnc-inspector-lock-fieldset"]',
    );
    expect((sensitivityFieldset.element as HTMLFieldSetElement).disabled).toBe(
      false,
    );

    await wrapper.find('[data-section="allocation"]').trigger("click");
    await flushPromises();
    const allocationFieldset = wrapper.get(
      '[data-testid="gnc-inspector-lock-fieldset"]',
    );
    expect((allocationFieldset.element as HTMLFieldSetElement).disabled).toBe(
      false,
    );

    await wrapper.find('[data-section="mc"]').trigger("click");
    await flushPromises();
    const mcFieldset = wrapper.get(
      'aside[data-section="mc"] [data-testid="gnc-inspector-lock-fieldset"]',
    );
    expect((mcFieldset.element as HTMLFieldSetElement).disabled).toBe(false);
    expect(wrapper.get('aside[data-section="mc"]').text()).toContain(
      "analysis mode",
    );

    expect((sensitivityFieldset.element as HTMLFieldSetElement).disabled).toBe(
      false,
    );

    await wrapper.find('[data-section="faults"]').trigger("click");
    await flushPromises();
    const faultsFieldset = wrapper.get(
      'aside[data-section="faults"] [data-testid="gnc-inspector-lock-fieldset"]',
    );
    expect((faultsFieldset.element as HTMLFieldSetElement).disabled).toBe(
      false,
    );
    expect(wrapper.get('aside[data-section="faults"]').text()).toContain(
      "analysis mode",
    );
    expect(wrapper.get('aside[data-section="faults"]').text()).toContain(
      "Catalog source stays locked",
    );
  });

  it("keeps exactly one transient floating tool and restores it with the same shortcut", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    const sensors = wrapper.get(
      '[data-testid="gnc-shortcut-button"][data-section="sensors"]',
    );
    const control = wrapper.get(
      '[data-testid="gnc-shortcut-button"][data-section="control"]',
    );
    expect(sensors.attributes("aria-pressed")).toBe("false");
    expect(control.attributes("aria-pressed")).toBe("false");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      0,
    );

    await sensors.trigger("click");
    await flushPromises();

    expect(sensors.attributes("aria-pressed")).toBe("true");
    expect(control.attributes("aria-pressed")).toBe("false");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      1,
    );
    await control.trigger("click");
    await flushPromises();

    expect(sensors.attributes("aria-pressed")).toBe("false");
    expect(control.attributes("aria-pressed")).toBe("true");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      1,
    );
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-section"),
    ).toBe("control");

    await control.trigger("click");
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-window-mode"),
    ).toBe("minimized");
    expect(wrapper.find('[data-testid="gnc-inspector-body"]').exists()).toBe(
      false,
    );

    await control.trigger("click");
    await flushPromises();
    expect(control.attributes("aria-pressed")).toBe("true");
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-window-mode"),
    ).toBe("normal");
    expect(wrapper.find('[data-testid="gnc-inspector-body"]').exists()).toBe(
      true,
    );
  });

  it("binds every work-mode tab to one panel and gives only the active panel primary-evidence ownership", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    const expectedOwners = {
      readiness: "terminal-decision",
      compare: "trajectory-comparison",
      diagnose: "failure-health-diagnostic",
      evidence: "provenance-execution",
    } as const;

    for (const [mode, owner] of Object.entries(expectedOwners)) {
      const tab = wrapper.get(
        `[data-testid="gnc-work-mode-button"][data-mode="${mode}"]`,
      );
      const panelId = `gnc-work-mode-panel-${mode}`;
      expect(tab.attributes("id")).toBe(`gnc-work-mode-tab-${mode}`);
      expect(tab.attributes("aria-controls")).toBe(panelId);
      expect(wrapper.find(`#${panelId}`).exists()).toBe(true);

      await tab.trigger("click");
      await flushPromises();

      expect(
        wrapper
          .get('[data-testid="gnc-workbench-grid"]')
          .attributes("data-work-mode"),
      ).toBe(mode);
      const activePanels = wrapper.findAll("[data-primary-evidence-owner]");
      expect(activePanels).toHaveLength(1);
      expect(activePanels[0]?.attributes("id")).toBe(panelId);
      expect(activePanels[0]?.attributes("aria-labelledby")).toBe(
        `gnc-work-mode-tab-${mode}`,
      );
      expect(activePanels[0]?.attributes("aria-owns")).toBe(
        "gnc-primary-evidence",
      );
      expect(activePanels[0]?.attributes("data-primary-evidence-owner")).toBe(
        owner,
      );
      expect(
        wrapper
          .get('[data-testid="gnc-primary-evidence"]')
          .attributes("data-evidence-for-owner"),
      ).toBe(owner);
    }

    await wrapper
      .get('[data-testid="gnc-command-kpis"] [data-axis="integrity"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper
        .find('[data-testid="gnc-inspector-panel"][data-section="faults"]')
        .exists(),
    ).toBe(true);
    expect(wrapper.findComponent(GncLiveComparisonPanel).exists()).toBe(true);
    expect(wrapper.findAllComponents(GncLiveComparisonPanel)).toHaveLength(1);
  });

  it("floats the active tool over mounted evidence and can close it", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    const grid = wrapper.find('[data-testid="gnc-workbench-grid"]');
    const sensors = wrapper.get(
      '[data-testid="gnc-shortcut-button"][data-section="sensors"]',
    );
    expect(grid.attributes("data-inspector-state")).toBe("hidden");
    expect(wrapper.find('[data-testid="gnc-canvas-stack"]').exists()).toBe(
      true,
    );
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      0,
    );
    expect(sensors.attributes("aria-pressed")).toBe("false");

    await sensors.trigger("click");
    await flushPromises();

    expect(grid.attributes("data-inspector-state")).toBe("visible");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      1,
    );
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-layout-policy"),
    ).toBe("floating-overlay");
    expect(
      wrapper.find('[data-testid="gnc-inspector-panel"]').classes(),
    ).toContain("absolute");
    expect(wrapper.find('[data-testid="gnc-primary-evidence"]').exists()).toBe(
      true,
    );
    expect(sensors.attributes("aria-pressed")).toBe("true");

    await wrapper.get('[data-testid="gnc-inspector-close"]').trigger("click");
    await flushPromises();

    expect(grid.attributes("data-inspector-state")).toBe("hidden");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      0,
    );
    expect(wrapper.find('[data-testid="gnc-flight-canvas"]').exists()).toBe(
      true,
    );
    expect(sensors.attributes("aria-pressed")).toBe("false");

    await sensors.trigger("click");
    await flushPromises();

    expect(grid.attributes("data-inspector-state")).toBe("visible");
    expect(wrapper.findAll('[data-testid="gnc-inspector-panel"]')).toHaveLength(
      1,
    );
    expect(sensors.attributes("aria-pressed")).toBe("true");
  });

  it("exposes bounded drag and resize controls on the floating window", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();
    await wrapper.find('[data-section="sensors"]').trigger("click");
    await flushPromises();

    const panel = wrapper.get('[data-testid="gnc-inspector-panel"]');
    expect(
      wrapper.find('[data-testid="gnc-inspector-drag-handle"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="gnc-inspector-resize-handle"]').exists(),
    ).toBe(true);
    expect(panel.attributes("style")).toContain("width:");
    expect(panel.attributes("style")).toContain("height:");
    expect(panel.classes()).toContain("absolute");
  });

  it("moves and resizes within workbench bounds and persists normal geometry", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = shallowMount(GncFlowView);
    await flushPromises();
    const stack = wrapper.get('[data-testid="gnc-canvas-stack"]');
    Object.defineProperty(stack.element, "getBoundingClientRect", {
      configurable: true,
      value: () => ({
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        right: 1000,
        bottom: 700,
        width: 1000,
        height: 700,
        toJSON: () => ({}),
      }),
    });
    await wrapper
      .get('[data-testid="gnc-shortcut-button"][data-section="sensors"]')
      .trigger("click");
    await flushPromises();

    const pointer = (type: string, x: number, y: number): PointerEvent => {
      const event = new MouseEvent(type, {
        bubbles: true,
        button: 0,
        clientX: x,
        clientY: y,
      }) as unknown as PointerEvent;
      Object.defineProperty(event, "pointerId", { value: 17 });
      return event;
    };

    wrapper
      .get('[data-testid="gnc-inspector-drag-handle"]')
      .element.dispatchEvent(pointer("pointerdown", 10, 10));
    window.dispatchEvent(pointer("pointermove", 110, 30));
    window.dispatchEvent(pointer("pointerup", 110, 30));
    await flushPromises();
    let style = wrapper
      .get('[data-testid="gnc-inspector-panel"]')
      .attributes("style");
    expect(style).toContain("left: 120px");
    expect(style).toContain("top: 38px");

    wrapper
      .get('[data-testid="gnc-inspector-resize-handle"]')
      .element.dispatchEvent(pointer("pointerdown", 0, 0));
    window.dispatchEvent(pointer("pointermove", 100, 100));
    window.dispatchEvent(pointer("pointerup", 100, 100));
    await flushPromises();
    style = wrapper
      .get('[data-testid="gnc-inspector-panel"]')
      .attributes("style");
    expect(style).toContain("width: 660px");
    expect(style).toContain("height: 680px");

    await wrapper
      .get('[data-testid="gnc-inspector-resize-handle"]')
      .trigger("keydown", { key: "ArrowLeft" });
    await flushPromises();
    style = wrapper
      .get('[data-testid="gnc-inspector-panel"]')
      .attributes("style");
    expect(style).toContain("width: 636px");

    const stored = JSON.parse(
      localStorage.getItem("jihad.gnc.floating-workbench.v1.normal-geometry") ??
        "{}",
    ) as Record<string, { x?: number; width?: number }>;
    expect(stored.sensors).toMatchObject({ x: 120, width: 636 });
  });

  it("keeps the floating tool and primary evidence in one overlay workbench", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();
    await wrapper.find('[data-section="sensors"]').trigger("click");
    await flushPromises();

    const stack = wrapper.get('[data-testid="gnc-canvas-stack"]');
    const panel = wrapper.get('[data-testid="gnc-inspector-panel"]');
    const evidence = wrapper.get('[data-testid="gnc-flight-canvas"]');
    expect(panel.element.parentElement).toBe(stack.element);
    expect(evidence.element.parentElement).toBe(stack.element);
    expect(panel.classes()).toContain("absolute");
    expect(evidence.classes()).toContain("h-full");
    expect(stack.classes()).toEqual(
      expect.arrayContaining(["relative", "overflow-hidden"]),
    );
  });

  it("minimizes, maximizes, and restores without unmounting primary evidence", async () => {
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();
    await wrapper.find('[data-section="sensors"]').trigger("click");
    await flushPromises();

    await wrapper
      .get('[data-testid="gnc-inspector-minimize"]')
      .trigger("click");
    await flushPromises();

    const minimized = wrapper.get('[data-testid="gnc-inspector-panel"]');
    expect(minimized.attributes("data-window-mode")).toBe("minimized");
    expect(wrapper.find('[data-testid="gnc-inspector-body"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="gnc-primary-evidence"]').exists()).toBe(
      true,
    );

    await wrapper
      .get('[data-testid="gnc-inspector-minimize"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-window-mode"),
    ).toBe("normal");
    expect(wrapper.find('[data-testid="gnc-inspector-body"]').exists()).toBe(
      true,
    );

    const normalStyle = wrapper
      .get('[data-testid="gnc-inspector-panel"]')
      .attributes("style");
    await wrapper
      .get('[data-testid="gnc-inspector-maximize"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-inspector-panel"]')
        .attributes("data-window-mode"),
    ).toBe("maximized");
    expect(
      wrapper.get('[data-testid="gnc-inspector-panel"]').attributes("style"),
    ).toContain("inset: 10px");
    await wrapper
      .get('[data-testid="gnc-inspector-maximize"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper.get('[data-testid="gnc-inspector-panel"]').attributes("style"),
    ).toBe(normalStyle);
    expect(wrapper.findComponent(GncLiveComparisonPanel).exists()).toBe(true);
  });
});

describe("GncFlowView — mount: settings gate (J-GNC-LIVE-LAB.SIM-SETTINGS-GATE)", () => {
  it("shows ONLY the gate before confirm — the Lab is hidden", async () => {
    const wrapper = mount(GncFlowView);
    await flushPromises();
    // The gate is visible; the workbench + comparison panel are NOT.
    expect(wrapper.find('[data-testid="gnc-sim-settings-gate"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-testid="gnc-cockpit-shell"]').exists()).toBe(
      false,
    );
    expect(wrapper.findComponent(GncLiveComparisonPanel).exists()).toBe(false);
  });

  it("runs a read-only analysis (reference + catalog controller) but keeps RUN + BROWSE controls live for catalog references", async () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "scn-gnc",
      name: "GNC reference",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "aim120_amraam_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };
    const lab = useGncLiveComparison();
    lab.setAutoRunCurrent(false);
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "full",
      roundEarthGravityModel: "wgs84_j2",
    });
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const runScenario = vi.spyOn(scenario, "run").mockResolvedValue({
      scenarioId: "scn-gnc",
      status: "dispatched",
      runId: "run-catalog",
      runResponse: { preset: "Qabthah1" } as simApi.RunResponse,
    });
    const runCur = vi
      .spyOn(lab, "runCurrent")
      .mockImplementation(async (_request, options) => {
        expect(options?.identityKey).toBe("catalog-scenario:scn-gnc");
        await options?.dispatch(new AbortController().signal);
      });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(wrapper.find('[data-testid="gnc-sim-settings-gate"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-testid="gnc-cockpit-shell"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="wizard-scenario-mode-banner"]').exists(),
    ).toBe(true);
    // J-GNC-REF-MANUAL — the locked Lab no longer auto-runs the analysis on
    // entry. Nothing fires until the operator clicks "Generate reference".
    expect(runRef).not.toHaveBeenCalled();
    expect(runCur).not.toHaveBeenCalled();
    // Clicking the explicit button runs the READ-ONLY analysis (reference +
    // catalog controller) so the operator sees the catalog GNC's metrics.
    await wrapper
      .find('[data-testid="gnc-generate-reference"]')
      .trigger("click");
    await flushPromises();
    expect(runRef).toHaveBeenCalledTimes(1);
    expect(runCur).toHaveBeenCalledTimes(1);
    expect(runScenario).toHaveBeenCalledWith(
      "scn-gnc",
      {
        roundEarthGravityModel: "wgs84_j2",
      },
      expect.objectContaining({
        signal: expect.anything(),
        operationGroup: expect.stringMatching(/^gnc-live-lab-/),
        responseProfile: "full",
      }),
    );

    // J-GNC-CATALOG-BROWSE — only DATA editing is frozen: the "Load template"
    // picker (overwrites the GNC draft) stays disabled...
    expect(
      (
        wrapper.get('[data-testid="gnc-template-picker-button"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    // ...but the RUN + BROWSE controls the operator needs to run / analyse /
    // browse are ENABLED (operational, not catalog data) — as agreed: catalog
    // mode locks the data, it does not prevent running or browsing.
    await wrapper
      .get('[data-testid="gnc-run-mode-menu-trigger"]')
      .trigger("click");
    for (const testId of [
      "gnc-live-source-open-picker",
      "gnc-reopen-sim-settings",
      "gnc-run-mode-auto",
      "gnc-run-mode-manual",
    ]) {
      expect(
        (wrapper.get(`[data-testid="${testId}"]`).element as HTMLButtonElement)
          .disabled,
      ).toBe(false);
    }
    // Auto mode has no pending local request after the authoritative catalog
    // dispatch, so the explicit Run button is intentionally disabled. Manual
    // mode makes it available without unlocking catalog authoring.
    expect(
      (
        wrapper.get('[data-testid="gnc-run-current-now"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    await wrapper.get('[data-testid="gnc-run-mode-manual"]').trigger("click");
    expect(
      (
        wrapper.get('[data-testid="gnc-run-current-now"]')
          .element as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });

  it("does NOT fire the reference run until the operator clicks Generate reference (J-GNC-REF-MANUAL)", async () => {
    const lab = useGncLiveComparison();
    useSimulationScenarioStore().update({
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const wrapper = mount(GncFlowView);
    await flushPromises();
    // Pre-confirm: no reference run.
    expect(runRef).not.toHaveBeenCalled();
    // Confirm via the gate's موافق button → reveals the Lab, but does NOT run
    // the reference (the reference is now button-driven, not gate-driven).
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    await flushPromises();
    expect(lab.simSettingsConfirmed).toBe(true);
    expect(runRef).not.toHaveBeenCalled();
    expect(wrapper.findComponent(GncLiveComparisonPanel).exists()).toBe(true);
    // The explicit "Generate reference" button fires the naked-sim run.
    await wrapper
      .find('[data-testid="gnc-generate-reference"]')
      .trigger("click");
    await flushPromises();
    expect(runRef).toHaveBeenCalledTimes(1);
  });

  it("persists operator-edited settings on confirm (Fajwa #2/#3)", async () => {
    const lab = useGncLiveComparison();
    useSimulationScenarioStore().update({
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const wrapper = mount(GncFlowView);
    await flushPromises();
    // Operator raises the horizon for a long-range flight + tightens dt.
    await wrapper.find('[data-testid="gnc-sim-gate-duration"]').setValue(180);
    await wrapper.find('[data-testid="gnc-sim-gate-dt"]').setValue(0.005);
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    await flushPromises();
    expect(lab.simSettings.durationS).toBe(180);
    expect(lab.simSettings.dtS).toBe(0.005);
    expect(lab.simSettings.integrator).toBe("rk4");
    expect(lab.simSettings.earthRotationMode).toBe("full");
  });

  it("mirrors confirmed settings into the Stage 4 Cinema run config", async () => {
    const lab = useGncLiveComparison();
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    useSimulationScenarioStore().update({
      integrationFrame: "flat_ned",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    const sim = useSimStore();
    sim.update({
      config: {
        preset: "sensitivity",
        integrator: "rk4",
        dt_s: 0.02,
        end_time_s: 55,
        monteCarloCount: 3,
        seed: 1234,
        injectNoise: true,
        mcDispersions: {
          windSigmaMps: 2,
          launchPitchSigmaDeg: 0.5,
          launchHeadingSigmaDeg: 0.4,
          massSigmaPct: 1.5,
          cgSigmaM: 0.02,
          aeroDragPct: 4,
        },
      },
    });
    sim.runMockPreview();
    expect(sim.telemetry).not.toBeNull();

    const wrapper = mount(GncFlowView);
    await flushPromises();
    await wrapper.find('[data-testid="gnc-sim-gate-duration"]').setValue(110);
    await wrapper.find('[data-testid="gnc-sim-gate-dt"]').setValue(0.005);
    await wrapper
      .find('[data-testid="gnc-sim-gate-earth-rotation"]')
      .setValue("coriolis");
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    await flushPromises();

    expect(sim.draft.config).toMatchObject({
      preset: "sensitivity",
      // Numerical integration is system/operator policy; the catalog's stale
      // Stage-4 value cannot replace the RK4 default without an explicit
      // operator change in this gate.
      integrator: "rk4",
      dt_s: 0.005,
      end_time_s: 110,
      earthRotationMode: "coriolis",
      monteCarloCount: 3,
      seed: 1234,
      injectNoise: true,
    });
    expect(sim.draft.config?.mcDispersions.windSigmaMps).toBe(2);
    expect(sim.telemetry).toBeNull();
    expect(sim.draft.verdict).toBeNull();
  });

  it("enables Coriolis in the entry gate when launch latitude exists", async () => {
    const lab = useGncLiveComparison();
    useSimulationScenarioStore().update({
      integrationFrame: "flat_ned",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const wrapper = mount(GncFlowView);
    await flushPromises();

    await wrapper
      .find('[data-testid="gnc-sim-gate-earth-rotation"]')
      .setValue("coriolis");
    await wrapper.find('[data-testid="gnc-sim-gate-confirm"]').trigger("click");
    await flushPromises();

    expect(lab.simSettings.earthRotationMode).toBe("coriolis");
  });
});

describe("GncFlowView — buildCurrentRequest: control_params (slice 2.B.1)", () => {
  // The outer beforeEach (top of the file) already clears localStorage
  // + recreates the pinia + stubs runSim — no extra teardown needed
  // here. We keep this describe focused on the wire shape of
  // control_params per backend.

  // Same capture trick as the slice 2.A test — pluck the builder
  // closure off the wireWatchers spy, run it against synthetic
  // drafts, assert the wire shape.
  //
  // J-R7.RULE70.RULE71.GNC — `GncFlowView.onMounted` is async and
  // awaits `gnc.ensureCreated()` (POST /gnc-config/drafts) BEFORE it
  // wires the watchers. So `captureBuilder` must (a) await the pending
  // microtasks after `mount(...)` so the awaited createGncDraft mock
  // resolves and onMounted proceeds to call `wireWatchers`, and
  // (b) be `async` so callers `await captureBuilder()`. Without the
  // flush the spy never sees the call (sync mount returns before the
  // awaited promise unblocks), so the old non-async return path throws
  // `builder not captured`.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    // Drain the onMounted microtask queue — gnc.ensureCreated() is a
    // mocked promise (resolves synchronously on the next tick); only
    // after it does onMounted call wireWatchers (capturing the builder).
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("emits pid_kp/ki/kd when control.backend = pid-cascade", async () => {
    useGncStore().update({
      control: {
        backend: "pid-cascade",
        gains: { kp: 2.5, ki: 0.1, kd: 0.6 },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("pid-cascade");
    expect(req.control_params?.pid_kp).toBe(2.5);
    expect(req.control_params?.pid_ki).toBe(0.1);
    expect(req.control_params?.pid_kd).toBe(0.6);
    // LQR fields MUST NOT appear when the backend is PID.
    expect(req.control_params?.lqr_q_diag).toBeUndefined();
    expect(req.control_params?.lqr_r_diag).toBeUndefined();
  });

  it("emits lqr_q_diag + lqr_r_diag when control.backend = lqr", async () => {
    useGncStore().update({
      control: {
        backend: "lqr",
        gains: { kp: 1, ki: 0, kd: 0 },
        lqrQDiag: [3, 0.1, 0.1, 0.1, 0.1, 0.1],
        lqrRDiag: [0.5, 1, 1],
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("lqr");
    expect(req.control_params?.lqr_q_diag).toEqual([
      3, 0.1, 0.1, 0.1, 0.1, 0.1,
    ]);
    expect(req.control_params?.lqr_r_diag).toEqual([0.5, 1, 1]);
    // PID fields MUST NOT leak.
    expect(req.control_params?.pid_kp).toBeUndefined();
  });

  it("omits control_params entirely when control is empty (Rule #36 honest)", async () => {
    const build = await captureBuilder();
    const req = build();
    expect(req.control_params).toBeUndefined();
  });

  // J-GNC-CTRL-START-DELAY — the general GNC control-start delay t_ctrl
  // (M130 launch-guard equivalent) lives at the ControlSpec top level and
  // is backend-independent. buildCurrentRequest MUST forward it as
  // control_start_delay_s ONLY when > 0 (0/undefined omit so the C++
  // runner default of 0 stays bit-identical — Rule #20).
  it("emits control_start_delay_s when controlStartDelayS > 0 (any backend)", async () => {
    useGncStore().update({
      control: {
        backend: "pid-cascade",
        gains: { kp: 1, ki: 0, kd: 0 },
        controlStartDelayS: 0.5,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_params?.control_start_delay_s).toBe(0.5);
  });

  it("omits control_start_delay_s when controlStartDelayS = 0 (Rule #20 bit-identical default)", async () => {
    useGncStore().update({
      control: {
        backend: "pid-cascade",
        gains: { kp: 1, ki: 0, kd: 0 },
        controlStartDelayS: 0,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_params?.control_start_delay_s).toBeUndefined();
  });

  // J-DFA.1 — the "Design from aero" button writes kA/kQ/kD/kRoll +
  // momentMax into gnc.draft.control.threeLoop; buildCurrentRequest MUST
  // forward them as three_loop_* so the airframe-matched gains reach the
  // C++ ThreeLoopAutopilot (the run-path half of the Rule #5 journey —
  // without this the designed gains die in the store).
  it("emits all three-loop gains, moment limits, and authority limiters", async () => {
    useGncStore().update({
      control: {
        backend: "three-loop",
        gains: { kp: 0, ki: 0, kd: 0 },
        threeLoop: {
          kA: 0.42,
          kQ: 1.7,
          kD: 0.09,
          kRoll: 3.5,
          momentMax: [12, 480, 480],
          qCmdMax: 6.5,
          accelAuthorityQbarCoeff: 0.004,
          accelAuthorityFloorMps2: 7.5,
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("three-loop");
    expect(req.control_params?.three_loop_k_a).toBe(0.42);
    expect(req.control_params?.three_loop_k_q).toBe(1.7);
    expect(req.control_params?.three_loop_k_d).toBe(0.09);
    expect(req.control_params?.three_loop_k_roll).toBe(3.5);
    expect(req.control_params?.three_loop_moment_max).toEqual([12, 480, 480]);
    expect(req.control_params?.three_loop_q_cmd_max).toBe(6.5);
    expect(req.control_params?.three_loop_accel_authority_qbar_coeff).toBe(
      0.004,
    );
    expect(req.control_params?.three_loop_accel_authority_floor_mps2).toBe(7.5);
    // Sibling-backend fields MUST NOT leak.
    expect(req.control_params?.lqr_q_diag).toBeUndefined();
    expect(req.control_params?.pid_kp).toBeUndefined();
  });

  it("drops a partial/invalid three-loop moment_max triple + negative/NaN gains (Rule #13 — never a partial saturation envelope)", async () => {
    useGncStore().update({
      control: {
        backend: "three-loop",
        gains: { kp: 0, ki: 0, kd: 0 },
        threeLoop: {
          kA: 0.42,
          // One axis non-finite ⇒ the whole triple is dropped (fall
          // through to the C++ canonical {0.5, 5, 5}).
          momentMax: [12, Number.NaN, 480],
          // A NEGATIVE gain is physics-impossible (server ge=0 rejects
          // it) ⇒ dropped. NOTE: 0 is NOT dropped — see the kRoll=0
          // regression below (Rule #100/#101).
          kQ: -1,
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("three-loop");
    expect(req.control_params?.three_loop_k_a).toBe(0.42);
    expect(req.control_params?.three_loop_k_q).toBeUndefined();
    expect(req.control_params?.three_loop_moment_max).toBeUndefined();
  });

  // J-CTRL-3L-KROLL-ZERO (2026-07-02) — Rule #100/#101 sim-path convergence.
  // `k_roll = 0` is the LEGITIMATE "roll damper OFF" value catalog rockets
  // like Qabthah1 (low roll authority) REQUIRE. The Live-Lab builder used to
  // guard `> 0`, silently dropping the catalog 0 so the cyan run fell through
  // to the C++ default (0.05), diverged in roll near t≈10 s, and tripped the
  // g-load violation (Miss 1061 m) — while scenario_run_builder (`is not None`)
  // + useSimStore (`isFinite`) forwarded 0 and hit the target. This locks the
  // `>= 0` guard so all three run-wire paths agree on 0.
  it("forwards three_loop_k_roll = 0 (roll damper OFF is a legitimate catalog value, NOT dropped)", async () => {
    useGncStore().update({
      control: {
        backend: "three-loop",
        gains: { kp: 0, ki: 0, kd: 0 },
        // Qabthah1's catalog control_tuning (kRoll intentionally 0).
        threeLoop: {
          kA: 16,
          kQ: 2,
          kD: 0.5,
          kRoll: 0,
          momentMax: [0.5, 30, 30],
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("three-loop");
    expect(req.control_params?.three_loop_k_a).toBe(16);
    expect(req.control_params?.three_loop_k_q).toBe(2);
    expect(req.control_params?.three_loop_k_d).toBe(0.5);
    // The decisive assertion: 0 must reach the wire, NOT be omitted
    // (omission ⇒ C++ default 0.05 ⇒ divergent roll ⇒ simulation failure).
    expect(req.control_params?.three_loop_k_roll).toBe(0);
    expect(req.control_params?.three_loop_moment_max).toEqual([0.5, 30, 30]);
  });

  // J-CAT-PID-MIGRATION (2026-07-02) — Rule #104 · Rule #55 · Rule #100/#101.
  // END-TO-END Live-Lab wire: applying a catalog `recommended_gnc` (pid-cascade
  // + roll-off control_tuning) through `applyRecommended` (= gncSpecToDraft) MUST
  // land the roll-off on the run wire as control_params.{kp,ki,kd,k_att}_roll = 0.
  // Before the fix gncSpecToDraft dropped control_tuning entirely, so the
  // Live-Lab flew the C++ default PID roll loop ON → Qabthah1 (zero roll
  // authority) departed → g-load violation (Miss 2573 m). This proves the TS
  // Live-Lab path now agrees with the Python scenario_run_builder path.
  it("forwards catalog control_tuning roll-off (kp_roll/k_att_roll = 0) to the PID wire via applyRecommended", async () => {
    useGncStore().applyRecommended({
      derived: true,
      derived_at: "2026-07-02T00:00:00Z",
      derived_by: "test",
      status: "pass",
      navigation: "ekf15",
      control: "pid-cascade",
      allocation: "fins",
      guidance: { boost: null, coast: null, terminal: "pn" },
      engagement: {
        launch_pitch_deg: 33,
        target_ned: [3000, 0, 0],
        success_radius_m: 100,
      },
      acceptance: { intercept: "pass", miss_m: 84.11 },
      control_tuning: {
        kp_roll: 0.0,
        ki_roll: 0.0,
        kd_roll: 0.0,
        k_att_roll: 0.0,
      },
    } as never);
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("pid-cascade");
    // The decisive assertions: the roll channel is disabled on the wire.
    expect(req.control_params?.kp_roll).toBe(0);
    expect(req.control_params?.ki_roll).toBe(0);
    expect(req.control_params?.kd_roll).toBe(0);
    expect(req.control_params?.k_att_roll).toBe(0);
    // The catalog did not author pid_kp/ki/kd, so UI default gains must not
    // become runtime truth for the verified reference.
    expect(req.control_params?.pid_kp).toBeUndefined();
    expect(req.control_params?.pid_ki).toBeUndefined();
    expect(req.control_params?.pid_kd).toBeUndefined();
    // Sibling-backend fields MUST NOT leak.
    expect(req.control_params?.three_loop_k_roll).toBeUndefined();
    expect(req.control_params?.lqr_q_diag).toBeUndefined();
  });

  // J-CAT-PID-MIGRATION.PARAMS-PASSTHROUGH (2026-07-02) — Rule #100/#101.
  // The LOCKED catalog reference draft is built SERVER-side by
  // catalog_scenarios.py, which lands recommended_gnc.control_tuning on the
  // flat `control.params` bag (NOT the structured attitudeLoop/perAxisGains
  // the FRESH-seed path produces). scenario_run_builder forwards it verbatim
  // (`default=_pick(control,"params")`). Before this fix the TS Live-Lab wire
  // read ONLY the structured fields, so a locked catalog reference — which has
  // no structured per-axis fields, only `control.params` — silently dropped the
  // roll-off: Qabthah1 (zero roll authority) flew the C++ default roll loop ON
  // → departure → g-load violation (the live violation the operator saw). This proves
  // the flat passthrough now reaches the wire.
  it("forwards a locked catalog reference control.params bag (roll-off) verbatim to the wire", async () => {
    useGncStore().update({
      control: {
        backend: "pid-cascade",
        // exactly what catalog_scenarios._default_persist_control emits for
        // Qabthah1: review-valid fallback gains plus catalog-authored flat
        // params. The gains are inspectable/sign-off seed data, not runtime
        // truth while the flat params bag is present.
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: {
          kp_roll: 0.0,
          ki_roll: 0.0,
          kd_roll: 0.0,
          k_att_roll: 0.0,
          alt_hold_direct_fin_output: true,
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("pid-cascade");
    // No catalog-authored broadcast gains: do not inject UI fallback PID values.
    expect(req.control_params?.pid_kp).toBeUndefined();
    expect(req.control_params?.pid_ki).toBeUndefined();
    expect(req.control_params?.pid_kd).toBeUndefined();
    // the decisive assertions: the flat `control.params` roll-off reaches
    // the wire even though there are NO structured attitudeLoop/perAxisGains.
    expect(req.control_params?.kp_roll).toBe(0);
    expect(req.control_params?.ki_roll).toBe(0);
    expect(req.control_params?.kd_roll).toBe(0);
    expect(req.control_params?.k_att_roll).toBe(0);
    expect(req.control_params?.alt_hold_direct_fin_output).toBe(true);
  });

  // J-CAT-CONTROL.3 (CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 3) — a
  // completeness=full locked catalog reference carries ALL 34 pid-cascade
  // fields on the flat `control.params` bag (Qabthah1 post-Phase-2 shape).
  // EVERY key must reach the run wire — one silently-dropped key is an
  // implicit-default-gap on the wire (Rule #55 + Rule #99).
  it("forwards a completeness=full catalog control.params bag (34 fields) without dropping any key", async () => {
    const fullParams: Record<string, number> = {
      kp_pitch: 0.3,
      ki_pitch: 0.05,
      kd_pitch: 0.005,
      kp_yaw: 0.3,
      ki_yaw: 0.05,
      kd_yaw: 0.005,
      kp_roll: 0,
      ki_roll: 0,
      kd_roll: 0,
      k_att_pitch: 4,
      k_att_yaw: 4,
      k_att_roll: 0,
      k_att_i_pitch: 0,
      k_att_i_yaw: 0,
      k_att_i_roll: 0,
      att_integrator_clamp_roll: 1,
      att_integrator_clamp_pitch: 1,
      att_integrator_clamp_yaw: 1,
      att_integrator_leak_hz: 0,
      omega_cmd_max: 5,
      omega_lpf_alpha: 0.7,
      omega_lpf_cutoff_hz: 0,
      moment_max_roll: 0.5,
      moment_max_pitch: 5,
      moment_max_yaw: 5,
      integrator_clamp_roll: 1,
      integrator_clamp_pitch: 5,
      integrator_clamp_yaw: 5,
      kaw_att_back_calc_roll: 0,
      kaw_att_back_calc_pitch: 0,
      kaw_att_back_calc_yaw: 0,
      kaw_back_calc_roll: 0,
      kaw_back_calc_pitch: 0,
      kaw_back_calc_yaw: 0,
    };
    useGncStore().update({
      control: {
        backend: "pid-cascade",
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: { ...fullParams },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("pid-cascade");
    for (const [key, value] of Object.entries(fullParams)) {
      expect(
        (req.control_params as Record<string, unknown> | undefined)?.[key],
        `control_params.${key} dropped on the wire`,
      ).toBe(value);
    }
    // The UI seed triple stays off the wire — catalog params are the truth.
    expect(req.control_params?.pid_kp).toBeUndefined();
    expect(req.control_params?.pid_ki).toBeUndefined();
    expect(req.control_params?.pid_kd).toBeUndefined();
  });

  // Slice 2.B.3 — advanced backends each forward ONE scalar essential.
  it("emits indi_omega_dot_cutoff_hz when control.backend = dynamic-inversion", async () => {
    useGncStore().update({
      control: {
        backend: "dynamic-inversion",
        gains: { kp: 0, ki: 0, kd: 0 },
        indi: { omegaDotCutoffHz: 75 },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("dynamic-inversion");
    expect(req.control_params?.indi_omega_dot_cutoff_hz).toBe(75);
    // Sibling-backend fields MUST NOT leak.
    expect(req.control_params?.smc_eta).toBeUndefined();
    expect(req.control_params?.lmpc_attitude_integral_gain).toBeUndefined();
    expect(req.control_params?.pid_kp).toBeUndefined();
  });

  it("emits smc_eta and all three SMC moment limits", async () => {
    useGncStore().update({
      control: {
        backend: "sliding-mode-control",
        gains: { kp: 0, ki: 0, kd: 0 },
        smc: {
          eta: 8.5,
          momentMaxRoll: 0.8,
          momentMaxPitch: 8,
          momentMaxYaw: 9,
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("sliding-mode-control");
    expect(req.control_params?.smc_eta).toBe(8.5);
    expect(req.control_params?.smc_moment_max_roll).toBe(0.8);
    expect(req.control_params?.smc_moment_max_pitch).toBe(8);
    expect(req.control_params?.smc_moment_max_yaw).toBe(9);
    expect(req.control_params?.indi_omega_dot_cutoff_hz).toBeUndefined();
  });

  it('emits lmpc_attitude_integral_gain when control.backend = linear-mpc (incl. explicit 0 = "bypass")', async () => {
    useGncStore().update({
      control: {
        backend: "linear-mpc",
        gains: { kp: 0, ki: 0, kd: 0 },
        lmpc: { attitudeIntegralGain: 0 },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.control_backend).toBe("linear-mpc");
    // 0 is a valid + meaningful value for LMPC (= "bypass the integral
    // output trim") — the wire MUST carry it, NOT drop it.
    expect(req.control_params?.lmpc_attitude_integral_gain).toBe(0);
  });

  it("drops invalid INDI/SMC values silently (Rule #13 visible-default over silent 422)", async () => {
    useGncStore().update({
      control: {
        backend: "dynamic-inversion",
        gains: { kp: 0, ki: 0, kd: 0 },
        // Negative cutoff is physics-impossible → drop, fall through to C++ default.
        indi: { omegaDotCutoffHz: -5 },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // backend forwards (operator picked it), but the bad value
    // doesn't reach the wire — the C++ canonical 50 Hz default takes over.
    expect(req.control_backend).toBe("dynamic-inversion");
    expect(req.control_params?.indi_omega_dot_cutoff_hz).toBeUndefined();
  });
});

describe("GncFlowView — buildCurrentRequest: guidance_params (slice 2.B.5)", () => {
  beforeEach(() => {
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
  });

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("emits guidance_program + guidance_params.pn_gain when a PN-family law is in the program (J-GNC-FP)", async () => {
    // J-GNC-FP — legacy perPhase buckets migrate to an explicit program
    // (boost→burnout, last bucket→manual) via the shared converter; the
    // wire carries `guidance_program`, NEVER `guidance_per_phase` (the
    // server 422s that field after Session 1).
    useGncStore().update({
      guidance: {
        perPhase: { boost: "pitch-program", terminal: "pn" },
        pnGain: 4.5,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.target_profile).toBeNull();
    expect(req.guidance_per_phase).toBeUndefined();
    expect(req.guidance_program).toEqual([
      { law_id: "pitch-program", guard: "burnout", guard_value: null },
      { law_id: "pn", guard: "manual", guard_value: null },
    ]);
    expect(req.guidance_params?.pn_gain).toBe(4.5);
  });

  it("omits guidance_params entirely when no program law uses a PN-family backend (J-GNC-FP)", async () => {
    useGncStore().update({
      guidance: {
        perPhase: { boost: "pitch-program", terminal: "pure-pursuit" },
        pnGain: 4.5,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.guidance_per_phase).toBeUndefined();
    expect(req.guidance_program).toEqual([
      { law_id: "pitch-program", guard: "burnout", guard_value: null },
      { law_id: "pure-pursuit", guard: "manual", guard_value: null },
    ]);
    expect(req.guidance_params).toBeUndefined();
  });

  it("drops pnGain outside Zarchan §8 bounds [2, 10] silently (Rule #13)", async () => {
    useGncStore().update({
      guidance: {
        perPhase: { terminal: "pn" },
        pnGain: 1.5, // Below floor — closed-loop instability.
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // The law reaches the program (operator picked PN), but the bad gain
    // doesn't reach the wire — the Pydantic default 4.0 takes over.
    expect(req.guidance_program?.[0]?.law_id).toBe("pn");
    expect(req.guidance_params).toBeUndefined();
  });

  // J-GNC-LIVELAB-PARITY — accel-path guidance gains (Rule #99). Stage 4
  // forwards k_alt/k_vz/k_gamma whenever authored+finite with NO program gate;
  // the Live Lab dropped them so the cruise/glide accel commands consumed by
  // the default three-loop autopilot used the C++ literals and operator tuning
  // had zero effect on the cyan run. These MUST now reach the wire.
  it("forwards guidance_params.k_alt/k_vz/k_gamma accel gains when authored + finite (no program gate)", async () => {
    useGncStore().update({
      guidance: {
        // No cruise/glide law in the program — the gains forward anyway
        // (they are inert in the C++ for other laws; gating here would
        // re-create the dropout when the program is edited later).
        perPhase: { terminal: "pn" },
        pnGain: 4.0,
        kAltAccelMps2PerM: 0.8,
        kVzAccelMps2PerMps: 2.2,
        kGammaAccel: 3.5,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.guidance_params?.k_alt_accel_mps2_per_m).toBe(0.8);
    expect(req.guidance_params?.k_vz_accel_mps2_per_mps).toBe(2.2);
    expect(req.guidance_params?.k_gamma_accel).toBe(3.5);
  });

  it("omits the accel gains when unset or non-finite (Rule #20 bit-exact / Rule #13)", async () => {
    useGncStore().update({
      guidance: {
        perPhase: { terminal: "pn" },
        pnGain: 4.0,
        // NaN/undefined ⇒ dropped ⇒ C++ legacy literal takes over.
        kAltAccelMps2PerM: Number.NaN,
        kGammaAccel: undefined,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // pn_gain still forwards (valid), proving guidance_params exists but the
    // bad/absent accel gains did NOT leak.
    expect(req.guidance_params?.pn_gain).toBe(4.0);
    expect(req.guidance_params?.k_alt_accel_mps2_per_m).toBeUndefined();
    expect(req.guidance_params?.k_vz_accel_mps2_per_mps).toBeUndefined();
    expect(req.guidance_params?.k_gamma_accel).toBeUndefined();
  });
});

describe("GncFlowView — buildCurrentRequest: Stage-4 parity (gain_schedule_enabled + mission_type)", () => {
  // J-GNC-LIVELAB-PARITY (2026-06-17) — two GNC-owned fields that Stage 4
  // (useSimStore.startMockRun) forwards but the Live Lab dropped, so the cyan
  // run silently diverged from the real flight: the control Static⟷Schedule
  // mode and the mission-regime homing-chain selector.
  beforeEach(() => {
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
  });

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("forwards gain_schedule_enabled = true (SCHEDULED) as a TOP-LEVEL field", async () => {
    useVehicleStore().update({
      source: "clone",
      cloneSource: "Qabthah1",
    } as never);
    useGainScheduleStore().$patch({
      loadedRocketId: "Qabthah1",
      baseline: { controller_kind: "pid-cascade" } as never,
    });
    useGncStore().update({
      control: { backend: "pid-cascade", gainScheduleEnabled: true } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.gain_schedule_enabled).toBe(true);
    // It is top-level, NOT nested under control_params.
    expect(
      (req.control_params as { gain_schedule_enabled?: unknown } | undefined)
        ?.gain_schedule_enabled,
    ).toBeUndefined();
  });

  it("refuses to build Schedule=true until the exact rocket/controller table is loaded", async () => {
    useVehicleStore().update({
      source: "clone",
      cloneSource: "Qabthah1",
    } as never);
    useGncStore().update({
      control: { backend: "pid-cascade", gainScheduleEnabled: true } as never,
    });
    const build = await captureBuilder();
    expect(() => build()).toThrow(
      /Schedule cannot run for Qabthah1 \/ pid-cascade/,
    );
  });

  it("forwards gain_schedule_enabled = false (explicit STATIC must reach the wire to suppress a sidecar)", async () => {
    useGncStore().update({
      control: { backend: "pid-cascade", gainScheduleEnabled: false } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.gain_schedule_enabled).toBe(false);
  });

  it("normalizes an untouched legacy toggle to explicit Static on the wire", async () => {
    useGncStore().update({
      control: { backend: "pid-cascade", gains: { kp: 1 } } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.gain_schedule_enabled).toBe(false);
  });

  it("forwards mission_type so a guided regime derives the same homing chain as Stage 4", async () => {
    useSimulationScenarioStore().update({ missionType: "intercept" });
    const build = await captureBuilder();
    const req = build();
    expect(req.mission_type).toBe("intercept");
  });

  it("omits mission_type when unset (null ≡ absent ⇒ open-loop, honest omission)", async () => {
    const build = await captureBuilder();
    const req = build();
    expect(req.mission_type).toBeUndefined();
  });
});

describe("GncFlowView — buildCurrentRequest: allocation_params (slice 2.B.6)", () => {
  beforeEach(() => {
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
  });

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  function enableCanonicalRcsPlant(): void {
    useGncStore().update({
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig: freshRcsConfig(),
        finServoModel: null,
      } as never,
    });
  }

  it("emits allocation_backend + allocation_params when blended with valid q crossover (lo < hi)", async () => {
    enableCanonicalRcsPlant();
    useGncStore().update({
      allocation: {
        backend: "blended",
        mixer: null,
        blenderQLowPa: 200,
        blenderQHighPa: 1500,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.allocation_backend).toBe("blended");
    expect(req.allocation_params?.blender_q_low_pa).toBe(200);
    expect(req.allocation_params?.blender_q_high_pa).toBe(1500);
  });

  it("drops allocation_params when blender ordering is inverted (lo >= hi, Rule #14 validator)", async () => {
    enableCanonicalRcsPlant();
    useGncStore().update({
      allocation: {
        backend: "blended",
        mixer: null,
        blenderQLowPa: 2000, // Inverted — must be < high.
        blenderQHighPa: 1000,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // Backend forwards (operator picked it), but the bad scalars
    // don't reach the wire — the C++ canonical {100, 1000} Pa takes over.
    expect(req.allocation_backend).toBe("blended");
    expect(req.allocation_params).toBeUndefined();
  });

  it("omits allocation_params entirely when the backend is single-channel (fins/tvc/rcs/ballistic)", async () => {
    useGncStore().update({
      allocation: {
        backend: "fins",
        mixer: null,
        // Even if blender scalars happen to be populated, they're
        // not consumed when the backend is single-channel.
        blenderQLowPa: 100,
        blenderQHighPa: 1000,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.allocation_backend).toBe("fins");
    expect(req.allocation_params).toBeUndefined();
  });

  it("forwards an explicit Ideal fin-servo mode through the Live Lab builder", async () => {
    useGncStore().update({
      actuators: {
        hasTVC: false,
        hasRCS: false,
        rcsConfig: null,
        finServoModel: {
          source: "ideal",
          catalogRef: null,
          tauServoS: 0.031,
          deltaMaxDeg: 25,
          deltaMinDeg: -20,
          rateMaxDps: 450,
        },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.actuator_override).toEqual({
      kind: "ideal",
      tau_servo_s: 0.031,
      delta_max_deg: 25,
      delta_min_deg: -20,
      rate_max_dps: 450,
    });
  });

  // ── J-GNC-LIVE-LAB.ALLOC-ADV-MORE — rcs_override wire forwarding ──

  it("forwards rcs_override when hasRCS=true + thrusters populated", async () => {
    useGncStore().update({
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig: {
          thrusters: [
            {
              name: "+Y",
              direction_body: [0, 1, 0],
              position_body: [-0.5, 0, 0],
              nominal_thrust_N: 10,
              specific_impulse_s: 220,
              min_pulse_width_s: 0.01,
            },
            {
              name: "-Y",
              direction_body: [0, -1, 0],
              position_body: [-0.5, 0, 0],
              nominal_thrust_N: 10,
              specific_impulse_s: 220,
              min_pulse_width_s: 0.01,
            },
          ],
          tank_volume_m3: 0.001,
          regulator_pressure_Pa: 7e6,
          shutoff_pressure_Pa: 5e6,
          tank_temperature_K: 293.15,
          gamma_adiabatic: 1.4,
          initial_propellant_mass_kg: 0.5,
        },
        finServoModel: null,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.rcs_override).toBeDefined();
    expect(req.rcs_override?.thrusters).toHaveLength(2);
    expect(req.rcs_override?.thrusters[0]!.name).toBe("+Y");
    expect(req.rcs_override?.config?.tank_volume_m3).toBeCloseTo(0.001, 6);
    expect(req.rcs_override?.config?.regulator_pressure_Pa).toBe(7e6);
  });

  it("omits rcs_override when hasRCS=false even if rcsConfig is populated (bit-exact pre-toggle)", async () => {
    useGncStore().update({
      actuators: {
        hasTVC: false,
        hasRCS: false, // operator hasn't enabled RCS
        rcsConfig: {
          // Stale config from a previous session — must NOT leak to the wire
          // when hasRCS=false. Rule #20 (bit-exact when disabled).
          thrusters: [
            {
              name: "stale",
              direction_body: [1, 0, 0],
              position_body: [0, 0, 0],
              nominal_thrust_N: 1,
              specific_impulse_s: 100,
              min_pulse_width_s: 0.01,
            },
          ],
          tank_volume_m3: 0,
          regulator_pressure_Pa: 0,
          shutoff_pressure_Pa: 0,
          tank_temperature_K: 293,
          gamma_adiabatic: 1.4,
          initial_propellant_mass_kg: 0,
        },
        finServoModel: null,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.rcs_override).toBeUndefined();
  });

  it("fails loud when hasRCS=true but the thruster array is empty", async () => {
    useGncStore().update({
      actuators: {
        hasTVC: false,
        hasRCS: true,
        rcsConfig: {
          thrusters: [], // operator toggled hasRCS but didn't author thrusters yet
          tank_volume_m3: 0.001,
          regulator_pressure_Pa: 7e6,
          shutoff_pressure_Pa: 5e6,
          tank_temperature_K: 293,
          gamma_adiabatic: 1.4,
          initial_propellant_mass_kg: 0,
        },
        finServoModel: null,
      } as never,
    });
    const build = await captureBuilder();
    expect(() => build()).toThrow("RCS is enabled but its thruster array is empty");
  });
});

describe("GncFlowView — buildCurrentRequest: seeker (slice 2.B.8)", () => {
  beforeEach(() => {
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
  });

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("drops seeker_override + seeker_los_noise when the master toggle is OFF (Rule #36)", async () => {
    useGncStore().update({
      seeker: {
        enabled: false,
        // Even with a config + losNoise present, master OFF wins.
        config: { kind: "IR", fov_half_angle_rad: 0.1 } as never,
        losNoise: {
          angle_noise_sigma_mrad: 1,
          angle_bias_sigma_mrad: 0,
          filter_beta: 0.8,
        } as never,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.seeker_override).toBeUndefined();
    expect(req.seeker_los_noise).toBeUndefined();
  });

  it("forwards seeker_override when enabled + config present + mission target authored", async () => {
    // J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — the seeker only survives
    // the helper's drop-on-no-target guard when a target is present
    // (Rule #41). Author one on Stage 2 so the wire carries the
    // (seeker, target_pose) pair.
    useSimulationScenarioStore().update({
      target: {
        type: "stationary",
        lat_deg: 30.01,
        lon_deg: 45.01,
        alt_m: 0,
      } as never,
      launchSite: {
        country: null,
        siteName: "t",
        lat_deg: 30,
        lon_deg: 45,
        alt_m: 100,
      } as never,
    });
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "Optical", fov_half_angle_rad: 0.05 } as never,
        losNoise: null,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.seeker_override?.kind).toBe("Optical");
    expect(req.seeker_override?.fov_half_angle_rad).toBeCloseTo(0.05, 4);
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeDefined();
    expect(req.seeker_los_noise).toBeUndefined();
  });

  it("forwards seeker_los_noise when enabled + losNoise present + mission target authored", async () => {
    // Pre-J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE this test asserted that
    // losNoise was forwarded INDEPENDENTLY of `config`. Post-fix, it
    // (along with `seeker_override`) is gated on the presence of a
    // target_pose because the server's `_seeker_requires_target`
    // validator pairs the LOS-rate model with the target too. A geographic
    // mission target stays geographic on the wire; the server derives NED.
    useSimulationScenarioStore().update({
      target: {
        type: "stationary",
        lat_deg: 30.01,
        lon_deg: 45.01,
        alt_m: 0,
      } as never,
      launchSite: {
        country: null,
        siteName: "t",
        lat_deg: 30,
        lon_deg: 45,
        alt_m: 100,
      } as never,
    });
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "IR" } as never,
        losNoise: {
          angle_noise_sigma_mrad: 0.5,
          angle_bias_sigma_mrad: 0,
          filter_beta: 0.8,
        } as never,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeDefined();
    expect(req.seeker_los_noise?.angle_noise_sigma_mrad).toBeCloseTo(0.5, 2);
    expect(req.seeker_los_noise?.filter_beta).toBeCloseTo(0.8, 2);
  });
});

describe("GncFlowView — buildCurrentRequest: navigation_params (slice 2.B.2)", () => {
  beforeEach(() => {
    if (typeof localStorage !== "undefined") localStorage.clear();
    setActivePinia(createPinia());
  });

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("emits ekf_q_diag + ekf_r_diag when ekfQDiag/ekfRDiag are populated", async () => {
    useGncStore().update({
      navigation: {
        backend: "ekf15",
        q: [],
        r: [],
        ekfQDiag: [0.07, 0.005, 1e-4, 1e-6],
        ekfRDiag: [3.0, 0.04, 1.0],
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.navigation_backend).toBe("ekf15");
    expect(req.navigation_params?.ekf_q_diag).toEqual([
      0.07, 0.005, 1e-4, 1e-6,
    ]);
    expect(req.navigation_params?.ekf_r_diag).toEqual([3.0, 0.04, 1.0]);
  });

  it("maps sensor-card multipliers onto every runtime noise channel", async () => {
    useGncStore().update({
      sensors: {
        mode: "library",
        perPhase: {
          boost: { imu: true, gps: true, baro: true, mag: true },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: true, mag: true },
        },
        noiseMultipliers: { imu: 6.2, gps: 8.45, baro: 2.3, mag: 1.7 },
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.navigation_params?.sensor_noise_multipliers).toEqual({
      imu_accel: 6.2,
      imu_gyro: 6.2,
      gps_pos: 8.45,
      gps_vel: 8.45,
      baro: 2.3,
      mag: 1.7,
    });
  });

  it("drops partial/corrupt arrays silently (any non-finite or non-positive entry omits the field)", async () => {
    const build = await captureBuilder();
    // Mutate after the authoritative mount/rehydrate barrier.  Doing this
    // before mount lets the store's persisted-draft reconciler repair the
    // deliberately corrupt fixture to the canonical positive defaults, so
    // the test would no longer exercise buildNavigationParams' rejection
    // branch.
    useGncStore().update({
      navigation: {
        backend: "ekf15",
        q: [],
        r: [],
        // index 2 is 0 → invalid (non-positive); the entire q field
        // is dropped from the wire so the C++ calibrated default
        // takes over (Rule #13: visible-default over silent 422).
        ekfQDiag: [0.05, 0.005, 0, 1e-6],
        ekfRDiag: [4.0, 0.04, 1.0],
      } as never,
    });
    const req = build();
    expect(req.navigation_params?.ekf_q_diag).toBeUndefined();
    expect(req.navigation_params?.ekf_r_diag).toEqual([4.0, 0.04, 1.0]);
  });

  it("omits navigation_params entirely when navigation is null (Rule #36 honest)", async () => {
    const build = await captureBuilder();
    const req = build();
    expect(req.navigation_params).toBeUndefined();
  });

  it("NEVER forwards persist-wire q/r (Rule #83 founding invariant — the runner does not consume them)", async () => {
    const build = await captureBuilder();
    useGncStore().update({
      navigation: {
        backend: "ekf15",
        // Populate the design-time covariance — must NOT reach the wire.
        q: [99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99],
        r: [99, 99, 99, 99, 99, 99],
        // Explicitly clear any recommended-stack run-wire tuning installed
        // during mount.  The assertion is that q/r are never promoted into
        // these semantically different fields.
        ekfQDiag: null,
        ekfRDiag: null,
      } as never,
    });
    const req = build();
    // backend forwards, params does NOT (because q/r are NOT promoted
    // to ekfQDiag/ekfRDiag — Rule #83 boundary).
    expect(req.navigation_backend).toBe("ekf15");
    expect(req.navigation_params).toBeUndefined();
  });
});

describe("GncFlowView — mount: kick-off lifecycle", () => {
  it("signed upstream: Static→Schedule click clears stale trajectory and acceptance synchronously", async () => {
    const vehicle = useVehicleStore();
    vehicle.update({ source: "clone", cloneSource: "Qabthah1" } as never);
    vehicle.signedAt = "2026-07-13T00:00:00.000Z";
    useGncStore().update({
      control: { backend: "pid-cascade", gainScheduleEnabled: false } as never,
    });
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();
    await wrapper.find('button[data-section="control"]').trigger("click");
    await flushPromises();

    const scheduleButton = wrapper.find(
      '[data-field="gain-mode-toggle"] button[data-mode="schedule"]',
    );
    expect(scheduleButton.exists()).toBe(true);
    expect(scheduleButton.attributes("disabled")).toBeUndefined();

    lab.currentTrajectory = { samples: [], meta: {} } as never;
    lab.currentAcceptance = { settling_time_s: 10.9735 } as never;
    await scheduleButton.trigger("click");

    // Same click stack/event path: no old cyan curve or canonical card may
    // remain visible while the missing-schedule 422/preflight is pending.
    expect(lab.currentTrajectory).toBeNull();
    expect(lab.currentAcceptance).toBeNull();
    expect(lab.currentError?.message).toMatch(
      /Schedule cannot run for Qabthah1 \/ pid-cascade/,
    );
    wrapper.unmount();
  });

  it("wires the watchers on mount but DEFERS the reference run to the gate confirm", async () => {
    // J-GNC-LIVE-LAB.SIM-SETTINGS-GATE — the reference run no longer
    // fires on a fresh mount; it waits for the operator to confirm the
    // settings gate. The watchers still wire immediately.
    const lab = useGncLiveComparison();
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    const wireWatchers = vi
      .spyOn(lab, "wireWatchers")
      .mockImplementation(() => undefined);

    mount(GncFlowView);
    await flushPromises();

    expect(runRef).not.toHaveBeenCalled();
    expect(wireWatchers).toHaveBeenCalledTimes(1);
    // First arg is the buildCurrentRequest function; second is the
    // debounce window. Lock the window so a regression that drops
    // it (or pushes it past gap D's 2 s ceiling) trips this test.
    expect(wireWatchers.mock.calls[0]![1]).toBe(1000);
    expect(typeof wireWatchers.mock.calls[0]![0]).toBe("function");
    expect(typeof wireWatchers.mock.calls[0]![2]).toBe("function");
  });

  it("does NOT auto-run the reference on re-mount — it waits for the Generate button (J-GNC-REF-MANUAL)", async () => {
    // J-GNC-REF-MANUAL — even when the gate was already confirmed this
    // session, returning to the stage no longer repaints the baseline
    // automatically; the operator must click "Generate reference".
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(runRef).not.toHaveBeenCalled();
    await wrapper
      .find('[data-testid="gnc-generate-reference"]')
      .trigger("click");
    await flushPromises();
    expect(runRef).toHaveBeenCalledTimes(1);
  });

  it("waits for persisted vehicle/mission/GNC ids to rehydrate before the first reference run after refresh", async () => {
    // J-GNC-LIVE-LAB.REF-HYDRATE — a hard browser refresh preserves only the
    // server ids in localStorage. signedAt/serverVersion live in Pinia memory,
    // so the reference must not build its RunRequest until the real records are
    // fetched; otherwise the same catalog scenario flips between sandbox and
    // signed-vehicle reference paths.
    localStorage.setItem("jihad.vehicle.serverId.v2", "veh-refresh");
    localStorage.setItem("jihad.simulationScenario.serverId.v1", "mis-refresh");
    localStorage.setItem("jihad.gnc.serverId.v1", "gnc-refresh");

    const vehicleRecord = {
      id: "veh-refresh",
      ownerActor: "operator",
      draft: freshVehicleDraft(),
      version: 7,
      parentVehicleId: null,
      variantOfRocketId: "qabthah1",
      signedAt: "2026-07-01T10:00:00.000Z",
      signedBy: "operator",
      signedHash: "veh-hash",
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    };
    const missionRecord = {
      id: "mis-refresh",
      ownerActor: "operator",
      draft: freshSimulationScenarioDraft(),
      version: 5,
      signedAt: "2026-07-01T10:01:00.000Z",
      signedBy: "operator",
      signedHash: "mis-hash",
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
      lockedAt: null,
      lockedBy: null,
      lockHash: null,
      lockHashAlgorithmVersion: 1,
      lockSignature: null,
      lockedSelection: null,
      lockManifest: null,
    };
    const gncRecord = {
      id: "gnc-refresh",
      ownerActor: "operator",
      draft: freshGncDraft() as unknown as Record<string, unknown>,
      version: 3,
      signedAt: "2026-07-01T10:02:00.000Z",
      signedBy: "operator",
      signedHash: "gnc-hash",
      signMarginGate: null,
      createdAt: "2026-07-01T10:02:00.000Z",
      lastEditedAt: null,
    };
    const vehicleFetch = deferred<typeof vehicleRecord>();
    const missionFetch = deferred<typeof missionRecord>();
    const gncFetch = deferred<typeof gncRecord>();
    vi.mocked(vehiclesApi.getVehicle).mockReturnValue(vehicleFetch.promise);
    vi.mocked(simulationScenariosApi.getSimulationScenario).mockReturnValue(missionFetch.promise);
    vi.mocked(gncApi.getGncDraft).mockReturnValue(gncFetch.promise);

    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const runRef = vi.spyOn(lab, "runReference").mockResolvedValue(undefined);

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(vehiclesApi.getVehicle).toHaveBeenCalledWith("veh-refresh");
    expect(simulationScenariosApi.getSimulationScenario).toHaveBeenCalledWith("mis-refresh");
    expect(gncApi.getGncDraft).toHaveBeenCalledWith("gnc-refresh");
    expect(runRef).not.toHaveBeenCalled();

    vehicleFetch.resolve(vehicleRecord);
    missionFetch.resolve(missionRecord);
    gncFetch.resolve(gncRecord);
    await flushPromises();
    await flushPromises();

    expect(useVehicleStore().signedAt).toBe("2026-07-01T10:00:00.000Z");
    // J-GNC-REF-MANUAL — the reference is button-driven. Clicking Generate
    // (after rehydrate completed) builds the RunRequest from the REAL records.
    expect(runRef).not.toHaveBeenCalled();
    await wrapper
      .find('[data-testid="gnc-generate-reference"]')
      .trigger("click");
    await flushPromises();
    expect(runRef).toHaveBeenCalledTimes(1);
  });

  it("stops the request watcher on unmount (clean HMR / SPA re-mount)", async () => {
    const lab = useGncLiveComparison();
    const unwire = vi.spyOn(lab, "unwireWatchers");

    const wrapper = mount(GncFlowView);
    await flushPromises();
    wrapper.unmount();

    expect(unwire).toHaveBeenCalled();
  });

  it("does not install a watcher when rehydrate resolves after unmount", async () => {
    const vehicleReady = deferred<boolean>();
    const missionReady = deferred<boolean>();
    vi.spyOn(useVehicleStore(), "rehydrateServerRecord").mockReturnValue(
      vehicleReady.promise,
    );
    vi.spyOn(useSimulationScenarioStore(), "rehydrateServerRecord").mockReturnValue(
      missionReady.promise,
    );
    const lab = useGncLiveComparison();
    const wire = vi.spyOn(lab, "wireWatchers");

    const wrapper = mount(GncFlowView);
    await flushPromises();
    wrapper.unmount();
    vehicleReady.resolve(true);
    missionReady.resolve(true);
    await flushPromises();
    await flushPromises();

    expect(wire).not.toHaveBeenCalled();
  });
});

describe("GncFlowView — buildCurrentRequest behaviour", () => {
  // We exercise `buildCurrentRequest` by capturing it as the first
  // arg passed to `wireWatchers` — that's the closure the view hands
  // the store, so this test runs the real production builder against
  // synthetic drafts.

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("emits a minimal request when both drafts are empty (server defaults take over)", async () => {
    const build = await captureBuilder();
    const req = build();
    expect(req.stop_on_ground_impact).toBe(true);
    expect(req.preset).toBeUndefined();
    expect(req.navigation_backend).toBeUndefined();
    expect(req.control_backend).toBeUndefined();
    expect(req.allocation_backend).toBeUndefined();
    expect(req.guidance_per_phase).toBeUndefined();
    expect(req.guidance_program).toBeUndefined();
  });

  it("forwards an operator-confirmed 8 second duration unchanged", async () => {
    useGncLiveComparison().confirmSimSettings({
      integrator: "rk4",
      dtS: 0.005,
      durationS: 8,
      earthRotationMode: "full",
    });
    const build = await captureBuilder();

    expect(build().duration).toBe(8);
  });

  it("always copies all five loaded ParameterStore scheduler rates into the run wire", async () => {
    const build = await captureBuilder();
    expect(build().scheduler_rates).toEqual({
      nav_rate_hz: 100,
      control_rate_hz: 100,
      guidance_rate_hz: 100,
      telemetry_rate_hz: 50,
      health_rate_hz: 10,
    });
  });

  it("forwards the gate-selected Coriolis mode into the current RunRequest", async () => {
    useSimulationScenarioStore().update({
      integrationFrame: "flat_ned",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    useGncLiveComparison().confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "coriolis",
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.enable_coriolis_force).toBe(true);
    expect(req.enable_centrifugal_force).toBe(false);
  });

  it("derives full Earth rotation for an ECEF current run despite stale off storage", async () => {
    useSimulationScenarioStore().update({
      integrationFrame: "ecef",
      launchSite: {
        country: null,
        siteName: "range",
        lat_deg: 24.5,
        lon_deg: 45.0,
        alt_m: 0,
      } as never,
    });
    useGncLiveComparison().confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 60,
      earthRotationMode: "off",
      roundEarthGravityModel: "wgs84_j2",
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.integration_frame).toBe("ecef");
    expect(req.enable_coriolis_force).toBe(true);
    expect(req.enable_centrifugal_force).toBe(true);
    expect(req.round_earth_gravity_model).toBe("wgs84_j2");
  });

  it("forwards vehicle.draft.cloneSource as the preset", async () => {
    useVehicleStore().draft.cloneSource = "rocket_canard_warhead_ZO_n";
    useVehicleStore().draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "rocket_canard_warhead_ZO_n",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const build = await captureBuilder();
    const req = build();
    expect(req.preset).toBe("rocket_canard_warhead_ZO_n");
  });

  it("forwards every backend the operator has selected", async () => {
    const gnc = useGncStore();
    // `update` is the canonical setter — same path the wizard pages use.
    gnc.update({
      navigation: { backend: "ekf15" } as never,
      control: { backend: "lqr" } as never,
      allocation: { backend: "pseudo-inverse" } as never,
      guidance: { perPhase: { terminal: "proportional-navigation" } } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.navigation_backend).toBe("ekf15");
    expect(req.control_backend).toBe("lqr");
    expect(req.allocation_backend).toBe("pseudo-inverse");
    // J-GNC-FP — the single terminal bucket migrates to a one-segment
    // program (last segment forced to a terminal `manual` guard); the
    // legacy `guidance_per_phase` field is no longer emitted.
    expect(req.guidance_per_phase).toBeUndefined();
    expect(req.guidance_program).toEqual([
      { law_id: "proportional-navigation", guard: "manual", guard_value: null },
    ]);
  });

  it("fused reserve keeps navigation but removes and does not preflight the separated stack", async () => {
    const gnc = useGncStore();
    gnc.update({
      gncMode: "fused-reserve",
      navigation: { backend: "ekf15", q: [], r: [] },
      guidance: {
        program: [{ lawId: "pitch-program", guard: "manual" }],
        pitchProgramMode: "tabulated",
        // Deliberately incomplete: this would fail the separated preflight.
        pitchSchedule: [],
      },
      control: {
        backend: "pid-cascade",
        gainScheduleEnabled: true,
      },
      allocation: { backend: "fins" },
    } as never);

    const build = await captureBuilder();
    const req = build();

    expect(req.navigation_backend).toBe("ekf15");
    expect(req.guidance_backend).toBeNull();
    expect(req.guidance_program).toBeNull();
    expect(req.guidance_params).toBeNull();
    expect(req.control_backend).toBeNull();
    expect(req.control_params).toBeNull();
    expect(req.gain_schedule_enabled).toBeNull();
    expect(req.allocation_backend).toBeNull();
    expect(req.allocation_params).toBeNull();
  });
});

// ──────────────────────────────────────────────────────────────────────
// J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — seeker / target
// pairing wireup. The FOUNDING regression suite for the 422 trap: the
// pre-fix `buildCurrentRequest` forwarded `seeker_override` without
// ever building `target_pose`, so the server's
// `_seeker_requires_target` validator rejected every live re-run with
// HTTP 422 the moment the operator enabled the seeker on Page 3.3b.
// ──────────────────────────────────────────────────────────────────────
describe("GncFlowView — buildCurrentRequest: seeker + target_pose (J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE)", () => {
  // The outer beforeEach (top of the file) already clears
  // localStorage + recreates the pinia + stubs runSim.

  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  // Source-text contract — locks the IMPORT path so a future refactor
  // can't silently strip the helper out.
  it("Rule #23 source-text — imports buildTargetPoseForRun + useSimulationScenarioStore", () => {
    const src = readSrc("src/views/stage3/GncFlowView.vue");
    expect(src).toMatch(/from ["']@\/composers\/buildTargetPoseForRun["']/);
    expect(src).toMatch(/from ["']@\/stores\/useSimulationScenarioStore["']/);
    expect(src).not.toContain("legacyComponents");
    expect(src).not.toContain("ComponentsConfig");
  });

  it("Rule #36 — seeker enabled + no target anywhere ⇒ DROPS seeker_override (no 422)", async () => {
    // This is the EXACT pre-fix screenshot scenario reproduced as a
    // unit test. With the seeker enabled but no mission target and no
    // hidden historical target authored, the wire MUST omit
    // `seeker_override` so the server's `_seeker_requires_target`
    // validator stays happy. The seeker config persists on the GNC
    // draft — once the operator adds a Stage 2 target, the next live
    // re-run will re-engage the seeker automatically.
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "IR" } as never,
      } as never,
    });
    // useSimulationScenarioStore + useVehicleStore are at their default empty
    // state from the outer beforeEach — no target anywhere.
    const build = await captureBuilder();
    const req = build();
    expect(req.seeker_override).toBeUndefined();
    expect(req.target_pose).toBeUndefined();
  });

  it("J-LIVELAB-TARGET-POSE-DECOUPLE — seeker disabled + mission target ⇒ seeker_override OMITTED but target_pose STILL forwarded (PN/APN/optimal-PN home on it)", async () => {
    // Founding fault (2026-06-12): with the seeker master toggle off,
    // the entire (seeker, target_pose) pair was wrapped in a single
    // `if (draft.seeker?.enabled)` block, so target_pose was silently
    // skipped even when the operator had authored a Stage 2.5 target
    // and the GNC program ran `Ballistic→PN(N'=4)`. The server's PN saw
    // no target_pose ⇒ `λ̇ = 0` ⇒ Segment 2 collapsed to ballistic ⇒
    // Qabthah1 climbed to 2.56 km apogee instead of the catalog's
    // 0.28 km flat-fire ATGM trajectory.
    //
    // Post-fix: target_pose forwarding is decoupled from the seeker
    // master toggle (Rule #23 — mirrors `useSimStore.startMockRun()` +
    // `useGncLiveComparison.buildReferenceRequestImpl()`). Only the
    // seeker_override (and losNoise) stay gated on `draft.seeker.enabled`
    // because those ARE seeker-owned fields.
    useSimulationScenarioStore().update({
      target: {
        type: "stationary",
        lat_deg: 30.01,
        lon_deg: 45.01,
        alt_m: 0,
      } as never,
      launchSite: {
        country: null,
        siteName: "t",
        lat_deg: 30,
        lon_deg: 45,
        alt_m: 100,
      } as never,
    });
    useGncStore().update({
      seeker: { enabled: false, config: null } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // seeker_override: seeker-owned, master toggle off ⇒ omitted ✓
    expect(req.seeker_override).toBeUndefined();
    // Geographic target: NOT seeker-owned ⇒ forwarded in its authoritative
    // frame so the server's WGS84 resolver derives the NED pose for PN.
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeDefined();
  });

  it("J-LIVELAB-TARGET-POSE-DECOUPLE — seeker disabled + NO target anywhere ⇒ both omitted (no fabricated target)", async () => {
    // Companion to the above: when there's nothing to home onto, the
    // composer drops target_pose silently (`buildTargetPoseForRun`
    // returns null). Rule #36 — never fabricate a target.
    useGncStore().update({
      seeker: { enabled: false, config: null } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.seeker_override).toBeUndefined();
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeUndefined();
  });

  it("Rule #41 — seeker enabled + mission target ⇒ BOTH seeker_override + geographic target forwarded", async () => {
    // The happy path: the operator picks a stationary target on Stage
    // 2.5 + enables the seeker on Page 3.3b. The wire carries the
    // (seeker, target) pair so the server validator passes and the
    // homing run proceeds.
    useSimulationScenarioStore().update({
      target: {
        type: "stationary",
        lat_deg: 30.01,
        lon_deg: 45.01,
        alt_m: 0,
      } as never,
      launchSite: {
        country: null,
        siteName: "t",
        lat_deg: 30,
        lon_deg: 45,
        alt_m: 100,
      } as never,
    });
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "IR", fov_half_angle_rad: 0.035 } as never,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeDefined();
    expect(req.seeker_override).toBeDefined();
    expect(req.seeker_override!.kind).toBe("IR");
  });

  it("Rule #36 — seeker enabled + historical components target ⇒ hidden target is ignored", async () => {
    // Old signed drafts may still carry a direct-NED target under the opaque
    // vehicle.components blob. It has no visible authoring surface and must
    // not command either the target or the seeker pairing.
    useVehicleStore().draft.components = {
      ...useVehicleStore().draft.components,
      targetPositionNed: [1500, 0, -450],
    } as never;
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "IR" } as never,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeUndefined();
    expect(req.seeker_override).toBeUndefined();
  });

  it("Rule #36 — losNoise dropped when no target survives (would 422 the same way)", async () => {
    // `seeker_los_noise` is paired with `target_pose` on the server
    // (the validator extends to the LOS-rate model too). The composer
    // gates both fields on the same boolean.
    useGncStore().update({
      seeker: {
        enabled: true,
        config: { kind: "IR" } as never,
        losNoise: { sigma_rad_per_s: 0.001 } as never,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.seeker_los_noise).toBeUndefined();
    expect(req.target_pose).toBeUndefined();
  });
});

// ──────────────────────────────────────────────────────────────────────
// J-LIVELAB-SHARED-RUN-CONTEXT (2026-06-12) — buildCurrentRequest must
// forward every wizard-authored mission + vehicle field that the gray
// reference run forwards, so the cyan vs gray comparison is honest.
//
// Founding incident: the operator engaged Qabthah1 (locked catalog
// reference, catalog elevation 33° from horizontal, 1.6 m miss via the
// persisted-scenario compiler) but the Live Lab cyan run launched the
// rocket vertically because `buildCurrentRequest` forwarded GNC
// backend ids ONLY — every Stage 1 / Stage 2 wizard-authored field was
// silently lost, and the server's Pydantic defaults (e.g.
// `launch_pitch_deg = 90.0`) shadowed the operator's input. The shared
// composer (`buildSharedRunContext`) closed this divergence; this
// describe block locks the contract so a future refactor cannot
// regress to "GNC backend ids only".
// ──────────────────────────────────────────────────────────────────────
describe("GncFlowView — buildCurrentRequest: shared run context (J-LIVELAB-SHARED-RUN-CONTEXT)", () => {
  // J-R7.RULE70.RULE71.GNC — see slice 2.B.1's `captureBuilder` docblock.
  // onMounted is async (awaits gnc.ensureCreated() before wireWatchers),
  // so flush the microtask queue before checking the spy.
  async function captureBuilder(): Promise<
    () => import("@/api/sim").RunRequest
  > {
    const lab = useGncLiveComparison();
    let captured: (() => import("@/api/sim").RunRequest) | null = null;
    vi.spyOn(lab, "wireWatchers").mockImplementation((fn) => {
      captured = fn;
    });
    vi.spyOn(lab, "runReference").mockResolvedValue(undefined);
    mount(GncFlowView);
    await flushPromises();
    if (!captured) throw new Error("builder not captured");
    return captured;
  }

  it("Rule #41 — Stage 2.3 launch elevation flows through to launch_pitch_deg (NOT shadowed by server default 90°)", async () => {
    // Founding fault for Qabthah1: catalog elevation = 33° from
    // horizontal, but the cyan run launched at server default 90°
    // (vertical) because `launch_pitch_deg` was never forwarded.
    useSimulationScenarioStore().update({
      launchSetup: {
        elevation_deg: 33,
        azimuth_deg: 0,
        window_start: null,
        window_end: null,
      } as never,
      launchSite: {
        country: "YE",
        siteName: "Sanaa",
        lat_deg: 15.3694,
        lon_deg: 44.191,
        alt_m: 2250,
      } as never,
    });
    const build = await captureBuilder();
    const req = build();
    // J-LAUNCH-ELEVATION-UNIFY: elevation_deg flows through unchanged
    // (the wire field name is `launch_pitch_deg` — also ° from horizontal).
    expect(req.launch_pitch_deg).toBe(33);
    expect(req.launch_heading_deg).toBe(0);
    expect(req.launch_altitude_m).toBe(2250);
    expect(req.launch_latitude_deg).toBe(15.3694);
    // J-GNC-LIVELAB-WIRE-GUARD — longitude now forwarded (was a real drop
    // surfaced by registering buildCurrentRequest under the Rule #55 gate:
    // the cyan run drew the pad at a default meridian pre-fix).
    expect(req.launch_longitude_deg).toBe(44.191);
  });

  it("Rule #36 — Stage 2.3 untouched ⇒ launch_pitch_deg / launch_heading_deg stay omitted (server default applies)", async () => {
    // Bit-exact untouched-draft path: with no launchSetup authored,
    // the wire MUST omit the launch IC fields so the server's Pydantic
    // defaults apply (Rule #20).
    const build = await captureBuilder();
    const req = build();
    expect(req.launch_pitch_deg).toBeUndefined();
    expect(req.launch_heading_deg).toBeUndefined();
    expect(req.launch_latitude_deg).toBeUndefined();
    expect(req.launch_longitude_deg).toBeUndefined();
    // launch_altitude_m has a documented sea-level fallback (composer
    // returns 0 when no site is authored, matching the server's
    // pre-existing default).
    expect(req.launch_altitude_m).toBe(0);
  });

  it("Rule #41 — Stage 1 vehicle authoring flows through (mass + geometry + wing overrides)", async () => {
    // Stage 1.2 frame + 1.4 mass authoring must reach the wire so the
    // cyan curve reflects the operator's rocket, not catalog defaults.
    useVehicleStore().update({
      frame: {
        length_m: 2.5,
        diameter_m: 0.2,
        wallThicknessMm: 3.5,
      } as never,
      massProperties: {
        wet: { mass_kg: 18, cg_x_m: 1.2, inertia_kgm2: [0.5, 1.5, 1.5] },
        dry: { mass_kg: 12, cg_x_m: 1.0, inertia_kgm2: [0.4, 1.2, 1.2] },
      } as never,
      payloadMassKg: 2.5,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.geometry_override).toBeDefined();
    expect(req.geometry_override?.length_m).toBe(2.5);
    expect(req.geometry_override?.diameter_m).toBe(0.2);
    expect(req.mass_override).toBeDefined();
    expect(req.mass_override?.wet.mass_kg).toBe(18);
    expect(req.mass_override?.dry.mass_kg).toBe(12);
    expect("payload_mass_kg" in req).toBe(false);
  });

  it("signed Raj sends sealed identity without runtime vehicle deltas", async () => {
    const vehicle = useVehicleStore();
    const intact = makeFreshStage(1);
    intact.propulsion = {
      name: "intact",
      kind: "solid",
      dry_mass_kg: 234.64245,
      propellant_mass_kg: 416.748,
      solid: { nominal_thrust_N: 43_277, isp_s: 249.38, burn_time_s: 23.55 },
    };
    const warhead = makeFreshStage(2);
    warhead.propulsion = {
      name: "warhead",
      kind: "coast",
      dry_mass_kg: 137.745184,
      propellant_mass_kg: 0,
    };
    vehicle.update({
      family: "tactical_ballistic_missile",
      missionClass: "two-stage",
      stageMassSemantics: "configuration_snapshots",
      frame: {
        length_m: 5.8,
        diameter_m: 0.397,
        wallThicknessMm: 3,
      } as never,
      stages: [intact, warhead],
    });
    const build = await captureBuilder();
    // Mount-time authority reconciliation is intentionally allowed to refresh
    // the store. Install the signed tuple afterwards, immediately before the
    // captured production builder reads it.
    vehicle.serverId = "signed-raj-plus-30kg";
    vehicle.signedAt = "2026-08-04T03:00:00Z";
    vehicle.signedHash = "a".repeat(64);
    const req = build();

    expect(req.vehicle_id).toBe("signed-raj-plus-30kg");
    expect(req.geometry_override).toBeUndefined();
    expect(req.mass_override).toBeUndefined();
    expect(req.stages_override).toBeUndefined();
    expect(req.aero_override).toBeUndefined();
    expect(req.propulsion_override).toBeUndefined();
    expect(req.preset).toBeUndefined();
    expect(req.vehicle_family).toBeUndefined();
    expect(req.vehicle_mission_class).toBeUndefined();
    expect(req.stage_mass_semantics).toBe("component_stack");
  });

  it("Rule #20 — preset + cloneSource flow through ctx (legacy bit-exact)", async () => {
    useVehicleStore().draft.cloneSource = "Qabthah1";
    useVehicleStore().draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const build = await captureBuilder();
    const req = build();
    expect(req.preset).toBe("Qabthah1");
  });

  it("Rule #41 + Qabthah1 regression — locked catalog reference forwards launch_pitch=33° AND target_pose so the cyan run hits the catalog target (matches the API run)", async () => {
    // End-to-end shape of the fix: the Live Lab cyan run for Qabthah1
    // (locked catalog reference) must carry BOTH the catalog launch
    // elevation (33° from horizontal) AND the catalog engagement
    // target (3000 m down-range) to the server. Pre-fix the cyan run
    // got NEITHER — apogee climbed to 2.56 km vertically and the run
    // tripped Rule 13 Mach-envelope advisories. Post-fix the wire
    // matches the persisted-scenario path that achieved 1.6 m miss.
    useSimulationScenarioStore().update({
      launchSetup: {
        elevation_deg: 33,
        azimuth_deg: 0,
        window_start: null,
        window_end: null,
      } as never,
      launchSite: {
        country: "YE",
        siteName: "Sanaa",
        lat_deg: 15.3694,
        lon_deg: 44.191,
        alt_m: 2250,
      } as never,
      target: {
        type: "stationary",
        lat_deg: 15.3964,
        lon_deg: 44.191,
        alt_m: 2250,
      } as never,
    });
    useVehicleStore().draft.cloneSource = "Qabthah1";
    useVehicleStore().draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    // Seeker DISABLED — the catalog program is `Ballistic→PN(N'=4)`
    // which homes via the geographic target the server projects, NOT via
    // a hardware seeker.
    useGncStore().update({
      seeker: { enabled: false, config: null } as never,
    });
    const build = await captureBuilder();
    const req = build();
    expect(req.launch_pitch_deg).toBe(33);
    expect(req.preset).toBe("Qabthah1");
    expect(req.target_pose).toBeUndefined();
    expect(req.target_geodetic).toBeDefined();
    // seeker stays out (disabled) — but PN still homes on the resolved target.
    expect(req.seeker_override).toBeUndefined();
  });
});

// ── J-GNC.G3 (Rule #49) — "Load template" picker ───────────────────────
//
// Closes `ui-orphan-gnc-fetchGncTemplates`. The founding lesson of Rule
// #49 is that a passing api/__tests__ file is NOT proof the operator can
// reach the function — a Vue CALLER is. These tests pin both: the
// source-text contract (GncFlowView imports `fetchGncTemplates` + calls
// `gnc.applyTemplate` — the regression guard the gate's MOCK_DEBT
// suppression cannot provide once the entry is closed) AND the live
// behaviour (clicking the command-strip picker lazy-fetches, lists the
// templates, and applying one overwrites the GNC draft).

describe("GncFlowView — Load-template picker (Rule #49)", () => {
  const TEMPLATES: gncApi.TemplatesResponse = {
    templates: [
      {
        name: "single_stage_tactical",
        title: "Single-stage tactical",
        description: "Pitch → coast → APN. PID cascade on fins.",
        config: (() => {
          const c = freshGncDraft() as unknown as Record<string, unknown>;
          c.navigation = { backend: "ekf15" };
          c.control = { backend: "pid-cascade" };
          c.allocation = { backend: "fins" };
          return c as unknown as gncApi.TemplateInfo["config"];
        })(),
      },
      {
        name: "boost_glide",
        title: "Boost-glide",
        description: "Pitch → Waypoint-3D → APN. Blended fins + TVC.",
        config: freshGncDraft(),
      },
    ],
  };

  it("source-text — imports fetchGncTemplates + calls gnc.applyTemplate (caller-proof)", () => {
    const src = readSrc("src/views/stage3/GncFlowView.vue");
    // The Rule #49 caller: the token MUST appear in this view (the gate
    // scans api-function names in CONSUMER_DIRS — a view file qualifies).
    expect(src).toMatch(
      /import \{\s*fetchGncTemplates,\s*type GncValidationContext,\s*type TemplateInfo,\s*\} from ["']@\/api\/gnc["']/,
    );
    expect(src).toMatch(/await fetchGncTemplates\(\)/);
    // The apply path goes through the store method (overwrites the draft).
    expect(src).toMatch(/gnc\.applyTemplate\(tpl\.config\)/);
    // The picker is disabled on a locked catalog reference.
    expect(src).toMatch(/:disabled="isWizardLocked"/);
  });

  it("lazy-fetches + lists templates on first open, applies the chosen one", async () => {
    const spy = vi
      .spyOn(gncApi, "fetchGncTemplates")
      .mockResolvedValue(TEMPLATES);
    const rehydrate =
      deferred<Awaited<ReturnType<typeof gncApi.getGncDraft>>>();
    const stalePreTemplateRecord = gncServerHarness.fakeRecord();
    vi.mocked(gncApi.getGncDraft).mockReturnValueOnce(rehydrate.promise);
    const getCallsBeforeMount = vi.mocked(gncApi.getGncDraft).mock.calls.length;
    // Parameters are a singleton and can already be warm from another stage.
    // That makes the command strip visible while GNC rehydrate is pending,
    // which is the production timing window this regression exercises.
    await useParametersStore().refresh();
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await vi.waitFor(() => {
      expect(gncApi.getGncDraft).toHaveBeenCalledTimes(getCallsBeforeMount + 1);
    });
    await wrapper.vm.$nextTick();

    // No fetch until the operator opens the menu (lazy).
    expect(spy).not.toHaveBeenCalled();
    expect(wrapper.find('[data-testid="gnc-template-menu"]').exists()).toBe(
      false,
    );

    await wrapper
      .find('[data-testid="gnc-template-picker-button"]')
      .trigger("click");
    await flushPromises();

    expect(spy).toHaveBeenCalledTimes(1);
    const items = wrapper.findAll('[data-testid="gnc-template-item"]');
    expect(items).toHaveLength(2);
    expect(items[0].attributes("data-template")).toBe("single_stage_tactical");

    // Apply the first template → store draft is overwritten + menu closes.
    await items[0].trigger("click");
    // The click joins the still-pending initial rehydrate. The template must
    // not be committed first and then be overwritten by this stale response.
    expect(useGncStore().draft.navigation).toBeNull();
    rehydrate.resolve(stalePreTemplateRecord);
    await flushPromises();

    const gnc = useGncStore();
    expect((gnc.draft.navigation as Record<string, unknown>).backend).toBe(
      "ekf15",
    );
    expect((gnc.draft.control as Record<string, unknown>).backend).toBe(
      "pid-cascade",
    );
    expect(wrapper.find('[data-testid="gnc-template-menu"]').exists()).toBe(
      false,
    );
  });

  it("disables the picker on a locked catalog reference", async () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "scn-gnc",
      name: "GNC reference",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "aim120_amraam_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };
    const spy = vi
      .spyOn(gncApi, "fetchGncTemplates")
      .mockResolvedValue(TEMPLATES);
    // `spyOn` returns the existing module spy when the preceding picker test
    // already installed it. Clear that sibling's one legitimate fetch so this
    // test measures only activity from the locked mount/click below.
    spy.mockClear();
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    const wrapper = mount(GncFlowView);
    await flushPromises();

    const button = wrapper.find('[data-testid="gnc-template-picker-button"]');
    expect((button.element as HTMLButtonElement).disabled).toBe(true);
    // A click on a disabled control must not open the menu nor fetch.
    await button.trigger("click");
    await flushPromises();
    expect(spy).not.toHaveBeenCalled();
    expect(wrapper.find('[data-testid="gnc-template-menu"]').exists()).toBe(
      false,
    );
  });
});

describe("GncFlowView — signed GNC fork-to-edit", () => {
  it("shows an honest lock, then switches to an unsigned editable child", async () => {
    const signedDraft = freshGncDraft();
    signedDraft.gncMode = "fused-reserve";
    const signedRecord = {
      ...gncServerHarness.fakeRecord(),
      id: "signed-gnc-parent",
      draft: signedDraft,
      version: 9,
      signedAt: "2026-07-28T21:00:00Z",
      signedBy: "operator",
      signedHash: "signed-gnc-hash",
    };
    vi.mocked(gncApi.getGncDraft).mockResolvedValue(signedRecord as never);
    const gnc = useGncStore();
    gnc.serverId = signedRecord.id;
    gnc.signedAt = signedRecord.signedAt;
    gnc.signedHash = signedRecord.signedHash;
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });

    const wrapper = mount(GncFlowView);
    await flushPromises();

    expect(
      wrapper.get('[data-testid="gnc-signed-edit-lock"]').text(),
    ).toContain("immutable");
    const fork = wrapper.get('[data-testid="gnc-fork-signed-to-edit"]');
    await fork.trigger("click");
    await flushPromises();

    expect(gncApi.createGncDraft).toHaveBeenCalledWith(
      expect.objectContaining({ gncMode: "fused-reserve" }),
    );
    expect(gnc.serverId).toBe("test-gnc-draft-id");
    expect(gnc.signedAt).toBeNull();
    expect(gnc.signedHash).toBeNull();
    expect(gnc.isAuthoringLocked).toBe(false);
    expect(wrapper.find('[data-testid="gnc-signed-edit-lock"]').exists()).toBe(
      false,
    );
  });
});

// ── F-FE-1/2 (J-GNC-STRUCT.1, Rule #94 #1) — recommended combo as the ────
//    STARTING POINT.
//
// The Rule #94 founding failure: a from-scratch operator opened Stage 3 with
// every backend null — no sensible default (Rule #94 #1). The verified combo
// + applyRecommended existed but were buried behind a button in the last
// Review section. GncFlowView now auto-seeds the verified combo on a fresh,
// unsigned stack BEFORE the first reference run (sandbox-safe: only when there
// is nothing to overwrite). These tests pin BOTH the source-text wiring
// (caller-proof, Rule #49 idiom) AND the live mount behaviour (Rule #31 —
// the handler must actually execute, not just exist).

describe("GncFlowView — recommended-combo auto-seed (F-FE-1/2, Rule #94)", () => {
  it("source-text — awaits maybeSeedRecommended in onMounted + seeds via the store guard", () => {
    const src = readSrc("src/views/stage3/GncFlowView.vue");
    // The Rule #94 #1 caller chain: fetch the per-rocket combo + seed it.
    expect(src).toMatch(
      /import \{ fetchRecommendedGnc \} from ["']@\/api\/rockets["']/,
    );
    expect(src).toMatch(
      /import \{ resolveLineagePresetId \} from ["']@\/composers\/lineage["']/,
    );
    expect(src).toMatch(/async function maybeSeedRecommended\(\)/);
    // Fresh-guard short-circuits BEFORE the fetch for the EDITABLE path only
    // (returning operators pay no network cost; an edited stack is never
    // clobbered — Rule #34). A LOCKED catalog reference is exempt: it force-
    // hydrates the read-only run source so buildCurrentRequest carries the
    // catalog's verified guidance params (J-QABTHAH1-LOCKED-SEED).
    expect(src).toMatch(
      /if \(!isCatalogWorkspaceLocked\.value && !gnc\.isStackFresh\) return/,
    );
    // The editable seed lands via the store guard (re-checks freshness
    // defensively).
    expect(src).toMatch(/gnc\.seedFromRecommendedIfFresh\(rec\)/);
    // The locked catalog reference hydrates the read-only run source from
    // recommended_gnc (Rule #99/#101 convergence with hydrate_catalog_reference).
    expect(src).toMatch(/gnc\.hydrateLockedRunSource\(rec\)/);
    // It is awaited in onMounted before the reference run fires.
    expect(src).toMatch(/await maybeSeedRecommended\(\)/);
  });

  it("seeds the verified combo onto a fresh stack from a library-clone vehicle", async () => {
    vi.mocked(rocketsApi.fetchRecommendedGnc).mockResolvedValueOnce({
      derived: true,
      derived_at: "2026-06-01T00:00:00Z",
      derived_by: "gnc_design_campaign",
      status: "pass",
      navigation: "ekf15",
      control: "three-loop",
      allocation: "fins",
      guidance: { boost: "pitch-program", coast: "lambert", terminal: "apn" },
      engagement: {
        launch_pitch_deg: 80,
        target_ned: [12000, 3000, 0],
        success_radius_m: 5,
      },
      acceptance: null,
    });
    const vehicle = useVehicleStore();
    // Library-clone lineage so resolveLineagePresetId returns the rep id.
    vehicle.draft.cloneSource = "Qabthah1";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-10T00:00:00Z",
    };

    const gnc = useGncStore();
    expect(gnc.draft.navigation).toBeNull(); // fresh stack pre-mount

    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    mount(GncFlowView);
    await flushPromises();

    // The auto-seed fired: the verified combo is now the starting point.
    expect(rocketsApi.fetchRecommendedGnc).toHaveBeenCalledWith("Qabthah1");
    expect(gnc.draft.navigation?.backend).toBe("ekf15");
    expect(gnc.draft.control?.backend).toBe("three-loop");
    expect(gnc.draft.allocation?.backend).toBe("fins");
    expect((gnc.draft.guidance?.program ?? []).length).toBeGreaterThan(0);
  });

  it("does NOT fetch when the vehicle is authored-from-scratch (no preset id)", async () => {
    // Default empty vehicle → scratch lineage → resolveLineagePresetId null →
    // maybeSeedRecommended early-returns BEFORE the fetch.
    const gnc = useGncStore();
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    mount(GncFlowView);
    await flushPromises();

    expect(rocketsApi.fetchRecommendedGnc).not.toHaveBeenCalled();
    expect(gnc.draft.navigation).toBeNull(); // stays fresh — operator authors
  });

  it("does NOT clobber an operator-edited stack (skips fetch on non-fresh)", async () => {
    const gnc = useGncStore();
    // Operator already picked a control backend before entering the Lab.
    gnc.update({ control: { backend: "pid-cascade" } });
    const vehicle = useVehicleStore();
    vehicle.draft.cloneSource = "Qabthah1";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-10T00:00:00Z",
    };
    const lab = useGncLiveComparison();
    lab.confirmSimSettings({
      integrator: "rk4",
      dtS: 0.01,
      durationS: 30,
      earthRotationMode: "off",
    });
    mount(GncFlowView);
    await flushPromises();

    // Non-fresh stack → no fetch, no seed; the operator's pick survives.
    expect(rocketsApi.fetchRecommendedGnc).not.toHaveBeenCalled();
    expect(gnc.draft.control?.backend).toBe("pid-cascade");
    expect(gnc.draft.navigation).toBeNull();
  });
});
