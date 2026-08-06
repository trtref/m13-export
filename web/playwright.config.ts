import { defineConfig, devices } from "@playwright/test";

/**
 * Playwright configuration for the JIHAD GCS UI.
 *
 * The smoke suite expects:
 *   • the FastAPI backend running on :8000 (`m13_py.server:app`)
 *   • the Vite dev server running on :5173 (`npx vite`)
 *
 * Both are started + supervised externally — Playwright won't spawn them
 * because they are long-running services with their own state and the
 * developer typically wants them attached to a terminal.
 *
 * Run with: `npx playwright test`
 */
export default defineConfig({
  testDir: "./e2e",
  // Single retry locally is enough — flakes here are almost always
  // network races against a freshly-spawned engine, not test logic.
  retries: process.env.CI ? 2 : 1,
  // Headless by default; pass `--headed` on the CLI for debugging.
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:5173",
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    video:
      process.env.PWDEBUG_CHANNEL === "system" ? "off" : "retain-on-failure",
    // The dev login uses bearer-tokens in localStorage so we don't
    // need Playwright's cookie / storage state machinery.
    // Vite dev mode is slow on the first cold compile of a route —
    // bump the action / navigation budgets so the smoke suite passes
    // even on a freshly-started dev server.
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
  },
  // Run serially: parallel HMR work on the same Vite instance is
  // flaky and gives no real speed-up at our N=4 suite size.
  workers: 1,
  timeout: 60_000,
  reporter: [
    ["list"],
    ["html", { outputFolder: "playwright-report", open: "never" }],
  ],
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // Use the system google-chrome binary when the bundled
        // Playwright headless-shell isn't installed (CI / minimal
        // dev machines). Set PWDEBUG_CHANNEL=system to opt in.
        ...(process.env.PWDEBUG_CHANNEL === "system"
          ? { channel: "chrome" }
          : {}),
      },
    },
    {
      name: "visual-regression",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 720 },
      },
      testMatch: /visual-regression/,
      snapshotPathTemplate:
        "{testDir}/__screenshots__/{testFilePath}/{arg}{ext}",
    },
  ],
});
