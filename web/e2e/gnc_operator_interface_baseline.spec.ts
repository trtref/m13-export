/**
 * J-GNC-UI-00 — runtime layout and basic accessibility baseline.
 *
 * Pixel evidence is captured by capture_gnc_operator_interface_baseline.mjs.
 * This CI-safe companion checks the same target viewports without writing
 * artifacts or depending on a completed simulator result.
 */
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

import { gotoStablePath } from "./helpers/stable-navigation";

const TARGET_VIEWPORTS = [
  { id: "operator-primary", width: 1920, height: 1080 },
  { id: "operator-minimum", width: 1366, height: 768 },
  { id: "compact-landscape", width: 1024, height: 768 },
  { id: "mobile-operator", width: 375, height: 812 },
] as const;

/**
 * The route guard requires approved Vehicle + Mission dependency entries.
 * This harness grants route access only; it does not seed wizard drafts,
 * backend records, telemetry, metrics, signatures, or a catalog scenario.
 * The captured GNC surface therefore remains visibly sandbox-sourced.
 */
async function seedRouteAccess(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const artifact = (status: "approved" | "locked") => ({
      status,
      contentHash: status === "approved" ? "e2e-route-access" : null,
      signedPayloadHash: null,
      upstreamHashes: {},
      approvedAt: status === "approved" ? "2026-07-26T00:00:00.000Z" : null,
      approvedBy: status === "approved" ? "e2e-route-access-harness" : null,
      signature: status === "approved" ? "e2e-route-access" : null,
      invalidationReason: null,
    });
    localStorage.setItem(
      "jihad.deps.v1",
      JSON.stringify({
        vehicle: artifact("approved"),
        mission: artifact("approved"),
        gnc: artifact("locked"),
        simulate: artifact("locked"),
        verify: artifact("locked"),
        hardware: artifact("locked"),
        validate: artifact("locked"),
        burn: artifact("locked"),
        calibration: artifact("locked"),
      }),
    );
  });
}

