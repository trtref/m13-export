import { expect, test, type Page } from "@playwright/test";
import { arch, cpus, platform, release, totalmem } from "node:os";

import { gotoStablePath } from "./helpers/stable-navigation";

const VIEWPORT = { width: 1366, height: 768 } as const;
const WARMUP_CYCLES = 3;
const MEASUREMENT_CYCLES = 6;
// Release-evidence budget for one complete browser representation/chart
// switch cycle on the declared target fingerprint. This is UI wall-clock,
// explicitly NOT flight-target WCET.
const UI_SWITCH_CYCLE_P99_BUDGET_MS = 12_000;
const MIN_TOLERANCE_BYTES = 2 * 1024 * 1024;
const BASELINE_VARIANCE_MULTIPLIER = 3;
const CHART_PAGES = [
  "overview",
  "trajectory",
  "reference",
  "gnc",
  "diag",
  "aero",
  "terminal",
  "sensor",
] as const;

function nearestRankPercentile(
  sortedAsc: readonly number[],
  percentile: number,
): number {
  const rank = Math.ceil((percentile / 100) * sortedAsc.length) - 1;
  return sortedAsc[Math.min(sortedAsc.length - 1, Math.max(0, rank))]!;
}

async function seedRouteAccess(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const artifact = (status: "approved" | "locked") => ({
      status,
      contentHash: status === "approved" ? "e2e-route-access" : null,
      signedPayloadHash: null,
      upstreamHashes: {},
      approvedAt: status === "approved" ? "2026-07-28T00:00:00.000Z" : null,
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
  await page.goto("/login");
  await page.locator('input[autocomplete="username"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').fill("operator");
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 });
}

async function openCockpit(page: Page): Promise<void> {
  await page.evaluate(() => {
    localStorage.removeItem("jihad.gnc.simSettings.v2");
    localStorage.removeItem("jihad.gnc.simSettingsConfirmed.v2");
  });
  await gotoStablePath(page, "/stage/gnc/live-lab");
  const cockpit = page.getByTestId("gnc-cockpit-shell");
  const confirm = page.getByTestId("gnc-sim-gate-confirm");
  for (
    let attempt = 0;
    attempt < 3 && !(await cockpit.isVisible());
    attempt += 1
  ) {
    await expect(confirm).toBeVisible({ timeout: 10_000 });
    await confirm.click();
  }
  await expect(cockpit).toBeVisible({ timeout: 10_000 });
  const manualMode = page.getByTestId("gnc-run-mode-manual");
  await manualMode.click();
  await expect(manualMode).toHaveAttribute("aria-pressed", "true");
}

