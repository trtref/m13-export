// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncLiveComparisonPanel.spec.ts
//
// J-GNC-LIVE-LAB.1.B mount + contract test suite for the MVP panel.
//
// Combines two flavours:
//
//   1. Source-text contract checks (Page42Charts pattern) — locks the
//      invariants that DON'T render in jsdom (Plotly is dynamic-imported
//      + the 3D path needs WebGL): lazy load, palette parity, fail-loud
//      branch, Rule #36 data flow.
//
//   2. Mount tests (Vue Test Utils + Pinia) — drives the panel through
//      the store's documented states and asserts the DOM reflects each:
//      idle empty, reference loaded, current loaded, error, telemetry
//      label.
//
// jsdom note: Plotly's real bundle touches canvas / Blob / WebWorker APIs
// that jsdom does not implement. The component reaches it through
// `@/lib/plotly-loader`, so this suite mocks the loader and records
// `react` / `purge` calls without exercising WebGL. The invariants we
// care about are "the panel CALLS react with the right data" and "the
// panel calls purge on unmount", not pixel output.

import { mount, flushPromises, VueWrapper } from "@vue/test-utils";
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Component } from "vue";

import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import {
  emptyGncGuidanceTrace,
  type GncGuidanceTrace,
  type GncNavTrace,
  type GncTraceSample,
  type GuidanceProgramEffective,
  type SubsystemHealthReportLite,
  type TelemetryDataset,
} from "@/lib/mock-telemetry";
import type { RunWarning } from "@/api/sim";
import type { MissionReferenceSeries } from "@/composers/missionReferenceSeries";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const WEB_ROOT = resolve(__dirname, "..", "..", "..", "..");

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), "utf-8");
}

// Plotly stub registered through the local loader before the component
// module is imported. The panel's `await loadPlotly()` then receives
// this stub instead of the real browser-heavy bundle (canvas/WebWorker/
// Blob APIs are not part of jsdom's contract).
type PlotlyListener = (event?: unknown) => void;
const plotlyListeners = new WeakMap<object, Map<string, Set<PlotlyListener>>>();

function installPlotlyEmitter(element: object): void {
  let listeners = plotlyListeners.get(element);
  if (!listeners) {
    listeners = new Map();
    plotlyListeners.set(element, listeners);
  }
  Object.assign(element, {
    on(eventName: string, listener: PlotlyListener) {
      let eventListeners = listeners!.get(eventName);
      if (!eventListeners) {
        eventListeners = new Set();
        listeners!.set(eventName, eventListeners);
      }
      eventListeners.add(listener);
      return element;
    },
    removeAllListeners(eventName: string) {
      listeners!.delete(eventName);
      return element;
    },
  });
}

function emitPlotly(element: object, eventName: string, event?: unknown): void {
  for (const listener of plotlyListeners.get(element)?.get(eventName) ?? []) {
    listener(event);
  }
}

function plotlyListenerCount(element: object, eventName: string): number {
  return plotlyListeners.get(element)?.get(eventName)?.size ?? 0;
}

const plotlyMocks = {
  react: vi.fn<(...args: unknown[]) => Promise<void>>(
    async (element, data, layout) => {
      const host = element as object;
      installPlotlyEmitter(host);
      Object.assign(host, { data, layout });
    },
  ),
  addTraces: vi.fn<(...args: unknown[]) => Promise<void>>(
    async (element, traces) => {
      const host = element as { data?: unknown[] };
      host.data = [...(host.data ?? []), ...(traces as unknown[])];
    },
  ),
  deleteTraces: vi.fn<(...args: unknown[]) => Promise<void>>(
    async (element, indices) => {
      const host = element as { data?: unknown[] };
      const remove = new Set(indices as number[]);
      host.data = (host.data ?? []).filter((_, index) => !remove.has(index));
    },
  ),
  purge: vi.fn<(...args: unknown[]) => void>((element) => {
    const host = element as { data?: unknown[]; layout?: unknown };
    plotlyListeners.delete(host);
    delete host.data;
    delete host.layout;
  }),
  relayout: vi.fn<(...args: unknown[]) => Promise<void>>(
    async (element, update) => {
      const host = element as { layout?: Record<string, unknown> };
      host.layout = { ...(host.layout ?? {}), ...(update as object) };
    },
  ),
  Plots: {
    resize: vi.fn<(...args: unknown[]) => Promise<void>>(async () => undefined),
  },
};
const plotlyReact = plotlyMocks.react;
const plotlyAddTraces = plotlyMocks.addTraces;
const plotlyDeleteTraces = plotlyMocks.deleteTraces;
const plotlyPurge = plotlyMocks.purge;
const plotlyRelayout = plotlyMocks.relayout;
const plotlyResize = plotlyMocks.Plots.resize;
let GncLiveComparisonPanel: Component;

// TelemetryDataset stub builder. The samples carry the `north_m` /
// `east_m` / `alt` fields the panel reads from
// `mapRunResponse` output.
function makeDataset(
  opts: {
    apogeeM?: number;
    missM?: number | null;
    nPoints?: number;
    impactEvent?: TelemetryDataset["meta"]["impactEvent"];
    missHit?: boolean | null;
    successRadiusM?: number | null;
    physicalHit?: boolean | null;
    targetRadiusM?: number | null;
    // J-ENV-MSIS Phase 5E — sealed per-run atmosphere provenance
    // (undefined = legacy fixture, null = explicit ISA run).
    atmosphereProvenance?: TelemetryDataset["meta"]["atmosphereProvenance"];
    gncTrace?: GncTraceSample[] | null;
    guidanceReferencePackage?: TelemetryDataset["meta"]["guidanceReferencePackage"];
  } = {},
): TelemetryDataset {
  const {
    apogeeM = 5000,
    missM = null,
    nPoints = 3,
    impactEvent = null,
    missHit = null,
    successRadiusM = null,
    physicalHit = null,
    targetRadiusM = null,
    atmosphereProvenance = null,
    gncTrace = null,
    guidanceReferencePackage = null,
  } = opts;
  const samples = Array.from({ length: nPoints }, (_, i) => ({
    t: i * 1.0,
    alt: i === 1 ? apogeeM : i * 100,
    speed: 100,
    vz: 0,
    g: 1,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    north_m: i * 1000,
    east_m: 0,
    phase: "boost" as const,
  }));
  return {
    samples,
    gncTrace,
    meta: {
      apogee_m: apogeeM,
      max_q_pa: 0,
      maxG: 1.0,
      flight_time_s: 60,
      impact_alt_m: 0,
      history_min_dt: 0.05,
      missDistanceM: missM,
      missHit,
      missSuccessRadiusM: successRadiusM,
      missPhysicalHit: physicalHit,
      missTargetRadiusM: targetRadiusM,
      impactEvent,
      final_speed_m_s: null,
      success_terminal_speed: null,
      final_target_pose: null,
      atmosphereProvenance,
      guidanceReferencePackage,
    } as unknown as TelemetryDataset["meta"],
  };
}

const warnAdvisory: RunWarning = {
  rule: "rule-98-recommended-gnc-divergence",
  severity: "warn",
  message: "GNC control diverges from catalog recommendation",
  details: { chosen: "passthrough", recommended: "three-loop" },
};

const errorAdvisory: RunWarning = {
  rule: "rule-32",
  severity: "error",
  message: "Flight envelope violation",
  details: { mach: 12.0 },
};

function missionReferenceSeries(): MissionReferenceSeries {
  const pathBase = {
    eastM: 0,
    crossrangeM: 0,
    velocityEastMps: 0,
    velocityDownMps: 0,
    crossrangeSpeedMps: 0,
    verticalUpSpeedMps: 0,
    flightPathAngleDeg: 0,
  };
  return {
    identity: {
      generationSha256: "a".repeat(64),
      sourceArtifactSha256: "c".repeat(64),
      missionSolveRequestSha256: "b".repeat(64),
      rocketId: "rocket_canard_warhead_raj",
      caseId: "raj_v4_bl5t1",
    },
    label: "Mission reference · aaaaaaaa",
    shortHash: "aaaaaaaa",
    path: [
      {
        ...pathBase,
        timeS: 0,
        horizontalRangeM: 0,
        altitudeM: 2255,
        speedMps: 0,
        northM: 0,
        downM: -2255,
        downrangeM: 0,
        velocityNorthMps: 0,
        downrangeSpeedMps: 0,
        totalSpeedMps: 0,
        bodyPitchDeg: 65,
        bodyHeadingDeg: 12,
      },
      {
        ...pathBase,
        timeS: 1,
        horizontalRangeM: 100,
        altitudeM: 2300,
        speedMps: 90,
        northM: 100,
        downM: -2300,
        downrangeM: 100,
        velocityNorthMps: 90,
        downrangeSpeedMps: 90,
        totalSpeedMps: 90,
        bodyPitchDeg: 64,
        bodyHeadingDeg: 12.5,
      },
    ],
    attitude: [
      { timeS: 0, pitchDeg: 65, bearingDeg: 12 },
      { timeS: 1, pitchDeg: 62, bearingDeg: 13 },
    ],
  };
}

beforeEach(async () => {
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: 1024,
  });
  document.documentElement.dir = "ltr";
  vi.resetModules();
  vi.doMock("@/lib/plotly-loader", () => ({
    loadPlotly: vi.fn(async () => plotlyMocks),
  }));
  vi.doMock("@/api/mcap", () => ({
    listArchives: vi.fn(async () => ({ archives: [] })),
    getArchive: vi.fn(async () => ({
      archive_id: "test-archive",
      label: "Test archive",
      profile: "sim",
      library: "jsonl",
      created_at: "2026-06-09T00:00:00Z",
      finalized_at: null,
      is_open: false,
      message_count: 0,
      schema_count: 0,
      channel_count: 0,
      duration_ns: 0,
      bytes_on_disk: 0,
    })),
    fetchAllRecords: vi.fn(async () => []),
  }));
  GncLiveComparisonPanel = (await import("../GncLiveComparisonPanel.vue"))
    .default;
  setActivePinia(createPinia());
  plotlyReact.mockClear();
  plotlyAddTraces.mockClear();
  plotlyDeleteTraces.mockClear();
  plotlyPurge.mockClear();
  plotlyRelayout.mockClear();
  plotlyResize.mockClear();
});

async function enterCharts(wrapper: VueWrapper): Promise<void> {
  const button = wrapper.find('[data-testid="gnc-display-charts"]');
  if (button.exists() && button.attributes("aria-pressed") !== "true") {
    await button.trigger("click");
  }
  await flushPromises();
  await wrapper.vm.$nextTick();
  await flushPromises();
}

// ── Source-text contract ────────────────────────────────────────────