async function login(page: Page): Promise<void> {
  await seedRouteAccess(page);
  await gotoStablePath(page, "/login");
  await page.locator('input[autocomplete="username"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });
}

async function openCockpit(page: Page): Promise<void> {
  await page.evaluate(() => {
    localStorage.removeItem("jihad.gnc.simSettings.v2");
    localStorage.removeItem("jihad.gnc.simSettingsConfirmed.v2");
    localStorage.removeItem("jihad.gnc.inspector.open.v2");
  });
  await gotoStablePath(page, "/stage/gnc/live-lab");
  const confirm = page.getByTestId("gnc-sim-gate-confirm");
  const cockpit = page.getByTestId("gnc-cockpit-shell");
  const maximumConfirmations = 3;

  // The first confirmation may deterministically tighten an incompatible
  // timestep (for example 0.01 s -> 0.001 s) and remount the gate so the
  // operator explicitly confirms the scheduler-compatible value. Follow that
  // bounded state transition instead of assuming every gate is single-step.
  for (let attempt = 1; attempt <= maximumConfirmations; attempt += 1) {
    if (await cockpit.isVisible()) break;

    await expect(confirm).toBeVisible({ timeout: 10_000 });
    const currentGate = await confirm.elementHandle();
    if (currentGate === null) {
      throw new Error(
        `GNC sim-settings gate disappeared before confirmation ${attempt}`,
      );
    }

    await confirm.click();
    await page.waitForFunction((element) => !element.isConnected, currentGate, {
      timeout: 10_000,
    });
    await currentGate.dispose();
  }

  if (!(await cockpit.isVisible())) {
    throw new Error(
      `GNC sim-settings gate did not settle after ${maximumConfirmations} confirmations`,
    );
  }
  const manualMode = page.getByTestId("gnc-run-mode-manual");
  await manualMode.click();
  await expect(manualMode).toHaveAttribute("aria-pressed", "true");
}

interface BrowserAudit {
  documentOverflowPx: number;
  cockpitOverflowPx: number;
  decisionContextScroll: {
    clientHeightPx: number;
    scrollHeightPx: number;
    overflowY: string;
    bottomReachable: boolean;
  } | null;
  chartWorkspaceScroll: {
    clientHeightPx: number;
    scrollHeightPx: number;
    overflowY: string;
    bottomReachable: boolean;
  } | null;
  namelessInteractive: string[];
  unlabeledFormControls: string[];
  duplicateIds: string[];
  visibleMainCount: number;
  commandStripVisible: boolean;
  canvasVisible: boolean;
  shortcutHintVisible: boolean;
  reviewActionVisible: boolean;
}

type MatrixState = "pending" | "failure" | "unavailable" | "ready";
type Ui07SemanticState = "design-run" | "replay" | "error" | "stale";
type MatrixWorkMode = "readiness" | "compare" | "diagnose" | "evidence";
type MatrixRepresentation = "charts" | "data";

interface StateMatrixRow {
  id: string;
  state: MatrixState;
  workMode: MatrixWorkMode;
  representation: MatrixRepresentation;
  viewport: { width: 1920 | 1366; height: 1200 | 768 };
  expectsRecovery: boolean;
}

/**
 * Pairwise state registry: every supported dimension and every critical state
 * is named here. Failure is exercised in both result representations at the
 * minimum viewport because both remain part of the operator workflow.
 */
const STATE_MATRIX: readonly StateMatrixRow[] = [
  {
    id: "pending-readiness-charts-primary",
    state: "pending",
    workMode: "readiness",
    representation: "charts",
    viewport: { width: 1920, height: 1200 },
    expectsRecovery: false,
  },
  {
    id: "unavailable-evidence-charts-minimum",
    state: "unavailable",
    workMode: "evidence",
    representation: "charts",
    viewport: { width: 1366, height: 768 },
    expectsRecovery: false,
  },
  {
    id: "ready-compare-data-minimum",
    state: "ready",
    workMode: "compare",
    representation: "data",
    viewport: { width: 1366, height: 768 },
    expectsRecovery: false,
  },
  {
    id: "ready-diagnose-charts-primary",
    state: "ready",
    workMode: "diagnose",
    representation: "charts",
    viewport: { width: 1920, height: 1200 },
    expectsRecovery: false,
  },
  {
    id: "failure-readiness-data-minimum",
    state: "failure",
    workMode: "readiness",
    representation: "data",
    viewport: { width: 1366, height: 768 },
    expectsRecovery: true,
  },
  {
    id: "failure-readiness-charts-minimum",
    state: "failure",
    workMode: "readiness",
    representation: "charts",
    viewport: { width: 1366, height: 768 },
    expectsRecovery: true,
  },
] as const;

async function installMatrixHarness(page: Page): Promise<void> {
  await page.evaluate(async () => {
    const loadModule = new Function(
      "specifier",
      "return import(specifier)",
    ) as (specifier: string) => Promise<Record<string, unknown>>;
    const storeModule = await loadModule("/src/stores/useGncLiveComparison.ts");
    const telemetryModule = await loadModule("/src/lib/mock-telemetry.ts");
    const useGncLiveComparison = storeModule.useGncLiveComparison as () => {
      cancelInFlight: () => void;
      unwireWatchers: () => void;
      runningReference: boolean;
      runningCurrent: boolean;
      loadingReference: boolean;
      referenceError: Error | null;
      currentError: Error | null;
      referenceTrajectory: unknown;
      currentTrajectory: unknown;
      referenceRunResponse: unknown;
      currentRunResponse: unknown;
      currentAcceptance: unknown;
      currentRunSidecars: unknown;
      referenceExportIdentity: unknown;
      referenceSource: "sim_naked" | "telemetry";
      referenceLabel: string;
      referenceKey: string;
      referenceKeyDerived: string;
      loadReferenceFromTelemetry: (dataset: unknown, label: string) => void;
    };
    const generateMockTelemetry =
      telemetryModule.generateMockTelemetry as (options: {
        dt: number;
        seed: number;
      }) => {
        meta: Record<string, unknown>;
      };
    const lab = useGncLiveComparison();
    Object.assign(window, {
      __gncStateMatrixHarness: { lab, generateMockTelemetry },
    });
  });
}

async function setMatrixState(page: Page, state: MatrixState): Promise<void> {
  await page.evaluate((nextState) => {
    const harness = (
      window as Window & {
        __gncStateMatrixHarness: {
          lab: {
            cancelInFlight: () => void;
            unwireWatchers: () => void;
            runningReference: boolean;
            runningCurrent: boolean;
            loadingReference: boolean;
            referenceError: Error | null;
            currentError: Error | null;
            referenceTrajectory: unknown;
            currentTrajectory: unknown;
            referenceRunResponse: unknown;
            currentRunResponse: unknown;
            currentAcceptance: unknown;
            currentRunSidecars: unknown;
            referenceExportIdentity: unknown;
            referenceSource: "sim_naked" | "telemetry";
            referenceLabel: string;
            referenceKey: string;
            referenceKeyDerived: string;
          };
          generateMockTelemetry: (options: { dt: number; seed: number }) => {
            meta: Record<string, unknown>;
          };
        };
      }
    ).__gncStateMatrixHarness;
    const { lab, generateMockTelemetry } = harness;
    lab.cancelInFlight();
    lab.unwireWatchers();
    lab.runningReference = false;
    lab.runningCurrent = false;
    lab.loadingReference = false;
    lab.referenceError = null;
    lab.currentError = null;
    lab.referenceTrajectory = null;
    lab.currentTrajectory = null;
    lab.referenceRunResponse = null;
    lab.currentRunResponse = null;
    lab.currentAcceptance = null;
    lab.currentRunSidecars = null;
    lab.referenceExportIdentity = null;
    lab.referenceSource = "sim_naked";
    lab.referenceLabel = "No-control simulation";
    lab.referenceKey = lab.referenceKeyDerived;

    if (nextState === "pending") {
      lab.runningCurrent = true;
      return;
    }
    if (nextState === "unavailable") return;

    const diagnostic = generateMockTelemetry({ dt: 1, seed: 7301 });
    const current = generateMockTelemetry({ dt: 1, seed: 7302 });
    const failed = nextState === "failure";
    const impact = {
      kind: failed ? "horizon" : "target_intercept",
      t_s: 142,
      altitude_m: failed ? 180 : 0,
      reason: failed
        ? "E2E state-matrix horizon before terminal intercept"
        : "E2E state-matrix target intercept",
    };
    current.meta.impactEvent = impact;
    current.meta.missDistanceM = failed ? 125 : 4;
    current.meta.missHit = !failed;
    current.meta.missSuccessRadiusM = 25;
    current.meta.missPhysicalHit = !failed;
    current.meta.missTargetRadiusM = 25;
    current.meta.missTofMet = !failed;
    current.meta.missMetricKind = "closest_approach";
    current.meta.missIntercepted = !failed;
    current.meta.subsystemHealth = {
      source: "e2e-state-matrix",
      nodes: [
        {
          subsystem: "navigation",
          status: failed ? "failed" : "ok",
          reason_code: failed ? "innovation_gate" : "nominal",
          reason_text: failed
            ? "E2E navigation innovation gate exceeded"
            : "E2E navigation chain nominal",
          source: "e2e-state-matrix",
          sample_time_s: 42,
          causal_role: failed ? "confirmed_cause" : "not_isolated",
          linked_chart_id: "nav-health",
        },
      ],
    };

    lab.referenceTrajectory = diagnostic;
    lab.currentTrajectory = current;
    lab.currentRunResponse = {
      preset: "e2e-state-matrix",
      duration: 142,
      steps: 143,
      final_time: 142,
      max_altitude: current.meta.apogee_m,
      flight_phase_final: failed ? 11 : 14,
      impact_event: impact,
      history: [],
      reliable: true,
      warnings: [],
    };
  }, state);
}

async function setUi07SemanticState(
  page: Page,
  state: Ui07SemanticState,
): Promise<void> {
  if (state === "design-run" || state === "stale") {
    await setMatrixState(page, "ready");
  } else {
    await setMatrixState(page, "unavailable");
  }

  await page.evaluate((nextState) => {
    const harness = (
      window as Window & {
        __gncStateMatrixHarness: {
          lab: {
            currentError: Error | null;
            referenceExportIdentity: unknown;
            referenceKey: string;
            referenceKeyDerived: string;
            loadReferenceFromTelemetry: (
              dataset: unknown,
              label: string,
            ) => void;
          };
          generateMockTelemetry: (options: { dt: number; seed: number }) => {
            meta: Record<string, unknown>;
          };
        };
      }
    ).__gncStateMatrixHarness;

    if (nextState === "error") {
      harness.lab.currentError = new Error(
        "UI07 deterministic design-run failure",
      );
      return;
    }
    if (nextState === "stale") {
      harness.lab.referenceKey = `ui07-stale:${harness.lab.referenceKeyDerived}`;
      return;
    }
    if (nextState !== "replay") return;

    const archiveId = "mcap-ui07-replay";
    const label = "UI07 MCAP replay fixture";
    const replay = harness.generateMockTelemetry({ dt: 1, seed: 7407 });
    harness.lab.loadReferenceFromTelemetry(replay, label);
    harness.lab.referenceExportIdentity = {
      source_kind: "mcap",
      archive: {
        archive_id: archiveId,
        label,
        profile: "ui07-e2e",
        library: "deterministic-fixtures",
        created_at: "2026-07-28T00:00:00.000Z",
        finalized_at: "2026-07-28T00:01:00.000Z",
      },
    };
  }, state);
}

async function auditBrowser(page: Page): Promise<BrowserAudit> {
  return page.evaluate(() => {
    const visible = (element: Element): element is HTMLElement => {
      if (!(element instanceof HTMLElement)) return false;
      const style = window.getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return (
        style.display !== "none" &&
        style.visibility !== "hidden" &&
        rect.width > 0 &&
        rect.height > 0
      );
    };
    const identify = (element: Element): string => {
      const html = element as HTMLElement;
      return (
        html.getAttribute("data-testid") ||
        html.getAttribute("data-section") ||
        html.id ||
        html.tagName.toLowerCase()
      );
    };
    const interactive = Array.from(
      document.querySelectorAll(
        'button, a[href], input, select, textarea, [role="button"], [role="tab"]',
      ),
    ).filter(visible);
    const namelessInteractive = interactive
      .filter((element) => {
        const html = element as HTMLElement;
        return !(
          html.getAttribute("aria-label")?.trim() ||
          html.getAttribute("aria-labelledby")?.trim() ||
          html.getAttribute("title")?.trim() ||
          html.textContent?.trim()
        );
      })
      .map(identify);

    const formControls = Array.from(
      document.querySelectorAll("input, select, textarea"),
    ).filter(visible);
    const unlabeledFormControls = formControls
      .filter((element) => {
        const html = element as HTMLInputElement;
        if (
          html.getAttribute("aria-label")?.trim() ||
          html.getAttribute("aria-labelledby")?.trim() ||
          html.getAttribute("title")?.trim()
        ) {
          return false;
        }
        if (
          html.id &&
          document.querySelector(`label[for="${CSS.escape(html.id)}"]`)
        ) {
          return false;
        }
        return html.closest("label") === null;
      })
      .map(identify);

    const idCounts = new Map<string, number>();
    document.querySelectorAll("[id]").forEach((element) => {
      idCounts.set(element.id, (idCounts.get(element.id) ?? 0) + 1);
    });
    const duplicateIds = [...idCounts.entries()]
      .filter(([, count]) => count > 1)
      .map(([id]) => id);

    const cockpit = document.querySelector<HTMLElement>(
      '[data-testid="gnc-cockpit-shell"]',
    );
    const commandStrip = document.querySelector(
      '[data-testid="gnc-command-strip"]',
    );
    const canvas = document.querySelector('[data-testid="gnc-flight-canvas"]');
    const shortcutHint = document.querySelector(
      '[data-testid="gnc-shortcut-hint"]',
    );
    const reviewAction = document.querySelector(
      '[data-testid="gnc-open-review"]',
    );
    const chartWorkspace = document.querySelector<HTMLElement>(
      '[data-testid="gnc-chart-primary-workspace"]',
    );
    const decisionContext = document.querySelector<HTMLElement>(
      '[data-testid="gnc-decision-context"]',
    );
    const scrollAudit = (element: HTMLElement) => {
      const originalScrollTop = element.scrollTop;
      const maximumScrollTop = Math.max(
        0,
        element.scrollHeight - element.clientHeight,
      );
      element.scrollTop = maximumScrollTop;
      const bottomReachable =
        Math.abs(element.scrollTop - maximumScrollTop) <= 1;
      element.scrollTop = originalScrollTop;
      return {
        clientHeightPx: element.clientHeight,
        scrollHeightPx: element.scrollHeight,
        overflowY: getComputedStyle(element).overflowY,
        bottomReachable,
      };
    };
    const chartWorkspaceScroll = chartWorkspace
      ? scrollAudit(chartWorkspace)
      : null;
    const decisionContextScroll = decisionContext
      ? scrollAudit(decisionContext)
      : null;

    return {
      documentOverflowPx: Math.max(
        0,
        document.documentElement.scrollWidth -
          document.documentElement.clientWidth,
      ),
      cockpitOverflowPx: cockpit
        ? Math.max(0, cockpit.scrollWidth - cockpit.clientWidth)
        : -1,
      decisionContextScroll,
      chartWorkspaceScroll,
      namelessInteractive,
      unlabeledFormControls,
      duplicateIds,
      visibleMainCount: Array.from(document.querySelectorAll("main")).filter(
        visible,
      ).length,
      commandStripVisible: commandStrip ? visible(commandStrip) : false,
      canvasVisible: canvas ? visible(canvas) : false,
      shortcutHintVisible: shortcutHint ? visible(shortcutHint) : false,
      reviewActionVisible: reviewAction ? visible(reviewAction) : false,
    };
  });
}

async function expectFloatingWorkbenchGeometry(
  page: Page,
  label: string,
  evidenceTestId = "gnc-primary-evidence",
): Promise<{
  label: string;
  tool: { x: number; y: number; width: number; height: number };
  evidence: { x: number; y: number; width: number; height: number };
}> {
  const tool = page.getByTestId("gnc-inspector-panel");
  const evidence = page.getByTestId(evidenceTestId);
  const workbench = page.getByTestId("gnc-canvas-stack");
  await expect(tool, `${label}: floating tool`).toBeVisible();
  await expect(evidence, `${label}: selected evidence`).toBeVisible();
  await expect(workbench, `${label}: workbench`).toBeVisible();
  const [toolBox, evidenceBox, workbenchBox] = await Promise.all([
    tool.boundingBox(),
    evidence.boundingBox(),
    workbench.boundingBox(),
  ]);
  expect(toolBox, `${label}: inspector bounds`).not.toBeNull();
  expect(evidenceBox, `${label}: evidence bounds`).not.toBeNull();
  expect(workbenchBox, `${label}: workbench bounds`).not.toBeNull();
  if (!toolBox || !evidenceBox || !workbenchBox) {
    throw new Error(`${label}: geometry disappeared after visibility check`);
  }

  const overlapWidth =
    Math.min(toolBox.x + toolBox.width, evidenceBox.x + evidenceBox.width) -
    Math.max(toolBox.x, evidenceBox.x);
  const overlapHeight =
    Math.min(toolBox.y + toolBox.height, evidenceBox.y + evidenceBox.height) -
    Math.max(toolBox.y, evidenceBox.y);
  expect(
    overlapWidth > 1 && overlapHeight > 1,
    `${label}: tool must float over the still-mounted evidence`,
  ).toBe(true);
  expect(toolBox.x, `${label}: left bound`).toBeGreaterThanOrEqual(
    workbenchBox.x - 1,
  );
  expect(toolBox.y, `${label}: top bound`).toBeGreaterThanOrEqual(
    workbenchBox.y - 1,
  );
  expect(
    toolBox.x + toolBox.width,
    `${label}: right bound`,
  ).toBeLessThanOrEqual(workbenchBox.x + workbenchBox.width + 1);
  expect(
    toolBox.y + toolBox.height,
    `${label}: bottom bound`,
  ).toBeLessThanOrEqual(workbenchBox.y + workbenchBox.height + 1);
  return { label, tool: toolBox, evidence: evidenceBox };
}

test.describe("J-GNC-UI-00 runtime baseline", () => {
  test("supports the complete keyboard state machine in EN and AR/RTL", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await page.setViewportSize({ width: 1366, height: 768 });

    for (const locale of ["en", "ar"] as const) {
      if ((await page.locator("html").getAttribute("lang")) !== locale) {
        await page.getByTestId("lang-toggle").click();
      }
      await expect(page.locator("html")).toHaveAttribute("lang", locale);
      await expect(page.locator("html")).toHaveAttribute(
        "dir",
        locale === "ar" ? "rtl" : "ltr",
      );

      const readiness = page.locator(
        '[data-testid="gnc-work-mode-button"][data-mode="readiness"]',
      );
      await readiness.focus();
      await readiness.press("Home");
      await expect(readiness).toHaveAttribute("aria-selected", "true");
      await readiness.press("ArrowRight");
      const visualRightMode = locale === "ar" ? "evidence" : "compare";
      const visualRight = page.locator(
        `[data-testid="gnc-work-mode-button"][data-mode="${visualRightMode}"]`,
      );
      await expect(visualRight).toHaveAttribute("aria-selected", "true");
      await expect(visualRight).toBeFocused();
      await visualRight.press("End");
      const evidence = page.locator(
        '[data-testid="gnc-work-mode-button"][data-mode="evidence"]',
      );
      await expect(evidence).toHaveAttribute("aria-selected", "true");
      await expect(evidence).toBeFocused();

      const charts = page.getByTestId("gnc-display-charts");
      await charts.focus();
      await charts.press("Enter");
      await expect(charts).toHaveAttribute("aria-pressed", "true");
      const data = page.getByTestId("gnc-display-data");
      await data.focus();
      await data.press("Space");
      await expect(data).toHaveAttribute("aria-pressed", "true");
      await charts.focus();
      await charts.press("Enter");

      const focusTrigger = page.getByTestId("gnc-chart-focus-range-altitude");
      await focusTrigger.focus();
      await focusTrigger.press("Enter");
      await expect(page.getByTestId("gnc-chart-focus-workspace")).toBeVisible();
      await expect(page.getByTestId("gnc-chart-tool-zoom")).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(
        page.getByTestId("gnc-chart-focus-workspace"),
      ).not.toBeVisible();
      await expect(focusTrigger).toBeFocused();
      await expect(page.locator("main:visible")).toHaveCount(1);
    }
  });

  test("has no serious/critical axe or color-contrast violations in EN and AR", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await page.setViewportSize({ width: 1366, height: 768 });

    for (const locale of ["en", "ar"] as const) {
      if ((await page.locator("html").getAttribute("lang")) !== locale) {
        await page.getByTestId("lang-toggle").click();
      }
      const results = await new AxeBuilder({ page })
        .include('[data-testid="gnc-cockpit-shell"]')
        .analyze();
      const severe = results.violations
        .filter(
          (violation) =>
            violation.impact === "critical" ||
            violation.impact === "serious" ||
            violation.id === "color-contrast",
        )
        .map((violation) => ({
          id: violation.id,
          impact: violation.impact,
          targets: violation.nodes.flatMap((node) => node.target),
        }));
      expect(severe, `${locale}: axe + contrast`).toEqual([]);
      await expect(page.locator("main:visible")).toHaveCount(1);
    }
  });

  test("fits the supported viewports and exposes named controls", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);

    for (const viewport of TARGET_VIEWPORTS) {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await page.waitForTimeout(250);
      const audit = await auditBrowser(page);

      expect(audit.commandStripVisible, viewport.id).toBe(true);
      expect(audit.canvasVisible, viewport.id).toBe(true);
      expect(audit.visibleMainCount, viewport.id).toBe(1);
      expect(audit.documentOverflowPx, viewport.id).toBeLessThanOrEqual(1);
      expect(audit.cockpitOverflowPx, viewport.id).toBeLessThanOrEqual(1);
      expect(audit.chartWorkspaceScroll, viewport.id).not.toBeNull();
      if (
        audit.chartWorkspaceScroll &&
        audit.chartWorkspaceScroll.scrollHeightPx >
          audit.chartWorkspaceScroll.clientHeightPx
      ) {
        expect(
          ["auto", "scroll"],
          `${viewport.id}: vertical overflow owner`,
        ).toContain(audit.chartWorkspaceScroll.overflowY);
        expect(
          audit.chartWorkspaceScroll.bottomReachable,
          `${viewport.id}: chart workspace bottom`,
        ).toBe(true);
      }
      expect(audit.namelessInteractive, viewport.id).toEqual([]);
      expect(audit.unlabeledFormControls, viewport.id).toEqual([]);
      expect(audit.duplicateIds, viewport.id).toEqual([]);

      expect(audit.shortcutHintVisible, viewport.id).toBe(true);
      expect(audit.reviewActionVisible, viewport.id).toBe(true);
    }
  });

  test("keeps the decision strip typography readable when Details is closed or open in EN and AR", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);

    const viewports = [
      { width: 1920, height: 1080, maxTitleLines: 1 },
      { width: 1366, height: 768, maxTitleLines: 1 },
      { width: 375, height: 812, maxTitleLines: 2 },
    ] as const;

    for (const locale of ["en", "ar"] as const) {
      if ((await page.locator("html").getAttribute("lang")) !== locale) {
        await page.getByTestId("lang-toggle").click();
      }
      await expect(page.locator("html")).toHaveAttribute("lang", locale);

      for (const viewport of viewports) {
        await page.setViewportSize(viewport);
        const disclosure = page.getByTestId("gnc-identity-disclosure");
        if (
          await disclosure.evaluate((node) => (node as HTMLDetailsElement).open)
        ) {
          await page.getByTestId("gnc-identity-disclosure-toggle").click();
        }

        for (const open of [false, true]) {
          if (open) {
            await page.getByTestId("gnc-identity-disclosure-toggle").click();
          }
          await expect(disclosure).toHaveJSProperty("open", open);

          const metrics = await page
            .getByTestId("gnc-command-identity")
            .evaluate((root) => {
              const lineCount = (selector: string): number => {
                const element = root.querySelector<HTMLElement>(selector);
                if (!element) return 0;
                const style = getComputedStyle(element);
                const lineHeight = Number.parseFloat(style.lineHeight);
                return Math.ceil(
                  element.getBoundingClientRect().height / lineHeight,
                );
              };
              const tooSmall = Array.from(
                root.querySelectorAll<HTMLElement>("*"),
              )
                .filter((element) => {
                  const directText = Array.from(element.childNodes).some(
                    (node) =>
                      node.nodeType === Node.TEXT_NODE &&
                      (node.textContent?.trim().length ?? 0) > 0,
                  );
                  if (!directText || element.getClientRects().length === 0) {
                    return false;
                  }
                  const rect = element.getBoundingClientRect();
                  if (
                    getComputedStyle(element).position === "absolute" &&
                    rect.width <= 1 &&
                    rect.height <= 1
                  ) {
                    return false;
                  }
                  return (
                    Number.parseFloat(getComputedStyle(element).fontSize) < 12
                  );
                })
                .map((element) => ({
                  tag: element.tagName,
                  text: element.textContent?.trim().slice(0, 80),
                  fontSize: getComputedStyle(element).fontSize,
                }));
              return {
                titleLines: lineCount('[data-testid="gnc-operator-title"]'),
                subtitleLines: lineCount(
                  '[data-testid="gnc-operator-subtitle"]',
                ),
                overflowPx: root.scrollWidth - root.clientWidth,
                tooSmall,
              };
            });

          expect(
            metrics.titleLines,
            `${locale}/${viewport.width}/${open ? "open" : "closed"}: title`,
          ).toBeLessThanOrEqual(viewport.maxTitleLines);
          expect(
            metrics.subtitleLines,
            `${locale}/${viewport.width}/${open ? "open" : "closed"}: subtitle`,
          ).toBe(1);
          expect(
            metrics.overflowPx,
            `${locale}/${viewport.width}/${open ? "open" : "closed"}: overflow`,
          ).toBeLessThanOrEqual(1);
          expect(
            metrics.tooSmall,
            `${locale}/${viewport.width}/${open ? "open" : "closed"}: minimum visible type`,
          ).toEqual([]);
        }

        if (viewport.width === 375) {
          const toolsToggle = page.getByTestId("gnc-command-actions-toggle");
          if ((await toolsToggle.getAttribute("aria-expanded")) !== "true") {
            await toolsToggle.click();
          }
          const settingsLabel = page
            .getByTestId("gnc-reopen-sim-settings")
            .locator("span");
          await expect(settingsLabel).toBeVisible();
          await expect(settingsLabel).not.toHaveText("");
          await toolsToggle.click();
        }
      }
    }
  });

  test("turns the live incomplete launch-origin rejection into one cause and a grounded recovery", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await installMatrixHarness(page);
    await setMatrixState(page, "unavailable");
    await page.evaluate(() => {
      const harness = (
        window as Window & {
          __gncStateMatrixHarness: {
            lab: { currentError: Error | null };
          };
        }
      ).__gncStateMatrixHarness;
      harness.lab.currentError = new Error(
        "round-earth/geodetic targeting requires both launch_latitude_deg and launch_longitude_deg",
      );
    });
    await page.setViewportSize({ width: 1366, height: 768 });

    const verdict = page.getByTestId("gnc-live-verdict");
    const firstCause = page.getByTestId("gnc-operator-first-cause");
    const terminalReason = page.getByTestId("gnc-terminal-gate-reason");
    const recovery = page.getByTestId("gnc-terminal-gate-recovery");
    await expect(verdict).toHaveAttribute("data-verdict", "error");
    await expect(firstCause).toContainText("launch_latitude_deg");
    await expect(firstCause).toContainText("launch_longitude_deg");
    await expect(terminalReason).toHaveText(
      "No accepted current result is available.",
    );
    await expect(recovery).toContainText("latitude and longitude");

    const decisionText = (await verdict.textContent()) ?? "";
    expect(decisionText.match(/launch_latitude_deg/g)).toHaveLength(1);
    expect(decisionText).not.toContain("Terminal validity");
    expect(decisionText).not.toContain("not applicable");
  });

  test("keeps secondary commands behind the accessible Tools popover", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await page.setViewportSize({ width: 1024, height: 768 });

    const actions = page.getByTestId("gnc-command-actions");
    const toggle = page.getByTestId("gnc-command-actions-toggle");
    const menu = page.getByTestId("gnc-command-actions-menu");
    await expect(actions).toHaveAttribute("data-command-row", "tools-popover");
    await expect(actions).toHaveAttribute("data-actions-state", "collapsed");
    await expect(toggle).toBeVisible();
    await expect(toggle).toHaveAttribute(
      "aria-controls",
      "gnc-command-actions-menu",
    );
    await expect(toggle).toHaveAttribute("aria-haspopup", "dialog");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(menu).toBeHidden();

    await toggle.click();
    await expect(actions).toHaveAttribute("data-actions-state", "expanded");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(menu).toBeVisible();
    await expect(menu.getByTestId("gnc-live-source-picker")).toBeVisible();
    await expect(menu.getByTestId("gnc-reopen-sim-settings")).toBeVisible();
  });

  test("reserves a useful viewport for default Charts while readiness scrolls independently", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);

    const supportedOperatorViewports = [
      { id: "operator-primary", width: 1920, height: 1200 },
      { id: "operator-minimum", width: 1366, height: 768 },
    ] as const;
    const minimumRepresentationHeightPx = 224;

    for (const viewport of supportedOperatorViewports) {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });

      const chartsButton = page.getByTestId("gnc-display-charts");
      await expect(chartsButton).toHaveAttribute("aria-pressed", "true");
      await expect(page.getByTestId("gnc-display-data")).toBeVisible();
      await expect(page.getByTestId("gnc-display-flight")).toHaveCount(0);

      const decisionContext = page.getByTestId("gnc-decision-context");
      const contextGeometry = await decisionContext.evaluate((element) => ({
        clientHeightPx: element.clientHeight,
        scrollHeightPx: element.scrollHeight,
        overflowY: getComputedStyle(element).overflowY,
      }));
      expect(
        contextGeometry.clientHeightPx,
        `${viewport.id}: bounded decision context`,
      ).toBeLessThanOrEqual(128);
      expect(
        contextGeometry.scrollHeightPx,
        `${viewport.id}: readiness content`,
      ).toBeGreaterThan(contextGeometry.clientHeightPx);
      expect(
        ["auto", "scroll"],
        `${viewport.id}: decision-context overflow owner`,
      ).toContain(contextGeometry.overflowY);

      const charts = page.getByTestId("gnc-chart-analysis-layout");
      await expect(
        charts,
        `${viewport.id}: Charts representation`,
      ).toBeVisible();
      const chartsBox = await charts.boundingBox();
      expect(chartsBox, `${viewport.id}: Charts bounding box`).not.toBeNull();
      expect(
        chartsBox?.height ?? 0,
        `${viewport.id}: Charts representation height`,
      ).toBeGreaterThanOrEqual(minimumRepresentationHeightPx);
    }
  });
});