async function installDeterministicTelemetry(page: Page) {
  return page.evaluate(async () => {
    const loadModule = new Function(
      "specifier",
      "return import(specifier)",
    ) as (specifier: string) => Promise<Record<string, unknown>>;
    const storeModule = await loadModule("/src/stores/useGncLiveComparison.ts");
    const telemetryModule = await loadModule("/src/lib/mock-telemetry.ts");
    const useGncLiveComparison = storeModule.useGncLiveComparison as () => {
      setAutoRunCurrent: (enabled: boolean) => void;
      cancelInFlight: () => void;
      unwireWatchers: () => void;
      runningReference: boolean;
      runningCurrent: boolean;
      loadingReference: boolean;
      pendingCurrentRun: boolean;
      referenceTrajectory: unknown;
      currentTrajectory: unknown;
      referenceRunResponse: unknown;
      currentRunResponse: unknown;
      referenceExportIdentity: unknown;
      currentExportIdentity: unknown;
      currentAcceptance: unknown;
      currentRunSidecars: unknown;
      referenceError: Error | null;
      currentError: Error | null;
    };
    const generateMockTelemetry =
      telemetryModule.generateMockTelemetry as (options: {
        dt: number;
        seed: number;
      }) => {
        samples: Array<Record<string, unknown>>;
        gncTrace: unknown[] | null;
      };
    const lab = useGncLiveComparison();
    // Confirming the numerical gate wires an immediate Auto-mode watcher and
    // schedules a 300 ms request. Stopping the watcher alone does not cancel
    // that already-scheduled debounce, so it could later overwrite this large
    // fixture with a genuine persisted mission request (including an invalid
    // round-earth/geodetic target). Switch through the production mode API
    // first; it drains the debounce, then cancel any request that already
    // crossed the dispatch boundary.
    lab.setAutoRunCurrent(false);
    lab.cancelInFlight();
    lab.unwireWatchers();
    lab.runningReference = false;
    lab.runningCurrent = false;
    lab.loadingReference = false;
    lab.pendingCurrentRun = false;
    lab.referenceError = null;
    lab.currentError = null;
    lab.referenceRunResponse = null;
    lab.currentRunResponse = null;
    lab.referenceExportIdentity = null;
    lab.currentExportIdentity = null;
    lab.currentAcceptance = null;
    lab.currentRunSidecars = null;
    const buildLoadedDataset = (seed: number) => {
      const dataset = generateMockTelemetry({ dt: 0.01, seed });
      dataset.samples = dataset.samples.map((sample, index) => {
        const t = sample.t as number;
        const phase = index < 4_500 ? "boost" : index < 9_000 ? "coast" : "terminal";
        return {
          ...sample,
          north_m: index * 1.7,
          east_m: Math.sin(t * 0.1) * 850,
          mach: 0.35 + index / 12_000,
          alpha: Math.sin(t) * 0.02,
          beta: Math.cos(t * 0.7) * 0.01,
          CA: 0.28,
          CN: Math.sin(t * 0.4) * 0.12,
          CM: Math.cos(t * 0.3) * 0.03,
          omega_body: [Math.sin(t), Math.cos(t), Math.sin(t * 0.5)],
          fin_deflections: [
            Math.sin(t) * 0.04,
            -Math.sin(t) * 0.04,
            Math.cos(t) * 0.03,
            -Math.cos(t) * 0.03,
          ],
          forces_body: [120, 35, -80],
          moments_body: [4, -3, 2],
          phase,
          vel_ned: [250, 8, -30],
        };
      });
      dataset.gncTrace = dataset.samples.map((sample, index) => {
        const t = sample.t as number;
        const fin = Math.sin(t) * 0.04;
        return {
          tick: index,
          t,
          flight_phase: index < 4_500 ? 4 : index < 9_000 ? 6 : 9,
          nav_fired: true,
          guidance_fired: true,
          control_fired: true,
          allocation_fired: true,
          tick_us: 125,
          keep_running: true,
          sat_flag: index >= 8_500 && index < 8_550,
          allocator_saturation_available: true,
          allocator_saturated: false,
          nav: {
            seeker_gated: index >= 10_500,
            has_covariance: true,
            covariance_trace: 0.5 + index / 20_000,
            has_filter_diagnostics: true,
            innovation_norm: Math.abs(Math.sin(t)),
            innovation_chi2: Math.abs(Math.cos(t)),
            rejections_total: index >= 10_500 ? 1 : 0,
            has_los_rate_meas: true,
            los_rate_meas_ned: [0.01, 0.02, 0.03],
            has_target_accel_est: true,
            target_accel_est_ned: [1, 2, 3],
            has_actuator_positions: true,
            actuator_positions: [fin, -fin, fin * 0.5, -fin * 0.5],
          },
          guidance: {
            mode: index < 9_000 ? 1 : 3,
            has_accel_cmd: true,
            accel_cmd_ned: [2, 0.5, -1],
            has_quat_cmd: true,
            quat_cmd: [1, 0, 0, 0],
            has_omega_cmd: true,
            omega_cmd: [0.01, 0.02, 0.03],
            has_thrust_cmd: true,
            thrust_cmd: 12_000,
            has_angular_accel_cmd: true,
            angular_accel_cmd_body: [0.1, 0.2, 0.3],
            has_los_los_rate: true,
            los_los_rate: [0.01, 0.02, 0.03],
            has_time_to_go: true,
            time_to_go: Math.max(0, 142 - t),
            has_min_range: true,
            min_range_m: Math.max(0, 30_000 - index),
            has_opn_diagnostics: true,
            opn_closing_speed: 420,
            opn_zem: [15, 4, 2],
            los_filter_rejections: index >= 10_500 ? 1 : 0,
            is_augmented_pn: true,
            diagnostic_kind: 1,
            frg_reference: null,
          },
          control: {
            diagnostic_kind: 1,
            saturated: index >= 8_500 && index < 8_550,
            moment_body: [4, -3, 2],
            has_pid_integrators: true,
            omega_integrator: [0.1, 0.2, 0.3],
            attitude_integrator: [0.01, 0.02, 0.03],
            has_lqr_diagnostics: false,
            lqr_gain_fro_norm: 0,
            has_sliding_diagnostics: false,
            sliding_surface: [0, 0, 0],
            unsat_moment_body: [4, -3, 2],
            has_mpc_diagnostics: false,
            mpc_primal_residual: 0,
            mpc_dual_residual: 0,
            has_hinf_diagnostics: false,
            hinf_state_l1: 0,
          },
          actuator: {
            fin_cmd: [fin, -fin, fin * 0.5, -fin * 0.5],
            tvc_gimbal: [0.01, -0.01],
            rcs_pulse_count: index % 4,
          },
          actual: {
            fin_deflections: [fin * 0.9, -fin * 0.9, fin * 0.45, -fin * 0.45],
            CA: 0.28,
            CN: Math.sin(t * 0.4) * 0.12,
            CM: Math.cos(t * 0.3) * 0.03,
            forces_body: [120, 35, -80],
          },
        };
      });
      return dataset;
    };
    const reference = buildLoadedDataset(8_101);
    const current = buildLoadedDataset(8_102);
    lab.referenceTrajectory = reference;
    lab.currentTrajectory = current;
    return {
      samplesPerRun: current.samples.length,
      traceRowsPerRun: current.gncTrace?.length ?? 0,
    };
  });
}