describe("GncLiveComparisonPanel — source-text contract", () => {
  const src = readSrc("src/components/gnc/GncLiveComparisonPanel.vue");
  const summarySrc = readSrc("src/composables/useGncLiveLabSummary.ts");

  it("Rule #36 — shared summary reads lab.currentTrajectory.meta verbatim (no fabricated KPI)", () => {
    // Miss + Apogee MUST hit `lab.currentTrajectory.meta.{missDistanceM,
    // apogee_m}` directly. A regression that fabricated a constant
    // would silently sign on an arbitrary number.
    expect(src).toMatch(/useGncLiveLabSummary\(\)/);
    expect(summarySrc).toMatch(/lab\.currentTrajectory\?\.meta/);
    expect(summarySrc).toMatch(/meta\?\.missDistanceM/);
    expect(summarySrc).toMatch(/meta\?\.apogee_m/);
  });

  it('Rule #36 — null/non-finite KPIs render the explicit "—" sentinel (not "0")', () => {
    // Pre-fix `miss = 6.2` hardcoded constant was the F30 founding
    // case. The MVP panel MUST use the dash sentinel when no miss is
    // resolved.
    expect(summarySrc).toMatch(
      /if \(miss === null \|\| !Number\.isFinite\(miss\)\) return ["']—["']/,
    );
    expect(summarySrc).toMatch(
      /if \(apogee === null \|\| !Number\.isFinite\(apogee\)\) return ["']—["']/,
    );
  });

  it("Bundle-size discipline — Plotly is dynamic-imported behind a local loader", () => {
    const loaderSrc = readSrc("src/lib/plotly-loader.ts");
    expect(src).toMatch(/await loadPlotly\(\)/);
    expect(loaderSrc).toMatch(/await import\('plotly\.js-dist-min'\)/);
  });

  it("Rule #20 — unmount purges the plot host (no leak across navigations)", () => {
    expect(src).toMatch(/onBeforeUnmount\(\(\) => \{/);
    expect(src).toMatch(/for \(const host of hosts\) purgePlotHost\(host\)/);
    expect(src).toMatch(/cancelAnimationFrame\(plotLifecycleAnimationFrame\)/);
  });

  it("Rule #13 — fail-loud branch surfaces a labelled error banner", () => {
    expect(src).toMatch(/v-if="errorMessage"/);
    expect(src).toMatch(/role="alert"/);
  });

  it("Rule #36 + J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE — draw* purges ONLY when both trajectories are gone (keeps reference visible on current-only failure)", () => {
    // Pre-fix, every draw* function purged the chart whenever
    // `errorMessage !== null`. That clobbered a still-valid reference
    // the moment the CURRENT run errored (a 422 on the operator's
    // draft hid the naked-flight baseline they were comparing
    // against). Post-fix, each draw* purges only on `bothEmpty` —
    // the error banner discloses the failure separately (Rule #13).
    //
    // Lock the new contract on the 7 draw paths (Main + Omega + Fins
    // + 3dTrajectory + Accel + Attitude + Env) by counting purge
    // guards that DO NOT include `errorMessage.value !== null`.
    expect(src).not.toMatch(
      /bothEmpty\.value \|\| errorMessage\.value !== null/,
    );
    // Each draw* function must reference bothEmpty.value as its purge
    // condition — confirm at least 6 such guards survive the fix.
    const bothEmptyGuards = (src.match(/if \(bothEmpty\.value\)/g) ?? [])
      .length;
    expect(bothEmptyGuards).toBeGreaterThanOrEqual(6);
  });

  it("Rule #23 — palette + axis defaults match Page42Charts (single design source)", () => {
    expect(src).toMatch(/accent: ["']#4FB8D6["']/);
    expect(src).toMatch(/family: ["']JetBrains Mono, ui-monospace["']/);
  });

  it("keeps canvas Plotly surfaces and secondary-card chrome centralized", () => {
    expect(src).toMatch(/function plotSurfaceLayout\(\)/);
    expect(src).toMatch(
      /isCanvasChrome\.value \? TRANSPARENT_PLOT_SURFACE : PALETTE\.bg/,
    );
    expect(src).toMatch(/const CANVAS_EVIDENCE_CARD_CLASS/);
    expect(src).toMatch(
      /canvas-evidence-card\[data-selected-evidence="true"\]/,
    );
  });

  it("Rule #36 — reference uses a compact dash cadence, current uses solid accent", () => {
    expect(src).toMatch(/const REFERENCE_LINE_DASH = ["']4px,3px["']/);
    expect(src).toMatch(/const REFERENCE_DOT_DASH = ["']1px,3px["']/);
    expect(src).toMatch(/line: referenceLine\(2\)/);
    expect(src).toMatch(/line: referenceLine\(1\.5\)/);
    expect(src).not.toMatch(
      /PALETTE\.reference[\s\S]{0,120}dash:\s*["']dash["']/,
    );
    expect(src).toMatch(/color: PALETTE\.accent/);
  });

  it("does not restore the removed reference-contract workspace", () => {
    expect(src).not.toMatch(/GncReferenceContractManifest/);
    expect(src).not.toMatch(/nominalReference/);
  });

  it("Rule #94 — surface tagged for the Operator Decision-Support registry", () => {
    expect(src).toMatch(/data-rule94-surface="gnc-live-comparison"/);
  });

  it("Rule #94 + Rule #114 — Charts is the default shape-adequate decision-support surface", () => {
    expect(src).toMatch(/type DisplayMode = "charts" \| "data"/);
    expect(src).toMatch(/const displayMode = ref<DisplayMode>\("charts"\)/);
    expect(src).not.toContain("GncTrajectoryScene");
    expect(src).toMatch(/type:\s*["']scatter3d["']/);
  });

  it("keeps the narrow focus toolbar wrappable so Reset and Close stay reachable", () => {
    expect(src).toMatch(
      /class="flex w-full flex-wrap items-center justify-end gap-1 sm:w-auto"/,
    );
  });

  it("Rule #94 — 2D charts use SVG scatter so navigation does not exhaust WebGL contexts", () => {
    expect(src).not.toMatch(/type:\s*["']scattergl["']/);
    expect(src).toMatch(/type:\s*["']scatter3d["']/);
    expect(src).toMatch(/type:\s*["']scatter["']/);
  });

  it("i18n — every string flows through t(); EN + AR catalogues are populated", () => {
    const activeSrc = `${src}\n${summarySrc}`;
    expect(src).toMatch(/t\(["']gncLiveLab\.header["']\)/);
    // J-GNC-LIVE-LAB.TELEM-REF — the old refFromSim / refFromTelemetry
    // spans were replaced by the source picker badges + dialog. The
    // legacy strings stay in the catalogue (defensive — older snapshots
    // may still grep them), but the active contract now lives on the
    // picker keys: sourcePickerLabel + sourceSimNaked + sourceTelemetry.
    expect(src).toMatch(/t\(["']gncLiveLab\.sourcePickerLabel["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.sourceSimNaked["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.sourceTelemetry["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.sourceTelemetryShort["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.sourceReset["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.runModeLabel["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.runModeAuto["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.runModeManual["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.runCurrent["']\)/);
    expect(activeSrc).toMatch(/t\(["']gncLiveLab\.verdictReady["']\)/);
    expect(activeSrc).toMatch(/t\(["']gncLiveLab\.verdictInvalid["']\)/);
    expect(activeSrc).toMatch(/t\(["']gncLiveLab\.verdictWarnings["']\)/);
    // The label is dynamic: physical target entry has its own metric name,
    // while CPA keeps the legacy "miss" label. The summary composable owns
    // that provenance switch, so inspect the combined active source.
    expect(activeSrc).toMatch(/t\(["']gncLiveLab\.miss["']\)/);
    expect(activeSrc).toMatch(/t\(["']gncLiveLab\.targetEntryRange["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.apogee["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.empty["']\)/);
    expect(src).toMatch(/t\(["']gncLiveLab\.legendCurrent["']\)/);

    const msgs = readSrc("src/i18n/messages.ts");
    // EN
    expect(msgs).toMatch(/header: ["']Live comparison["']/);
    expect(msgs).toMatch(/sourcePickerLabel: ["']Baseline source["']/);
    expect(msgs).toMatch(/sourceSimNaked: ["']No-control simulation["']/);
    expect(msgs).toMatch(/sourceTelemetry: ["']From MCAP recording["']/);
    expect(msgs).toMatch(/runModeLabel: ["']Run mode["']/);
    expect(msgs).toMatch(/runModeManual: ["']Manual["']/);
    expect(msgs).toMatch(/verdictReady: ["']Ready["']/);
    expect(msgs).toMatch(/verdictInvalid: ["']Invalid["']/);
    expect(msgs).toMatch(/verdictWarnings: ["']Warnings only["']/);
    expect(msgs).toMatch(/chartFocusTitle: ["']Focused inspection["']/);
    expect(msgs).toMatch(/chartToolReset: ["']Reset \/ Fit["']/);
    // AR
    expect(msgs).toMatch(/header: ["']المُقارَنَة الحيَّة["']/);
    expect(msgs).toMatch(/sourcePickerLabel: ["']مَصدَر خَطّ الأَساس["']/);
    expect(msgs).toMatch(/sourceSimNaked: ["']مُحاكاة بِلا تَحكُّم["']/);
    expect(msgs).toMatch(/sourceTelemetry: ["']مِن تَسجيل MCAP["']/);
    expect(msgs).toMatch(/runModeLabel: ["']نَمط التَشغيل["']/);
    expect(msgs).toMatch(/runModeManual: ["']يَدوي["']/);
    expect(msgs).toMatch(/verdictReady: ["']جاهِز["']/);
    expect(msgs).toMatch(/verdictInvalid: ["']غير صالح["']/);
    expect(msgs).toMatch(/verdictWarnings: ["']تَنبيهات فقط["']/);
    expect(msgs).toMatch(/chartFocusTitle: ["']فحص مركّز["']/);
    expect(msgs).toMatch(/chartToolReset: ["']إعادة الضبط \/ ملاءمة["']/);
  });
});

// ── Mount tests — DOM reflects the documented store states ──────────

describe("GncLiveComparisonPanel — mount: idle empty state", () => {
  it('renders the empty banner + "—" KPIs when no run has happened yet', async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();
    await enterCharts(wrapper);

    expect(wrapper.find('[data-state="empty"]').exists()).toBe(true);
    expect(wrapper.find('[data-kpi="miss"]').text()).toBe("—");
    expect(wrapper.find('[data-kpi="apogee"]').text()).toBe("—");
    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("ready");
    expect(verdict.text()).toContain("Ready");
    // One active formal Mission-reference host plus the two runtime
    // diagnostic hosts draw axes/grid even without data. Hidden reference
    // tabs do not create zero-width Plotly instances.
    const idleCalls = plotlyReact.mock.calls.map((call) => ({
      host: (call[0] as HTMLElement).dataset.plotlyHost,
      traces: call[1] as unknown[],
    }));
    expect([...new Set(idleCalls.map((call) => call.host))].sort()).toEqual([
      "gnc-mission-reference-channel",
      "gnc-mission-runtime-control",
      "gnc-mission-runtime-lateral",
    ]);
    expect(idleCalls.every((call) => call.traces.length === 0)).toBe(true);
  });

  it("renders the sim-naked reference source badge by default", () => {
    const wrapper = mount(GncLiveComparisonPanel);
    // J-GNC-LIVE-LAB.TELEM-REF — the old "Reference · naked flight"
    // span was replaced by the source-picker badge. The badge carries
    // the same provenance signal in two complementary forms: text
    // ("No-control simulation") + a data-source attribute the registry +
    // tests can grep on.
    const badge = wrapper.find('[data-testid="gnc-live-source-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.attributes("data-source")).toBe("sim_naked");
    expect(badge.text()).toContain("No-control simulation");
  });

  it("defaults to auto-run mode and disables Run current until an edit is queued", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();

    expect(lab.autoRunCurrent).toBe(true);
    expect(
      wrapper
        .find('[data-testid="gnc-run-mode-auto"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(
      wrapper
        .find('[data-testid="gnc-run-mode-manual"]')
        .attributes("aria-pressed"),
    ).toBe("false");
    expect(
      wrapper.find('[data-testid="gnc-run-current-now"]').attributes(),
    ).toHaveProperty("disabled");
  });

  it("lets the operator switch to manual mode and run the queued current request", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    const runPending = vi
      .spyOn(lab, "runPendingCurrent")
      .mockResolvedValue(undefined);

    await wrapper.find('[data-testid="gnc-run-mode-manual"]').trigger("click");
    expect(lab.autoRunCurrent).toBe(false);
    expect(
      wrapper
        .find('[data-testid="gnc-run-mode-manual"]')
        .attributes("aria-pressed"),
    ).toBe("true");

    lab.pendingCurrentRun = true;
    await flushPromises();
    await wrapper.find('[data-testid="gnc-run-current-now"]').trigger("click");

    expect(runPending).toHaveBeenCalledTimes(1);
  });
});

describe("GncLiveComparisonPanel — adopted Mission reference tracking", () => {
  it("gives the canvas chart stack one vertical scroll owner and preserves usable plot heights", async () => {
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset();
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();

    const panel = wrapper.find('[data-rule94-surface="gnc-live-comparison"]');
    expect(panel.classes()).toContain("overflow-hidden");
    expect(panel.classes()).not.toContain("overflow-y-auto");

    const workspace = wrapper.find(
      '[data-testid="gnc-chart-primary-workspace"]',
    );
    expect(workspace.attributes("data-scroll-owner")).toBe("canvas-charts");
    expect(workspace.classes()).toContain("overflow-y-auto");
    expect(workspace.classes()).toContain("overscroll-contain");

    const rangeCard = wrapper.find('[data-chart-card="range-altitude"]');
    expect(rangeCard.attributes("data-canvas-min-height")).toBe(
      "range-altitude",
    );
    expect(rangeCard.classes()).toContain("min-h-[14rem]");
    expect(rangeCard.classes()).toContain("shrink-0");

    const referenceGroup = wrapper.find(
      '[data-testid="gnc-mission-reference-details"]',
    );
    expect(referenceGroup.attributes("data-layout-contract")).toBe(
      "persistent-reference-plots",
    );
    expect(referenceGroup.classes()).toContain("shrink-0");

    const evidenceBand = wrapper.find('[data-state="mini-charts"]');
    expect(evidenceBand.classes()).toContain("h-[18rem]");
    expect(evidenceBand.classes()).toContain("lg:h-[36rem]");
    expect(evidenceBand.classes()).toContain(
      "lg:grid-cols-[repeat(2,minmax(0,1fr))]",
    );
    expect(evidenceBand.classes()).toContain("shrink-0");

    await wrapper
      .get('[data-testid="gnc-chart-tab-gnc"]')
      .trigger("click");
    await flushPromises();
    expect(evidenceBand.classes()).toContain("lg:h-[28rem]");
    expect(evidenceBand.classes()).toContain(
      "lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)]",
    );
  });

  it("keeps the official tracking group visible with no active reference", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();
    await enterCharts(wrapper);
    const tracking = wrapper.find(
      '[data-testid="gnc-mission-reference-details"]',
    );
    expect(tracking.exists()).toBe(true);
    expect(tracking.attributes("data-state")).toBe("no-active");
    expect(tracking.text()).toContain("No active Mission reference");
    expect(
      wrapper
        .find('[data-plotly-host="gnc-mission-reference-channel"]')
        .exists(),
    ).toBe(true);
    const overlays = wrapper.findAll(
      '[data-testid="gnc-mission-reference-plot-overlay"]',
    );
    expect(overlays).toHaveLength(1);
    expect(
      overlays.every(
        (overlay) => overlay.attributes("data-state") === "no-active",
      ),
    ).toBe(true);
    expect(overlays[0]!.text()).toContain(
      "No Mission reference data available — generate and adopt from Mission 2.9",
    );
    const registry = wrapper.find(
      '[data-testid="gnc-mission-reference-channel-registry"]',
    );
    expect(registry.text()).toContain("tetac ↔ tetam");
    expect(registry.text()).toContain("Zm ↔ zm_c");
    expect(registry.text()).toContain("fin command ↔ actual");
  });

  it("replaces both empty hosts with adopted Mission traces without a new run", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();
    await enterCharts(wrapper);
    plotlyReact.mockClear();
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    await flushPromises();
    expect(wrapper.find('[data-state="empty"]').exists()).toBe(false);
    expect(
      wrapper.findAll('[data-testid="gnc-mission-reference-plot-overlay"]'),
    ).toHaveLength(0);
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-details"]')
        .attributes("data-state"),
    ).toBe("partial");
    const names = plotlyReact.mock.calls.flatMap((call) =>
      Array.isArray(call[1])
        ? (call[1] as Array<{ name?: string }>).map((trace) => trace.name)
        : [],
    );
    expect(names).toContain("Mission reference · aaaaaaaa");
    expect(lab.referenceTrajectory).toBeNull();
  });

  it("separates realized reference states from missing command channels", async () => {
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();
    await enterCharts(wrapper);

    expect(
      wrapper
        .find('[data-plotly-host="gnc-mission-reference-channel"]')
        .exists(),
    ).toBe(true);
    const realized = wrapper.find(
      '[data-testid="gnc-mission-reference-realized-only"]',
    );
    expect(realized.text()).toContain("gamac ↔ gamam");
    expect(realized.text()).toContain("Xm ↔ Xt");
    expect(
      wrapper.find('[data-testid="gnc-mission-reference-channel-gaps"]').text(),
    ).toContain("fin command ↔ actual");

    await wrapper
      .find('[data-testid="gnc-mission-reference-tab-gamac_gamam"]')
      .trigger("click");
    await flushPromises();
    const names = plotlyReact.mock.calls.flatMap((call) =>
      Array.isArray(call[1])
        ? (call[1] as Array<{ name?: string }>).map((trace) => trace.name)
        : [],
    );
    expect(names).toContain("tetac · pitch command");
    expect(names).toContain("gamam · reference-realized flight-path angle");
    expect(names).not.toContain("fin command");
  });

  it("renders ten accessible reference tabs but only one Plotly host", async () => {
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();

    const tablist = wrapper.find('[data-testid="gnc-mission-reference-tabs"]');
    expect(tablist.attributes("role")).toBe("tablist");
    expect(tablist.attributes("tabindex")).toBe("0");
    expect(tablist.attributes("data-scroll-affordance")).toBe("edge-fade");
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-tabs-affordance"]')
        .exists(),
    ).toBe(true);
    const tabs = tablist.findAll('[role="tab"]');
    expect(tabs).toHaveLength(10);
    expect(
      tabs.every(
        (tab) =>
          tab.attributes("aria-controls") ===
          "gnc-mission-reference-channel-panel",
      ),
    ).toBe(true);
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-tab-tetac_tetam"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(
      wrapper.findAll('[data-plotly-host="gnc-mission-reference-channel"]'),
    ).toHaveLength(1);
    expect(
      wrapper.findAll(
        '[data-plotly-host^="gnc-mission-reference-"]:not([data-plotly-host="gnc-mission-reference-channel"])',
      ),
    ).toHaveLength(0);
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-channel-panel"]')
        .attributes("data-channel"),
    ).toBe("tetac_tetam");
    const chartTitle = wrapper
      .findAll('[data-testid="gnc-chart-card-title"]')
      .find((title) => title.attributes("title")?.includes("tetac"));
    expect(chartTitle).toBeDefined();
    expect(chartTitle!.classes()).toContain("line-clamp-2");
    // J-GNC-NAVHEALTH-AXES — the title must NOT be clipped to one line. It is
    // the only place the plotted series are named (`miniLayout` disables the
    // Plotly legend), so `sm:truncate` removed the sole key to reading the
    // chart and left a hover tooltip as the single recovery path.
    expect(chartTitle!.classes()).not.toContain("sm:truncate");
    expect(chartTitle!.classes()).not.toContain("truncate");
    expect(chartTitle!.attributes("title")).toContain("tetac");
  });

  it("switches the single reference plot with click and keyboard navigation", async () => {
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    const wrapper = mount(GncLiveComparisonPanel, {
      attachTo: document.body,
    });
    await flushPromises();
    await enterCharts(wrapper);

    const speedTab = wrapper.find(
      '[data-testid="gnc-mission-reference-tab-speed_vm"]',
    );
    await speedTab.trigger("click");
    await flushPromises();
    expect(speedTab.attributes("aria-selected")).toBe("true");
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-channel-panel"]')
        .attributes("data-channel"),
    ).toBe("speed_vm");
    const host = wrapper.find(
      '[data-plotly-host="gnc-mission-reference-channel"]',
    ).element as HTMLElement & { data?: Array<{ name?: string }> };
    expect(host.data?.map((trace) => trace.name)).toContain("speed reference");

    (speedTab.element as HTMLElement).focus();
    await speedTab.trigger("keydown", { key: "End" });
    await flushPromises();
    const finalTab = wrapper.find(
      '[data-testid="gnc-mission-reference-tab-vertical_speed_vz"]',
    );
    expect(finalTab.attributes("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(finalTab.element);
    await finalTab.trigger("keydown", { key: "Home" });
    await flushPromises();
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-tab-tetac_tetam"]')
        .attributes("aria-selected"),
    ).toBe("true");
    wrapper.unmount();
  });

  it("caps every large Mission/current Plotly trace with matching coordinate lengths", async () => {
    const count = 10_211;
    const mission = missionReferenceSeries();
    const pathSeed = mission.path[0]!;
    const attitudeSeed = mission.attitude[0]!;
    mission.path = Array.from({ length: count }, (_, index) => ({
      ...pathSeed,
      timeS: index * 0.02,
      horizontalRangeM: index * 2,
      altitudeM: index === 8_765 ? 92_000 : index,
      northM: index * 2,
      eastM: Math.sin(index * 0.01) * 100,
      downM: -index,
      totalSpeedMps: index === 9_111 ? 4_200 : 300,
    }));
    mission.attitude = Array.from({ length: count }, (_, index) => ({
      ...attitudeSeed,
      timeS: index * 0.02,
      pitchDeg: index === 8_888 ? -35 : 4,
      bearingDeg: Math.sin(index * 0.01) * 20,
    }));
    const current = makeDataset({ nPoints: count });
    current.samples.forEach((sample, index) => {
      Object.assign(sample, {
        north_m: index * 2,
        east_m: Math.sin(index * 0.01) * 100,
        vel_ned: [250, 5, -30],
      });
    });
    const lab = useGncLiveComparison();
    lab.missionReference = mission;
    lab.currentTrajectory = current;
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "readiness" },
    });
    await flushPromises();
    await enterCharts(wrapper);

    const budget = Number(
      wrapper
        .get('[data-rule94-surface="gnc-live-comparison"]')
        .attributes("data-plotly-point-budget"),
    );
    const assertBoundedFigure = (hostName: string) => {
      const host = wrapper.get(`[data-plotly-host="${hostName}"]`)
        .element as HTMLElement & {
        data?: Array<{
          x?: unknown[];
          y?: unknown[];
          z?: unknown[];
          customdata?: unknown[];
        }>;
      };
      expect(host.data?.length ?? 0).toBeGreaterThan(0);
      for (const trace of host.data ?? []) {
        for (const values of [trace.x, trace.y, trace.z, trace.customdata]) {
          if (values) expect(values.length).toBeLessThanOrEqual(budget);
        }
        if (trace.x && trace.y) expect(trace.x.length).toBe(trace.y.length);
        if (trace.x && trace.z) expect(trace.x.length).toBe(trace.z.length);
        if (trace.x && trace.customdata) {
          expect(trace.x.length).toBe(trace.customdata.length);
        }
      }
    };

    assertBoundedFigure("gnc-live-range-altitude");
    assertBoundedFigure("gnc-live-attitude");

    await wrapper
      .get('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    await flushPromises();
    assertBoundedFigure("gnc-live-3d-trajectory");

    await wrapper
      .get('[data-testid="gnc-chart-tab-reference"]')
      .trigger("click");
    await wrapper
      .get('[data-testid="gnc-mission-reference-tab-altitude"]')
      .trigger("click");
    await flushPromises();
    assertBoundedFigure("gnc-mission-reference-channel");
    await wrapper
      .get('[data-testid="gnc-mission-reference-tab-speed_vm"]')
      .trigger("click");
    await flushPromises();
    assertBoundedFigure("gnc-mission-reference-channel");
    wrapper.unmount();
  });

  it("focuses exactly the active mission-reference channel", async () => {
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    const wrapper = mount(GncLiveComparisonPanel, {
      attachTo: document.body,
    });
    await flushPromises();
    await enterCharts(wrapper);
    await wrapper
      .find('[data-testid="gnc-mission-reference-tab-position_z"]')
      .trigger("click");
    await flushPromises();
    await wrapper
      .find('[data-testid="gnc-chart-focus-mission-reference-channel"]')
      .trigger("click");
    await flushPromises();

    const workspace = wrapper.find('[data-testid="gnc-chart-focus-workspace"]');
    expect(workspace.attributes("data-chart-id")).toBe(
      "mission-reference-channel",
    );
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-title"]').text(),
    ).toContain("Zm ↔ zm_c · km D");
    const focusedHost = wrapper.find(
      '[data-plotly-host="gnc-live-focused-chart"]',
    ).element as HTMLElement & { data?: Array<{ name?: string }> };
    expect(focusedHost.data?.map((trace) => trace.name)).toContain(
      "Zm · reference down (NED)",
    );
    wrapper.unmount();
  });

  it("shows provenance failure and never leaves a stale Mission series visible", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.missionReference = null;
    lab.missionReferenceError = new Error("Mission reference rocket mismatch");
    await flushPromises();
    const error = wrapper.find('[data-testid="gnc-mission-reference-error"]');
    expect(error.exists()).toBe(true);
    expect(error.text()).toContain("rocket mismatch");
    expect(
      wrapper
        .find('[data-testid="gnc-mission-reference-details"]')
        .attributes("data-state"),
    ).toBe("error");
    const overlays = wrapper.findAll(
      '[data-testid="gnc-mission-reference-plot-overlay"]',
    );
    expect(overlays).toHaveLength(1);
    expect(
      overlays.every((overlay) => overlay.attributes("data-state") === "error"),
    ).toBe(true);
    expect(overlays[0]!.text()).toContain("adopted artifact was rejected");
  });

  it("keeps the active chart host visible while the adopted artifact is loading", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.missionReferenceLoading = true;
    await flushPromises();

    const overlays = wrapper.findAll(
      '[data-testid="gnc-mission-reference-plot-overlay"]',
    );
    expect(overlays).toHaveLength(1);
    expect(
      overlays.every(
        (overlay) => overlay.attributes("data-state") === "loading",
      ),
    ).toBe(true);
    expect(overlays[0]!.text()).toContain("Loading Mission reference data");
    expect(
      wrapper
        .find('[data-plotly-host="gnc-mission-reference-channel"]')
        .exists(),
    ).toBe(true);
  });
});

// M6 (J-GNC-LIVE-LAB.RUN-BUDGET) — the run-budget meter is the visible
// proof that auto-mode editing spends backend runs (Rule #94 + #13). The
// pre-fix panel claimed "explicit run-budget control" in its docstring
// but rendered no counter at all.
describe("GncLiveComparisonPanel — mount: run budget (M6)", () => {
  it("renders the session run count beside the run-mode toggle", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();

    const meter = wrapper.find('[data-testid="gnc-run-budget"]');
    expect(meter.exists()).toBe(true);
    expect(meter.text()).toContain("0");

    lab.currentRunCount = 7;
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-run-budget"]').text()).toContain(
      "7",
    );
  });

  it("hides the superseded badge at zero and shows it when runs are cancelled", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();

    expect(
      wrapper.find('[data-testid="gnc-run-budget-superseded"]').exists(),
    ).toBe(false);

    lab.currentRunSuperseded = 3;
    await flushPromises();
    const badge = wrapper.find('[data-testid="gnc-run-budget-superseded"]');
    expect(badge.exists()).toBe(true);
    expect(badge.text()).toContain("3");
  });
});

describe("GncLiveComparisonPanel — mount: reference loaded", () => {
  it('paints Plotly when only the reference is set + KPIs stay "—" (Rule #36 honest)', async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 2500 });
    lab.referenceLabel = "Naked-flight reference";
    await flushPromises();

    expect(plotlyReact).toHaveBeenCalled();
    // The current-design KPIs MUST stay "—" because no current run has
    // resolved yet — the reference is the chart, not a KPI source.
    expect(wrapper.find('[data-kpi="miss"]').text()).toBe("—");
    expect(wrapper.find('[data-kpi="apogee"]').text()).toBe("—");
  });
});

// ── J-ENV-MSIS Phase 5E — atmosphere sensitivity disclosure ──────────
describe("GncLiveComparisonPanel — mount: atmosphere sensitivity (Phase 5E)", () => {
  const MSIS_PROV = {
    profile_id: "midlat_avg_solaravg",
    model: "nrlmsise00",
    f107: 140,
    ap: 15,
  } as const;

  it("hides the disclosure when both runs flew the same atmosphere", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 2500 });
    lab.currentTrajectory = makeDataset({ apogeeM: 5000 });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-atmosphere-sensitivity"]').exists(),
    ).toBe(false);
  });

  it("shows the disclosure when reference=ISA and current=MSIS, with both labels + deltas", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    // reference: legacy ISA run (no provenance emitted by the server).
    lab.referenceTrajectory = makeDataset({ apogeeM: 10_000 });
    // current: MSIS mid-latitude climatology.
    lab.currentTrajectory = makeDataset({
      apogeeM: 10_600,
      atmosphereProvenance: { ...MSIS_PROV },
    });
    await flushPromises();

    const box = wrapper.find('[data-testid="gnc-atmosphere-sensitivity"]');
    expect(box.exists()).toBe(true);
    // Both profile labels named (Rule #36 — the operator sees WHICH two
    // atmospheres are being conflated).
    expect(box.text()).toContain("MSIS midlat/avg");
    // Δapogee = +0.60 km spliced into the physics explanation.
    expect(box.text()).toContain("+0.60 km");
  });

  it("stays hidden when a trajectory is missing (no fabricated comparison)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      apogeeM: 10_600,
      atmosphereProvenance: { ...MSIS_PROV },
    });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-atmosphere-sensitivity"]').exists(),
    ).toBe(false);
  });
});

describe("GncLiveComparisonPanel — mount: current trajectory loaded", () => {
  it("mounts Charts by default with Data as the only alternate in canvas and full chrome", async () => {
    const canvas = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();
    expect(
      canvas.find('[data-testid="gnc-workspace-view-switch"]').exists(),
    ).toBe(false);
    expect(
      canvas.find('[data-testid="gnc-chart-analysis-layout"]').exists(),
    ).toBe(true);
    expect(
      canvas
        .find('[data-testid="gnc-display-charts"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(canvas.find('[data-testid="gnc-display-data"]').exists()).toBe(true);
    expect(canvas.find('[data-testid="gnc-display-flight"]').exists()).toBe(
      false,
    );
    canvas.unmount();

    const full = mount(GncLiveComparisonPanel);
    await flushPromises();
    expect(
      full.find('[data-testid="gnc-workspace-view-switch"]').exists(),
    ).toBe(false);
    expect(full.find('[data-testid="gnc-display-charts"]').exists()).toBe(true);
    expect(
      full
        .find('[data-testid="gnc-display-charts"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(full.find('[data-testid="gnc-display-data"]').exists()).toBe(true);
    expect(full.find('[data-testid="gnc-display-flight"]').exists()).toBe(
      false,
    );
    full.unmount();
  });

  it("bounds supporting decision context and scopes the full readiness sequence to Readiness mode", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "readiness" },
    });
    await flushPromises();

    const decisionContext = wrapper.get('[data-testid="gnc-decision-context"]');
    expect(decisionContext.attributes("data-layout-contract")).toBe(
      "bounded-supporting-context",
    );
    expect(decisionContext.attributes("data-scroll-owner")).toBe(
      "decision-context",
    );
    expect(decisionContext.classes()).toContain("max-h-28");
    expect(decisionContext.classes()).toContain("overflow-y-auto");
    expect(
      decisionContext.find('[data-testid="gnc-readiness-sequence"]').exists(),
    ).toBe(true);

    await wrapper.setProps({ activeWorkMode: "compare" });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-readiness-sequence"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="gnc-chart-analysis-layout"]').exists(),
    ).toBe(true);

    wrapper.unmount();
  });

  it("defaults to Charts, keeps the 3D trajectory there, and shows Data only after an explicit click", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 2500 });
    lab.currentTrajectory = makeDataset({ apogeeM: 5432, missM: 17.3 });
    await flushPromises();

    expect(
      wrapper
        .find('[data-testid="gnc-display-charts"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(wrapper.find('[data-testid="gnc-display-flight"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-plotly-host="gnc-live-range-altitude"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-plotly-host="gnc-live-3d-trajectory"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-section="gnc-result-data"]').exists()).toBe(
      false,
    );

    await wrapper.find('[data-testid="gnc-display-data"]').trigger("click");
    await flushPromises();

    expect(
      wrapper
        .find('[data-testid="gnc-display-data"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(wrapper.find('[data-section="gnc-result-data"]').exists()).toBe(
      true,
    );
  });

  it("populates the diff strip from data.meta and overlays the current trace", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 2500 });
    // `runReference()` always sets the label alongside the trajectory; mirror
    // that here so the trace carries the same name the operator reads.
    lab.referenceLabel = "no-control baseline";
    lab.currentTrajectory = makeDataset({ apogeeM: 5432, missM: 17.3 });
    await flushPromises();

    expect(wrapper.find('[data-kpi="miss"]').text()).toBe("17.3 m");
    expect(wrapper.find('[data-kpi="apogee"]').text()).toBe("5.43 km");
    // Both main-chart traces shipped to Plotly in one react() call.
    // The full CHARTS slice also paints 3D/accel/attitude/omega/fins/env,
    // so do not assume the final react() call is the main Range/Altitude
    // chart.
    expect(plotlyReact).toHaveBeenCalled();
    // J-GNC-REF-LABEL — the trace name is the LOCALIZED reference label, not
    // the store's raw field. For a `sim_naked` source the store holds a
    // hardcoded Arabic literal, so reading it raw shipped Arabic trace names
    // into an English session.
    const mainChartCall = plotlyReact.mock.calls.find((call) => {
      const traces = call[1] as unknown as Array<{
        name?: string;
        mode?: string;
      }>;
      if (!Array.isArray(traces)) return false;
      // Both polylines ship in ONE react() call. The count is deliberately not
      // pinned: the same call also carries landmark + end-of-series markers.
      const lines = traces.filter((trace) => trace.mode === "lines");
      return (
        lines.length === 2 &&
        lines.some((trace) => trace.name === "No-control simulation")
      );
    });
    expect(mainChartCall).toBeTruthy();
  });

  it("pins a chart sample into the existing inspector without interpolation", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 900 });
    const current = makeDataset({ apogeeM: 1234 });
    Object.assign(current.samples[1]!, {
      north_m: 3000,
      east_m: 4000,
      yaw: 37,
      pitch: -12,
      vel_ned: [30, 40, -50],
      phase: "terminal",
    });
    lab.currentTrajectory = current;
    await flushPromises();

    const chartHost = wrapper.get(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element as object;
    emitPlotly(chartHost, "plotly_click", {
      points: [
        {
          pointIndex: 1,
          data: { meta: { cursorDataset: "current" } },
        },
      ],
    });
    await flushPromises();
    expect(
      wrapper.find('[data-moment-metric="horizontalRange"]').text(),
    ).toContain("5.000");
    expect(wrapper.find('[data-moment-metric="heading"]').text()).toContain(
      "37.00",
    );
    expect(
      wrapper.find('[data-testid="gnc-moment-provenance"]').text(),
    ).toContain("1.000 s");
  });

  it('shows "—" for a current run that has no miss resolved (open-loop, no target)', async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 4321, missM: null });
    await flushPromises();

    // No fabricated value — Rule #36 + F30 lesson.
    expect(wrapper.find('[data-kpi="miss"]').text()).toBe("—");
    expect(wrapper.find('[data-kpi="apogee"]').text()).toBe("4.32 km");
  });
});

describe("GncLiveComparisonPanel — mount: fail-loud (Rule #13)", () => {
  it("displaces the chart with the error alert when referenceError is set", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    lab.referenceError = new Error("503 simulation backend unavailable");
    await flushPromises();

    const errBanner = wrapper.find('[data-state="error"]');
    expect(errBanner.exists()).toBe(true);
    expect(errBanner.text()).toContain("503");
    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("invalid");
    expect(verdict.text()).toContain("Invalid");
    // The unrelated run error must not remove the permanent Mission
    // reference chart hosts; only their empty axes/grid are rendered.
    const plottedHosts = plotlyReact.mock.calls.map(
      (call) => (call[0] as HTMLElement).dataset.plotlyHost,
    );
    expect(new Set(plottedHosts)).toEqual(
      new Set([
        "gnc-mission-runtime-control",
        "gnc-mission-runtime-lateral",
        "gnc-mission-reference-channel",
      ]),
    );
  });

  it("keeps a previously-rendered reference chart when only the current run errors (Rule #36)", async () => {
    // Realistic scenario: a reference run paints the chart, then a
    // subsequent current-run fetch fails. The panel MUST keep the
    // surviving reference visible; the error banner discloses the
    // failed branch separately.
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 4000 });
    await flushPromises();
    expect(plotlyReact).toHaveBeenCalled(); // baseline draw
    plotlyPurge.mockClear();

    lab.currentError = new Error("422 invalid GNC combo");
    await flushPromises();

    expect(wrapper.find('[data-state="error"]').exists()).toBe(true);
    const purgedHosts = plotlyPurge.mock.calls.map(
      (call) => (call[0] as HTMLElement | undefined)?.dataset.plotlyHost,
    );
    expect(purgedHosts).not.toContain("gnc-live-range-altitude");
  });
});

describe("GncLiveComparisonPanel — mount: telemetry reference (Rule #36 honesty)", () => {
  it("shows the operator-supplied label inside the telemetry source badge", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.loadReferenceFromTelemetry(
      makeDataset({ apogeeM: 8800 }),
      "Falcon-9 ascent recording 2024-11-03",
    );
    await flushPromises();

    // The badge surfaces both the short "MCAP" tag AND the operator's
    // verbatim label (TELEM-REF source-picker contract). The CSS-only
    // strings ("·") sit between them in the badge.
    const badge = wrapper.find('[data-testid="gnc-live-source-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.attributes("data-source")).toBe("telemetry");
    expect(badge.text()).toContain("MCAP");
    expect(badge.text()).toContain("Falcon-9 ascent recording 2024-11-03");
  });
});

describe("GncLiveComparisonPanel — mount: run verdict + advisory summary", () => {
  it("shows Warnings only and keeps run advisories collapsed into one card", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentWarnings = [warnAdvisory, { ...warnAdvisory, rule: "rule-18" }];
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("warnings");
    expect(verdict.text()).toContain("Warnings only");
    expect(verdict.text()).toContain("2 advisories");

    const summary = wrapper.find('[data-testid="run-warnings-summary-toggle"]');
    expect(summary.exists()).toBe(true);
    expect(summary.attributes("aria-expanded")).toBe("false");
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(false);

    await summary.trigger("click");
    expect(summary.attributes("aria-expanded")).toBe("true");
    expect(
      wrapper.find('[data-testid="run-warnings-summary-details"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="run-warning-0"]').text()).toContain(
      "GNC control diverges",
    );
    expect(wrapper.find('[data-testid="run-warning-1"]').exists()).toBe(true);
  });

  it("canvas chrome keeps advisories and end-state in a compact disclosure row", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const lab = useGncLiveComparison();
    lab.currentWarnings = [warnAdvisory];
    lab.currentTrajectory = makeDataset({
      impactEvent: {
        kind: "horizon",
        t_s: 10,
        altitude_m: 502.4,
        reason: "duration limit reached",
      },
    });
    await flushPromises();

    const row = wrapper.find('[data-testid="gnc-live-disclosure-row"]');
    expect(row.exists()).toBe(true);
    expect(row.classes()).toContain("flex");
    expect(
      wrapper.find('[data-testid="run-warnings-banner"]').classes(),
    ).toContain("inline-block");
    const section = wrapper.find('[data-section="run-end-state"]');
    expect(section.classes()).toContain("flex");
    expect(section.find('[data-kind="horizon"]').classes()).toContain(
      "inline-flex",
    );
  });

  it("escalates error-level advisories to the blocking-findings verdict", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentWarnings = [errorAdvisory];
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("invalid");
    // NOT "Run blocked" — that reads as "the system refused to run", which is
    // the dispatch-guard state and demands the opposite operator action.
    expect(verdict.text()).toContain("Blocking findings");
    expect(verdict.text()).not.toContain("Run blocked");
    // A single advisory must not be reported in the plural.
    expect(verdict.text()).toContain(
      "Run completed — 1 blocking issue requires review.",
    );
  });

  it("names an accuracy failure and its threshold without implying collision", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    // The founding contradiction: a resolved miss (missHit=false) must NOT
    // read as a green "Ready" badge (Rule #94). Advisories are absent here,
    // so pre-fix this rendered "Ready".
    lab.currentTrajectory = makeDataset({
      missM: 315.2,
      missHit: false,
      successRadiusM: 100,
    });
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("accuracy-fail");
    expect(verdict.text()).toContain("Accuracy fail: outside 100 m");
    expect(verdict.text()).toContain("315.2");
  });

  it("shows an accuracy pass and never calls it Hit when physical_hit is null", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      missM: 9.7,
      missHit: true,
      successRadiusM: 100,
      physicalHit: null,
    });
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("accuracy-pass");
    expect(verdict.text()).toContain("Accuracy pass: within 100 m");
    expect(verdict.text()).toContain("Physical impact was not evaluated");
    expect(verdict.text()).not.toMatch(/\bHit\b/);
    expect(verdict.text()).toContain("9.7");
  });

  it("uses physical-hit wording only when physical_hit is true", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      missM: 4.2,
      missHit: true,
      successRadiusM: 100,
      physicalHit: true,
      targetRadiusM: 5,
    });
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    expect(verdict.attributes("data-verdict")).toBe("physical-hit");
    expect(verdict.text()).toContain("Physical footprint hit");
    expect(verdict.text()).toContain("4.2 m ≤ 5 m physical target radius");
  });

  it("a resolved miss dominates advisory-only warnings in the verdict", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentWarnings = [warnAdvisory];
    lab.currentTrajectory = makeDataset({ missM: 315.2, missHit: false });
    await flushPromises();

    const verdict = wrapper.find('[data-testid="gnc-live-verdict"]');
    // The miss is the headline; warnings are secondary (Rule #94).
    expect(verdict.attributes("data-verdict")).toBe("accuracy-fail");
  });
});

// ── J-GNC-LIVE-LAB.CHARTS — mini-charts band (omega + fins + env) ──

describe("GncLiveComparisonPanel — mount: mini-charts band (CHARTS slice)", () => {
  it("merges Plotly into the canvas evidence field while full chrome stays opaque", async () => {
    const canvas = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    const canvasLab = useGncLiveComparison();
    canvasLab.currentTrajectory = makeDataset({ apogeeM: 5000, missM: 12 });
    await enterCharts(canvas);

    const canvasHost = canvas.get(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element as HTMLElement & {
      layout?: { paper_bgcolor?: string; plot_bgcolor?: string };
    };
    expect(canvasHost.layout?.paper_bgcolor).toBe("rgba(0,0,0,0)");
    expect(canvasHost.layout?.plot_bgcolor).toBe("rgba(0,0,0,0)");
    canvas.unmount();

    setActivePinia(createPinia());
    const full = mount(GncLiveComparisonPanel, {
      props: { chrome: "full" },
    });
    const fullLab = useGncLiveComparison();
    fullLab.currentTrajectory = makeDataset({ apogeeM: 5000, missM: 12 });
    await enterCharts(full);

    const fullHost = full.get(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element as HTMLElement & {
      layout?: { paper_bgcolor?: string; plot_bgcolor?: string };
    };
    expect(fullHost.layout?.paper_bgcolor).toBe("#060708");
    expect(fullHost.layout?.plot_bgcolor).toBe("#060708");
    full.unmount();
  });

  it("mounts the 3 mini-chart hosts when a current trajectory is loaded", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000, missM: 12 });
    await flushPromises();
    expect(wrapper.find('[data-plotly-host="gnc-live-omega"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-plotly-host="gnc-live-fins"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-plotly-host="gnc-live-env"]').exists()).toBe(
      true,
    );
  });

  it("hides the mini-charts band on the empty/error states (chart absent ⇒ no stale hosts)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.referenceError = new Error("503");
    await flushPromises();
    // Error displaces the entire band — the 3 hosts disappear.
    expect(wrapper.find('[data-state="mini-charts"]').exists()).toBe(false);
    expect(wrapper.find('[data-plotly-host="gnc-live-omega"]').exists()).toBe(
      false,
    );
  });

  it("the panel mounts the 3 mini-chart hosts when wire data is present (DOM presence — Rule #94 hosts available)", async () => {
    // jsdom + the stubbed Plotly.react makes counting per-host
    // react() calls fragile (template-ref binding races vs the
    // mock spy). The structural invariant — the 3 hosts EXIST in
    // the DOM when wire data is loaded — is what guarantees the
    // CHARTS band paints in production where Plotly is real.
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000 });
    ds.samples.forEach((s, i) => {
      Object.assign(s, {
        mach: 0.5 + i * 0.1,
        omega_body: [0.1 * i, 0.2 * i, 0.05 * i] as [number, number, number],
        fin_deflections: [0.01 * i, -0.01 * i, 0.02 * i, -0.02 * i],
        vel_ned: [10 * i, 0, -1 * i] as [number, number, number],
      });
    });
    lab.currentTrajectory = ds;
    await flushPromises();
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-state="mini-charts"]').exists()).toBe(true);
    expect(wrapper.find('[data-plotly-host="gnc-live-omega"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-plotly-host="gnc-live-fins"]').exists()).toBe(
      true,
    );
    expect(wrapper.find('[data-plotly-host="gnc-live-env"]').exists()).toBe(
      true,
    );
    // The main chart paint happens via the dataset watcher → at
    // least 1 react() call always lands.
    expect(plotlyReact).toHaveBeenCalled();
  });

  it("gives Overview a six-card 2-by-3 matrix and 3D its own full-rail page", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000, missM: 12 });
    ds.samples.forEach((s, i) => {
      Object.assign(s, {
        mach: 0.5 + i * 0.1,
        omega_body: [0.1 * i, 0.2 * i, 0.05 * i] as [number, number, number],
        fin_deflections: [0.01 * i, -0.01 * i, 0.02 * i, -0.02 * i],
        forces_body: [1000 + i * 10, 2000 + i * 20, 3000 + i * 30] as [
          number,
          number,
          number,
        ],
      });
    });
    lab.currentTrajectory = ds;
    await flushPromises();
    await wrapper.vm.$nextTick();

    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();

    for (const host of [
      "gnc-live-accel",
      "gnc-live-attitude",
      "gnc-live-omega",
      "gnc-live-fins",
      "gnc-live-env",
      "gnc-live-body-loads",
    ]) {
      const el = wrapper.find(`[data-plotly-host="${host}"]`);
      expect(el.exists()).toBe(true);
      expect((el.element.parentElement as HTMLElement).style.display).not.toBe(
        "none",
      );
    }
    const rail = wrapper.get('[data-state="mini-charts"]');
    const visibleOverviewCards = Array.from(rail.element.children).filter(
      (child) => (child as HTMLElement).style.display !== "none",
    );
    expect(visibleOverviewCards).toHaveLength(6);
    expect(rail.attributes("data-chart-rail-layout")).toBe("overview-six-up");
    expect(rail.classes()).toContain(
      "lg:grid-cols-[repeat(2,minmax(0,1fr))]",
    );
    expect(rail.classes()).toContain(
      "lg:grid-rows-[repeat(3,minmax(0,1fr))]",
    );
    expect(
      (
        wrapper.get('[data-plotly-host="gnc-live-3d-trajectory"]').element
          .parentElement as HTMLElement
      ).style.display,
    ).toBe("none");

    await wrapper
      .get('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    await flushPromises();
    expect(rail.attributes("data-chart-rail-layout")).toBe(
      "trajectory-inspection",
    );
    const trajectoryCard = wrapper.get('[data-chart-card="trajectory-3d"]');
    expect(trajectoryCard.classes()).toContain("lg:col-span-full");
    expect(trajectoryCard.classes()).toContain("lg:row-span-3");
    expect((trajectoryCard.element as HTMLElement).style.display).not.toBe(
      "none",
    );
    const visibleTrajectoryCards = Array.from(rail.element.children).filter(
      (child) => (child as HTMLElement).style.display !== "none",
    );
    expect(visibleTrajectoryCards).toHaveLength(1);
  });

  it("the legend labels match the operator-facing strings (Rule #88 — inline proximity)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000 });
    await flushPromises();
    const txt = wrapper.text();
    expect(txt).toContain("Body angular rates");
    expect(txt).toContain("Fin deflections");
    expect(txt).toContain("Flight envelope");
    // Legend chips for omega (roll/pitch/yaw) + env (Mach left, Q right).
    expect(txt).toMatch(/roll/i);
    expect(txt).toMatch(/pitch/i);
    expect(txt).toMatch(/yaw/i);
    expect(txt).toContain("Mach (left)");
    expect(txt).toContain("Q kPa (right)");
  });

  it('shows the "no fin telemetry" honest note when the wire dropped fin_deflections', async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000 });
    // Force-clear fin_deflections (simulates a TVC/RCS allocator run).
    ds.samples.forEach((s) => {
      (s as { fin_deflections?: number[] }).fin_deflections = undefined;
    });
    lab.currentTrajectory = ds;
    await flushPromises();
    expect(wrapper.text()).toContain("No fin telemetry");
  });

  it("GNC page shows a no-series chart state instead of blank panels when gncTrace is absent", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset({ apogeeM: 5000 });
    await flushPromises();

    plotlyReact.mockClear();
    await wrapper.find('[data-testid="gnc-chart-tab-gnc"]').trigger("click");
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();

    const noSeriesCalls = plotlyReact.mock.calls.filter((call) => {
      const traces = call[1] as unknown[];
      const layout = call[2] as { annotations?: Array<{ text?: string }> };
      return (
        Array.isArray(traces) &&
        traces.length === 0 &&
        layout.annotations?.some((a) => a.text === "No trace series")
      );
    });
    expect(noSeriesCalls.length).toBeGreaterThanOrEqual(3);
  });

  it("Aero page draws CA/CN/CM and body loads from history when gncTrace is absent", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000, missM: 12 });
    ds.samples.forEach((s, i) => {
      Object.assign(s, {
        mach: 0.7 + i * 0.1,
        CA: 0.2 + i * 0.01,
        CN: 0.35 + i * 0.02,
        CM: -0.03 + i * 0.005,
        forces_body: [1000 + i * 10, 2000 + i * 20, 3000 + i * 30] as [
          number,
          number,
          number,
        ],
      });
    });
    lab.currentTrajectory = ds;
    await flushPromises();

    plotlyReact.mockClear();
    await wrapper.find('[data-testid="gnc-chart-tab-aero"]').trigger("click");
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();

    const traceNames = plotlyReact.mock.calls.flatMap((call) => {
      const traces = call[1] as Array<{ name?: string }>;
      return Array.isArray(traces) ? traces.map((trace) => trace.name) : [];
    });
    expect(traceNames).toContain("cur CA");
    expect(traceNames).toContain("cur Fx");
  });
});

describe("GncLiveComparisonPanel — direct chart navigation + focused inspection", () => {
  async function flushCursorVisuals(): Promise<void> {
    await new Promise((resolve) => window.setTimeout(resolve, 24));
    await flushPromises();
  }

  async function mountCanvasWithData() {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
      attachTo: document.body,
    });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-workspace-view-switch"]').exists(),
    ).toBe(false);
    expect(
      wrapper.find('[data-testid="gnc-chart-analysis-layout"]').exists(),
    ).toBe(true);
    await wrapper.find('[data-testid="gnc-display-charts"]').trigger("click");
    await flushPromises();
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ apogeeM: 5000, missM: 12 });
    dataset.samples.forEach((sample, index) => {
      Object.assign(sample, {
        mach: 0.5 + index * 0.1,
        omega_body: [0.1 * index, 0.2 * index, 0.05 * index],
        fin_deflections: [
          0.01 * index,
          -0.01 * index,
          0.02 * index,
          -0.02 * index,
        ],
      });
    });
    lab.referenceTrajectory = makeDataset({ apogeeM: 4200 });
    lab.currentTrajectory = dataset;
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();
    return { wrapper, lab, dataset };
  }

  it("shows key moments only after usable current telemetry exists", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
    });
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-engineering-event-strip"]').exists(),
    ).toBe(false);

    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset();
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-engineering-event-strip"]').exists(),
    ).toBe(true);
    wrapper.unmount();
  });

  it("keeps charts first with a bounded bottom analysis sheet below desktop width", async () => {
    const { wrapper } = await mountCanvasWithData();
    const layout = wrapper.find('[data-testid="gnc-chart-analysis-layout"]');
    const primary = wrapper.find('[data-testid="gnc-chart-primary-workspace"]');
    const dock = wrapper.find('[data-testid="gnc-analysis-dock"]');

    expect(layout.attributes("data-analysis-layout")).toBe(
      "bounded-bottom-sheet",
    );
    expect(layout.classes()).toContain("flex-1");
    expect(layout.classes()).toContain("grid-rows-[minmax(0,1fr)_auto]");
    expect(layout.classes()).not.toContain(
      "xl:grid-cols-[minmax(0,1fr)_minmax(17rem,22rem)]",
    );
    expect(primary.classes()).toContain("min-h-0");
    expect(primary.classes()).toContain("min-w-0");
    expect(dock.attributes("data-layout-contract")).toBe(
      "bounded-bottom-sheet",
    );
    expect(dock.classes()).toContain("max-h-11");
    expect(dock.classes()).not.toContain("sm:max-h-[11rem]");
    expect(dock.classes()).toContain("overflow-hidden");
    const dockToggle = dock.get('[data-testid="gnc-analysis-dock-toggle"]');
    expect(dockToggle.classes()).toContain("h-11");
    expect(dockToggle.classes()).not.toContain("sm:hidden");
    expect(dockToggle.attributes("aria-expanded")).toBe("false");
    const chartTrigger = wrapper.get(
      '[data-testid="gnc-analysis-drawer-trigger"]',
    );
    expect(chartTrigger.attributes("aria-expanded")).toBe("false");
    expect(dockToggle.attributes("aria-controls")).toBe(
      "gnc-analysis-dock-content",
    );
    const dockScroll = dock.find('[data-testid="gnc-analysis-dock-scroll"]');
    expect(dockScroll.classes()).toContain("overflow-y-auto");
    expect(dockScroll.classes()).toContain("hidden");
    expect(dockScroll.classes()).not.toContain("sm:block");
    await dockToggle.trigger("click");
    expect(dockToggle.attributes("aria-expanded")).toBe("true");
    expect(chartTrigger.attributes("aria-expanded")).toBe("true");
    expect(dock.classes()).toContain("max-h-[11rem]");
    expect(dock.classes()).not.toContain("max-h-11");
    expect(dockScroll.classes()).toContain("block");

    (primary.element as HTMLElement).scrollTop = 96;
    await wrapper.get('[data-testid="gnc-display-data"]').trigger("click");
    await wrapper.get('[data-testid="gnc-display-charts"]').trigger("click");
    await flushPromises();
    expect((primary.element as HTMLElement).scrollTop).toBe(0);
    expect(dockToggle.attributes("aria-expanded")).toBe("false");
    expect(primary.element.parentElement).toBe(layout.element);
    expect(dock.element.parentElement).toBe(layout.element);
    expect(
      primary.find('[data-testid="gnc-engineering-event-strip"]').exists(),
    ).toBe(false);
    expect(
      dock.find('[data-testid="gnc-engineering-events-region"]').exists(),
    ).toBe(true);
    expect(primary.find('[data-chart-card="range-altitude"]').exists()).toBe(
      true,
    );
    expect(primary.find('[data-state="mini-charts"]').exists()).toBe(true);

    const miniCharts = primary.find('[data-state="mini-charts"]');
    expect(miniCharts.attributes("data-layout-contract")).toBe(
      "responsive-evidence-scroller",
    );
    expect(miniCharts.classes()).toContain("flex");
    expect(miniCharts.classes()).toContain("overflow-x-auto");
    expect(miniCharts.classes()).toContain("[&>div]:min-w-[11.25rem]");
    expect(miniCharts.classes()).toContain("lg:grid");
    expect(miniCharts.classes()).toContain("lg:[&>div]:min-w-0");

    await dock.find('[data-event-id="max-q"]').trigger("click");
    await flushCursorVisuals();
    const focusWorkspace = wrapper.get(
      '[data-testid="gnc-chart-focus-workspace"]',
    );
    expect(
      focusWorkspace.find('[data-testid="gnc-moment-inspector"]').exists(),
    ).toBe(true);
    await focusWorkspace
      .get('[data-testid="gnc-chart-focus-close"]')
      .trigger("click");
    await flushPromises();
    expect(dock.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      true,
    );
    const summary = dock.find('[data-testid="gnc-dock-pinned-summary"]');
    expect(summary.exists()).toBe(true);
    expect(summary.text()).toContain("Moment inspector");
    expect(
      summary
        .find('[data-testid="gnc-dock-inspector-jump"]')
        .attributes("aria-controls"),
    ).toBe("gnc-dock-inspector-details");
    expect(dock.find("#gnc-dock-inspector-details").exists()).toBe(true);
    expect(
      dock
        .find('[data-testid="gnc-moment-explanation"]')
        .attributes("data-explanation-layout"),
    ).toBe("compact");
    const environmentCard = primary
      .find('[data-plotly-host="gnc-live-env"]')
      .element.closest("[data-selected-evidence]") as HTMLElement | null;
    expect(environmentCard?.dataset.selectedEvidence).toBe("true");
    expect(environmentCard?.classList.contains("order-first")).toBe(true);

    for (const page of [
      "overview",
      "gnc",
      "diag",
      "aero",
      "terminal",
      "sensor",
    ]) {
      await wrapper
        .find(`[data-testid="gnc-chart-tab-${page}"]`)
        .trigger("click");
      await flushPromises();
      const pageMiniCharts = primary.find('[data-state="mini-charts"]');
      const visibleCards = Array.from(pageMiniCharts.element.children).filter(
        (element) => (element as HTMLElement).style.display !== "none",
      );
      expect(visibleCards.length).toBeGreaterThan(0);
      expect(dock.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
        true,
      );
    }
    await dock.find('[data-testid="gnc-dock-moment-release"]').trigger("click");
    await flushPromises();
    expect(dock.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );
    expect(dock.find('[data-testid="gnc-dock-pinned-summary"]').exists()).toBe(
      false,
    );
    wrapper.unmount();
  });

  it("keeps the desktop drawer closed by default, overlays without reflow, and pins only by explicit command", async () => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1920,
    });
    const { wrapper } = await mountCanvasWithData();
    const layout = wrapper.get('[data-testid="gnc-chart-analysis-layout"]');
    const primary = wrapper.get('[data-testid="gnc-chart-primary-workspace"]');
    const trigger = wrapper.get('[data-testid="gnc-analysis-drawer-trigger"]');
    const dock = wrapper.get('[data-testid="gnc-analysis-dock"]');

    expect(layout.attributes("data-analysis-layout")).toBe("closed");
    expect(layout.attributes("style") ?? "").not.toContain(
      "grid-template-columns",
    );
    expect(dock.classes()).toContain("hidden");
    expect(trigger.attributes("aria-expanded")).toBe("false");

    await trigger.trigger("click");
    await flushPromises();
    expect(layout.attributes("data-analysis-layout")).toBe("overlay");
    expect(layout.attributes("style") ?? "").not.toContain(
      "grid-template-columns",
    );
    expect(dock.classes()).toContain("absolute");
    expect(dock.attributes("style")).toContain("inset-inline-end: 0");
    expect(dock.attributes("style")).toContain("inset-inline-start: auto");
    expect(primary.element.parentElement).toBe(layout.element);
    expect(dock.element.parentElement).toBe(layout.element);
    const dockScroll = dock.get('[data-testid="gnc-analysis-dock-scroll"]');
    expect(dockScroll.classes()).toContain("block");
    expect(dockScroll.classes()).not.toContain("hidden");

    await dock.get('[data-event-id="max-q"]').trigger("click");
    await flushCursorVisuals();
    await wrapper.get('[data-testid="gnc-chart-focus-close"]').trigger("click");
    await flushPromises();
    const pinnedSummary = dock.get('[data-testid="gnc-dock-pinned-summary"]');
    expect(pinnedSummary.classes()).toContain("flex");
    expect(pinnedSummary.classes()).not.toContain("hidden");

    const pin = wrapper.get('[data-testid="gnc-analysis-drawer-pin"]');
    expect(pin.attributes("aria-pressed")).toBe("false");
    await pin.trigger("click");
    await flushPromises();
    expect(layout.attributes("data-analysis-layout")).toBe("pinned");
    expect(layout.attributes("style")).toContain(
      "grid-template-columns: minmax(0, 1fr) 480px",
    );
    expect(dock.attributes("style")).toContain("width: 100%");
    expect(dock.attributes("style")).toContain("max-width: none");
    expect(dock.attributes("style")).not.toContain("calc(100% - 1rem)");
    expect(dock.classes()).toContain("relative");
    expect(pin.attributes("aria-pressed")).toBe("true");
    expect(dockScroll.classes()).toContain("block");
    expect(pinnedSummary.classes()).toContain("flex");

    const resize = wrapper.get('[data-testid="gnc-analysis-drawer-resize"]');
    expect(resize.attributes("role")).toBe("separator");
    expect(resize.attributes("aria-orientation")).toBe("vertical");
    expect(resize.attributes("aria-valuemin")).toBe("360");
    expect(resize.attributes("aria-valuemax")).toBe("640");
    expect(resize.attributes("aria-valuenow")).toBe("480");
    await resize.trigger("pointerdown", {
      button: 0,
      clientX: 600,
      pointerId: 1,
    });
    await resize.trigger("pointermove", { clientX: 500, pointerId: 1 });
    await resize.trigger("pointerup", { clientX: 500, pointerId: 1 });
    expect(resize.attributes("aria-valuenow")).toBe("580");
    await resize.trigger("keydown", { key: "Home" });
    expect(resize.attributes("aria-valuenow")).toBe("360");
    expect(layout.attributes("style")).toContain(
      "grid-template-columns: minmax(0, 1fr) 360px",
    );
    expect(dock.attributes("style")).toContain("width: 100%");
    await resize.trigger("keydown", { key: "End" });
    expect(resize.attributes("aria-valuenow")).toBe("640");
    await resize.trigger("keydown", { key: "ArrowRight" });
    expect(resize.attributes("aria-valuenow")).toBe("616");

    await pin.trigger("click");
    await flushPromises();
    expect(layout.attributes("data-analysis-layout")).toBe("overlay");
    expect(layout.attributes("style") ?? "").not.toContain(
      "grid-template-columns",
    );
    expect(dock.classes()).toContain("absolute");

    const close = wrapper.get('[data-testid="gnc-analysis-drawer-close"]');
    close.element.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    await flushPromises();
    expect(layout.attributes("data-analysis-layout")).toBe("closed");
    expect(document.activeElement).toBe(trigger.element);
    wrapper.unmount();
  });

  it("auto-opens Diagnose as an unpinned overlay and never offers pin at 1366px", async () => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1366,
    });
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset();
    await flushPromises();
    await wrapper.vm.$nextTick();

    const layout = wrapper.get('[data-testid="gnc-chart-analysis-layout"]');
    expect(layout.attributes("data-analysis-layout")).toBe("overlay");
    expect(
      wrapper.find('[data-testid="gnc-analysis-drawer-pin"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .get('[data-testid="gnc-analysis-dock"]')
        .attributes("data-drawer-pinned"),
    ).toBe("false");

    await wrapper.setProps({ activeWorkMode: "readiness" });
    await flushPromises();
    expect(layout.attributes("data-analysis-layout")).toBe("closed");
    wrapper.unmount();
  });

  it("reverses Arrow-key resize semantics under RTL logical anchoring", async () => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1920,
    });
    const { useI18n } = await import("@/i18n/useI18n");
    useI18n().setLocale("ar");
    const { wrapper } = await mountCanvasWithData();
    expect(
      wrapper.get('[data-testid="gnc-chart-tab-trajectory"]').text(),
    ).toBe("المسار ثلاثي الأبعاد");
    await wrapper
      .get('[data-testid="gnc-analysis-drawer-trigger"]')
      .trigger("click");
    const dock = wrapper.get('[data-testid="gnc-analysis-dock"]');
    expect(document.documentElement.dir).toBe("rtl");
    expect(dock.attributes("style")).toContain("direction: rtl");
    expect(dock.attributes("style")).toContain("inset-inline-end: 0");
    expect(dock.attributes("style")).toContain("inset-inline-start: auto");
    expect(
      dock.get('[data-testid="gnc-analysis-dock-scroll"]').classes(),
    ).toContain("block");
    const resize = wrapper.get('[data-testid="gnc-analysis-drawer-resize"]');
    expect(resize.attributes("aria-valuenow")).toBe("480");
    await resize.trigger("pointerdown", {
      button: 0,
      clientX: 500,
      pointerId: 1,
    });
    await resize.trigger("pointermove", { clientX: 600, pointerId: 1 });
    await resize.trigger("pointerup", { clientX: 600, pointerId: 1 });
    expect(resize.attributes("aria-valuenow")).toBe("580");
    await resize.trigger("keydown", { key: "Home" });
    expect(resize.attributes("aria-valuenow")).toBe("360");
    await resize.trigger("keydown", { key: "ArrowRight" });
    expect(resize.attributes("aria-valuenow")).toBe("384");
    await resize.trigger("keydown", { key: "ArrowLeft" });
    expect(resize.attributes("aria-valuenow")).toBe("360");
    wrapper.unmount();
    useI18n().setLocale("en");
  });

  it("preserves full chrome as long-form document flow without a canvas dock", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full" },
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset();
    await flushPromises();

    const layout = wrapper.find('[data-testid="gnc-chart-analysis-layout"]');
    expect(layout.attributes("data-analysis-layout")).toBe("document-flow");
    expect(layout.classes()).toContain("contents");
    expect(wrapper.find('[data-testid="gnc-analysis-dock"]').exists()).toBe(
      false,
    );
    expect(
      layout.find('[data-testid="gnc-engineering-event-strip"]').exists(),
    ).toBe(true);
    wrapper.unmount();
  });

  // The trajectory chart used to be two bare polylines: no apogee, no max-Q, no
  // stage event, and — the failure the operator trips over — nothing saying WHY
  // the no-control baseline stops far short of the guided run.
  it("marks flight landmarks and names why each series ends", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    const current = makeDataset({ nPoints: 12, apogeeM: 4200 });
    // `mapRunResponse` publishes the peak INDICES alongside the peak values;
    // the fixture builder omits them, so set them as the backend would.
    current.meta.apogeeIndex = 1;
    current.meta.maxQIndex = 3;
    current.meta.max_q_pa = 48000;
    current.meta.impactEvent = {
      kind: "target_intercept",
      t_s: 11,
      altitude_m: 12,
      reason: null,
    } as TelemetryDataset["meta"]["impactEvent"];
    const reference = makeDataset({ nPoints: 5, apogeeM: 900 });
    reference.meta.apogeeIndex = 1;
    reference.meta.impactEvent = {
      kind: "ground_impact",
      t_s: 4,
      altitude_m: 0,
      reason: "terrain collision",
    } as TelemetryDataset["meta"]["impactEvent"];
    lab.currentTrajectory = current;
    lab.referenceTrajectory = reference;
    await flushPromises();

    const trajectoryTraces = plotlyReact.mock.calls
      .map(
        (call: unknown[]) =>
          call[1] as Array<{
            meta?: {
              cursorDataset?: string;
              trajectoryLandmarks?: boolean;
              seriesEnd?: boolean;
            };
            text?: string[];
            hovertext?: string[];
            customdata?: number[];
          }>,
      )
      .filter((traces) =>
        traces?.some((trace) => trace?.meta?.seriesEnd === true),
      )
      .at(-1);
    expect(trajectoryTraces).toBeDefined();

    // Landmarks on the current path, labelled.
    const landmarkTrace = trajectoryTraces!.find(
      (trace) =>
        trace?.meta?.trajectoryLandmarks === true &&
        trace?.meta?.cursorDataset === "current",
    );
    expect(landmarkTrace?.text).toEqual(
      expect.arrayContaining(["Apogee", "Max-Q"]),
    );
    expect(landmarkTrace?.hovertext?.join(" ")).toContain("Apogee · 4200 m");

    // Both series state their own end reason — that is what turns the short
    // dashed baseline from "truncated data" into a comparison.
    const endTraces = trajectoryTraces!.filter(
      (trace) => trace?.meta?.seriesEnd === true,
    );
    expect(endTraces).toHaveLength(2);
    const currentEnd = endTraces.find(
      (trace) => trace.meta?.cursorDataset === "current",
    );
    const referenceEnd = endTraces.find(
      (trace) => trace.meta?.cursorDataset === "reference",
    );
    expect(currentEnd?.text).toEqual(["intercept"]);
    expect(referenceEnd?.text).toEqual(["impact"]);
    // The backend's free-text reason reaches the operator, not just the kind.
    expect(referenceEnd?.hovertext?.[0]).toContain("Ground impact");
    expect(referenceEnd?.hovertext?.[0]).toContain("terrain collision");

    wrapper.unmount();
  });

  it("draws no landmark for an unreliable run", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ nPoints: 12 });
    // apogee_m / max_q_pa are fabricated numerics when reliable === false.
    dataset.meta.reliable = false;
    lab.currentTrajectory = dataset;
    await flushPromises();

    const everyTrace = plotlyReact.mock.calls.flatMap(
      (call: unknown[]) =>
        (call[1] as Array<{ meta?: { trajectoryLandmarks?: boolean } }>) ?? [],
    );
    expect(
      everyTrace.some((trace) => trace?.meta?.trajectoryLandmarks === true),
    ).toBe(false);

    wrapper.unmount();
  });

  // J-GNC-UI-05 §5.9 — the diagnosis rail states onsets in seconds; before this
  // no chart carried a mark at the stated instant, so "which subsystem owns the
  // first actionable cause?" was unanswerable from the plots.
  it("draws every published onset on the time-series charts and on the flown path", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ nPoints: 24 });
    dataset.meta.subsystemHealth = {
      source: "derived_from_gnc_trace",
      nodes: [
        {
          subsystem: "navigation",
          status: "degraded",
          reason_code: "estimator_degraded",
          reason_text: "state estimate degraded",
          source: "gnc_trace.nav.health",
          sample_time_s: 4.701,
          causal_role: "candidate_cause",
          linked_chart_id: "nav-health",
          navigation_usable: true,
          navigation_state_valid: true,
          navigation_failure_reason: 0,
          navigation_failure_reason_name: "none",
          first_invalid_time_s: null,
          last_valid_time_s: 4.701,
          measurement_time_reference_s: 4.701,
          measurement_freshness: [],
        },
        {
          subsystem: "control",
          status: "degraded",
          reason_code: "control_saturation_sustained",
          reason_text: "controller demand limited",
          source: "gnc_trace.control.saturated",
          sample_time_s: 15.301,
          causal_role: "symptom",
          linked_chart_id: "control",
        },
      ],
    } as SubsystemHealthReportLite;
    lab.currentTrajectory = dataset;
    await flushPromises();

    // Every `t (s)` chart that plots a series carries a rule at BOTH onsets.
    // Empty charts are excluded on purpose: `drawNoSeries` forces a [0,1] axis
    // and strips markers, because a rule with no data to relate it to is noise.
    const timeSeriesLayouts = plotlyReact.mock.calls
      .filter((call) => (call[1] as unknown[])?.length > 0)
      .map(
        (call) =>
          call[2] as {
            xaxis?: { title?: { text?: string } };
            shapes?: Array<{ name?: string; x0?: number }>;
            annotations?: Array<{ text?: string; x?: number }>;
          },
      )
      .filter((layout) => layout?.xaxis?.title?.text === "t (s)");
    expect(timeSeriesLayouts.length).toBeGreaterThan(0);
    for (const layout of timeSeriesLayouts) {
      const onsetShapes = (layout.shapes ?? []).filter((shape) =>
        shape.name?.startsWith("__gnc_diagnosis_onset__"),
      );
      expect(onsetShapes.map((shape) => shape.x0)).toEqual([4.701, 15.301]);
    }

    // The rule is labelled with WHO owns it — a bare line would only say
    // "something happened here" (Rule #88).
    for (const layout of timeSeriesLayouts) {
      const label = (layout.annotations ?? []).find((annotation) =>
        annotation.text?.includes("4.701"),
      );
      expect(label?.text).toContain("Navigation");
    }

    // The range/altitude chart cannot take a `t` rule (x is distance), so the
    // instants are projected onto the flown path instead.
    const trajectoryCalls = plotlyReact.mock.calls.filter(
      (call: unknown[]) =>
        (call[2] as { xaxis?: { title?: { text?: string } } })?.xaxis?.title
          ?.text !== "t (s)" &&
        (call[1] as Array<{ meta?: { diagnosisOnsets?: boolean } }>)?.some(
          (trace) => trace?.meta?.diagnosisOnsets === true,
        ),
    );
    const trajectoryCall = trajectoryCalls.at(-1);
    expect(trajectoryCall).toBeDefined();
    const onsetTrace = (
      trajectoryCall?.[1] as Array<{
        meta?: { diagnosisOnsets?: boolean };
        customdata?: number[];
        text?: string[];
        x?: number[];
      }>
    ).find((trace) => trace?.meta?.diagnosisOnsets === true);
    expect(onsetTrace?.customdata).toEqual([4.701, 15.301]);
    expect(onsetTrace?.text?.[0]).toContain("Navigation");
    // Projected onto real samples, never a silent origin.
    expect(onsetTrace?.x?.every((value) => Number.isFinite(value))).toBe(true);

    wrapper.unmount();
  });

  it("shows the time on the trajectory hover so a point can be tied to a stated onset", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ nPoints: 12 });
    lab.referenceTrajectory = makeDataset({ nPoints: 12 });
    await flushPromises();

    const trajectoryTraces = plotlyReact.mock.calls
      .map(
        (call: unknown[]) =>
          call[1] as Array<{ meta?: { cursorDataset?: string } }>,
      )
      .filter((traces) =>
        traces?.some((trace) => trace?.meta?.cursorDataset === "current"),
      )
      .at(-1);
    const lineTraces = (
      trajectoryTraces as Array<{
        mode?: string;
        meta?: { cursorDataset?: string };
        hovertemplate?: string;
      }>
    ).filter((trace) => trace?.meta?.cursorDataset && trace?.mode === "lines");
    expect(lineTraces.length).toBe(2);
    for (const trace of lineTraces) {
      expect(trace.hovertemplate).toContain("t=%{customdata:.3f} s");
    }

    wrapper.unmount();
  });

  it("pins the shared cursor from the rail's onset without navigating away", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ nPoints: 24 });
    dataset.meta.subsystemHealth = {
      source: "derived_from_gnc_trace",
      nodes: [
        {
          subsystem: "navigation",
          status: "degraded",
          reason_code: "estimator_degraded",
          reason_text: "state estimate degraded",
          source: "gnc_trace.nav.health",
          sample_time_s: 4.701,
          causal_role: "candidate_cause",
          linked_chart_id: null,
          navigation_usable: true,
          navigation_state_valid: true,
          navigation_failure_reason: 0,
          navigation_failure_reason_name: "none",
          first_invalid_time_s: null,
          last_valid_time_s: 4.701,
          measurement_time_reference_s: 4.701,
          measurement_freshness: [],
        },
      ],
    } as SubsystemHealthReportLite;
    lab.currentTrajectory = dataset;
    await flushPromises();

    const focusBefore = wrapper
      .find('[data-testid="gnc-chart-focus-workspace"]')
      .exists();
    await wrapper
      .get('[data-subsystem="navigation"] [data-testid="gnc-subsystem-onset"]')
      .trigger("click");
    await flushPromises();

    // The cursor moved: the moment inspector now reports the pinned instant.
    expect(wrapper.text()).toContain("4.701");
    // …and the operator was NOT thrown into a focused chart.
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(focusBefore);
    // The rail marks the finding whose instant every chart is now showing.
    expect(
      wrapper
        .get(
          '[data-subsystem="navigation"] [data-testid="gnc-subsystem-onset"]',
        )
        .attributes("aria-pressed"),
    ).toBe("true");

    wrapper.unmount();
  });

  it("places diagnosis first in the analysis dock and pins its exact onset before opening evidence", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ nPoints: 6 });
    const subsystemHealth: SubsystemHealthReportLite = {
      source: "derived_from_gnc_trace",
      nodes: [
        {
          subsystem: "control",
          status: "degraded",
          reason_code: "control_saturation_sustained",
          reason_text: "saturated 3/6 ticks",
          source: "gnc_trace.control.saturated",
          sample_time_s: 4.5,
          causal_role: "symptom",
          linked_chart_id: "control",
        },
        {
          subsystem: "allocation",
          status: "ok",
          reason_code: "allocation_nominal",
          reason_text: "no saturation across 6 allocation cycles",
          source: "gnc_trace.allocator_saturated",
          sample_time_s: null,
          causal_role: "not_isolated",
          linked_chart_id: "actuator-trace",
        },
      ],
    };
    dataset.meta.subsystemHealth = subsystemHealth;
    lab.currentTrajectory = dataset;
    await flushPromises();

    expect(
      wrapper
        .find('[data-testid="gnc-decision-context"]')
        .find('[data-testid="gnc-subsystem-health-chain"]')
        .exists(),
    ).toBe(false);
    const dockScroll = wrapper.get('[data-testid="gnc-analysis-dock-scroll"]');
    expect(
      (dockScroll.element.firstElementChild as HTMLElement)?.dataset.testid,
    ).toBe("gnc-subsystem-health-chain");
    expect(
      wrapper.get('[data-testid="gnc-analysis-dock-causal-summary"]').text(),
    ).toContain("1 finding");
    for (const testId of [
      "gnc-analysis-dock-title",
      "gnc-analysis-dock-causal-summary",
      "gnc-analysis-dock-action",
    ]) {
      expect(wrapper.get(`[data-testid="${testId}"]`).classes()).toContain(
        "text-xs",
      );
    }

    await dockScroll
      .get(
        '[data-subsystem="control"] [data-testid="gnc-subsystem-open-evidence"]',
      )
      .trigger("click");
    await flushPromises();
    expect(
      wrapper
        .get('[data-testid="gnc-chart-focus-workspace"]')
        .attributes("data-chart-id"),
    ).toBe("control");
    await wrapper.get('[data-testid="gnc-chart-focus-close"]').trigger("click");
    await flushPromises();
    expect(
      wrapper.get('[data-testid="gnc-dock-pinned-summary"]').text(),
    ).toContain("4.500");
    wrapper.unmount();
  });

  it("selects an event through the existing pin/inspector path and clears on Release", async () => {
    const { wrapper, lab, dataset } = await mountCanvasWithData();
    dataset.meta.maxQIndex = 2;
    dataset.meta.max_q_pa = 64_200;
    dataset.samples[2]!.q = 60_000;
    lab.currentTrajectory = {
      ...dataset,
      samples: [...dataset.samples],
      meta: { ...dataset.meta },
    };
    await flushPromises();

    const maxQ = wrapper.find('[data-event-id="max-q"]');
    expect(maxQ.exists()).toBe(true);
    await maxQ.trigger("mouseenter");
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );

    await maxQ.trigger("click");
    await flushCursorVisuals();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-aero"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 2.000 s");
    expect(
      wrapper.find('[data-event-id="max-q"]').attributes("aria-pressed"),
    ).toBe("true");

    await wrapper.find('[data-testid="gnc-moment-release"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-event-id="max-q"]').attributes("aria-pressed"),
    ).toBe("false");
    wrapper.unmount();
  });

  it("resolves all four explanation evidence links through chart definitions without losing the pin", async () => {
    const { wrapper, lab, dataset } = await mountCanvasWithData();
    dataset.meta.maxQIndex = 1;
    dataset.meta.max_q_pa = 32_400;
    dataset.samples[1]!.q = 30_000;
    dataset.samples[1]!.g = 3.25;
    lab.currentRunSidecars = {
      gLoad: {
        g_load_max_configured: 8,
        peak_g_load: 7.5,
        peak_time_s: 1.25,
        violated: false,
      },
      envelope: {
        max_q_pa_configured: 40_000,
        peak_q_pa: 32_400,
        geofence_max_range_m_configured: 0,
        peak_range_m: 0,
        geofence_max_altitude_m_configured: 0,
        peak_altitude_m: 0,
        geofence_lateral_bound_m_configured: 0,
        peak_lateral_m: 0,
        violated: false,
        violation_reason: "",
      },
    };
    lab.currentTrajectory = {
      ...dataset,
      samples: [...dataset.samples],
      meta: { ...dataset.meta },
    };
    await flushPromises();
    await wrapper.find('[data-event-id="max-q"]').trigger("click");
    await flushCursorVisuals();

    const inspector = wrapper.find('[data-testid="gnc-moment-inspector"]');
    expect(
      inspector.find('[data-testid="gnc-moment-explanation"]').exists(),
    ).toBe(true);
    expect(inspector.text()).toContain("Backend-authored limit for this run");
    const pinnedText = "t = 1.000 s";
    expect(inspector.text()).toContain(pinnedText);

    const evidenceCases = [
      ["range-altitude", "overview"],
      ["accel", "overview"],
      ["environment", "aero"],
      ["fins", "gnc"],
    ] as const;
    for (const [chartId, page] of evidenceCases) {
      await wrapper.find(`[data-evidence-chart="${chartId}"]`).trigger("click");
      await flushPromises();
      expect(
        wrapper
          .find(`[data-testid="gnc-chart-tab-${page}"]`)
          .attributes("aria-selected"),
      ).toBe("true");
      expect(document.activeElement).toBe(
        wrapper.find(`[data-testid="gnc-chart-focus-${chartId}"]`).element,
      );
      expect(
        wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
      ).toContain(pinnedText);
    }
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(false);
    wrapper.unmount();
  });

  it("renders all eight direct tabs and selects a non-adjacent page in one click", async () => {
    const { wrapper } = await mountCanvasWithData();
    const pages = [
      "reference",
      "overview",
      "trajectory",
      "gnc",
      "diag",
      "aero",
      "terminal",
      "sensor",
    ];
    for (const page of pages) {
      expect(
        wrapper.find(`[data-testid="gnc-chart-tab-${page}"]`).exists(),
      ).toBe(true);
    }
    expect(
      wrapper.get('[data-testid="gnc-chart-tab-trajectory"]').text(),
    ).toBe("3D Path");
    expect(wrapper.find('[data-testid="gnc-chart-next-page"]').exists()).toBe(
      false,
    );

    await wrapper
      .find('[data-testid="gnc-chart-tab-terminal"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-terminal"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(
      (
        wrapper.find('[data-plotly-host="gnc-live-los-rate"]').element
          .parentElement as HTMLElement
      ).style.display,
    ).not.toBe("none");
    wrapper.unmount();
  });

  it("supports ArrowLeft/ArrowRight plus Home/End with focus following selection", async () => {
    const { wrapper } = await mountCanvasWithData();
    // J-GNC-NAV-COLLAPSE — the strip is the CONTENT of the active work mode, so
    // the preset's own pages lead the row and the rest follow after a divider.
    // Every page is still one click away; only emphasis and order changed.
    // Roving traversal must follow VISUAL order (ARIA), so this is the order
    // Arrow/Home/End walk. Default mode here is `readiness`.
    expect(
      wrapper
        .findAll('[data-testid^="gnc-chart-tab-"]')
        .map((tab) => tab.attributes("data-testid")),
    ).toEqual([
      "gnc-chart-tab-overview",
      "gnc-chart-tab-diag",
      "gnc-chart-tab-aero",
      "gnc-chart-tab-reference",
      "gnc-chart-tab-trajectory",
      "gnc-chart-tab-gnc",
      "gnc-chart-tab-terminal",
      "gnc-chart-tab-sensor",
    ]);
    expect(
      wrapper.find('[data-testid="gnc-chart-tabs-divider"]').exists(),
    ).toBe(true);
    for (const page of ["overview", "diag", "aero"]) {
      expect(
        wrapper
          .find(`[data-testid="gnc-chart-tab-${page}"]`)
          .attributes("data-preset-page"),
      ).toBe("true");
    }
    for (const page of [
      "reference",
      "trajectory",
      "gnc",
      "terminal",
      "sensor",
    ]) {
      expect(
        wrapper
          .find(`[data-testid="gnc-chart-tab-${page}"]`)
          .attributes("data-preset-page"),
      ).toBe("false");
    }

    const overview = wrapper.find('[data-testid="gnc-chart-tab-overview"]');
    (overview.element as HTMLElement).focus();

    await overview.trigger("keydown", { key: "ArrowRight" });
    await wrapper.vm.$nextTick();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-diag"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(document.activeElement).toBe(
      wrapper.find('[data-testid="gnc-chart-tab-diag"]').element,
    );

    await wrapper
      .find('[data-testid="gnc-chart-tab-diag"]')
      .trigger("keydown", { key: "End" });
    await wrapper.vm.$nextTick();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-sensor"]')
        .attributes("aria-selected"),
    ).toBe("true");

    await wrapper
      .find('[data-testid="gnc-chart-tab-sensor"]')
      .trigger("keydown", { key: "Home" });
    await wrapper.vm.$nextTick();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-overview"]')
        .attributes("aria-selected"),
    ).toBe("true");

    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("keydown", {
        key: "ArrowLeft",
      });
    await wrapper.vm.$nextTick();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-sensor"]')
        .attributes("aria-selected"),
    ).toBe("true");
    wrapper.unmount();
  });

  it("provides one accessible focus action for every registered chart host", async () => {
    const { wrapper } = await mountCanvasWithData();
    const focusActions = wrapper.findAll('[data-testid^="gnc-chart-focus-"]');
    expect(focusActions).toHaveLength(29);
    for (const action of focusActions) {
      expect(action.attributes("aria-label")).toContain("Focus chart");
    }
    wrapper.unmount();
  });

  // J-GNC-FAULT-CHIP — the fault card is a sibling of the advisories and
  // run-end-state chips inside an `items-center … overflow-hidden` row. A
  // multi-line block there drove the row past chip height (reading as a popover
  // covering its neighbours) and silently clipped whatever overflowed.
  it("keeps the fault card at chip height and drops zero-valued counters", async () => {
    const { wrapper } = await mountCanvasWithData();
    const lab = useGncLiveComparison();

    // A run that injected NOTHING must not wear the amber warning skin and
    // must not enumerate seven zeros (Rule #102 — no claim beyond the data).
    lab.currentRunResponse = {
      fault_injection: {
        armed_count: 0,
        triggered_count: 0,
        connected_count: 0,
        no_effect_count: 0,
        unknown_count: 0,
        suppressed_count: 0,
        overridden_count: 0,
        entries: [],
      },
    } as never;
    await flushPromises();

    const clearCard = wrapper.get('[data-section="fault-injection-result"]');
    expect(clearCard.attributes("data-fault-tone")).toBe("clear");
    expect(clearCard.classes()).toContain("h-7");
    expect(clearCard.classes()).not.toContain("bg-amber-500/10");
    expect(wrapper.get('[data-testid="fault-report-summary"]').text()).toBe(
      "No fault injection",
    );
    expect(wrapper.find('[data-testid="fault-report-entries"]').exists()).toBe(
      false,
    );

    // An armed run keeps the amber skin, lists only the non-zero counters, and
    // parks the per-fault detail behind an explicit disclosure.
    lab.currentRunResponse = {
      fault_injection: {
        armed_count: 2,
        triggered_count: 1,
        connected_count: 0,
        no_effect_count: 0,
        unknown_count: 0,
        suppressed_count: 0,
        overridden_count: 0,
        entries: [
          {
            path: "sensors.imu.gyro_bias",
            effect_status: "not_triggered",
            window_entered: false,
            fired: false,
            consumed: false,
            state_changed: false,
            trajectory_changed: null,
          },
        ],
      },
    } as never;
    await flushPromises();

    const armedCard = wrapper.get('[data-section="fault-injection-result"]');
    expect(armedCard.attributes("data-fault-tone")).toBe("armed");
    expect(armedCard.classes()).toContain("h-7");
    expect(armedCard.classes()).toContain("bg-amber-500/10");
    const summary = wrapper.get('[data-testid="fault-report-summary"]').text();
    expect(summary).toBe("2 armed · 1 triggered");
    for (const dropped of [
      "connected",
      "suppressed",
      "overridden",
      "unknown",
    ]) {
      expect(summary).not.toContain(dropped);
    }
    // Detail is available, but closed until the operator asks for it.
    const details = wrapper.get('[data-testid="fault-report-entries"]');
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    expect(details.get("summary").text()).toBe("1 faults");
    wrapper.unmount();
  });

  it("preserves the exact 29-chart inventory and all eight pages across Charts and Data", async () => {
    const { wrapper, lab, dataset } = await mountCanvasWithData();
    const referenceBefore = lab.referenceTrajectory;
    const currentBefore = lab.currentTrajectory;
    const expectedChartIds = [
      "range-altitude",
      "trajectory-3d",
      "accel",
      "attitude",
      "omega",
      "fins",
      "guidance",
      "control",
      "actuator-trace",
      "nav-health",
      "controller-diag",
      "margins",
      "environment",
      "aero-coeff",
      "body-loads",
      "los-rate",
      "zem",
      "tgo",
      "closing",
      "min-range",
      "los-rejections",
      "program-timeline",
      "seeker-los",
      "target-accel",
      "sensor-actuator",
      "seeker-gate",
      "mission-reference-channel",
      "mission-runtime-lateral",
      "mission-runtime-control",
    ].sort();
    const pages = [
      "reference",
      "overview",
      "trajectory",
      "gnc",
      "diag",
      "aero",
      "terminal",
      "sensor",
    ] as const;
    const representativeCharts = {
      reference: "mission-reference-channel",
      overview: "range-altitude",
      trajectory: "trajectory-3d",
      gnc: "guidance",
      diag: "nav-health",
      aero: "environment",
      terminal: "los-rate",
      sensor: "seeker-los",
    } as const;

    expect(
      wrapper
        .findAll('[data-testid^="gnc-chart-focus-"]')
        .map((action) =>
          action.attributes("data-testid")!.replace("gnc-chart-focus-", ""),
        )
        .sort(),
    ).toEqual(expectedChartIds);
    for (const page of pages) {
      expect(
        wrapper.find(`[data-testid="gnc-chart-tab-${page}"]`).exists(),
      ).toBe(true);
      await wrapper
        .find(`[data-testid="gnc-chart-tab-${page}"]`)
        .trigger("click");
      await wrapper
        .find(`[data-testid="gnc-chart-focus-${representativeCharts[page]}"]`)
        .trigger("click");
      await flushPromises();
      expect(
        wrapper
          .find('[data-testid="gnc-chart-focus-workspace"]')
          .attributes("data-chart-id"),
      ).toBe(representativeCharts[page]);
      await wrapper
        .find('[data-testid="gnc-chart-focus-close"]')
        .trigger("click");
      await flushPromises();
    }

    await wrapper.find('[data-testid="gnc-display-data"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-section="gnc-result-data"]').exists()).toBe(
      true,
    );
    await wrapper.find('[data-testid="gnc-display-charts"]').trigger("click");
    await flushPromises();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-sensor"]')
        .attributes("aria-selected"),
    ).toBe("true");
    expect(lab.referenceTrajectory).toBe(referenceBefore);
    expect(lab.currentTrajectory).toBe(currentBefore);

    for (const sample of dataset.samples) {
      sample.north_m = undefined;
      sample.east_m = undefined;
    }
    for (const sample of lab.referenceTrajectory?.samples ?? []) {
      sample.north_m = undefined;
      sample.east_m = undefined;
    }
    await wrapper
      .find('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-trajectory-3d"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-plotly-host="gnc-live-3d-trajectory"]').exists(),
    ).toBe(true);
    const trajectoryHost = wrapper.find(
      '[data-plotly-host="gnc-live-3d-trajectory"]',
    ).element;
    const unavailableCall = plotlyReact.mock.calls
      .filter((call) => call[0] === trajectoryHost)
      .at(-1);
    expect(unavailableCall?.[1]).toEqual([]);
    expect(unavailableCall?.[2]).toEqual(
      expect.objectContaining({
        annotations: expect.arrayContaining([
          expect.objectContaining({ text: "No trace series" }),
        ]),
      }),
    );
    wrapper.unmount();
  });

  it("opens the selected chart, exposes Zoom/Pan/Reset, and preserves run data", async () => {
    const { wrapper, lab, dataset } = await mountCanvasWithData();
    const beforeReference = lab.referenceTrajectory;
    await wrapper
      .find('[data-testid="gnc-chart-focus-accel"]')
      .trigger("click");
    await flushPromises();

    const workspace = wrapper.find('[data-testid="gnc-chart-focus-workspace"]');
    expect(workspace.attributes("data-chart-id")).toBe("accel");
    const focusTitle = wrapper.find('[data-testid="gnc-chart-focus-title"]');
    expect(focusTitle.text()).toContain("Acceleration — g-load over time");
    expect(focusTitle.classes()).toContain("break-words");
    expect(focusTitle.classes()).not.toContain("truncate");
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tool-zoom"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(document.activeElement).toBe(
      wrapper.find('[data-testid="gnc-chart-tool-zoom"]').element,
    );

    plotlyRelayout.mockClear();
    await wrapper.find('[data-testid="gnc-chart-tool-pan"]').trigger("click");
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tool-pan"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(plotlyRelayout).toHaveBeenCalledWith(expect.anything(), {
      dragmode: "pan",
    });

    await wrapper.find('[data-testid="gnc-chart-tool-zoom"]').trigger("click");
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tool-zoom"]')
        .attributes("aria-pressed"),
    ).toBe("true");
    expect(plotlyRelayout).toHaveBeenLastCalledWith(expect.anything(), {
      dragmode: "zoom",
    });

    await wrapper.find('[data-testid="gnc-chart-tool-reset"]').trigger("click");
    expect(plotlyRelayout).toHaveBeenLastCalledWith(
      expect.anything(),
      expect.objectContaining({
        "xaxis.autorange": true,
        "yaxis.autorange": true,
      }),
    );
    expect(plotlyResize).toHaveBeenCalled();
    expect(lab.currentTrajectory).toBe(dataset);
    expect(lab.referenceTrajectory).toBe(beforeReference);
    wrapper.unmount();
  });

  it("adds a second 2D chart as a same-frame focused subplot, not a separate card", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();
    await wrapper
      .find('[data-testid="gnc-chart-focus-range-altitude"]')
      .trigger("click");
    await flushPromises();
    const focusedHost = wrapper.find(
      '[data-plotly-host="gnc-live-focused-chart"]',
    ).element as HTMLElement & {
      data?: Array<{ name?: string; xaxis?: string; yaxis?: string }>;
      layout?: Record<string, unknown>;
    };

    plotlyReact.mockClear();
    await wrapper
      .find<HTMLSelectElement>('[data-testid="gnc-focus-layer-select"]')
      .setValue("accel");
    await flushPromises();

    expect(
      wrapper.findAll('[data-plotly-host="gnc-live-focused-chart"]'),
    ).toHaveLength(1);
    expect(plotlyReact).toHaveBeenLastCalledWith(
      focusedHost,
      expect.any(Array),
      expect.objectContaining({
        xaxis2: expect.objectContaining({ anchor: "y2" }),
        yaxis2: expect.objectContaining({
          anchor: "x2",
          domain: expect.any(Array),
        }),
      }),
      expect.any(Object),
    );
    expect(focusedHost.layout?.xaxis2).toEqual(
      expect.objectContaining({ anchor: "y2" }),
    );
    expect(focusedHost.layout?.yaxis2).toEqual(
      expect.objectContaining({ anchor: "x2" }),
    );
    expect(focusedHost.data?.some((trace) => trace.yaxis === "y2")).toBe(true);
    expect(
      wrapper.find('[data-testid="gnc-focus-layer-chip"]').text(),
    ).toContain("Acceleration");

    await wrapper.find('[data-testid="gnc-focus-layer-chip"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-focus-layer-chip"]').exists()).toBe(
      false,
    );
    wrapper.unmount();
  });

  it("purges a delayed focused render when focus closes before Plotly resolves", async () => {
    const originalReact = plotlyReact.getMockImplementation();
    if (!originalReact) throw new Error("Plotly react mock is unavailable");
    let releaseFocusedDraw!: () => void;
    let reportFocusedDrawStarted!: () => void;
    const focusedDrawStarted = new Promise<void>((resolve) => {
      reportFocusedDrawStarted = resolve;
    });
    const focusedDrawGate = new Promise<void>((resolve) => {
      releaseFocusedDraw = resolve;
    });
    let delayed = false;
    plotlyReact.mockImplementation(async (...args: unknown[]) => {
      const host = args[0] as HTMLElement;
      if (!delayed && host.dataset.plotlyHost === "gnc-live-focused-chart") {
        delayed = true;
        reportFocusedDrawStarted();
        await focusedDrawGate;
      }
      await originalReact(...args);
    });

    const { wrapper } = await mountCanvasWithData();
    try {
      const openPromise = wrapper
        .find('[data-testid="gnc-chart-focus-accel"]')
        .trigger("click");
      await focusedDrawStarted;
      const staleFocusedHost = wrapper.get(
        '[data-plotly-host="gnc-live-focused-chart"]',
      ).element as HTMLElement & { data?: unknown[] };

      await wrapper
        .find('[data-testid="gnc-chart-focus-close"]')
        .trigger("click");
      releaseFocusedDraw();
      await openPromise;
      await flushPromises();
      await wrapper.vm.$nextTick();
      await flushPromises();

      expect(
        wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
      ).toBe(false);
      expect(staleFocusedHost.data).toBeUndefined();
      expect(plotlyPurge).toHaveBeenCalledWith(staleFocusedHost);
      const surface = wrapper.get(
        '[data-rule94-surface="gnc-live-comparison"]',
      );
      const declaredRoots = Number(
        surface.attributes("data-plotly-live-roots"),
      );
      const actualRoots = wrapper.findAll("[data-plotly-host]").filter(
        (host) =>
          (
            host.element as HTMLElement & {
              data?: unknown[];
            }
          ).data !== undefined,
      ).length;
      expect(declaredRoots).toBe(actualRoots);
    } finally {
      releaseFocusedDraw();
      wrapper.unmount();
      plotlyReact.mockImplementation(originalReact);
    }
  });

  it("resets all 3D scene axes and Close preserves the selected page", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-tab-terminal"]')
      .trigger("click");
    await flushPromises();
    await wrapper
      .find('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    const focusTrigger = wrapper.find(
      '[data-testid="gnc-chart-focus-trajectory-3d"]',
    );
    (focusTrigger.element as HTMLElement).focus();
    await focusTrigger.trigger("click");
    await flushPromises();

    plotlyRelayout.mockClear();
    await wrapper.find('[data-testid="gnc-chart-tool-reset"]').trigger("click");
    expect(plotlyRelayout).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        "scene.xaxis.autorange": true,
        "scene.yaxis.autorange": true,
        "scene.zaxis.autorange": true,
      }),
    );
    plotlyResize.mockClear();
    await wrapper
      .find('[data-testid="gnc-chart-focus-close"]')
      .trigger("click");
    await flushPromises();
    expect(plotlyResize).not.toHaveBeenCalled();
    await flushCursorVisuals();
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(false);
    expect(document.activeElement).toBe(focusTrigger.element);
    expect(plotlyResize).toHaveBeenCalled();
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-trajectory"]')
        .attributes("aria-selected"),
    ).toBe("true");
    wrapper.unmount();
  });

  it("contains keyboard focus inside focused inspection", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-focus-accel"]')
      .trigger("click");
    await flushPromises();
    const zoom = wrapper.find('[data-testid="gnc-chart-tool-zoom"]');
    const close = wrapper.find('[data-testid="gnc-chart-focus-close"]');

    (close.element as HTMLElement).focus();
    window.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Tab", bubbles: true }),
    );
    expect(document.activeElement).toBe(zoom.element);

    (zoom.element as HTMLElement).focus();
    window.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Tab",
        shiftKey: true,
        bubbles: true,
      }),
    );
    expect(document.activeElement).toBe(close.element);
    wrapper.unmount();
  });

  it("Escape exits focus without changing the active chart page", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper.find('[data-testid="gnc-chart-tab-aero"]').trigger("click");
    await flushPromises();
    await wrapper
      .find('[data-testid="gnc-chart-focus-aero-coeff"]')
      .trigger("click");
    await flushPromises();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushPromises();

    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-aero"]')
        .attributes("aria-selected"),
    ).toBe("true");
    wrapper.unmount();
  });

  it("links hover across visible charts and keeps each non-uniform grid honest", async () => {
    const { wrapper, lab } = await mountCanvasWithData();
    lab.currentTrajectory = makeDataset({ nPoints: 3 });
    lab.referenceTrajectory = makeDataset({ nPoints: 3 });
    [0, 1.7, 4.2].forEach((timeS, index) => {
      lab.currentTrajectory!.samples[index]!.t = timeS;
    });
    [0, 2.9, 5.1].forEach((timeS, index) => {
      lab.referenceTrajectory!.samples[index]!.t = timeS;
    });
    const currentBeforeInspection = structuredClone(lab.currentTrajectory);
    const referenceBeforeInspection = structuredClone(lab.referenceTrajectory);
    await flushPromises();

    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();

    const accelHost = wrapper.find(
      '[data-plotly-host="gnc-live-accel"]',
    ).element;
    await vi.waitFor(() => {
      expect(plotlyListenerCount(accelHost, "plotly_hover")).toBe(1);
    });
    emitPlotly(accelHost, "plotly_hover", { points: [{ x: 2.8 }] });
    await flushCursorVisuals();

    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );

    await vi.waitFor(() => {
      const accelShapes = (
        accelHost as unknown as { layout: { shapes: Array<{ name?: string }> } }
      ).layout.shapes;
      expect(
        accelShapes.some((shape) => shape.name === "__gnc_linked_cursor__"),
      ).toBe(true);
    });
    await vi.waitFor(() => {
      expect(plotlyAddTraces).toHaveBeenCalled();
    });
    const addedMarkers = plotlyAddTraces.mock.calls.flatMap(
      (call) => call[1] as Array<Record<string, unknown>>,
    );
    expect(addedMarkers).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ hoverinfo: "skip", showlegend: false }),
      ]),
    );
    expect(addedMarkers.some((trace) => trace.type === "scatter")).toBe(true);
    expect(addedMarkers.some((trace) => trace.type === "scatter3d")).toBe(false);
    expect(lab.currentTrajectory).toEqual(currentBeforeInspection);
    expect(lab.referenceTrajectory).toEqual(referenceBeforeInspection);

    emitPlotly(accelHost, "plotly_unhover");
    await flushCursorVisuals();
    await vi.waitFor(() => {
      expect(
        wrapper.find('[data-testid="gnc-moment-inspector"]').exists(),
      ).toBe(false);
      expect(
        (
          accelHost as unknown as {
            layout: { shapes: Array<{ name?: string }> };
          }
        ).layout.shapes.some((shape) => shape.name === "__gnc_linked_cursor__"),
      ).toBe(false);
    });

    emitPlotly(accelHost, "plotly_click", { points: [{ x: 2.8 }] });
    await flushCursorVisuals();
    const inspector = wrapper.find('[data-testid="gnc-moment-inspector"]');
    expect(inspector.exists()).toBe(true);
    expect(inspector.text()).toContain("t = 2.800 s");
    expect(inspector.findAll("[data-moment-metric]")).toHaveLength(9);
    expect(inspector.find('[data-moment-metric="mach"]').text()).toContain("—");
    expect(
      inspector.find('[data-moment-metric="finDeflection"]').text(),
    ).toContain("—");
    expect(
      wrapper.find('[data-testid="gnc-moment-provenance"]').text(),
    ).toContain("1.700 s");
    expect(
      wrapper.find('[data-testid="gnc-moment-provenance"]').text(),
    ).toContain("2.900 s");

    await wrapper.find('[data-testid="gnc-moment-release"]').trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );
    wrapper.unmount();
  });

  it("resolves trajectory time from its source point, never the spatial x coordinate", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();
    const rangeHost = wrapper.find(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element;
    emitPlotly(rangeHost, "plotly_click", {
      points: [
        {
          x: 999,
          pointIndex: 1,
          data: { meta: { cursorDataset: "current" } },
        },
      ],
    });
    await flushCursorVisuals();

    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 1.000 s");
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).not.toContain("t = 999.000 s");

    await wrapper.find('[data-testid="gnc-moment-release"]').trigger("click");
    await wrapper
      .find('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    await flushPromises();
    const trajectory3dHost = wrapper.find(
      '[data-plotly-host="gnc-live-3d-trajectory"]',
    ).element;
    emitPlotly(trajectory3dHost, "plotly_click", {
      points: [
        {
          x: 777,
          pointIndex: 2,
          data: { meta: { cursorDataset: "current" } },
        },
      ],
    });
    await flushCursorVisuals();
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 2.000 s");
    wrapper.unmount();
  });

  it("does not manufacture 2D or 3D cursor markers from missing horizontal coordinates", async () => {
    const { wrapper, dataset } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();
    const selected = dataset.samples[1]!;
    selected.alt = 4200;
    selected.north_m = undefined;
    selected.east_m = undefined;
    plotlyAddTraces.mockClear();

    const accelHost = wrapper.find(
      '[data-plotly-host="gnc-live-accel"]',
    ).element;
    await vi.waitFor(() => {
      expect(plotlyListenerCount(accelHost, "plotly_hover")).toBe(1);
    });
    emitPlotly(accelHost, "plotly_hover", { points: [{ x: selected.t }] });
    await flushCursorVisuals();

    await vi.waitFor(() => {
      const accelShapes = (
        accelHost as unknown as {
          layout: { shapes: Array<{ name?: string }> };
        }
      ).layout.shapes;
      expect(
        accelShapes.some((shape) => shape.name === "__gnc_linked_cursor__"),
      ).toBe(true);
    });
    const addedMarkers = plotlyAddTraces.mock.calls.flatMap(
      (call) => call[1] as Array<{ name?: string; type?: string }>,
    );
    expect(
      addedMarkers.some((trace) => trace.name === "linked cursor current"),
    ).toBe(false);
    expect(
      addedMarkers.filter(
        (trace) =>
          trace.name === "linked cursor current" &&
          (trace.type === "scatter" || trace.type === "scatter3d"),
      ),
    ).toHaveLength(0);
    wrapper.unmount();
  });

  it("builds interval analysis only from deliberate range-mode clicks", async () => {
    const { wrapper, lab, dataset } = await mountCanvasWithData();
    dataset.samples.forEach((sample, index) => {
      sample.g = 2 + index * 2;
      sample.q = 1000 * (2 + index * 2);
    });
    lab.currentRunSidecars = {
      gLoad: {
        g_load_max_configured: 4,
        peak_g_load: 6,
        peak_time_s: 2,
        violated: false,
      },
      envelope: {
        max_q_pa_configured: 4000,
        peak_q_pa: 6000,
        geofence_max_range_m_configured: 0,
        peak_range_m: 0,
        geofence_max_altitude_m_configured: 0,
        peak_altitude_m: 0,
        geofence_lateral_bound_m_configured: 0,
        peak_lateral_m: 0,
        violated: false,
        violation_reason: "",
      },
    };
    await flushPromises();

    const rangeHost = wrapper.find(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element;
    emitPlotly(rangeHost, "plotly_hover", {
      points: [{ pointIndex: 1, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushCursorVisuals();
    expect(
      wrapper
        .find('[data-testid="gnc-interval-analysis-results-dock"]')
        .exists(),
    ).toBe(false);

    await wrapper
      .find('[data-testid="gnc-range-analysis-toggle-dock"]')
      .trigger("click");
    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 0, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushPromises();
    expect(
      wrapper
        .find('[data-testid="gnc-interval-analysis-results-dock"]')
        .exists(),
    ).toBe(false);

    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 2, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushCursorVisuals();
    const interval = wrapper.find(
      '[data-testid="gnc-interval-analysis-results-dock"]',
    );
    expect(interval.exists()).toBe(true);
    expect(interval.text()).toContain("0.000 → 2.000 s");
    expect(
      wrapper.find('[data-testid="gnc-interval-dock-tabs"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="gnc-interval-dock-panel-summary"]').exists(),
    ).toBe(true);

    await wrapper
      .find('[data-testid="gnc-interval-dock-tab-metrics"]')
      .trigger("click");
    const metrics = wrapper.find(
      '[data-testid="gnc-interval-dock-panel-metrics"]',
    );
    expect(metrics.findAll("[data-interval-metric-dock]")).toHaveLength(7);
    expect(
      metrics.find('[data-interval-metric-dock="finDeflection"]').exists(),
    ).toBe(true);
    expect(metrics.text()).toContain("published-sample mean");

    await wrapper
      .find('[data-testid="gnc-interval-dock-tab-limits"]')
      .trigger("click");
    const limits = wrapper.find(
      '[data-testid="gnc-interval-dock-panel-limits"]',
    );
    expect(limits.find('[data-interval-limit-dock="gLoad"]').exists()).toBe(
      true,
    );
    expect(
      limits.find('[data-interval-limit-dock="dynamicPressure"]').exists(),
    ).toBe(true);
    expect(limits.text()).toContain("exceed");

    await wrapper
      .find('[data-testid="gnc-interval-dock-tab-phases"]')
      .trigger("click");
    expect(
      wrapper.find('[data-testid="gnc-interval-dock-panel-phases"]').text(),
    ).toContain("No published phase transitions");
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );
    wrapper.unmount();
  });

  it("clears an active interval before releasing a pinned moment on Escape", async () => {
    const { wrapper } = await mountCanvasWithData();
    const rangeHost = wrapper.find(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element;

    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 1, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushCursorVisuals();
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      true,
    );

    await wrapper
      .find('[data-testid="gnc-range-analysis-toggle-dock"]')
      .trigger("click");
    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 0, data: { meta: { cursorDataset: "current" } } }],
    });
    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 2, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushCursorVisuals();
    expect(
      wrapper
        .find('[data-testid="gnc-interval-analysis-results-dock"]')
        .exists(),
    ).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushCursorVisuals();
    expect(
      wrapper
        .find('[data-testid="gnc-interval-analysis-results-dock"]')
        .exists(),
    ).toBe(false);
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      true,
    );

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );
    wrapper.unmount();
  });

  it("shows published phase transitions in the interval dock phases tab", async () => {
    const { wrapper, dataset } = await mountCanvasWithData();
    dataset.samples[0]!.phase = "preflight";
    dataset.samples[1]!.phase = "boost";
    dataset.samples[2]!.phase = "coast";
    await flushPromises();

    const rangeHost = wrapper.find(
      '[data-plotly-host="gnc-live-range-altitude"]',
    ).element;
    await wrapper
      .find('[data-testid="gnc-range-analysis-toggle-dock"]')
      .trigger("click");
    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 0, data: { meta: { cursorDataset: "current" } } }],
    });
    emitPlotly(rangeHost, "plotly_click", {
      points: [{ pointIndex: 2, data: { meta: { cursorDataset: "current" } } }],
    });
    await flushCursorVisuals();

    await wrapper
      .find('[data-testid="gnc-interval-dock-tab-phases"]')
      .trigger("click");
    const phases = wrapper.find(
      '[data-testid="gnc-interval-dock-panel-phases"]',
    );
    expect(phases.findAll("[data-interval-transition-dock]")).toHaveLength(2);
    expect(phases.text()).toContain("preflight→boost");
    expect(phases.text()).toContain("boost→coast");
    wrapper.unmount();
  });

  it("keeps event binding idempotent across redraws and preserves existing shapes", async () => {
    const { wrapper, lab } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-tab-overview"]')
      .trigger("click");
    await flushPromises();
    const accelHost = wrapper.find(
      '[data-plotly-host="gnc-live-accel"]',
    ).element;
    expect(plotlyListenerCount(accelHost, "plotly_hover")).toBe(1);
    expect(plotlyListenerCount(accelHost, "plotly_click")).toBe(1);
    expect(plotlyListenerCount(accelHost, "plotly_unhover")).toBe(1);

    lab.currentTrajectory = makeDataset({ nPoints: 4 });
    await flushPromises();
    expect(plotlyListenerCount(accelHost, "plotly_hover")).toBe(1);

    const transitionShape = { type: "line", x0: 0.5, x1: 0.5 };
    const host = accelHost as unknown as {
      layout: { shapes: Array<Record<string, unknown>> };
    };
    host.layout.shapes = [transitionShape];
    emitPlotly(accelHost, "plotly_hover", { points: [{ x: 1 }] });
    await flushCursorVisuals();
    expect(host.layout.shapes).toContain(transitionShape);
    expect(host.layout.shapes).toHaveLength(2);

    wrapper.unmount();
    expect(plotlyListenerCount(accelHost, "plotly_hover")).toBe(0);
  });

  it("pins on click; the first Escape releases and the second closes focus", async () => {
    const { wrapper } = await mountCanvasWithData();
    await wrapper
      .find('[data-testid="gnc-chart-focus-accel"]')
      .trigger("click");
    await flushPromises();
    const focusedHost = wrapper.find(
      '[data-plotly-host="gnc-live-focused-chart"]',
    ).element;
    emitPlotly(focusedHost, "plotly_click", { points: [{ x: 1 }] });
    await flushCursorVisuals();

    expect(wrapper.find('[data-testid="gnc-moment-state"]').text()).toContain(
      "Pinned",
    );
    emitPlotly(focusedHost, "plotly_hover", { points: [{ x: 2 }] });
    await flushCursorVisuals();
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 1.000 s");

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="gnc-moment-inspector"]').exists()).toBe(
      false,
    );

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-chart-focus-workspace"]').exists(),
    ).toBe(false);
    wrapper.unmount();
  });
});