test.describe("J-GNC-UI floating workbench evidence ownership", () => {
  test("binds every work mode and floats a bounded tool over live evidence", async ({
    page,
  }, testInfo) => {
    await login(page);
    await openCockpit(page);
    await installMatrixHarness(page);
    await setMatrixState(page, "failure");

    const ownerByMode = {
      readiness: "terminal-decision",
      compare: "trajectory-comparison",
      diagnose: "failure-health-diagnostic",
      evidence: "provenance-execution",
    } as const;
    const viewports = [
      { id: "operator-primary", width: 1920, height: 1200 },
      { id: "operator-minimum", width: 1366, height: 768 },
    ] as const;
    const geometryMeasurements: Awaited<
      ReturnType<typeof expectFloatingWorkbenchGeometry>
    >[] = [];

    for (const viewport of viewports) {
      await page.setViewportSize(viewport);

      for (const [mode, owner] of Object.entries(ownerByMode)) {
        const tab = page.locator(
          `[data-testid="gnc-work-mode-button"][data-mode="${mode}"]`,
        );
        const panel = page.locator(`#gnc-work-mode-panel-${mode}`);
        await expect(tab, `${viewport.id}/${mode}: tab id`).toHaveAttribute(
          "id",
          `gnc-work-mode-tab-${mode}`,
        );
        await expect(
          tab,
          `${viewport.id}/${mode}: controlled panel`,
        ).toHaveAttribute("aria-controls", `gnc-work-mode-panel-${mode}`);
        await expect(
          panel,
          `${viewport.id}/${mode}: panel exists`,
        ).toBeAttached();
        await tab.click();
        await expect(
          panel,
          `${viewport.id}/${mode}: active panel`,
        ).toBeVisible();
        await expect(
          panel,
          `${viewport.id}/${mode}: primary owner`,
        ).toHaveAttribute("data-primary-evidence-owner", owner);
        await expect(
          page.locator("[data-primary-evidence-owner]"),
          `${viewport.id}/${mode}: one owner`,
        ).toHaveCount(1);
      }

      // Verdict/first-cause path: Integrity is an existing operator axis
      // activation and must land in Diagnose with its faults inspector.
      const detailsDisclosure = page.getByTestId("gnc-identity-disclosure");
      if (
        !(await detailsDisclosure.evaluate(
          (node) => (node as HTMLDetailsElement).open,
        ))
      ) {
        await page.getByTestId("gnc-identity-disclosure-toggle").click();
      }
      await page
        .locator('[data-testid="gnc-command-kpis"] [data-axis="integrity"]')
        .click();
      const diagnosePanel = page.locator("#gnc-work-mode-panel-diagnose");
      await expect(diagnosePanel).toHaveAttribute(
        "data-primary-evidence-owner",
        ownerByMode.diagnose,
      );
      await expect(
        page.locator(
          '[data-testid="gnc-inspector-panel"][data-section="faults"]',
        ),
      ).toBeVisible();
      geometryMeasurements.push(
        await expectFloatingWorkbenchGeometry(
          page,
          `${viewport.id}/first-cause`,
        ),
      );

      // Health path: the deterministic failure fixture exposes Navigation as
      // a linked node. Its click opens the existing chart-focus evidence.
      const healthNode = page.locator(
        '[data-testid="gnc-subsystem-health-chain"] button[data-subsystem="navigation"]',
      );
      await healthNode.scrollIntoViewIfNeeded();
      await expect(
        healthNode,
        `${viewport.id}: linked navigation health node`,
      ).toBeVisible();
      await expect(
        healthNode,
        `${viewport.id}: linked navigation health node enabled`,
      ).toBeEnabled();
      await healthNode.click({ trial: true });
      await healthNode.click();
      await expect(page.getByTestId("gnc-chart-focus-workspace")).toBeVisible();
      geometryMeasurements.push(
        await expectFloatingWorkbenchGeometry(
          page,
          `${viewport.id}/health-node`,
          "gnc-chart-focus-workspace",
        ),
      );
      await page.getByTestId("gnc-chart-focus-close").click();

      // Event path: Compare owns the trajectory evidence. Selecting a real
      // engineering event must retain that owner while opening chart focus.
      await page
        .locator('[data-testid="gnc-work-mode-button"][data-mode="compare"]')
        .click();
      const eventsToggle = page.getByTestId("gnc-engineering-events-toggle");
      if ((await eventsToggle.getAttribute("aria-expanded")) === "false") {
        await eventsToggle.click();
      }
      const event = page
        .locator(
          '[data-testid="gnc-engineering-events-region"] button[data-event-id]',
        )
        .first();
      await expect(event, `${viewport.id}: engineering event`).toBeVisible();
      await event.click();
      await expect(page.getByTestId("gnc-chart-focus-workspace")).toBeVisible();
      await expect(
        page.locator("#gnc-work-mode-panel-compare"),
      ).toHaveAttribute("data-primary-evidence-owner", ownerByMode.compare);
      geometryMeasurements.push(
        await expectFloatingWorkbenchGeometry(
          page,
          `${viewport.id}/engineering-event`,
          "gnc-chart-focus-workspace",
        ),
      );
      await page.getByTestId("gnc-chart-focus-close").click();
    }

    await testInfo.attach("post05-01-geometry.json", {
      body: JSON.stringify(geometryMeasurements, null, 2),
      contentType: "application/json",
    });
  });
});