async function waitForRootAccounting(page: Page, expectedZero = false) {
  await page.waitForFunction(
    (zero) => {
      const surface = document.querySelector<HTMLElement>(
        '[data-rule94-surface="gnc-live-comparison"]',
      );
      if (!surface) return false;
      const declared = Number(surface.dataset.plotlyLiveRoots);
      const actual = Array.from(
        document.querySelectorAll<HTMLElement>("[data-plotly-host]"),
      ).filter((host) => {
        const plotHost = host as HTMLElement & {
          data?: unknown[];
          _fullLayout?: unknown;
        };
        return Array.isArray(plotHost.data) && plotHost._fullLayout != null;
      }).length;
      return (
        Number.isFinite(declared) &&
        declared === actual &&
        (!zero || actual === 0)
      );
    },
    expectedZero,
    { timeout: 15_000 },
  );
  return page
    .locator('[data-rule94-surface="gnc-live-comparison"]')
    .evaluate((surface) => {
      const budget = Number(
        (surface as HTMLElement).dataset.plotlyLiveRootBudget,
      );
      const declared = Number((surface as HTMLElement).dataset.plotlyLiveRoots);
      const actual = Array.from(
        document.querySelectorAll<HTMLElement>("[data-plotly-host]"),
      ).filter((host) => {
        const plotHost = host as HTMLElement & {
          data?: unknown[];
          _fullLayout?: unknown;
        };
        return Array.isArray(plotHost.data) && plotHost._fullLayout != null;
      }).length;
      return { budget, declared, actual };
    });
}

async function runFixedSwitchCycle(
  page: Page,
): Promise<{ maximumRoots: number; durationMs: number }> {
  const startedAt = await page.evaluate(() => performance.now());
  await page.getByTestId("gnc-display-charts").click();
  let roots = await waitForRootAccounting(page);
  let maximumRoots = roots.actual;
  expect(roots.actual).toBeLessThanOrEqual(roots.budget);

  for (const chartPage of CHART_PAGES) {
    await page.getByTestId(`gnc-chart-tab-${chartPage}`).click();
    roots = await waitForRootAccounting(page);
    maximumRoots = Math.max(maximumRoots, roots.actual);
    expect(roots.declared).toBe(roots.actual);
    expect(roots.actual).toBeLessThanOrEqual(roots.budget);
  }

  await page.getByTestId("gnc-display-data").click();
  roots = await waitForRootAccounting(page, true);
  expect(roots.actual).toBe(0);
  const settledAt = await page.evaluate(() => performance.now());
  return {
    maximumRoots,
    durationMs: settledAt - startedAt,
  };
}