describe("GncLiveComparisonPanel — mount: running banner", () => {
  it("shows the running-reference banner during a reference run", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.runningReference = true;
    await flushPromises();

    const running = wrapper.find('[data-state="running"]');
    expect(running.exists()).toBe(true);
    expect(running.text()).toContain("Computing no-control baseline");
  });

  it("switches to running-current banner once the reference settled", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.referenceTrajectory = makeDataset();
    lab.runningCurrent = true;
    await flushPromises();

    expect(wrapper.find('[data-state="running"]').text()).toContain(
      "Re-running",
    );
  });

  // M5 (J-GNC-LIVE-LAB.RUN-PROGRESS) — the indicator is no longer a bare
  // binary line. It now renders an animated spinner + a wall-clock elapsed
  // counter + a `data-stalled` flag the store drives. (The elapsed VALUE +
  // stall flip are unit-tested in the store spec; here we lock that the
  // panel consumes them.)
  it("renders the spinner + elapsed counter + non-stalled flag while running", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.runningReference = true;
    await flushPromises();

    const running = wrapper.find('[data-testid="gnc-live-running-indicator"]');
    expect(running.exists()).toBe(true);
    // Animated liveness spinner (replaces the dead binary text).
    expect(running.find(".animate-spin").exists()).toBe(true);
    // Elapsed counter present (idle ticker in a bare mount ⇒ "0.0s").
    const elapsed = running.find('[data-testid="gnc-live-running-elapsed"]');
    expect(elapsed.exists()).toBe(true);
    expect(elapsed.text()).toContain("0.0");
    // Not stalled (ticker idle, under threshold) ⇒ no amber hint.
    expect(running.attributes("data-stalled")).toBe("false");
    expect(
      running.find('[data-testid="gnc-live-running-stalled"]').exists(),
    ).toBe(false);
  });
});

