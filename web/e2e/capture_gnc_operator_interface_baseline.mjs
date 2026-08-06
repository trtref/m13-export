#!/usr/bin/env node
/**
 * J-GNC-UI-00 evidence capture.
 *
 * Requires the existing Vite and FastAPI processes on 127.0.0.1:5173/8000.
 * It captures the settings gate plus the revealed cockpit at the three
 * declared operator viewports, and writes a provenance-rich runtime baseline.
 */
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright";

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, "..");
const repoRoot = resolve(webRoot, "..");
const evidenceDir = resolve(
  repoRoot,
  "docs/audits/evidence/gnc-operator-interface/2026-07-26",
);
const baseUrl =
  process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:5173";

const viewports = [
  { id: "operator-primary", width: 1920, height: 1080 },
  { id: "operator-minimum", width: 1366, height: 768 },
  { id: "compact-landscape", width: 1024, height: 768 },
];

async function sha256(path) {
  return createHash("sha256").update(await readFile(path)).digest("hex");
}

async function stablePage(page) {
  await page.addStyleTag({
    content: `
      *, *::before, *::after {
        animation-duration: 0s !important;
        animation-delay: 0s !important;
        transition-duration: 0s !important;
        transition-delay: 0s !important;
        scroll-behavior: auto !important;
      }
    `,
  });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(300);
}