test("GNC Plotly switching has bounded roots and no one-way retained-heap growth", async ({
  page,
  context,
  browser,
  browserName,
}, testInfo) => {
  test.setTimeout(120_000);
  await page.setViewportSize(VIEWPORT);
  await login(page);
  await openCockpit(page);
  const loadedDataset = await installDeterministicTelemetry(page);
  expect(loadedDataset.samplesPerRun).toBeGreaterThan(10_000);
  expect(loadedDataset.traceRowsPerRun).toBeGreaterThan(10_000);

  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  await cdp.send("HeapProfiler.enable");
  const heapUsed = async (): Promise<number> => {
    await cdp.send("HeapProfiler.collectGarbage");
    const metrics = await cdp.send("Performance.getMetrics");
    const value = metrics.metrics.find(
      (metric) => metric.name === "JSHeapUsedSize",
    )?.value;
    if (typeof value !== "number" || !Number.isFinite(value)) {
      throw new Error("Chromium CDP did not publish finite JSHeapUsedSize");
    }
    return value;
  };

  const warmupHeap: number[] = [];
  const warmupCycleCostMs: number[] = [];
  let maximumLiveRoots = 0;
  for (let cycle = 0; cycle < WARMUP_CYCLES; cycle += 1) {
    const measurement = await runFixedSwitchCycle(page);
    maximumLiveRoots = Math.max(
      maximumLiveRoots,
      measurement.maximumRoots,
    );
    warmupCycleCostMs.push(measurement.durationMs);
    warmupHeap.push(await heapUsed());
  }

  const baselineMin = Math.min(...warmupHeap);
  const baselineMax = Math.max(...warmupHeap);
  const baselineVariance = baselineMax - baselineMin;
  const toleranceBytes = Math.max(
    MIN_TOLERANCE_BYTES,
    baselineVariance * BASELINE_VARIANCE_MULTIPLIER,
  );

  const measuredHeap: number[] = [];
  const measuredCycleCostMs: number[] = [];
  for (let cycle = 0; cycle < MEASUREMENT_CYCLES; cycle += 1) {
    const measurement = await runFixedSwitchCycle(page);
    maximumLiveRoots = Math.max(
      maximumLiveRoots,
      measurement.maximumRoots,
    );
    measuredCycleCostMs.push(measurement.durationMs);
    measuredHeap.push(await heapUsed());
  }

  expect(measuredCycleCostMs).toHaveLength(MEASUREMENT_CYCLES);
  for (const costMs of measuredCycleCostMs) {
    expect(Number.isFinite(costMs)).toBe(true);
    expect(costMs).toBeGreaterThan(0);
  }
  const sortedCycleCostMs = [...measuredCycleCostMs].sort(
    (left, right) => left - right,
  );
  const updateCycleCostMs = {
    p50: nearestRankPercentile(sortedCycleCostMs, 50),
    p95: nearestRankPercentile(sortedCycleCostMs, 95),
    p99: nearestRankPercentile(sortedCycleCostMs, 99),
  };
  expect(updateCycleCostMs.p99).toBeLessThanOrEqual(
    UI_SWITCH_CYCLE_P99_BUDGET_MS,
  );

  const measuredGrowth =
    measuredHeap.at(-1)! - Math.min(measuredHeap[0]!, baselineMin);
  expect(measuredHeap.at(-1)!).toBeLessThanOrEqual(
    baselineMax + toleranceBytes,
  );
  expect(measuredGrowth).toBeLessThanOrEqual(toleranceBytes);

  const actualBrowserIdentity = await cdp.send("Browser.getVersion");
  const actualBrowserVersion = actualBrowserIdentity.product.split("/").at(-1);
  expect(actualBrowserVersion).toBe(browser.version());

  // Desktop Chrome's device descriptor intentionally emulates page-facing UA
  // and platform values. Keep those separate from the actual CDP browser and
  // runner host so release evidence never calls an emulation the hardware.
  const emulatedPageIdentity = await page.evaluate(() => {
    const extendedNavigator = navigator as Navigator & {
      deviceMemory?: number;
      userAgentData?: { platform?: string };
    };
    return {
      userAgent: navigator.userAgent,
      platform: extendedNavigator.userAgentData?.platform ?? navigator.platform,
      hardwareConcurrency: navigator.hardwareConcurrency,
      deviceMemoryGiB: extendedNavigator.deviceMemory ?? null,
      devicePixelRatio: window.devicePixelRatio,
    };
  });
  const runnerCpus = cpus();
  const runnerHost = {
    platform: platform(),
    release: release(),
    arch: arch(),
    logicalCpuCount: runnerCpus.length,
    cpuModels: [...new Set(runnerCpus.map((cpu) => cpu.model))],
    totalMemoryBytes: totalmem(),
  };
  const report = {
    browserName,
    browserVersion: actualBrowserVersion,
    actualBrowserIdentity,
    channel:
      testInfo.project.use.channel ??
      (process.env.PWDEBUG_CHANNEL === "system" ? "chrome" : "bundled"),
    viewport: VIEWPORT,
    emulatedPageIdentity,
    runnerHost,
    loadedDataset,
    warmupCycles: WARMUP_CYCLES,
    measurementCycles: MEASUREMENT_CYCLES,
    sampleCount: measuredCycleCostMs.length,
    measurementWindow:
      "one fixed Flight → Charts[overview,trajectory,reference,gnc,diag,aero,terminal,sensor] → Flight → Numbers cycle",
    budgetKind: "browser UI update/switch cycle; not flight-target WCET",
    uiSwitchCycleP99BudgetMs: UI_SWITCH_CYCLE_P99_BUDGET_MS,
    warmupCycleCostMs,
    measuredCycleCostMs,
    updateCycleCostMs,
    warmupHeap,
    measuredHeap,
    baselineVariance,
    toleranceFormula: `max(${MIN_TOLERANCE_BYTES}, baselineVariance * ${BASELINE_VARIANCE_MULTIPLIER})`,
    toleranceBytes,
    measuredGrowth,
    maximumLiveRoots,
  };
  console.log(`GNC Plotly lifecycle benchmark ${JSON.stringify(report)}`);
  await testInfo.attach("gnc-plotly-lifecycle-benchmark.json", {
    body: JSON.stringify(report, null, 2),
    contentType: "application/json",
  });
});
