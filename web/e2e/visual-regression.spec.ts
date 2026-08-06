/**
 * P0.7 — Visual regression baselines for the JIHAD GCS UI.
 *
 * Uses Playwright's built-in `toHaveScreenshot()` to capture and
 * compare pixel-level baselines for every key page. Any CSS / layout
 * change that drifts beyond 1 % pixel ratio fails CI.
 *
 * First run:  npx playwright test --project=visual-regression --update-snapshots
 * CI / local: npx playwright test --project=visual-regression
 *
 * Baselines live in `e2e/__screenshots__/` and are tracked in git.
 *
 * @req SR-VIS-REG-001
 */
import { test, expect, type Page } from '@playwright/test'
import { setupVisualTest, loginAsOperator, setTheme } from './helpers/visual-test-utils'
import { gotoStablePath } from './helpers/stable-navigation'

const SCREENSHOT_OPTS = { maxDiffPixelRatio: 0.01 } as const

async function grantGncRouteAccess(page: Page): Promise<void> {
  await page.evaluate(() => {
    const artifact = (status: 'approved' | 'locked') => ({
      status,
      contentHash: status === 'approved' ? 'visual-route-access' : null,
      signedPayloadHash: null,
      upstreamHashes: {},
      approvedAt: status === 'approved' ? '2026-07-28T00:00:00.000Z' : null,
      approvedBy: status === 'approved' ? 'visual-route-access-harness' : null,
      signature: status === 'approved' ? 'visual-route-access' : null,
      invalidationReason: null,
    })
    localStorage.setItem(
      'jihad.deps.v1',
      JSON.stringify({
        vehicle: artifact('approved'),
        mission: artifact('approved'),
        gnc: artifact('locked'),
        simulate: artifact('locked'),
        verify: artifact('locked'),
        hardware: artifact('locked'),
        validate: artifact('locked'),
        burn: artifact('locked'),
        calibration: artifact('locked'),
      }),
    )
  })
}

// ─── Public pages (no auth required) ─────────────────────────────────────────

test.describe('Visual regression — public pages', () => {
  test('Login page', async ({ page }) => {
    await page.goto('/login')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('login-page.png', SCREENSHOT_OPTS)
  })

  test('404 Not Found', async ({ page }) => {
    await page.goto('/this-route-does-not-exist')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('not-found.png', SCREENSHOT_OPTS)
  })
})

// ─── Authenticated pages ─────────────────────────────────────────────────────

test.describe('Visual regression — authenticated pages', () => {
  test.beforeEach(async ({ page }) => {
    await loginAsOperator(page)
  })

  test('Home — Mission Control', async ({ page }) => {
    await page.goto('/')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('home-mission-control.png', SCREENSHOT_OPTS)
  })

  test('Rocket Library', async ({ page }) => {
    await page.goto('/library')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('rocket-library.png', SCREENSHOT_OPTS)
  })

  test('Rocket Designer', async ({ page }) => {
    await page.goto('/designer')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('rocket-designer.png', SCREENSHOT_OPTS)
  })
})

// ─── Wizard stages ───────────────────────────────────────────────────────────

