/**
 * Manual audit end-to-end (2026-06-04).
 *
 * Opens the wizard as a fresh operator (no pre-loaded draft), navigates
 * to /stage/simulate/run, clicks Run, and captures Page 4.5 Review.
 *
 * Captures: page screenshot, console errors, network failures, and the
 * raw text content of Page 4.5 so we can verify which KPIs the wizard
 * actually renders.
 */
import { test, expect, type Page, type ConsoleMessage } from '@playwright/test'
import * as fs from 'fs'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const OUT = '/tmp/jihad-audit-2026-06-04'

async function login(page: Page, request: Page['request']): Promise<string> {
  const r = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await r.json()).token as string
  await page.addInitScript((t: string) => {
    try { localStorage.setItem('jihad.auth.token.v1', t) } catch { /* ignore */ }
  }, tok)
  return tok
}

test.describe('Manual audit — Page 4.1 Run → 4.5 Review', () => {
  test.setTimeout(5 * 60 * 1000)

  test('walk Stage 4.1 → 4.5 with a blank draft', async ({ page, request }) => {
    fs.mkdirSync(OUT, { recursive: true })
    await login(page, request)

    const consoleErrors: string[] = []
    const consoleWarnings: string[] = []
    const networkFailures: { url: string; status: number; method: string }[] = []
    const pageErrors: string[] = []

    page.on('console', (msg: ConsoleMessage) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text().slice(0, 400))
      else if (msg.type() === 'warning') consoleWarnings.push(msg.text().slice(0, 200))
    })
    page.on('pageerror', (err: Error) => {
      pageErrors.push(`${err.name}: ${err.message}`.slice(0, 400))
    })
    page.on('response', (r) => {
      const s = r.status()
      if (s >= 400 && r.url().includes('/api/')) {
        networkFailures.push({
          url: r.url().replace('http://127.0.0.1:5173', '').replace('http://127.0.0.1:8000', ''),
          status: s,
          method: r.request().method(),
        })
      }
    })

    // ── 1. Open Page 4.1 (Run) ────────────────────────────────────
    await page.goto('/stage/simulate/run', { waitUntil: 'domcontentloaded' })
    await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {})
    await page.screenshot({ path: `${OUT}/01_page41_initial.png`, fullPage: true })

    const runButton = page.locator('button', { hasText: /^(Run simulation|Re-run|Running…)$/ })
    const runButtonExists = await runButton.count()
    const runButtonEnabled = runButtonExists > 0
      ? await runButton.first().isEnabled().catch(() => false)
      : false
    const runButtonText = runButtonExists > 0
      ? (await runButton.first().textContent()) ?? '(empty)'
      : '(no button found)'

    // ── 2. Click Run ──────────────────────────────────────────────
    if (runButtonExists > 0 && runButtonEnabled) {
      await runButton.first().click()
      // Wait for the response — either the button text changes or a network
      // call to /api/runs completes.
      await page.waitForResponse(
        (r) => r.url().includes('/api/runs') && r.request().method() === 'POST',
        { timeout: 60_000 },
      ).catch(() => {})
      // Give the UI a moment to render the result
      await page.waitForTimeout(2000)
      await page.screenshot({ path: `${OUT}/02_page41_after_run.png`, fullPage: true })
    } else {
      await page.screenshot({ path: `${OUT}/02_page41_button_blocked.png`, fullPage: true })
    }

    // ── 3. Navigate to Page 4.5 (Review) ──────────────────────────
    await page.goto('/stage/simulate/review', { waitUntil: 'domcontentloaded' })
    await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {})
    await page.waitForTimeout(1500)
    await page.screenshot({ path: `${OUT}/03_page45_review.png`, fullPage: true })

    const page45Text = await page.locator('main, [role="main"], body').first()
      .textContent({ timeout: 3000 }).catch(() => '(failed to extract text)')
    const page45TextTrimmed = (page45Text ?? '').replace(/\s+/g, ' ').slice(0, 4000)

    // ── 4. Also check Page 4.2 charts + 4.3 map + 4.4 cinema ──────
    for (const slug of ['charts', 'map', 'cinema']) {
      await page.goto(`/stage/simulate/${slug}`, { waitUntil: 'domcontentloaded' })
      await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {})
      await page.waitForTimeout(1000)
      await page.screenshot({ path: `${OUT}/04_page4_${slug}.png`, fullPage: true })
    }

    // ── 5. Write summary ──────────────────────────────────────────
    const summary = {
      timestamp: new Date().toISOString(),
      run_button: {
        exists: runButtonExists,
        enabled: runButtonEnabled,
        label: runButtonText,
      },
      consoleErrors,
      consoleWarnings: consoleWarnings.slice(0, 10),
      pageErrors,
      networkFailures,
      page45_text_preview: page45TextTrimmed,
    }
    fs.writeFileSync(`${OUT}/playwright_summary.json`, JSON.stringify(summary, null, 2))

    // Always pass — this is an audit, not a regression test.
    expect(true).toBe(true)
  })
})