// ── J-GNC-LIVE-LAB.CHARTS (full slice) — 3D hero + accel + attitude ──

describe("GncLiveComparisonPanel — mount: 3D hero + accel + attitude (CHARTS full slice)", () => {
  it("mounts the 3D scatter3d host when wire data is present", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000, missM: 12 });
    await flushPromises();
    expect(
      wrapper.find('[data-plotly-host="gnc-live-3d-trajectory"]').exists(),
    ).toBe(true);
  });

  it("mounts the accel + attitude hosts alongside the existing band", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000, missM: 12 });
    await flushPromises();
    expect(wrapper.find('[data-plotly-host="gnc-live-accel"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-plotly-host="gnc-live-attitude"]').exists(),
    ).toBe(true);
  });

  it("hides all 3 new hosts on empty/error states (chart absent ⇒ no stale hosts)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentError = new Error("503");
    await flushPromises();
    expect(
      wrapper.find('[data-plotly-host="gnc-live-3d-trajectory"]').exists(),
    ).toBe(false);
    expect(wrapper.find('[data-plotly-host="gnc-live-accel"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-plotly-host="gnc-live-attitude"]').exists(),
    ).toBe(false);
  });

  it("the hero section labels render in the operator-facing string", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000 });
    await flushPromises();
    const txt = wrapper.text();
    expect(txt).toContain("Flight path — 3D");
    expect(txt).toContain("Acceleration — g-load");
    expect(txt).toContain("Attitude — pitch / roll / yaw");
    expect(txt).toContain("Launch");
    expect(txt).toContain("Apogee");
  });

  it("Rule #36 + #94 — surfaces a simulation-horizon end state beside the results", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      impactEvent: {
        kind: "horizon",
        t_s: 10,
        altitude_m: 502.4,
        reason: "duration limit reached",
      },
    });
    await flushPromises();

    const section = wrapper.find('[data-section="run-end-state"]');
    expect(section.exists()).toBe(true);
    expect(section.find('[data-kind="horizon"]').exists()).toBe(true);
    expect(section.text()).toContain("Stopped at simulation horizon");
    expect(section.text()).toContain("duration limit reached");
  });

  it("labels estimator termination as navigation failure, never horizon", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      impactEvent: {
        kind: "failed",
        t_s: 12.1,
        altitude_m: 205.0,
        reason: "navigation_failed:5",
      },
    });
    await flushPromises();

    const section = wrapper.find('[data-section="run-end-state"]');
    expect(section.text()).toContain("Navigation failure");
    expect(section.text()).not.toContain("simulation horizon");
  });
});