test.describe("J-GNC-UI-POST05-02 deterministic state matrix", () => {
  test("keeps decision evidence and applicable representations reachable", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await installMatrixHarness(page);

    for (const row of STATE_MATRIX) {
      await page.setViewportSize(row.viewport);
      // Reset to the non-Plotly representation before swapping a data fixture.
      // Injecting a populated dataset while Charts is still active asks every
      // Plotly watcher to render during the same evaluate call and obscures
      // the state transition behind unrelated plot lifecycle work.
      await page.getByTestId("gnc-display-data").click();
      await page
        .locator('[data-testid="gnc-work-mode-button"][data-mode="readiness"]')
        .click();
      await setMatrixState(page, row.state);

      const workMode = page.locator(
        `[data-testid="gnc-work-mode-button"][data-mode="${row.workMode}"]`,
      );
      await workMode.click();
      await expect(
        page.getByTestId("gnc-work-mode-nav"),
        `${row.id}: work mode`,
      ).toHaveAttribute("data-active-mode", row.workMode);

      const displayButton = page.getByTestId(
        `gnc-display-${row.representation}`,
      );
      await displayButton.click();
      await expect(
        displayButton,
        `${row.id}: selected representation`,
      ).toHaveAttribute("aria-pressed", "true");

      const representation =
        row.representation === "charts"
          ? page.getByTestId("gnc-chart-analysis-layout")
          : page.locator('[data-section="gnc-result-data"]');
      await expect(
        representation,
        `${row.id}: representation visible`,
      ).toBeVisible();

      const detailsDisclosure = page.getByTestId("gnc-identity-disclosure");
      if (
        !(await detailsDisclosure.evaluate(
          (node) => (node as HTMLDetailsElement).open,
        ))
      ) {
        await page.getByTestId("gnc-identity-disclosure-toggle").click();
      }

      await expect(
        page.getByTestId("gnc-live-verdict"),
        `${row.id}: verdict visible`,
      ).toBeVisible();
      await expect(
        page.getByTestId("gnc-operator-first-cause"),
        `${row.id}: first cause visible`,
      ).toBeVisible();
      if (row.expectsRecovery) {
        await expect(
          page.getByTestId("gnc-terminal-gate-recovery"),
          `${row.id}: recovery visible`,
        ).toBeVisible();
      }

      const audit = await auditBrowser(page);
      expect(audit.visibleMainCount, `${row.id}: main landmark`).toBe(1);
      expect(
        audit.documentOverflowPx,
        `${row.id}: document overflow`,
      ).toBeLessThanOrEqual(1);
      expect(
        audit.cockpitOverflowPx,
        `${row.id}: cockpit overflow`,
      ).toBeLessThanOrEqual(1);
      expect(
        audit.decisionContextScroll,
        `${row.id}: decision scroll`,
      ).not.toBeNull();
      if (audit.decisionContextScroll) {
        expect(
          audit.decisionContextScroll.bottomReachable,
          `${row.id}: decision bottom`,
        ).toBe(true);
        if (
          audit.decisionContextScroll.scrollHeightPx >
          audit.decisionContextScroll.clientHeightPx
        ) {
          expect(
            ["auto", "scroll"],
            `${row.id}: decision overflow owner`,
          ).toContain(audit.decisionContextScroll.overflowY);
        }
      }
      if (row.representation === "charts") {
        expect(
          audit.chartWorkspaceScroll,
          `${row.id}: chart scroll`,
        ).not.toBeNull();
        expect(
          audit.chartWorkspaceScroll?.bottomReachable,
          `${row.id}: chart bottom`,
        ).toBe(true);
      }

      if (row.viewport.width === 1366 && row.representation !== "data") {
        const box = await representation.boundingBox();
        expect(box, `${row.id}: representation bounds`).not.toBeNull();
        expect(
          box?.height ?? 0,
          `${row.id}: representation height`,
        ).toBeGreaterThanOrEqual(224);
      }
    }
  });
});

