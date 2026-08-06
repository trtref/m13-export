/**
 * E2E — Live Flight Params (R3.14, J-R3.14.5 + J-GNC-LIVE-LAB.FLIGHT-PARAMS).
 *
 * The signed-ParameterStore subsystem moved out of the retired Page 3.6 into
 * the `GncFlightParamsCard` inside the GNC Live Lab (2026-06-16). This suite
 * drives it through the Live Lab (sim-settings gate → "Flight Params" inspector
 * section) and exercises the full UI ↔ backend chain on the surfaces that
 * actually live there now — the scheduler rates:
 *   1. The Flight Params card renders the scheduler-rate rows.
 *   2. A scheduler-rate commit issues a signed PUT, the server audits +
 *      broadcasts; the version label ticks + history records it.
 *   3. Rollback restores the prior store version.
 *   4. Stream badge reflects SSE connection state.
 *   5. Out-of-range input surfaces the server's 400 detail to the user.
 *
 * The gain sliders (PN/APN/PID/LQR/EKF) are NOT here — they moved to the
 * dedicated Live Lab cards (GncGuidanceCard / GncControlCard / GncNavigationCard)
 * which write the sim-draft, not the ParameterStore. The live KPI re-run also
 * moved — the Live Lab flight canvas re-runs the trajectory on every edit.
 *
 * Requires Vite :5173 + FastAPI :8000 running. Tests share a single login.
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const BACKEND = 'http://127.0.0.1:8000'
const LIVE_LAB_URL = '/stage/gnc/live-lab'

// The Flight Params card now hosts the scheduler-rate rows. guidance_rate_hz
// is the canonical operator-tunable row (envelope 50-200 Hz, step 10) — the
// signed-commit / history / rollback paths all flow through it.
const RATE = 'guidance_rate_hz'

async function login(page: Page) {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

/** Reset the backend parameter store so each test starts fresh. */
async function resetParameterStore(page: Page): Promise<void> {
  // Read the current state then roll back to version 0 — cheap + deterministic.
  const tokenRes = await page.request.post(`${BACKEND}/api/auth/login`, {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokenRes.json()).token as string
  await page.request.post(`${BACKEND}/api/parameters/_rollback/0`, {
    headers: { Authorization: `Bearer ${tok}` },
    data: { reason: 'e2e-reset' },
  })
}

/**
 * Open the GNC Live Lab and reveal the Flight Params inspector card:
 * confirm the sim-settings gate (canonical defaults), then click the
 * `params` icon-rail button. Returns once the scheduler-rate section paints.
 */
async function openFlightParams(page: Page): Promise<void> {
  await page.goto(LIVE_LAB_URL)
  // The gate is the first thing shown — confirm with the canonical defaults.
  const confirm = page.getByTestId('gnc-sim-gate-confirm')
  await expect(confirm).toBeVisible({ timeout: 8_000 })
  await confirm.click()
  // Reveal the Flight Params inspector section via its icon-rail button.
  await page.locator('[data-section="params"]').click()
  await expect(page.getByTestId('scheduler-rate-section')).toBeVisible({
    timeout: 8_000,
  })
}

test.describe('Live flight params · GncFlightParamsCard', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
    await resetParameterStore(page)
  })

  test('Flight Params card renders the scheduler-rate rows', async ({ page }) => {
    await openFlightParams(page)
    await expect(page.getByTestId('scheduler-rate-row-nav_rate_hz')).toBeVisible()
    await expect(page.getByTestId('scheduler-rate-row-control_rate_hz')).toBeVisible()
    await expect(page.getByTestId(`scheduler-rate-row-${RATE}`)).toBeVisible()
    // nav/control are engineering-fixed (read-only); guidance is the expert input.
    await expect(page.getByTestId('scheduler-rate-fixed-nav_rate_hz')).toBeVisible()
    await expect(page.getByTestId(`scheduler-rate-input-${RATE}`)).toBeVisible()
  })

  test('scheduler-rate commit issues signed PUT and history records it', async ({ page }) => {
    await openFlightParams(page)

    const input = page.getByTestId(`scheduler-rate-input-${RATE}`)
    await expect(input).toBeVisible({ timeout: 8_000 })

    // Bump the guidance rate (50-200 envelope). @change triggers commit().
    await input.fill('120')
    await input.press('Enter')

    // Version label ticks from v0/1 up.
    await expect(page.getByTestId(`scheduler-rate-version-${RATE}`)).toContainText(
      /^v[1-9]/,
      { timeout: 5_000 },
    )

    // History pane records the scheduler param id.
    await expect(
      page
        .getByTestId('history-section')
        .locator(`text=scheduler.${RATE}`)
        .first(),
    ).toBeVisible({ timeout: 5_000 })
  })

  test('out-of-range value surfaces the server error inline', async ({ page }) => {
    await openFlightParams(page)

    const input = page.getByTestId(`scheduler-rate-input-${RATE}`)
    await expect(input).toBeVisible({ timeout: 8_000 })

    // guidance_rate_hz MDB range tops out at 200 Hz. 9999 is clearly out.
    // Bypass the HTML clamp with a raw value + dispatched events so the
    // server's MDB validator is the thing that rejects (400).
    await input.evaluate((el, v) => {
      ;(el as HTMLInputElement).value = String(v)
      el.dispatchEvent(new Event('input', { bubbles: true }))
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }, 9999)

    await expect(page.getByTestId(`scheduler-rate-error-${RATE}`)).toBeVisible({
      timeout: 5_000,
    })
    await expect(page.getByTestId(`scheduler-rate-error-${RATE}`)).toContainText(
      /range/i,
    )
  })

  test('rollback button restores the prior store version', async ({ page }) => {
    await openFlightParams(page)

    const input = page.getByTestId(`scheduler-rate-input-${RATE}`)
    await expect(input).toBeVisible({ timeout: 8_000 })

    // Commit two distinct values so we have at least two history entries.
    await input.fill('120')
    await input.press('Enter')
    await expect(page.getByTestId(`scheduler-rate-version-${RATE}`)).toContainText(
      /^v[1-9]/,
      { timeout: 5_000 },
    )

    await input.fill('150')
    await input.press('Enter')
    await expect(input).toHaveValue('150', { timeout: 5_000 })

    // The newest history entry has a rollback button; click it.
    const rollbackBtn = page
      .getByTestId('history-section')
      .getByRole('button', { name: /rollback/i })
      .first()
    await rollbackBtn.click()

    // The input reverts to 120 (the pre-rollback version).
    await expect(input).toHaveValue('120', { timeout: 5_000 })
  })

  test('stream badge reports live when SSE connects', async ({ page }) => {
    await openFlightParams(page)
    // The badge flips to `live` after the first message (initial store_version
    // snapshot is always sent by the server on connect).
    await expect(page.getByTestId('flight-params-stream-status')).toContainText(
      /live/i,
      { timeout: 8_000 },
    )
  })
})
