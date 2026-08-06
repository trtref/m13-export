/**
 * P0.7 — Visual regression test helpers.
 *
 * Shared utilities for Playwright visual-regression screenshots.
 * The goal is deterministic captures: disable animations, wait for
 * fonts + network, and set a consistent viewport so pixel diffs
 * across machines stay within the 1 % tolerance budget.
 */
import { type Page } from '@playwright/test'

import { gotoStablePath } from './stable-navigation'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

/**
 * Prepare the page for a deterministic screenshot:
 *   1. Inject CSS to disable all transitions / animations
 *   2. Wait for web-fonts to finish loading
 *   3. Wait for network to go idle (Vite HMR + API prefetches)
 *   4. Extra settling time for Vue's async component mounting
 */
export async function setupVisualTest(page: Page): Promise<void> {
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
  })

  await page.evaluate(() => document.fonts.ready)
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(300)
}

/**
 * Take a screenshot after the page has fully settled.
 *
 * Wraps `setupVisualTest` + `page.screenshot()` so callers that
 * only need a single capture don't repeat the boilerplate.
 *
 * Returns the screenshot buffer for callers that need it (e.g.
 * manual attachment to the test report).
 */
export async function takeStableScreenshot(
  page: Page,
  name: string,
): Promise<Buffer> {
  await setupVisualTest(page)
  return await page.screenshot({ path: undefined, fullPage: true })
}

/**
 * Log in via the operator form — mirrors the pattern from
 * `smoke.spec.ts`. Visual tests that hit auth-gated routes
 * call this before navigating.
 */
export async function loginAsOperator(page: Page): Promise<void> {
  await gotoStablePath(page, '/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await page.waitForURL(/^(?!.*\/login)/, { timeout: 10_000 })
}

/**
 * Set the active theme via `localStorage` and reload.
 *
 * The theme store reads `jihad.theme.v1` on construction, so
 * pre-seeding localStorage before navigation picks up the
 * chosen theme without needing to interact with the UI.
 */
export async function setTheme(
  page: Page,
  theme: 'day' | 'night' | 'combat',
): Promise<void> {
  await page.evaluate((t) => {
    window.localStorage.setItem('jihad.theme.v1', t)
  }, theme)
}