test.describe("J-GNC-UI-07 execution-context truth matrix", () => {
  test("distinguishes design, replay, error, and stale evidence without flight-command authority", async ({
    page,
  }) => {
    await login(page);
    await openCockpit(page);
    await installMatrixHarness(page);
    await page.setViewportSize({ width: 1920, height: 1080 });

    const commandStrip = page.getByTestId("gnc-command-strip");
    const identityValue = (id: string) =>
      page.locator(
        `[data-testid="gnc-command-identity"] [data-identity="${id}"] dd`,
      );
    const forbiddenTestIds = [
      "gnc-command-arm",
      "gnc-command-launch",
      "gnc-command-abort",
      "gnc-live-link-control",
      "gnc-recording-writer",
      "gnc-recording-rec",
    ] as const;

    const rows = [
      {
        state: "design-run",
        context: "design_run",
        timeBasis: "simulation_elapsed",
        replayMode: "not-applicable",
        source: "/api/runs · e2e-state-matrix",
        rawResult: null,
        verdict: null,
      },
      {
        state: "replay",
        context: "replay",
        timeBasis: "sample_timestamp",
        replayMode: "read-only",
        source: "UI07 MCAP replay fixture",
        rawResult: "mcap-ui07-replay",
        verdict: "unavailable",
      },
      {
        state: "error",
        context: "design_run",
        timeBasis: "simulation_elapsed",
        replayMode: "not-applicable",
        source: null,
        rawResult: null,
        verdict: "error",
      },
      {
        state: "stale",
        context: "design_run",
        timeBasis: "simulation_elapsed",
        replayMode: "not-applicable",
        source: "/api/runs · e2e-state-matrix",
        rawResult: null,
        verdict: "stale",
      },
    ] as const;

    for (const row of rows) {
      await setUi07SemanticState(page, row.state);
      await expect(commandStrip).toHaveAttribute(
        "data-execution-context",
        row.context,
      );
      await expect(commandStrip).toHaveAttribute(
        "data-time-basis",
        row.timeBasis,
      );
      await expect(commandStrip).toHaveAttribute(
        "data-replay-mode",
        row.replayMode,
      );
      await expect(commandStrip).toHaveAttribute(
        "data-command-authority",
        "design-only",
      );
      await expect(commandStrip).toHaveAttribute(
        "data-live-link-authority",
        "none",
      );
      await expect(commandStrip).toHaveAttribute(
        "data-recording-authority",
        "none",
      );
      await expect(commandStrip).not.toHaveAttribute(
        "data-execution-context",
        "live_hardware",
      );
      if (row.source)
        await expect(identityValue("source")).toContainText(row.source);
      if (row.rawResult) {
        await expect(
          page.locator(
            '[data-testid="gnc-operator-identity-spine"] [data-identity="result"]',
          ),
        ).toHaveAttribute("data-raw-identity", row.rawResult);
      }
      if (row.verdict) {
        await expect(page.getByTestId("gnc-live-verdict")).toHaveAttribute(
          "data-verdict",
          row.verdict,
        );
      }
      if (row.state === "error") {
        await expect(
          page.getByTestId("gnc-operator-first-cause"),
        ).toContainText("UI07 deterministic design-run failure");
      }
      if (row.state === "stale") {
        await expect(
          page.locator(
            '[data-testid="gnc-operator-identity-spine"] [data-identity="freshness"]',
          ),
        ).toHaveAttribute("data-state", "stale");
      }
      for (const testId of forbiddenTestIds) {
        await expect(page.getByTestId(testId)).toHaveCount(0);
      }
    }
  });
});