// ── J-GNC-LIVE-LAB.CHARTS — Rule #17 acceptance metrics block ───────

describe("GncLiveComparisonPanel — mount: Rule #17 acceptance metrics", () => {
  it("shows legacy undefined gain-source state as Static, never Auto/catalog", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await enterCharts(wrapper);
    await flushPromises();
    const provenance = wrapper.find('[data-stat="acceptance-provenance"]');
    expect(provenance.text()).toContain("Static gains");
    expect(provenance.text()).not.toContain("Auto/catalog");
  });

  it("renders the 8 canonical metric cells when currentAcceptance is set", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 12.5,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 8.2,
      phase_margin_deg: 42.5,
      command_to_motion_lag_ms: 12.0,
    };
    await flushPromises();
    const grid = wrapper.find('[data-grid="acceptance-metrics"]');
    expect(grid.exists()).toBe(true);
    expect(grid.findAll("li").length).toBe(8);
    // Rule #17 keys must all appear.
    for (const key of [
      "rise_time_s",
      "settling_time_s",
      "overshoot_pct",
      "steady_state_error_pct",
      "cross_coupling_pct",
      "gain_margin_db",
      "phase_margin_deg",
      "command_to_motion_lag_ms",
    ]) {
      expect(wrapper.find(`[data-metric="${key}"]`).exists()).toBe(true);
    }
  });

  it("grades the metrics against Jackson §VII thresholds (PASS branch)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    // All 5 graded metrics inside thresholds:
    //   overshoot ≤ 30%, ss_error ≤ 5%, cross_coupling ≤ 10%,
    //   gain_margin ≥ 6 dB, phase_margin ≥ 30°.
    lab.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 12.5,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 8.2,
      phase_margin_deg: 42.5,
      command_to_motion_lag_ms: 12.0,
    };
    await flushPromises();
    // 5 graded metrics ⇒ tally shows N/5 pass.
    const tally = wrapper.find('[data-stat="acceptance-tally"]');
    expect(tally.exists()).toBe(true);
    expect(tally.text()).toBe("5/5 pass");
    expect(
      wrapper.find('[data-metric="gain_margin_db"]').attributes("data-state"),
    ).toBe("pass");
    expect(
      wrapper.find('[data-metric="phase_margin_deg"]').attributes("data-state"),
    ).toBe("pass");
    expect(
      wrapper.find('[data-metric="overshoot_pct"]').attributes("data-state"),
    ).toBe("pass");
  });

  it("Rule #94 — a 5/5 controller grade still warns when the flight ended at the horizon", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({
      impactEvent: {
        kind: "horizon",
        t_s: 10,
        altitude_m: 502.4,
        reason: "duration limit reached",
      },
    });
    lab.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 12.5,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 8.2,
      phase_margin_deg: 42.5,
      command_to_motion_lag_ms: 12.0,
    };
    await flushPromises();

    expect(wrapper.find('[data-stat="acceptance-tally"]').text()).toBe(
      "5/5 pass",
    );
    const context = wrapper.find('[data-stat="acceptance-context"]');
    expect(context.exists()).toBe(true);
    expect(context.text()).toContain("simulation horizon");
  });

  it("grades the metrics against Jackson §VII thresholds (FAIL branch)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    // GM 4 dB < 6, PM 22° < 30, overshoot 45% > 30 — 3 fails.
    lab.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 45.0,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 4.0,
      phase_margin_deg: 22.0,
      command_to_motion_lag_ms: 12.0,
    };
    await flushPromises();
    expect(wrapper.find('[data-stat="acceptance-tally"]').text()).toBe(
      "2/5 pass",
    );
    expect(
      wrapper.find('[data-metric="gain_margin_db"]').attributes("data-state"),
    ).toBe("fail");
    expect(
      wrapper.find('[data-metric="phase_margin_deg"]').attributes("data-state"),
    ).toBe("fail");
    expect(
      wrapper.find('[data-metric="overshoot_pct"]').attributes("data-state"),
    ).toBe("fail");
  });

  it("shows the empty banner and no benchmark cells when no run resolved a grade (Rule #36)", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    // currentAcceptance is null by default in a fresh store
    await flushPromises();
    const emptyStat = wrapper.find('[data-stat="acceptance-empty"]');
    expect(emptyStat.exists()).toBe(true);
    expect(emptyStat.text()).toContain("No grade yet");
    // No canonical benchmark cell is allowed to look like a current result
    // before a run resolves one — the empty disclosure is the sole surface.
    for (const key of [
      "rise_time_s",
      "gain_margin_db",
      "phase_margin_deg",
      "command_to_motion_lag_ms",
    ]) {
      const cell = wrapper.find(`[data-metric="${key}"]`);
      expect(cell.exists()).toBe(false);
    }
  });

  it("marks unscored metrics (no threshold) as informational only", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentAcceptance = {
      command_kind: "attitude",
      rise_time_s: 0.45,
      settling_time_s: 1.2,
      overshoot_pct: 12.5,
      steady_state_error_pct: 2.1,
      cross_coupling_pct: 5.0,
      gain_margin_db: 8.2,
      phase_margin_deg: 42.5,
      command_to_motion_lag_ms: 12.0,
    };
    await flushPromises();
    // 3 metrics have no global threshold per Rule #17:
    //   rise_time_s, settling_time_s, command_to_motion_lag_ms.
    for (const key of [
      "rise_time_s",
      "settling_time_s",
      "command_to_motion_lag_ms",
    ]) {
      expect(
        wrapper.find(`[data-metric="${key}"]`).attributes("data-state"),
      ).toBe("unscored");
    }
  });
});