test.describe('Visual regression — wizard stages', () => {
  test.beforeEach(async ({ page }) => {
    await loginAsOperator(page)
  })

  test('Stage 1 — Vehicle Wizard (Entry)', async ({ page }) => {
    await page.goto('/stage/vehicle/entry')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage1-vehicle-entry.png', SCREENSHOT_OPTS)
  })

  test('Stage 1 — Vehicle Wizard (Review)', async ({ page }) => {
    await page.goto('/stage/vehicle/review')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage1-vehicle-review.png', SCREENSHOT_OPTS)
  })

  test('Stage 2 — Mission Wizard (Mission Type)', async ({ page }) => {
    await page.goto('/stage/mission/mission-type')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage2-mission-type.png', SCREENSHOT_OPTS)
  })

  // J-GNC-LIVE-LAB.HARD-DELETE — the 7 per-page GNC wizard surfaces
  // (sensors / control / review / ...) were retired; every legacy slug now
  // redirects to the single-page Live Lab. The first surface the Live Lab
  // shows is the simulation-settings gate (deterministic, no backend run),
  // so it is the honest Stage 3 GNC visual baseline. The full lab is
  // intentionally NOT screenshotted: confirming the gate fires a live
  // simulator run whose Plotly trajectory is non-deterministic and unfit
  // for pixel regression. (Replaces the stale stage3-gnc-{sensors,control,
  // review}.png baselines, which all captured this same redirected gate.)
  test('Stage 3 — GNC Live Lab (Settings Gate)', async ({ page }) => {
    await grantGncRouteAccess(page)
    await gotoStablePath(page, '/stage/gnc/live-lab')
    await setupVisualTest(page)
    await expect(page.getByTestId('gnc-sim-settings-gate')).toBeVisible()
    await expect(page).toHaveScreenshot('stage3-gnc-live-lab-gate.png', SCREENSHOT_OPTS)
  })

  test('Stage 4 — Simulate Cinema (auto-run)', async ({ page }) => {
    // J-CINEMA.E2E-REFRESH (2026-07-01) — `/stage/simulate/run` and
    // `/stage/simulate/review` are both retired (redirect to `cinema`).
    // The single-page cinema wizard now hosts Run + Review in place.
    await page.goto('/stage/simulate/cinema')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage4-simulate-cinema.png', SCREENSHOT_OPTS)
  })

  test('Stage 6 — Hardware Configurator', async ({ page }) => {
    await page.goto('/stage/hardware/configurator?mode=configure')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage6-hardware-configurator.png', SCREENSHOT_OPTS)
  })

  test('Stage 8 — Burn Wizard (Target)', async ({ page }) => {
    await page.goto('/stage/burn/target')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('stage8-burn-target.png', SCREENSHOT_OPTS)
  })
})

// ─── Dashboards & tools ──────────────────────────────────────────────────────

test.describe('Visual regression — dashboards', () => {
  test.beforeEach(async ({ page }) => {
    await loginAsOperator(page)
  })

  test('Compliance Dashboard', async ({ page }) => {
    await page.goto('/compliance')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('compliance-dashboard.png', SCREENSHOT_OPTS)
  })

  test('GCS Flight List', async ({ page }) => {
    await page.goto('/gcs')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('gcs-flight-list.png', SCREENSHOT_OPTS)
  })

  test('Hardware Configurator', async ({ page }) => {
    await page.goto('/stage/hardware/configurator')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('hardware-configurator.png', SCREENSHOT_OPTS)
  })

  test('Mission Database Browser', async ({ page }) => {
    await page.goto('/mdb')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('mdb-browser.png', SCREENSHOT_OPTS)
  })

  test('Certification Pack', async ({ page }) => {
    await page.goto('/cert-pack')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('cert-pack.png', SCREENSHOT_OPTS)
  })

  test('Audit Log', async ({ page }) => {
    await page.goto('/audit')
    await setupVisualTest(page)
    await expect(page).toHaveScreenshot('audit-log.png', SCREENSHOT_OPTS)
  })
})

// ─── Theme variants ──────────────────────────────────────────────────────────
//
// The theme store reads `data-theme` from localStorage on boot.
// We pre-seed the value, navigate, and capture. Each theme is tested
// against the login page (public, no backend dependency) so baseline
// generation works without a running API server.

test.describe('Visual regression — theme variants', () => {
  for (const theme of ['day', 'night', 'combat'] as const) {
    test(`Login page — ${theme} theme`, async ({ page }) => {
      await setTheme(page, theme)
      await page.goto('/login')
      await setupVisualTest(page)
      await expect(page).toHaveScreenshot(`login-${theme}-theme.png`, SCREENSHOT_OPTS)
    })
  }
})

test.describe('Visual regression — theme variants (authenticated)', () => {
  for (const theme of ['day', 'night', 'combat'] as const) {
    test(`Home — ${theme} theme`, async ({ page }) => {
      await loginAsOperator(page)
      await setTheme(page, theme)
      await page.goto('/')
      await setupVisualTest(page)
      await expect(page).toHaveScreenshot(`home-${theme}-theme.png`, SCREENSHOT_OPTS)
    })
  }
})