async function sampleFps(page, durationMs = 2_000) {
  return page.evaluate((duration) => {
    return new Promise((resolveSample) => {
      const started = performance.now();
      let frames = 0;
      const step = (now) => {
        frames += 1;
        if (now - started >= duration) {
          const elapsedMs = now - started;
          resolveSample({
            window_ms: elapsedMs,
            frame_callbacks: frames,
            fps: (frames * 1000) / elapsedMs,
          });
          return;
        }
        requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }, durationMs);
}

async function browserAudit(page) {
  return page.evaluate(() => {
    const visible = (element) => {
      if (!(element instanceof HTMLElement)) return false;
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return (
        style.display !== "none" &&
        style.visibility !== "hidden" &&
        rect.width > 0 &&
        rect.height > 0
      );
    };
    const identify = (element) =>
      element.getAttribute("data-testid") ??
      element.getAttribute("data-section") ??
      element.id ??
      element.tagName.toLowerCase();
    const interactive = Array.from(
      document.querySelectorAll(
        'button, a[href], input, select, textarea, [role="button"], [role="tab"]',
      ),
    ).filter(visible);
    const namelessInteractive = interactive
      .filter(
        (element) =>
          !(
            element.getAttribute("aria-label")?.trim() ||
            element.getAttribute("aria-labelledby")?.trim() ||
            element.getAttribute("title")?.trim() ||
            element.textContent?.trim()
          ),
      )
      .map(identify);
    const unlabeledFormControls = Array.from(
      document.querySelectorAll("input, select, textarea"),
    )
      .filter(visible)
      .filter((element) => {
        if (
          element.getAttribute("aria-label")?.trim() ||
          element.getAttribute("aria-labelledby")?.trim() ||
          element.getAttribute("title")?.trim()
        ) {
          return false;
        }
        if (
          element.id &&
          document.querySelector(`label[for="${CSS.escape(element.id)}"]`)
        ) {
          return false;
        }
        return element.closest("label") === null;
      })
      .map(identify);
    const ids = new Map();
    document.querySelectorAll("[id]").forEach((element) => {
      ids.set(element.id, (ids.get(element.id) ?? 0) + 1);
    });
    const duplicateIds = [...ids.entries()]
      .filter(([, count]) => count > 1)
      .map(([id]) => id);
    const cockpit = document.querySelector(
      '[data-testid="gnc-cockpit-shell"]',
    );
    const actionScroller = document.querySelector(
      '[data-testid="gnc-command-actions-scroll"]',
    );
    const chartWorkspace = document.querySelector(
      '[data-testid="gnc-chart-primary-workspace"]',
    );
    const chartWorkspaceScroll = chartWorkspace
      ? (() => {
          const originalScrollTop = chartWorkspace.scrollTop;
          const maximumScrollTop = Math.max(
            0,
            chartWorkspace.scrollHeight - chartWorkspace.clientHeight,
          );
          chartWorkspace.scrollTop = maximumScrollTop;
          const bottomReachable =
            Math.abs(chartWorkspace.scrollTop - maximumScrollTop) <= 1;
          chartWorkspace.scrollTop = originalScrollTop;
          return {
            client_height_px: chartWorkspace.clientHeight,
            scroll_height_px: chartWorkspace.scrollHeight,
            overflow_y: getComputedStyle(chartWorkspace).overflowY,
            bottom_reachable: bottomReachable,
          };
        })()
      : null;
    const nav = performance.getEntriesByType("navigation")[0];
    const paints = Object.fromEntries(
      performance
        .getEntriesByType("paint")
        .map((entry) => [entry.name, entry.startTime]),
    );
    const resources = performance
      .getEntriesByType("resource")
      .filter((entry) => entry.name.includes("/api/runs"))
      .map((entry) => ({
        name: new URL(entry.name).pathname,
        start_time_ms: entry.startTime,
        duration_ms: entry.duration,
        transfer_size_bytes: entry.transferSize,
      }));
    return {
      url: location.href,
      title: document.title,
      dom_nodes: document.getElementsByTagName("*").length,
      plotly_hosts: document.querySelectorAll("[data-plotly-host]").length,
      canvas_elements: document.querySelectorAll("canvas").length,
      visible_buttons: interactive.filter((element) =>
        element.matches('button, [role="button"]'),
      ).length,
      visible_form_controls: Array.from(
        document.querySelectorAll("input, select, textarea"),
      ).filter(visible).length,
      visible_main_count: Array.from(document.querySelectorAll("main")).filter(
        visible,
      ).length,
      document_overflow_px: Math.max(
        0,
        document.documentElement.scrollWidth -
          document.documentElement.clientWidth,
      ),
      cockpit_overflow_px: cockpit
        ? Math.max(0, cockpit.scrollWidth - cockpit.clientWidth)
        : null,
      action_scroller: actionScroller
        ? {
            client_width_px: actionScroller.clientWidth,
            scroll_width_px: actionScroller.scrollWidth,
            overflow_x: getComputedStyle(actionScroller).overflowX,
          }
        : null,
      chart_workspace_scroll: chartWorkspaceScroll,
      nameless_interactive: namelessInteractive,
      unlabeled_form_controls: unlabeledFormControls,
      duplicate_ids: duplicateIds,
      navigation: nav
        ? {
            dom_content_loaded_ms: nav.domContentLoadedEventEnd,
            load_event_ms: nav.loadEventEnd,
            response_end_ms: nav.responseEnd,
          }
        : null,
      paints_ms: paints,
      lcp_ms: window.__gncBaseline?.lcp ?? null,
      long_tasks: {
        count: window.__gncBaseline?.longTasks.length ?? 0,
        total_duration_ms:
          window.__gncBaseline?.longTasks.reduce(
            (sum, duration) => sum + duration,
            0,
          ) ?? 0,
      },
      run_resources: resources,
      run_state: document.querySelector(
        '[data-testid="gnc-live-running-indicator"]',
      )
        ? "running"
        : "idle",
    };
  });
}

await mkdir(evidenceDir, { recursive: true });

const launchOptions =
  process.env.PWDEBUG_CHANNEL === "system"
    ? { headless: true, channel: "chrome" }
    : { headless: true };
const browser = await chromium.launch(launchOptions);
const context = await browser.newContext({
  viewport: { width: 1920, height: 1080 },
  deviceScaleFactor: 1,
  reducedMotion: "reduce",
});
const page = await context.newPage();
const consoleErrors = [];
const consoleErrorDetails = [];
const pageErrors = [];
const httpFailures = [];
const httpFailureBodyTasks = [];
page.on("console", (message) => {
  if (message.type() !== "error") return;
  consoleErrors.push(message.text());
  consoleErrorDetails.push({
    text: message.text(),
    location: message.location(),
  });
});
page.on("pageerror", (error) => pageErrors.push(error.message));
page.on("response", (response) => {
  if (response.status() < 400) return;
  const failure = {
    method: response.request().method(),
    url: response.url(),
    status: response.status(),
    status_text: response.statusText(),
    response_body: null,
  };
  httpFailures.push(failure);
  httpFailureBodyTasks.push(
    response
      .text()
      .then((body) => {
        failure.response_body = body.slice(0, 4_000);
      })
      .catch(() => {}),
  );
});

await page.addInitScript(() => {
  // Route-access harness only. It does not create wizard drafts, server
  // records, telemetry, metrics, signatures, or a catalog scenario; the
  // captured GNC page remains visibly sandbox-sourced.
  const artifact = (status) => ({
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
  window.__gncBaseline = { lcp: null, longTasks: [] };
  try {
    new PerformanceObserver((list) => {
      const entries = list.getEntries();
      const last = entries.at(-1);
      if (last) window.__gncBaseline.lcp = last.startTime;
    }).observe({ type: "largest-contentful-paint", buffered: true });
  } catch {
    // Browser does not expose LCP; the evidence remains null.
  }
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        window.__gncBaseline.longTasks.push(entry.duration);
      }
    }).observe({ type: "longtask", buffered: true });
  } catch {
    // Browser does not expose Long Tasks; count remains zero.
  }
});

await page.goto(`${baseUrl}/login`);
await page.locator('input[autocomplete="username"]').fill("operator");
await page.locator('input[autocomplete="current-password"]').fill("operator");
await page.locator('input[autocomplete="current-password"]').press("Enter");
await page.waitForURL((url) => !url.pathname.includes("/login"), {
  timeout: 10_000,
});
await page.evaluate(() => {
  localStorage.removeItem("jihad.gnc.simSettings.v2");
  localStorage.removeItem("jihad.gnc.simSettingsConfirmed.v2");
  localStorage.removeItem("jihad.gnc.inspector.open.v2");
});
await page.goto(`${baseUrl}/stage/gnc/live-lab`);
await page.getByTestId("gnc-sim-settings-gate").waitFor({
  state: "visible",
  timeout: 10_000,
});
await stablePage(page);

const gatePath = resolve(evidenceDir, "settings-gate-1920x1080.png");
await page.screenshot({ path: gatePath, fullPage: false });

await page.getByTestId("gnc-sim-gate-confirm").click();
await page.getByTestId("gnc-cockpit-shell").waitFor({
  state: "visible",
  timeout: 10_000,
});
const manualMode = page.getByTestId("gnc-run-mode-manual");
await manualMode.click();
await page.waitForFunction(
  () =>
    document
      .querySelector('[data-testid="gnc-run-mode-manual"]')
      ?.getAttribute("aria-pressed") === "true",
);
await stablePage(page);

// Give the initial watcher/API activity a bounded chance to settle. The
// capture remains valid if a real 6-DOF run is still in flight; run_state and
// resource timings disclose that state instead of fabricating completion.
await page
  .getByTestId("gnc-live-running-indicator")
  .waitFor({ state: "hidden", timeout: 12_000 })
  .catch(() => {});

const viewportEvidence = [];
for (const viewport of viewports) {
  await page.setViewportSize({
    width: viewport.width,
    height: viewport.height,
  });
  await stablePage(page);
  const fps = await sampleFps(page);
  const audit = await browserAudit(page);
  const screenshotPath = resolve(
    evidenceDir,
    `cockpit-${viewport.width}x${viewport.height}.png`,
  );
  await page.screenshot({ path: screenshotPath, fullPage: false });
  viewportEvidence.push({
    ...viewport,
    screenshot: screenshotPath.slice(repoRoot.length + 1),
    screenshot_sha256: await sha256(screenshotPath),
    fps,
    audit,
  });
}

const gateHash = await sha256(gatePath);
await Promise.all(httpFailureBodyTasks);
const result = {
  schema_version: 1,
  phase_id: "J-GNC-UI-00",
  captured_at: new Date().toISOString(),
  base_url: baseUrl,
  route: "/stage/gnc/live-lab",
  browser: {
    engine: "chromium",
    version: browser.version(),
    headless: true,
    device_scale_factor: 1,
  },
  methodology: {
    route_access:
      "frontend dependency harness marks Vehicle and Mission approved only to traverse the router guard; no wizard draft, backend record, telemetry, metric, signature, or catalog scenario is seeded",
    screenshot_state:
      "real application after operator login and simulation-settings confirmation",
    run_mode:
      "Manual is selected immediately after confirmation to cancel the route-access-only harness's incomplete auto-run; no simulation request is dispatched",
    fps:
      "requestAnimationFrame callbacks divided by measured wall-clock seconds over a nominal 2 s settled window",
    lcp: "PerformanceObserver largest-contentful-paint from initial page navigation",
    long_tasks: "PerformanceObserver longtask entries from initial page navigation",
    accessibility:
      "visible interactive accessible-name scan, visible form-label scan, duplicate-id scan and landmark count; not an axe substitute",
    overflow:
      "scrollWidth minus clientWidth for document and cockpit; command actions use an explicit horizontal scroller, and the chart stack is verified to reach its bottom through its explicit vertical scroller",
  },
  settings_gate: {
    screenshot: gatePath.slice(repoRoot.length + 1),
    screenshot_sha256: gateHash,
  },
  viewports: viewportEvidence,
  console_errors: [...new Set(consoleErrors)],
  console_error_details: consoleErrorDetails.filter(
    (failure, index, all) =>
      all.findIndex(
        (candidate) =>
          candidate.text === failure.text &&
          candidate.location.url === failure.location.url &&
          candidate.location.lineNumber === failure.location.lineNumber,
      ) === index,
  ),
  page_errors: [...new Set(pageErrors)],
  http_failures: httpFailures.filter(
    (failure, index, all) =>
      all.findIndex(
        (candidate) =>
          candidate.method === failure.method &&
          candidate.url === failure.url &&
          candidate.status === failure.status,
      ) === index,
  ),
};

const metricsPath = resolve(evidenceDir, "runtime-baseline.json");
await writeFile(metricsPath, `${JSON.stringify(result, null, 2)}\n`, "utf8");
await browser.close();

const hardFailures = viewportEvidence.flatMap((entry) => {
  const failures = [];
  if (entry.audit.document_overflow_px > 1) {
    failures.push(`${entry.id}: document overflow ${entry.audit.document_overflow_px}px`);
  }
  if (
    entry.audit.cockpit_overflow_px !== null &&
    entry.audit.cockpit_overflow_px > 1
  ) {
    failures.push(`${entry.id}: cockpit overflow ${entry.audit.cockpit_overflow_px}px`);
  }
  if (entry.audit.visible_main_count !== 1) {
    failures.push(`${entry.id}: visible main count ${entry.audit.visible_main_count}`);
  }
  const chartScroll = entry.audit.chart_workspace_scroll;
  if (chartScroll === null) {
    failures.push(`${entry.id}: chart workspace scroll owner missing`);
  } else if (chartScroll.scroll_height_px > chartScroll.client_height_px) {
    if (!["auto", "scroll"].includes(chartScroll.overflow_y)) {
      failures.push(
        `${entry.id}: chart overflow is not owned by a vertical scroller`,
      );
    }
    if (!chartScroll.bottom_reachable) {
      failures.push(`${entry.id}: chart workspace bottom is unreachable`);
    }
  }
  if (entry.audit.nameless_interactive.length > 0) {
    failures.push(
      `${entry.id}: nameless interactive ${entry.audit.nameless_interactive.join(", ")}`,
    );
  }
  if (entry.audit.unlabeled_form_controls.length > 0) {
    failures.push(
      `${entry.id}: unlabeled controls ${entry.audit.unlabeled_form_controls.join(", ")}`,
    );
  }
  if (entry.audit.duplicate_ids.length > 0) {
    failures.push(
      `${entry.id}: duplicate ids ${entry.audit.duplicate_ids.join(", ")}`,
    );
  }
  return failures;
});
if (result.console_errors.length > 0) {
  hardFailures.push(`${result.console_errors.length} browser console error(s)`);
}
if (result.page_errors.length > 0) {
  hardFailures.push(`${result.page_errors.length} uncaught page error(s)`);
}
if (result.http_failures.length > 0) {
  hardFailures.push(`${result.http_failures.length} failed HTTP response(s)`);
}

if (hardFailures.length > 0) {
  process.stderr.write(`${hardFailures.join("\n")}\n`);
  process.exitCode = 1;
} else {
  process.stdout.write(`${metricsPath}\n`);
}