// ── J-GNC-LIVE-LAB.CHARTS — source-text contract extensions ─────────

describe("GncLiveComparisonPanel — source-text contract (full CHARTS slice)", () => {
  const src = readSrc("src/components/gnc/GncLiveComparisonPanel.vue");

  it("Rule #36 — acceptance row uses dash sentinel + null/NaN guard", () => {
    expect(src).toMatch(
      /const num = typeof v === ["']number["'] && Number\.isFinite\(v\) \? v : null/,
    );
    expect(src).toMatch(/text = num === null \? ["']—["']/);
  });

  it("Rule #17 — the 8 canonical metrics are wired against Jackson §VII thresholds", () => {
    expect(src).toMatch(/key: ["']gain_margin_db["']/);
    expect(src).toMatch(/threshold: 6/);
    expect(src).toMatch(/key: ["']phase_margin_deg["']/);
    expect(src).toMatch(/threshold: 30/);
    expect(src).toMatch(/key: ["']overshoot_pct["']/);
    expect(src).toMatch(/key: ["']steady_state_error_pct["']/);
    expect(src).toMatch(/key: ["']cross_coupling_pct["']/);
    expect(src).toMatch(/key: ["']command_to_motion_lag_ms["']/);
  });

  it("Rule #20 — 3D + accel + attitude hosts purged on unmount", () => {
    expect(src).toMatch(/CHART_DEFINITIONS\.flatMap/);
    expect(src).toMatch(/for \(const host of hosts\) purgePlotHost\(host\)/);
  });

  it("Rule #94 — acceptance block tagged for Rule #17 surface registry", () => {
    expect(src).toMatch(/data-rule17-surface="gnc-live-acceptance"/);
  });
});

// ── J-GNC-LIVE-LAB.TELEM-REF — source picker (badge + reset + dialog) ──

describe("GncLiveComparisonPanel — TELEM-REF source picker (mount)", () => {
  it("renders the sim-naked badge by default", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();

    const badge = wrapper.find('[data-testid="gnc-live-source-badge"]');
    expect(badge.exists()).toBe(true);
    expect(badge.attributes("data-source")).toBe("sim_naked");
    expect(badge.text()).toContain("No-control simulation");
    // No reset button shown on the default source — only the dialog
    // opener is visible.
    expect(wrapper.find('[data-testid="gnc-live-source-reset"]').exists()).toBe(
      false,
    );
    expect(
      wrapper.find('[data-testid="gnc-live-source-open-picker"]').exists(),
    ).toBe(true);
  });

  it("flips to the telemetry badge + shows the reset button after an MCAP load", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.loadReferenceFromTelemetry(
      makeDataset({ apogeeM: 5500 }),
      "Falcon-9 ascent recording 2024-11-03",
    );
    await flushPromises();

    const badge = wrapper.find('[data-testid="gnc-live-source-badge"]');
    expect(badge.attributes("data-source")).toBe("telemetry");
    // Short tag "MCAP" + the operator's verbatim label side-by-side.
    expect(badge.text()).toContain("MCAP");
    expect(badge.text()).toContain("Falcon-9 ascent recording 2024-11-03");
    // Reset button appears + the dialog opener stays available.
    expect(wrapper.find('[data-testid="gnc-live-source-reset"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="gnc-live-source-open-picker"]').exists(),
    ).toBe(true);
  });

  it("reset button calls store.resetReferenceToSimNaked", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    const resetSpy = vi
      .spyOn(lab, "resetReferenceToSimNaked")
      .mockResolvedValue(undefined);

    // Put the store into telemetry mode so the reset button renders.
    lab.loadReferenceFromTelemetry(
      makeDataset({ apogeeM: 1234 }),
      "Recording X",
    );
    await flushPromises();

    await wrapper
      .find('[data-testid="gnc-live-source-reset"]')
      .trigger("click");
    expect(resetSpy).toHaveBeenCalledOnce();
  });

  it('open-picker button opens the MCAP dialog (data-testid="mcap-picker-dialog" appears)', async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();

    // Dialog hidden by default.
    expect(wrapper.find('[data-testid="mcap-picker-dialog"]').exists()).toBe(
      false,
    );

    await wrapper
      .find('[data-testid="gnc-live-source-open-picker"]')
      .trigger("click");
    await flushPromises();

    // Dialog renders after the picker opens.
    expect(wrapper.find('[data-testid="mcap-picker-dialog"]').exists()).toBe(
      true,
    );
  });
});

describe("GncLiveComparisonPanel — TELEM-REF source-text contract", () => {
  const src = readSrc("src/components/gnc/GncLiveComparisonPanel.vue");

  it("mounts the McapReferencePicker dialog inside the panel", () => {
    expect(src).toMatch(
      /import McapReferencePicker from ["']\.\/McapReferencePicker\.vue["']/,
    );
    expect(src).toMatch(
      /<McapReferencePicker[\s\S]*v-if="showPanelChrome"[\s\S]*:open="pickerOpen"/,
    );
    expect(src).toMatch(/@close="onPickerClose"/);
    expect(src).toMatch(/@loaded="onPickerLoaded"/);
  });

  it("reset button calls the store action (not a synthetic state poke — Rule #36 single source)", () => {
    expect(src).toMatch(/await lab\.resetReferenceToSimNaked\(\)/);
  });

  it("source badge carries both data-source variants for the picker registry", () => {
    expect(src).toMatch(/data-source="telemetry"/);
    expect(src).toMatch(/data-source="sim_naked"/);
  });
});

// ── J-GNC-SURFACE-OUTPUTS — Data matrix surfaces previously-hidden
//    simulation outputs. Every new row DERIVES from a real wire field
//    (SnapshotOut sample or gnc_trace) and self-hides ("—") when the
//    source is absent — never a fabricated 0 (Rule #36 + Rule #16).
describe("GncLiveComparisonPanel — Data matrix sim-output rows (J-GNC-SURFACE-OUTPUTS)", () => {
  function guidanceTrace(p: Partial<GncGuidanceTrace> = {}): GncGuidanceTrace {
    return {
      ...emptyGncGuidanceTrace(),
      mode: 0,
      accel_cmd_ned: [0, 0, 0],
      has_accel_cmd: false,
      quat_cmd: [1, 0, 0, 0],
      has_quat_cmd: false,
      omega_cmd: [0, 0, 0],
      has_omega_cmd: false,
      thrust_cmd: 0,
      has_thrust_cmd: false,
      los_los_rate: [0, 0, 0],
      has_los_los_rate: false,
      time_to_go: 0,
      has_time_to_go: false,
      angular_accel_cmd_body: [0, 0, 0],
      has_angular_accel_cmd: false,
      diagnostic_kind: 0,
      is_augmented_pn: false,
      los_filter_rejections: 0,
      has_min_range: false,
      min_range_m: 0,
      has_opn_diagnostics: false,
      opn_t_go: 0,
      opn_closing_speed: 0,
      opn_zem: [0, 0, 0],
      ...p,
    };
  }
  function navTrace(p: Partial<GncNavTrace> = {}): GncNavTrace {
    return {
      pos_ned: [0, 0, 0],
      vel_ned: [0, 0, 0],
      quat: [1, 0, 0, 0],
      omega_body: [0, 0, 0],
      accel_body: [0, 0, 0],
      has_accel_body: false,
      mass: 100,
      thrust: 0,
      alt: 0,
      actuator_positions: [],
      has_actuator_positions: false,
      los_rate_meas_ned: [0, 0, 0],
      has_los_rate_meas: false,
      seeker_gated: false,
      target_accel_est_ned: [0, 0, 0],
      has_target_accel_est: false,
      has_covariance: false,
      covariance_rows: 0,
      covariance_cols: 0,
      covariance_trace: 0,
      has_filter_diagnostics: false,
      health: 1,
      failure_reason: 0,
      state_valid: true,
      reset_count: 0,
      innovation_norm: 0,
      innovation_chi2: 0,
      rejections_total: 0,
      gps: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      imu: {
        supported: true,
        samples: 1,
        propagated: 1,
        invalid: 0,
        last_sample_time_s: 0,
        last_propagated_time_s: 0,
        last_status: 3,
      },
      baro: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      mag: {
        supported: true,
        attempts: 1,
        accepted: 1,
        rejected: 0,
        last_attempt_time_s: 0,
        last_accepted_time_s: 0,
        last_status: 1,
      },
      q_dynamic_pa_used: 0,
      previous_q_dynamic_pa: 0,
      has_previous_q_dynamic_pa: false,
      air_data_source: 0,
      ...p,
    };
  }
  function traceSample(
    t: number,
    opts: {
      guidance?: Partial<GncGuidanceTrace>;
      nav?: Partial<GncNavTrace>;
      tvcGimbal?: number[];
      rcsPulseCount?: number;
    } = {},
  ): GncTraceSample {
    return {
      tick: Math.round(t * 100),
      t,
      flight_phase: 12,
      nav_fired: true,
      guidance_fired: true,
      control_fired: true,
      allocation_fired: true,
      tick_us: 0,
      keep_running: true,
      sat_flag: false,
      allocator_saturation_available: true,
      allocator_saturated: false,
      nav: navTrace(opts.nav),
      guidance: guidanceTrace(opts.guidance),
      control: {
        moment_body: [0, 0, 0],
        force_body: [0, 0, 0],
        saturated: false,
        has_rcs_request: false,
        rcs_request_count: 0,
        rcs_request_l1: 0,
        diagnostic_kind: 0,
        has_pid_integrators: false,
        omega_integrator: [0, 0, 0],
        attitude_integrator: [0, 0, 0],
        has_lqr_diagnostics: false,
        lqr_gain_rows: 0,
        lqr_gain_cols: 0,
        lqr_gain_fro_norm: 0,
        lqr_cost_trace: 0,
        lqr_dare_iterations: 0,
        has_sliding_diagnostics: false,
        sliding_surface: [0, 0, 0],
        unsat_moment_body: [0, 0, 0],
        has_mpc_diagnostics: false,
        mpc_iterations: 0,
        mpc_converged: false,
        mpc_primal_residual: 0,
        mpc_dual_residual: 0,
        mpc_solution_l1: 0,
        has_hinf_diagnostics: false,
        hinf_controller_order: 0,
        hinf_state_l1: 0,
        has_active_gains: false,
        active_gain_count: 0,
        active_gains: [],
      },
      actuator: {
        fin_cmd: [0, 0, 0, 0],
        tvc_gimbal: opts.tvcGimbal ?? [],
        rcs_pulse_count: opts.rcsPulseCount ?? 0,
        rcs_pulse_l1: 0,
      },
      actual: {
        fin_deflections: [0, 0, 0, 0],
        fin_pos_saturated: [false, false, false, false],
        fin_rate_saturated: [false, false, false, false],
        any_saturated: false,
        motor_anomaly: false,
        mach: 1.0,
        dynamic_pressure: 1000,
        alpha: 0,
        beta: 0,
        CA: 0.3,
        CN: 0.2,
        CM: -0.01,
        forces_body: [0, 0, 0],
        moments_body: [0, 0, 0],
        has_hinge_moment: false,
        hinge_moment_per_fin_Nm: [0, 0, 0, 0],
      },
    };
  }

  it("plots the exact fused runtime table/control trace and run package identity", async () => {
    const frgReference = {
      phase: 2,
      has_attitude_reference: true,
      attitude_lower_index: 7,
      attitude_upper_index: 8,
      attitude_alpha: 0.25,
      pitch_table_rad: Math.PI / 4,
      bearing_table_rad: Math.PI / 6,
      pitch_trim_rad: 0.01,
      bearing_trim_rad: -0.02,
      pitch_effective_cmd_rad: Math.PI / 4 + 0.01,
      bearing_effective_cmd_rad: Math.PI / 6 - 0.02,
      pitch_measured_rad: 0.7,
      bearing_measured_rad: 0.4,
      pitch_error_raw_rad: 0.095,
      pitch_error_applied_rad: 0.08,
      bearing_error_rad: 0.104,
      has_lateral_reference: true,
      lateral_lower_index: 3,
      lateral_upper_index: 4,
      lateral_alpha: 0.75,
      lateral_pos_cmd_m: 12,
      lateral_vel_cmd_mps: 4,
      lateral_pos_measured_m: 9,
      lateral_vel_measured_mps: 2.5,
      lateral_pos_error_m: 3,
      lateral_vel_error_mps: 1.5,
      lateral_vel_error_weighted_m: 30,
      lateral_gain: 0.0012,
      lateral_limit_g: 2.3,
      lateral_accel_cmd_g: 0.0396,
      accel_feedback_pitch_g: 0.4,
      accel_feedback_yaw_g: -0.2,
      terminal_yaw_law: 1,
      terminal_bias_limit_g: 4.0,
      terminal_pitch_limit_g: 5.0,
      terminal_yaw_limit_g: 2.0,
      terminal_pitch_gate_blocked: true,
      terminal_yaw_gate_blocked: false,
      terminal_signed_downrange_m: -125,
      terminal_forward_velocity_mps: 315,
      launch_gate_held: false,
      pressure_regime: 6,
      pressure_coordinate_semantics: 0,
      surface_mach_coordinate: 0,
      inner_rate_pitch_enabled: true,
      inner_rate_yaw_enabled: true,
      rate_axis_convention: 0,
      yaw_command_axis_convention: 1,
      angular_rate_reference: 1,
      roll_attitude_reference: 1,
      control_bank_angle_rad: 0.01,
      pitch_rate_feedback_mode: 1,
      accel_feedback_output_semantics: 2,
      pitch_control_sign: -1,
      yaw_control_sign: 1,
      effective_qbar_pa: 55125,
      guidance_qbar_pa: 55000,
      has_guidance_qbar_sample: true,
      guidance_qbar_sample_boundary: 0,
      boost_peak_latched: true,
      terminal_falling_latched: true,
      control_input_cmd: [0.11, -0.24, 0],
      active_gains: [1, 2, 3, 4],
      virtual_fin_cmd: [0.1, -0.2, 0.3],
      pitch_command_applied_rad: 0.12,
      pitch_integrand_applied_rad: 0.12,
      pitch_rate_filter_body_z_rad_s: -0.03,
      pitch_rate_feedback_rad_s: -0.02,
      pitch_outer_integrator_rad: 0.01,
      pitch_attitude_term_rad: 0.24,
      pitch_rate_term_rad: -0.06,
      pitch_inner_integrator_term_rad: 0.02,
      pitch_output_pre_rotation_rad: 0.29,
      pitch_equation_sum_rad: 0.29,
      pitch_equation_residual_rad: 0,
      pitch_command_limit_rad: 0.3,
      yaw_command_applied_rad: -0.21,
      yaw_integrand_applied_rad: -0.2,
      yaw_rate_filter_body_y_rad_s: 0.031,
      yaw_rate_feedback_rad_s: 0.029,
      yaw_gain_att: 1.7,
      yaw_gain_rate: 0.8,
      yaw_gain_int: 0.3,
      yaw_outer_integrator_rad: -0.01,
      yaw_attitude_term_rad: -0.357,
      yaw_rate_term_rad: 0.0232,
      yaw_inner_integrator_term_rad: 0.004,
      yaw_output_pre_rotation_rad: -0.3942,
      yaw_equation_sum_rad: -0.3942,
      yaw_equation_residual_rad: 0,
      yaw_command_limit_rad: 0.25,
    };
    const lab = useGncLiveComparison();
    lab.missionReference = missionReferenceSeries();
    lab.currentTrajectory = makeDataset({
      gncTrace: [
        traceSample(2, {
          guidance: { frg_reference: frgReference },
        }),
      ],
      guidanceReferencePackage: {
        schema: "jih-m13-guidance-reference-package-binding.v1",
        rocketId: "rocket_canard_warhead_raj",
        caseId: "raj_v4_bl5t1",
        artifactSha256: "a".repeat(64),
        missionSolveRequestSha256: "b".repeat(64),
        readyForGuidanceReplay: true,
        readyForControlTuningReference: true,
        appliedComponents: ["tetac", "psic", "zm"],
        missingComponents: [],
      },
    });
    const wrapper = mount(GncLiveComparisonPanel);
    await flushPromises();
    await enterCharts(wrapper);

    expect(
      wrapper.find('[data-testid="gnc-runtime-reference-identity"]').text(),
    ).toContain("aaaaaaaaaaaa");
    const lateralHost = wrapper.find(
      '[data-plotly-host="gnc-mission-runtime-lateral"]',
    ).element as HTMLElement & {
      data?: Array<{ name?: string; y?: number[] }>;
    };
    expect(
      lateralHost.data?.find((trace) => trace.name === "z command")?.y,
    ).toEqual([12]);
    expect(lateralHost.data?.find((trace) => trace.name === "ayc")?.y).toEqual([
      0.0396,
    ]);
    const controlHost = wrapper.find(
      '[data-plotly-host="gnc-mission-runtime-control"]',
    ).element as HTMLElement & {
      data?: Array<{ name?: string; y?: number[] }>;
      layout?: { annotations?: Array<{ text?: string }> };
    };
    expect(
      controlHost.data?.find((trace) => trace.name === "K_att")?.y,
    ).toEqual([1]);
    expect(
      controlHost.data?.find(
        (trace) => trace.name === "guidance pressure sample",
      )?.y,
    ).toEqual([55000]);
    expect(
      controlHost.layout?.annotations?.some((item) =>
        item.text?.includes("canonical pitch=body-Y"),
      ),
    ).toBe(true);
    expect(
      controlHost.layout?.annotations?.some((item) =>
        item.text?.includes(
          "Roll-angle reference: launch inertial (Earth rotation included)",
        ),
      ),
    ).toBe(true);
    expect(
      controlHost.layout?.annotations?.some((item) =>
        item.text?.includes("Control bank: 0.5730° · runtime trace"),
      ),
    ).toBe(true);
    expect(
      controlHost.layout?.annotations?.some((item) =>
        item.text?.includes("Terminal geometry gates: pitch 1/1 · yaw 0/1"),
      ),
    ).toBe(true);
    const attitudeHost = wrapper.find(
      '[data-plotly-host="gnc-mission-reference-channel"]',
    ).element as HTMLElement & {
      data?: Array<{ name?: string; y?: number[] }>;
    };
    expect(
      attitudeHost.data?.find((trace) => trace.name === "runtime tetac")?.y,
    ).toEqual([45]);
  });

  async function openData(wrapper: VueWrapper): Promise<void> {
    await wrapper.find('[data-testid="gnc-display-data"]').trigger("click");
    await flushPromises();
  }

  function cells(
    wrapper: VueWrapper,
    key: string,
  ): { exists: boolean; reference: string; current: string; delta: string } {
    const row = wrapper.find(`[data-result="${key}"]`);
    if (!row.exists()) {
      return { exists: false, reference: "", current: "", delta: "" };
    }
    // Row layout: <td>group</td><th>label</th><td>ref</td><td>gnc</td><td>Δ</td>
    const tds = row.findAll("td");
    return {
      exists: true,
      reference: tds[1]?.text() ?? "",
      current: tds[2]?.text() ?? "",
      delta: tds[3]?.text() ?? "",
    };
  }

  it("derives propulsion / drag / atmosphere rows from the sample stream", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    // Reference lacks the new sample fields ⇒ those cells stay "—".
    lab.referenceTrajectory = makeDataset({ apogeeM: 2500, nPoints: 3 });
    const ds = makeDataset({ apogeeM: 5000, missM: 12, nPoints: 3 });
    const rich = [
      {
        thrust: 15000,
        mass: 120,
        mass_flow: 5,
        drag_force_n: 800,
        density: 1.2,
        temperature: 288,
        speed_of_sound: 340,
        motor_anomaly: false,
      },
      {
        thrust: 20000,
        mass: 90,
        mass_flow: 8,
        drag_force_n: 1500,
        density: 0.4,
        temperature: 250,
        speed_of_sound: 316,
        motor_anomaly: true,
      },
      {
        thrust: 0,
        mass: 80,
        mass_flow: 0,
        drag_force_n: 300,
        density: 0.05,
        temperature: 220,
        speed_of_sound: 297,
        motor_anomaly: false,
      },
    ];
    ds.samples.forEach((s, i) => Object.assign(s, rich[i]));
    lab.currentTrajectory = ds;
    await flushPromises();
    await openData(wrapper);

    expect(cells(wrapper, "maxThrustKn").current).toContain("20.0 kN");
    // Mass consumed = liftoff (120) − burnout minimum (80).
    expect(cells(wrapper, "massConsumedKg").current).toContain("40.00 kg");
    expect(cells(wrapper, "maxMassFlowKgS").current).toContain("8.00 kg/s");
    expect(cells(wrapper, "motorAnomalyTicks").current).toContain("1");
    expect(cells(wrapper, "maxDragForceKn").current).toContain("1.50 kN");
    expect(cells(wrapper, "minAirDensityKgM3").current).toContain("0.0500");
    expect(cells(wrapper, "minAirTemperatureK").current).toContain("220.0 K");
    expect(cells(wrapper, "minSpeedOfSoundMps").current).toContain("297.0 m/s");

    // Rule #36 — the reference had no mass/drag/atmosphere samples, so its
    // column shows the "—" sentinel, NEVER a fabricated 0.
    expect(cells(wrapper, "massConsumedKg").reference).toBe("—");
    expect(cells(wrapper, "maxDragForceKn").reference).toBe("—");
    expect(cells(wrapper, "minAirDensityKgM3").reference).toBe("—");
  });

  it("self-hides the closed-loop trace metrics when no gnc_trace is present", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5000 }); // no gncTrace
    await flushPromises();
    await openData(wrapper);

    for (const key of [
      "maxTvcGimbalDeg",
      "maxRcsPulseCount",
      "maxClosingSpeedMps",
      "maxInnovationChi2",
      "maxNavRejections",
      "maxLosFilterRejections",
    ]) {
      expect(cells(wrapper, key).current).toBe("—");
    }
  });

  it("derives TVC / RCS / guidance / nav rows from the gnc_trace", async () => {
    const wrapper = mount(GncLiveComparisonPanel);
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000, missM: 12 });
    ds.gncTrace = [
      traceSample(0, {
        tvcGimbal: [0.05, -0.1],
        rcsPulseCount: 1,
        guidance: {
          has_opn_diagnostics: true,
          opn_closing_speed: 600,
          los_filter_rejections: 2,
        },
        nav: {
          has_filter_diagnostics: true,
          innovation_chi2: 3.1,
          rejections_total: 1,
        },
      }),
      traceSample(1, {
        tvcGimbal: [0.02, 0.0],
        rcsPulseCount: 3,
        guidance: {
          has_opn_diagnostics: true,
          opn_closing_speed: 800,
          los_filter_rejections: 5,
        },
        nav: {
          has_filter_diagnostics: true,
          innovation_chi2: 4.2,
          rejections_total: 2,
        },
      }),
    ];
    lab.currentTrajectory = ds;
    await flushPromises();
    await openData(wrapper);

    // 0.1 rad ⇒ 5.73° (peak |gimbal|).
    expect(cells(wrapper, "maxTvcGimbalDeg").current).toContain("5.73");
    expect(cells(wrapper, "maxRcsPulseCount").current).toContain("3");
    expect(cells(wrapper, "maxClosingSpeedMps").current).toContain("800 m/s");
    expect(cells(wrapper, "maxInnovationChi2").current).toContain("4.20");
    expect(cells(wrapper, "maxNavRejections").current).toContain("2");
    expect(cells(wrapper, "maxLosFilterRejections").current).toContain("5");
  });
  // J-GNC-NAVHEALTH-AXES — covariance trace, innovation norm, dimensionless χ²
  // and a monotonic reject COUNTER cannot share one linear axis: the filter-init
  // covariance spike owns the range and crushes everything else onto zero. The
  // contract itself declares the unit "mixed", so each quantity gets its own
  // independently-scaled row rather than a normalised or log-collapsed axis.
  it("gives each navigation-health quantity its own scaled row", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
    });
    await flushPromises();
    const lab = useGncLiveComparison();
    const ds = makeDataset({ apogeeM: 5000, missM: 12 });
    ds.gncTrace = [0, 1, 2].map((t) =>
      traceSample(t, {
        nav: {
          has_covariance: true,
          // A filter-init spike three orders of magnitude above every other
          // quantity — exactly the transient that used to own the whole axis.
          covariance_trace: t === 0 ? 15000 : 12,
          has_filter_diagnostics: true,
          innovation_norm: 0.4 + t * 0.1,
          innovation_chi2: 3.1 + t,
          rejections_total: t,
        },
      }),
    );
    lab.currentTrajectory = ds;
    await flushPromises();
    // `diagnose` already lands on the `diag` page via its chart preset, so the
    // draw happens on load — do not clear the spy, or the only call is lost.
    await wrapper.find('[data-testid="gnc-chart-tab-diag"]').trigger("click");
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();

    const navHealthCall = plotlyReact.mock.calls.find((call) => {
      const traces = call[1] as Array<{ name?: string }>;
      return (
        Array.isArray(traces) &&
        traces.some((trace) => trace.name?.includes("P trace"))
      );
    });
    expect(navHealthCall).toBeTruthy();

    const traces = navHealthCall![1] as Array<{
      name?: string;
      yaxis?: string;
    }>;
    const layout = navHealthCall![2] as Record<string, { domain?: number[] }>;

    // Every trace is pinned to a row axis, and same-named quantities share one.
    const axisByQuantity = new Map<string, string>();
    for (const trace of traces) {
      const quantity = trace.name!.replace(/^(ref|cur) /, "");
      expect(trace.yaxis).toBeTruthy();
      const seen = axisByQuantity.get(quantity);
      if (seen) expect(trace.yaxis).toBe(seen);
      else axisByQuantity.set(quantity, trace.yaxis!);
    }
    // Distinct quantities never share an axis — that sharing was the bug.
    const axes = [...axisByQuantity.values()];
    expect(new Set(axes).size).toBe(axisByQuantity.size);
    expect(axisByQuantity.size).toBe(4);

    // Each row owns a disjoint vertical band, so no row can be crushed by
    // another row's transient.
    const domains = axes
      .map((axis) => layout[axis === "y" ? "yaxis" : `yaxis${axis.slice(1)}`])
      .map((cfg) => cfg?.domain);
    for (const domain of domains) {
      expect(domain).toBeTruthy();
      expect(domain![1]).toBeGreaterThan(domain![0]);
    }
    const sorted = [...domains].sort((a, b) => a![0] - b![0]);
    for (let i = 1; i < sorted.length; i += 1) {
      expect(sorted[i]![0]).toBeGreaterThanOrEqual(sorted[i - 1]![1]);
    }

    // Each row states its OWN unit. The four quantities are dimensionally
    // unrelated, so a row labelled only "P trace" left the operator to guess
    // the dimension of the number being read (Rule #119).
    const axisTitles = Object.entries(layout)
      .filter(([key]) => key.startsWith("yaxis"))
      .map(
        ([, cfg]) =>
          (cfg as unknown as { title?: { text?: string } })?.title?.text ?? "",
      );
    expect(axisTitles).toEqual(
      expect.arrayContaining([
        "P trace (m²)",
        "|innovation| (m)",
        "χ² (—)",
        "rejects (count)",
      ]),
    );
    wrapper.unmount();
  });

  it("mounts authoritative invalidity evidence inside the Navigation Health card", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "diagnose" },
    });
    const lab = useGncLiveComparison();
    const ds = makeDataset({ nPoints: 4 });
    ds.meta.subsystemHealth = {
      source: "derived_from_gnc_trace",
      nodes: [
        {
          subsystem: "navigation",
          status: "failed",
          reason_code: "estimator_failed",
          reason_text: "failed",
          source: "gnc_trace.nav",
          sample_time_s: 2.25,
          causal_role: "candidate_cause",
          linked_chart_id: "nav-health",
          navigation_usable: false,
          navigation_state_valid: false,
          navigation_failure_reason: 9,
          navigation_failure_reason_name: "invalid_gps_measurement",
          first_invalid_time_s: 2.25,
          last_valid_time_s: 2,
          measurement_time_reference_s: 2.5,
          measurement_freshness: [
            {
              sensor: "gps",
              supported: true,
              last_accepted_time_s: 2,
              age_s: 0.5,
              last_status: 1,
            },
            {
              sensor: "imu",
              supported: true,
              last_accepted_time_s: 2.4,
              age_s: 0.1,
              last_status: 3,
            },
            {
              sensor: "baro",
              supported: true,
              last_accepted_time_s: null,
              age_s: null,
              last_status: 2,
            },
            {
              sensor: "mag",
              supported: false,
              last_accepted_time_s: null,
              age_s: null,
              last_status: 5,
            },
          ],
        },
      ],
    };
    lab.currentTrajectory = ds;
    await flushPromises();

    const plot = wrapper.get('[data-plotly-host="gnc-live-nav-health"]');
    const card = plot.element.parentElement;
    const rail = card?.parentElement;
    const evidence = card?.querySelector(
      '[data-testid="gnc-navigation-validity-evidence"]',
    );
    expect(rail?.getAttribute("data-chart-rail-layout")).toBe(
      "diagnostic-evidence",
    );
    expect(rail?.classList.contains("h-[44rem]")).toBe(true);
    expect(rail?.classList.contains("min-h-[44rem]")).toBe(true);
    expect(rail?.classList.contains("lg:h-[58rem]")).toBe(true);
    expect(card?.getAttribute("data-chart-card")).toBe(
      "navigation-health-evidence",
    );
    expect(card?.classList.contains("lg:col-span-3")).toBe(true);
    expect(card?.classList.contains("lg:min-h-[30rem]")).toBe(true);
    expect(card?.getAttribute("data-layout-contract")).toBe(
      "evidence-plus-minimum-plot",
    );
    expect(evidence).not.toBeNull();
    expect(evidence?.getAttribute("data-verdict")).toBe("invalid");
    expect(evidence?.textContent).toContain("9·invalid_gps_measurement");
    expect(evidence?.querySelectorAll("[data-sensor]")).toHaveLength(4);
    expect(plot.attributes("data-canvas-min-height")).toBe(
      "navigation-health-plot",
    );
    expect(plot.classes()).toContain("min-h-[12rem]");

    wrapper.unmount();
  });
});

describe("GncLiveComparisonPanel — visible-only Plotly lifecycle", () => {
  async function mountCanvasWithOverviewData(): Promise<VueWrapper> {
    const lab = useGncLiveComparison();
    const dataset = makeDataset({ apogeeM: 5_000, missM: 12 });
    dataset.samples.forEach((sample, index) => {
      Object.assign(sample, {
        mach: 0.6 + index * 0.1,
        omega_body: [index, index * 2, index * 3],
        fin_deflections: [0.01, -0.01, 0.02, -0.02],
        forces_body: [100, 200, 300],
      });
    });
    lab.currentTrajectory = dataset;
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "readiness" },
    });
    await flushPromises();
    return wrapper;
  }

  it("draws the active Charts page immediately on mount", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');
    expect(plotlyReact).toHaveBeenCalled();
    expect(
      Number(surface.attributes("data-plotly-live-roots")),
    ).toBeGreaterThan(0);
    wrapper.unmount();
  });

  it("draws only the active canvas page plus always-visible-within-Charts roots", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    await enterCharts(wrapper);
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');

    const plottedHosts = new Set(
      plotlyReact.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(plottedHosts).toEqual(
      new Set([
        "gnc-live-range-altitude",
        "gnc-live-accel",
        "gnc-live-attitude",
        "gnc-live-omega",
        "gnc-live-fins",
        "gnc-live-env",
        "gnc-live-body-loads",
      ]),
    );
    expect(Number(surface.attributes("data-plotly-live-roots"))).toBe(
      plottedHosts.size,
    );
    wrapper.unmount();
  });

  it("removes visible roots from live accounting when their data disappears", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    await enterCharts(wrapper);
    const lab = useGncLiveComparison();
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');
    expect(
      Number(surface.attributes("data-plotly-live-roots")),
    ).toBeGreaterThan(0);

    lab.currentTrajectory = null;
    lab.referenceTrajectory = null;
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();

    const actualLiveRoots = wrapper.findAll("[data-plotly-host]").filter(
      (host) =>
        (
          host.element as HTMLElement & {
            data?: unknown[];
          }
        ).data !== undefined,
    );
    expect(actualLiveRoots).toHaveLength(0);
    expect(surface.attributes("data-plotly-live-roots")).toBe("0");
    wrapper.unmount();
  });

  it("bounds the overview to trajectory to reference lifecycle", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    await enterCharts(wrapper);
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');
    plotlyPurge.mockClear();
    plotlyReact.mockClear();

    await wrapper
      .get('[data-testid="gnc-chart-tab-trajectory"]')
      .trigger("click");
    await flushPromises();

    const overviewPurged = new Set(
      plotlyPurge.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(overviewPurged).toContain("gnc-live-accel");
    expect(overviewPurged).not.toContain("gnc-live-range-altitude");
    const trajectoryDrawn = new Set(
      plotlyReact.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(trajectoryDrawn).toEqual(
      new Set(["gnc-live-range-altitude", "gnc-live-3d-trajectory"]),
    );
    expect(surface.attributes("data-plotly-live-roots")).toBe("2");

    plotlyPurge.mockClear();
    plotlyReact.mockClear();
    await wrapper
      .get('[data-testid="gnc-chart-tab-reference"]')
      .trigger("click");
    await flushPromises();

    const trajectoryPurged = new Set(
      plotlyPurge.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(trajectoryPurged).toContain("gnc-live-3d-trajectory");
    expect(trajectoryPurged).not.toContain("gnc-live-range-altitude");
    const referenceDrawn = new Set(
      plotlyReact.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(referenceDrawn).toEqual(
      new Set([
        "gnc-live-range-altitude",
        "gnc-mission-reference-channel",
        "gnc-mission-runtime-lateral",
        "gnc-mission-runtime-control",
      ]),
    );
    expect(surface.attributes("data-plotly-live-roots")).toBe("4");
    wrapper.unmount();
  });

  it("discards a late Plotly result from a page that lost visibility", async () => {
    const originalReact = plotlyReact.getMockImplementation();
    if (!originalReact) throw new Error("Plotly react mock is unavailable");
    let releaseLateDraw!: () => void;
    let reportLateDrawStarted!: () => void;
    const lateDrawStarted = new Promise<void>((resolve) => {
      reportLateDrawStarted = resolve;
    });
    const lateDrawGate = new Promise<void>((resolve) => {
      releaseLateDraw = resolve;
    });
    let delayed = false;
    plotlyReact.mockImplementation(async (...args: unknown[]) => {
      const host = args[0] as HTMLElement;
      if (!delayed && host.dataset.plotlyHost === "gnc-live-accel") {
        delayed = true;
        reportLateDrawStarted();
        await lateDrawGate;
      }
      await originalReact(...args);
    });

    const lab = useGncLiveComparison();
    const dataset = makeDataset({ apogeeM: 5_000, missM: 12 });
    dataset.samples.forEach((sample, index) => {
      Object.assign(sample, {
        mach: 0.6 + index * 0.1,
        omega_body: [index, index * 2, index * 3],
        fin_deflections: [0.01, -0.01, 0.02, -0.02],
        forces_body: [100, 200, 300],
      });
    });
    lab.currentTrajectory = dataset;
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "readiness" },
    });
    try {
      await lateDrawStarted;
      await wrapper
        .get('[data-testid="gnc-chart-tab-reference"]')
        .trigger("click");
      releaseLateDraw();
      await flushPromises();
      await wrapper.vm.$nextTick();
      await flushPromises();

      const surface = wrapper.get(
        '[data-rule94-surface="gnc-live-comparison"]',
      );
      expect(surface.attributes("data-plotly-live-roots")).toBe("4");
      expect(
        (
          wrapper.get('[data-plotly-host="gnc-live-accel"]')
            .element as HTMLElement & { data?: unknown[] }
        ).data,
      ).toBeUndefined();
    } finally {
      releaseLateDraw();
      wrapper.unmount();
      plotlyReact.mockImplementation(originalReact);
    }
  });

  it("purges all chart roots on Data and redraws only the visible Charts page", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    await enterCharts(wrapper);
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');
    const host = wrapper.get('[data-plotly-host="gnc-live-accel"]')
      .element as object;
    emitPlotly(host, "plotly_hover", { points: [{ x: 1 }] });
    plotlyRelayout.mockClear();

    await wrapper.get('[data-testid="gnc-display-data"]').trigger("click");
    await new Promise((resolve) => window.setTimeout(resolve, 30));
    await flushPromises();

    expect(surface.attributes("data-plotly-live-roots")).toBe("0");
    expect(plotlyRelayout).not.toHaveBeenCalled();

    plotlyReact.mockClear();
    await enterCharts(wrapper);
    const redrawnHosts = new Set(
      plotlyReact.mock.calls.map(
        (call) => (call[0] as HTMLElement).dataset.plotlyHost,
      ),
    );
    expect(redrawnHosts).toEqual(
      new Set([
        "gnc-live-range-altitude",
        "gnc-live-accel",
        "gnc-live-attitude",
        "gnc-live-omega",
        "gnc-live-fins",
        "gnc-live-env",
        "gnc-live-body-loads",
      ]),
    );
    const redrawnHost = wrapper.get('[data-plotly-host="gnc-live-accel"]')
      .element as object;
    emitPlotly(redrawnHost, "plotly_hover", { points: [{ x: 0.5 }] });
    plotlyRelayout.mockClear();
    await wrapper.get('[data-testid="gnc-display-data"]').trigger("click");
    await new Promise((resolve) => window.setTimeout(resolve, 30));
    await flushPromises();
    expect(surface.attributes("data-plotly-live-roots")).toBe("0");
    expect(plotlyRelayout).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("coalesces cursor relayout to at most one call per visible host per frame", async () => {
    const wrapper = await mountCanvasWithOverviewData();
    await enterCharts(wrapper);
    const host = wrapper.get('[data-plotly-host="gnc-live-accel"]')
      .element as object;
    plotlyRelayout.mockClear();
    emitPlotly(host, "plotly_hover", { points: [{ x: 0.25 }] });
    emitPlotly(host, "plotly_hover", { points: [{ x: 0.5 }] });
    emitPlotly(host, "plotly_hover", { points: [{ x: 0.75 }] });
    await new Promise((resolve) => window.setTimeout(resolve, 30));
    await flushPromises();

    const callsPerHost = new Map<unknown, number>();
    for (const call of plotlyRelayout.mock.calls) {
      callsPerHost.set(call[0], (callsPerHost.get(call[0]) ?? 0) + 1);
    }
    expect(Math.max(0, ...callsPerHost.values())).toBeLessThanOrEqual(1);
    wrapper.unmount();
  });

  it("keeps full-chrome live roots within the declared production budget", async () => {
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ apogeeM: 5_000, missM: 12 });
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full" },
    });
    await enterCharts(wrapper);
    const surface = wrapper.get('[data-rule94-surface="gnc-live-comparison"]');

    const budget = Number(surface.attributes("data-plotly-live-root-budget"));
    const roots = Number(surface.attributes("data-plotly-live-roots"));
    const plottedHosts = new Set(plotlyReact.mock.calls.map((call) => call[0]));
    expect(budget).toBe(30);
    expect(roots).toBe(plottedHosts.size);
    expect(roots).toBeLessThanOrEqual(budget);

    await wrapper.get('[data-testid="gnc-display-data"]').trigger("click");
    await flushPromises();
    expect(surface.attributes("data-plotly-live-roots")).toBe("0");
    wrapper.unmount();
  });
});

// ── J-GNC-UI-04 — synchronized consumers ────────────────────────────────
// The acceptance gate: selecting a timestamp OR an event moves EVERY consumer
// (charts, moment inspector, event strip highlight, guidance-program panel)
// to the SAME sample. Proven here with non-default values (t = 2 s, distinct
// per-sample guidance authority) so a stub or a coincidental default cannot
// pass the assertions.
describe("GncLiveComparisonPanel — J-GNC-UI-04 synchronized consumers", () => {
  const GUIDANCE_PROGRAM: GuidanceProgramEffective = {
    source: "authored",
    segments: [
      {
        index: 0,
        law_id: "pitch-program",
        guard: "burnout",
        guard_value: null,
        activated_at_s: 0.0,
        activated_at_flight_phase: 3,
        exited_at_s: 1.5,
        exited_at_flight_phase: 6,
      },
      {
        index: 1,
        law_id: "passthrough",
        guard: "flight_phase_reached",
        guard_value: 8,
        activated_at_s: 1.5,
        activated_at_flight_phase: 6,
        exited_at_s: 2.5,
        exited_at_flight_phase: 8,
      },
      {
        index: 2,
        law_id: "apn",
        guard: "manual",
        guard_value: null,
        activated_at_s: 2.5,
        activated_at_flight_phase: 8,
        exited_at_s: null,
        exited_at_flight_phase: null,
      },
    ],
  };

  // Distinct command authority per sample so the guidance panel's displayed
  // authority is a real function of the pinned time, not a constant.
  function syncTraceSample(t: number, authorityIndex: number): GncTraceSample {
    return {
      tick: Math.round(t * 100),
      t,
      flight_phase: 8,
      nav_fired: true,
      guidance_fired: true,
      control_fired: true,
      allocation_fired: true,
      tick_us: 0,
      keep_running: true,
      sat_flag: false,
      allocator_saturation_available: true,
      allocator_saturated: false,
      nav: {
        pos_ned: [0, 0, 0],
        vel_ned: [0, 0, 0],
        quat: [1, 0, 0, 0],
        omega_body: [0, 0, 0],
        accel_body: [0, 0, 0],
        has_accel_body: false,
        mass: 100,
        thrust: 0,
        alt: 0,
        actuator_positions: [],
        has_actuator_positions: false,
        los_rate_meas_ned: [0, 0, 0],
        has_los_rate_meas: false,
        seeker_gated: false,
        target_accel_est_ned: [0, 0, 0],
        has_target_accel_est: false,
        has_covariance: false,
        covariance_rows: 0,
        covariance_cols: 0,
        covariance_trace: 0,
        has_filter_diagnostics: false,
        innovation_norm: 0,
        innovation_chi2: 0,
        rejections_total: 0,
        q_dynamic_pa_used: 0,
        previous_q_dynamic_pa: 0,
        has_previous_q_dynamic_pa: false,
        air_data_source: 0,
      },
      guidance: {
        mode: 0,
        accel_cmd_ned: [0, 0, 0],
        has_accel_cmd: false,
        quat_cmd: [1, 0, 0, 0],
        has_quat_cmd: false,
        omega_cmd: [0, 0, 0],
        has_omega_cmd: false,
        thrust_cmd: 0,
        has_thrust_cmd: false,
        los_los_rate: [0, 0, 0],
        has_los_los_rate: false,
        time_to_go: 0,
        has_time_to_go: false,
        angular_accel_cmd_body: [0, 0, 0],
        has_angular_accel_cmd: false,
        diagnostic_kind: 0,
        is_augmented_pn: false,
        los_filter_rejections: 0,
        has_min_range: false,
        min_range_m: 0,
        has_opn_diagnostics: false,
        opn_t_go: 0,
        opn_closing_speed: 0,
        opn_zem: [0, 0, 0],
        has_program: true,
        program_segment_count: 3,
        program_calculating_mask: 1 << authorityIndex,
        program_authority_index: authorityIndex,
        controller_selected_output_domains: ["acceleration_ned"],
      },
      control: {
        moment_body: [0, 0, 0],
        force_body: [0, 0, 0],
        saturated: false,
        has_rcs_request: false,
        rcs_request_count: 0,
        rcs_request_l1: 0,
        diagnostic_kind: 0,
        has_pid_integrators: false,
        omega_integrator: [0, 0, 0],
        attitude_integrator: [0, 0, 0],
        has_lqr_diagnostics: false,
        lqr_gain_rows: 0,
        lqr_gain_cols: 0,
        lqr_gain_fro_norm: 0,
        lqr_cost_trace: 0,
        lqr_dare_iterations: 0,
        has_sliding_diagnostics: false,
        sliding_surface: [0, 0, 0],
        unsat_moment_body: [0, 0, 0],
        has_mpc_diagnostics: false,
        mpc_iterations: 0,
        mpc_converged: false,
        mpc_primal_residual: 0,
        mpc_dual_residual: 0,
        mpc_solution_l1: 0,
        has_hinf_diagnostics: false,
        hinf_controller_order: 0,
        hinf_state_l1: 0,
        has_active_gains: false,
        active_gain_count: 0,
        active_gains: [],
      },
      actuator: {
        fin_cmd: [0, 0, 0, 0],
        tvc_gimbal: [],
        rcs_pulse_count: 0,
        rcs_pulse_l1: 0,
      },
      actual: {
        fin_deflections: [0, 0, 0, 0],
        fin_pos_saturated: [false, false, false, false],
        fin_rate_saturated: [false, false, false, false],
        any_saturated: false,
        motor_anomaly: false,
        mach: 1.0,
        dynamic_pressure: 1000,
        alpha: 0,
        beta: 0,
        CA: 0.3,
        CN: 0.2,
        CM: -0.01,
        forces_body: [0, 0, 0],
        moments_body: [0, 0, 0],
        has_hinge_moment: false,
        hinge_moment_per_fin_Nm: [0, 0, 0, 0],
      },
    } as unknown as GncTraceSample;
  }

  function guidanceTraceByTime(): GncTraceSample[] {
    return [0, 1, 2, 3].map((t) =>
      syncTraceSample(t, t < 2 ? 0 : t === 2 ? 1 : 2),
    );
  }

  function makeSyncDataset(): TelemetryDataset {
    const dataset = makeDataset({
      apogeeM: 5000,
      missM: 12,
      nPoints: 4,
      gncTrace: guidanceTraceByTime(),
    });
    // A real max-Q engineering moment at t = 2 s (the sample the operator will
    // navigate to). The event strip derives this from meta + sample q.
    (dataset.meta as Record<string, unknown>).maxQIndex = 2;
    (dataset.meta as Record<string, unknown>).max_q_pa = 64_200;
    (dataset.meta as Record<string, unknown>).guidanceProgramEffective =
      GUIDANCE_PROGRAM;
    dataset.samples[2]!.q = 60_000;
    // Spatial values so the HUD range readout is unambiguous at t = 2 s.
    Object.assign(dataset.samples[2]!, { north_m: 2000, east_m: 0, yaw: 37 });
    return dataset;
  }

  async function flushCursorVisuals(): Promise<void> {
    await new Promise((resolve) => window.setTimeout(resolve, 24));
    await flushPromises();
  }

  async function mountSynced() {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas" },
      attachTo: document.body,
    });
    await flushPromises();
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeSyncDataset();
    await flushPromises();
    await wrapper.vm.$nextTick();
    await flushPromises();
    return { wrapper, lab };
  }

  it("event selection pins the cursor and moves the inspector, event strip and guidance panel to the same sample", async () => {
    const { wrapper } = await mountSynced();
    await wrapper.find('[data-testid="gnc-display-charts"]').trigger("click");
    await flushPromises();

    // Guidance panel starts on the last program sample (t = 3 → apn).
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("apn (#3)");

    await wrapper.find('[data-event-id="max-q"]').trigger("click");
    await flushCursorVisuals();

    // Consumer 1 — moment inspector at t = 2 s.
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 2.000 s");
    // Consumer 2 — event strip highlights the selected moment.
    expect(
      wrapper.find('[data-event-id="max-q"]').attributes("aria-pressed"),
    ).toBe("true");
    // Consumer 3 — guidance panel now tracks the t = 2 s sample (authority 1).
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("passthrough (#2)");
    expect(
      wrapper.get('[data-testid="gnc-guidance-lifecycle-time"]').text(),
    ).toContain("runtime state at cursor t=2.000 s");

    wrapper.unmount();
  });

  it("timestamp selection from a chart moves guidance, inspector and event highlight to the same sample", async () => {
    const { wrapper } = await mountSynced();

    // Charts is the default. Pin t = 2 s from the shared Plotly cursor path.
    const chartHost = wrapper.get('[data-plotly-host="gnc-live-accel"]')
      .element as object;
    emitPlotly(chartHost, "plotly_click", { points: [{ x: 2 }] });
    await flushCursorVisuals();

    // Consumer 1 — guidance panel tracks the pinned time (authority 1), not
    // the run's last sample.
    expect(
      wrapper.get('[data-testid="gnc-guidance-authority"]').text(),
    ).toContain("passthrough (#2)");

    // Consumer 2 — moment inspector at the same t = 2 s.
    expect(
      wrapper.find('[data-testid="gnc-moment-inspector"]').text(),
    ).toContain("t = 2.000 s");
    // Consumer 3 — a plain timestamp (no explicit event click) still lights
    // up the moment that lives at that sample.
    expect(
      wrapper.find('[data-event-id="max-q"]').attributes("aria-pressed"),
    ).toBe("true");

    wrapper.unmount();
  });

  it("emphasizes the active work-mode preset's event domains and lands the charts on its page", async () => {
    const { wrapper } = await mountSynced();
    await wrapper.setProps({ activeWorkMode: "diagnose" });
    await flushPromises();
    await wrapper.find('[data-testid="gnc-display-charts"]').trigger("click");
    await flushPromises();

    // The diagnose preset lands on the diag chart page.
    expect(
      wrapper
        .find('[data-testid="gnc-chart-tab-diag"]')
        .attributes("aria-selected"),
    ).toBe("true");

    // The max-Q landmark is NOT a diagnose-emphasized domain, so it carries no
    // priority marker; a control/limit domain would. Emphasis never reorders
    // or hides the timeline — the moment is still present.
    expect(wrapper.find('[data-event-id="max-q"]').exists()).toBe(true);
    expect(
      wrapper.find('[data-event-id="max-q"]').attributes("data-emphasized"),
    ).toBeUndefined();

    wrapper.unmount();
  });
});

describe("GncLiveComparisonPanel — operational Alerts rail and inspector", () => {
  function advisoryWarnings(count: number): RunWarning[] {
    return Array.from({ length: count }, (_, index) => ({
      rule: `rule-alert-${index}`,
      severity: "warn" as const,
      message: `Advisory ${index + 1}`,
      details: index === 0 ? { time_s: 1.25 } : {},
    }));
  }

  function addViolationAndAdvisories(
    lab: ReturnType<typeof useGncLiveComparison>,
    total: number,
  ): void {
    lab.currentWarnings = advisoryWarnings(Math.max(0, total - 1));
    lab.currentRunSidecars = {
      gLoad: null,
      envelope: {
        max_q_pa_configured: 40_000,
        peak_q_pa: 41_000,
        geofence_max_range_m_configured: 0,
        peak_range_m: 0,
        geofence_max_altitude_m_configured: 0,
        peak_altitude_m: 0,
        geofence_lateral_bound_m_configured: 0,
        peak_lateral_m: 0,
        violated: true,
        violation_reason: "max_q",
      },
    };
  }

  async function mountAlertsCanvas(
    count = 4,
    width = 1920,
  ): Promise<{
    wrapper: VueWrapper;
    lab: ReturnType<typeof useGncLiveComparison>;
  }> {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: width,
    });
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "canvas", activeWorkMode: "readiness" },
      attachTo: document.body,
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset({ nPoints: 8 });
    if (count > 0) addViolationAndAdvisories(lab, count);
    await flushPromises();
    await wrapper.vm.$nextTick();
    return { wrapper, lab };
  }

  it("keeps four alerts in the 52px operational rail and out of decision-context", async () => {
    const { wrapper } = await mountAlertsCanvas(4);
    const decisionContext = wrapper.get('[data-testid="gnc-decision-context"]');
    const rail = decisionContext.get('[data-testid="gnc-eff-program"]');
    const trigger = rail.get('[data-testid="gnc-alerts-inspector-trigger"]');

    expect(rail.classes()).toContain("min-h-[3.25rem]");
    expect(
      decisionContext.find('[data-testid="gnc-alert-hierarchy"]').exists(),
    ).toBe(false);
    expect(trigger.get('[data-testid="gnc-alerts-trigger-count"]').text()).toBe(
      "4",
    );
    expect(
      trigger.get('[data-testid="gnc-alerts-trigger-severity"]').text(),
    ).toBe("Violation");
    expect(trigger.attributes("data-alert-tone")).toBe("violation");
    expect(trigger.attributes("aria-expanded")).toBe("false");
    expect(wrapper.find('[data-testid="gnc-alerts-inspector"]').exists()).toBe(
      false,
    );

    await trigger.trigger("click");
    await flushPromises();
    const inspector = wrapper.get('[data-testid="gnc-alerts-inspector"]');
    expect(trigger.attributes("aria-expanded")).toBe("true");
    expect(inspector.attributes("data-alert-count")).toBe("4");
    expect(inspector.attributes("data-layout-contract")).toBe("overlay");
    expect(inspector.attributes("style")).toContain("width: 480px");
    expect(inspector.attributes("style")).toContain("right: 0");
    expect(inspector.attributes("style")).toContain("left: auto");
    expect(inspector.findAll('[data-testid="gnc-alert-message"]')).toHaveLength(
      4,
    );
    expect(
      inspector
        .get('[data-testid="gnc-alert-hierarchy"]')
        .attributes("data-presentation"),
    ).toBe("embedded");
    wrapper.unmount();
  });

  it("reports exact 0, 1, 4 and 10 counts without adding inline hierarchy height", async () => {
    for (const count of [0, 1, 4, 10]) {
      const { wrapper, lab } = await mountAlertsCanvas(0);
      if (count > 0) addViolationAndAdvisories(lab, count);
      await flushPromises();
      const trigger = wrapper.get(
        '[data-testid="gnc-alerts-inspector-trigger"]',
      );
      expect(
        trigger.get('[data-testid="gnc-alerts-trigger-count"]').text(),
      ).toBe(String(count));
      expect(
        wrapper
          .get('[data-testid="gnc-decision-context"]')
          .find('[data-testid="gnc-alert-hierarchy"]')
          .exists(),
      ).toBe(false);
      if (count === 0)
        expect(trigger.attributes("aria-label")).toBe("No alerts");

      await trigger.trigger("click");
      await flushPromises();
      expect(
        wrapper
          .get('[data-testid="gnc-alerts-inspector"]')
          .attributes("data-alert-count"),
      ).toBe(String(count));
      expect(
        wrapper.findAll('[data-testid="gnc-alerts-inspector"] [data-alert-id]'),
      ).toHaveLength(count);
      wrapper.unmount();
    }
  });

  it("opens from Charts, Data and Explore without switching mode", async () => {
    const { wrapper } = await mountAlertsCanvas(4);
    const trigger = wrapper.get('[data-testid="gnc-alerts-inspector-trigger"]');

    for (const mode of ["data", "explore", "charts"] as const) {
      await wrapper.get(`[data-testid="gnc-display-${mode}"]`).trigger("click");
      await flushPromises();
      if (trigger.attributes("aria-expanded") === "true") {
        await wrapper
          .get('[data-testid="gnc-alerts-inspector-close"]')
          .trigger("click");
      }
      await trigger.trigger("click");
      await flushPromises();
      expect(
        wrapper
          .get(`[data-testid="gnc-display-${mode}"]`)
          .attributes("aria-pressed"),
      ).toBe("true");
      expect(
        wrapper.find('[data-testid="gnc-alerts-inspector"]').exists(),
      ).toBe(true);
    }
    wrapper.unmount();
  });

  it("returns focus on close/Escape and keeps Alerts mutually exclusive with Diagnosis", async () => {
    const { wrapper } = await mountAlertsCanvas(4);
    const alertsTrigger = wrapper.get(
      '[data-testid="gnc-alerts-inspector-trigger"]',
    );
    const analysisTrigger = wrapper.get(
      '[data-testid="gnc-analysis-drawer-trigger"]',
    );

    await alertsTrigger.trigger("click");
    await analysisTrigger.trigger("click");
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-alerts-inspector"]').exists()).toBe(
      false,
    );
    expect(analysisTrigger.attributes("aria-expanded")).toBe("true");

    await alertsTrigger.trigger("click");
    await flushPromises();
    expect(analysisTrigger.attributes("aria-expanded")).toBe("false");
    const close = wrapper.get('[data-testid="gnc-alerts-inspector-close"]');
    await close.trigger("click");
    await flushPromises();
    expect(document.activeElement).toBe(alertsTrigger.element);

    await alertsTrigger.trigger("click");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await flushPromises();
    expect(wrapper.find('[data-testid="gnc-alerts-inspector"]').exists()).toBe(
      false,
    );
    expect(document.activeElement).toBe(alertsTrigger.element);
    wrapper.unmount();
  });

  it("resizes 360/480/640 with RTL-correct logical semantics", async () => {
    const { wrapper } = await mountAlertsCanvas(4);
    await wrapper
      .get('[data-testid="gnc-alerts-inspector-trigger"]')
      .trigger("click");
    const resize = wrapper.get('[data-testid="gnc-alerts-inspector-resize"]');
    expect(resize.attributes("aria-valuenow")).toBe("480");
    await resize.trigger("keydown", { key: "Home" });
    expect(resize.attributes("aria-valuenow")).toBe("360");
    await resize.trigger("keydown", { key: "End" });
    expect(resize.attributes("aria-valuenow")).toBe("640");
    await resize.trigger("keydown", { key: "ArrowRight" });
    expect(resize.attributes("aria-valuenow")).toBe("616");
    wrapper.unmount();

    const { useI18n } = await import("@/i18n/useI18n");
    useI18n().setLocale("ar");
    const rtl = await mountAlertsCanvas(4);
    await rtl.wrapper
      .get('[data-testid="gnc-alerts-inspector-trigger"]')
      .trigger("click");
    const rtlInspector = rtl.wrapper.get(
      '[data-testid="gnc-alerts-inspector"]',
    );
    expect(rtlInspector.attributes("style")).toContain("direction: rtl");
    expect(rtlInspector.attributes("style")).toContain("left: 0");
    expect(rtlInspector.attributes("style")).toContain("right: auto");
    const rtlResize = rtl.wrapper.get(
      '[data-testid="gnc-alerts-inspector-resize"]',
    );
    await rtlResize.trigger("keydown", { key: "Home" });
    await rtlResize.trigger("keydown", { key: "ArrowRight" });
    expect(rtlResize.attributes("aria-valuenow")).toBe("384");
    rtl.wrapper.unmount();
    useI18n().setLocale("en");
  });

  it("uses a bounded floating bottom sheet below desktop without changing mode", async () => {
    const { wrapper } = await mountAlertsCanvas(10, 1024);
    await wrapper
      .get('[data-testid="gnc-alerts-inspector-trigger"]')
      .trigger("click");
    const inspector = wrapper.get('[data-testid="gnc-alerts-inspector"]');
    expect(inspector.attributes("data-layout-contract")).toBe(
      "bounded-bottom-sheet",
    );
    expect(inspector.classes()).toContain("absolute");
    expect(inspector.classes()).toContain("bottom-0");
    expect(inspector.classes()).toContain("max-h-[min(65dvh,32rem)]");
    expect(
      inspector.get('[data-testid="gnc-alerts-inspector-scroll"]').classes(),
    ).toContain("overflow-y-auto");
    expect(
      inspector.find('[data-testid="gnc-alerts-inspector-resize"]').exists(),
    ).toBe(false);
    const close = inspector.get('[data-testid="gnc-alerts-inspector-close"]');
    expect(close.classes()).toContain("h-11");
    expect(close.classes()).toContain("w-11");
    expect(close.classes()).not.toContain("sm:h-9");
    expect(close.classes()).not.toContain("sm:w-9");
    wrapper.unmount();
  });

  it("keeps the 375px operational rail one 52px row with an unclipped exact-count action", async () => {
    const { wrapper } = await mountAlertsCanvas(10, 375);
    const decisionContext = wrapper.get('[data-testid="gnc-decision-context"]');
    const rail = decisionContext.get('[data-testid="gnc-eff-program"]');
    const railLayout = rail.get(":scope > div");
    const trigger = rail.get('[data-testid="gnc-alerts-inspector-trigger"]');

    expect(rail.classes()).toContain("h-[3.25rem]");
    expect(rail.classes()).toContain("min-h-[3.25rem]");
    expect(rail.classes()).toContain("overflow-hidden");
    expect(railLayout.classes()).toContain("flex-nowrap");
    expect(railLayout.classes()).not.toContain("flex-wrap");
    expect(
      rail.get('[data-testid="gnc-eff-program-empty"]').classes(),
    ).toContain("hidden");
    expect(trigger.get('[data-testid="gnc-alerts-trigger-count"]').text()).toBe(
      "10",
    );
    expect(
      trigger.get('[data-testid="gnc-alerts-trigger-severity"]').text(),
    ).toBe("Violation");
    expect(trigger.element.closest('[data-testid="gnc-eff-program"]')).toBe(
      rail.element,
    );
    wrapper.unmount();
  });

  it("preserves the complete inline hierarchy in full document chrome", async () => {
    const wrapper = mount(GncLiveComparisonPanel, {
      props: { chrome: "full" },
    });
    const lab = useGncLiveComparison();
    lab.currentTrajectory = makeDataset();
    addViolationAndAdvisories(lab, 4);
    await flushPromises();
    expect(
      wrapper.find('[data-testid="gnc-alerts-inspector-trigger"]').exists(),
    ).toBe(false);
    expect(
      wrapper
        .get('[data-testid="gnc-alert-hierarchy"]')
        .attributes("data-presentation"),
    ).toBe("full");
    expect(wrapper.findAll('[data-testid="gnc-alert-message"]')).toHaveLength(
      4,
    );
    wrapper.unmount();
  });
});
