/**
 * A10 — full UI walkthrough sweep.
 *
 * Visits every major route, captures pageerrors + console errors,
 * and writes a JSON summary to /tmp/a10_sweep.json.
 *
 * This is an audit harness — not a regression test. It deliberately
 * never fails the suite on console errors; it just records them.
 */
import { test, expect, type Page, type ConsoleMessage } from '@playwright/test'
import * as fs from 'fs'
import * as path from 'path'
import { fileURLToPath } from 'url'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
const HERE = path.dirname(fileURLToPath(import.meta.url))
const SCREENSHOT_DIR = path.join(HERE, '__a10_screenshots__')

interface ViewResult {
  url: string
  status: 'ok' | 'error'
  loadMs: number
  consoleErrors: string[]
  consoleWarnings: string[]
  pageErrors: string[]
  networkFailures: { url: string; status: number }[]
  visible: boolean
}

const VIEWS: { url: string; label: string }[] = [
  { url: '/', label: 'home' },
  { url: '/stage/vehicle/entry', label: 'vehicle-entry' },
  { url: '/stage/vehicle/frame', label: 'vehicle-frame' },
  { url: '/stage/vehicle/review', label: 'vehicle-review' },
  { url: '/stage/mission/mission-type', label: 'mission-type' },
  { url: '/stage/mission/launch-site', label: 'mission-launch-site' },
  { url: '/stage/mission/review', label: 'mission-review' },
  // J-GNC-LIVE-LAB.HARD-DELETE — the per-page GNC slugs (navigation /
  // control / review / ...) were retired and all redirect to the single
  // Live Lab. Sweep the canonical destination directly + its sibling
  // Tuning page (the only other live GNC component-mount route).
  { url: '/stage/gnc/live-lab', label: 'gnc-live-lab' },
  { url: '/stage/gnc/tuning', label: 'gnc-tuning' },
  { url: '/stage/sim/run', label: 'sim-run' },
  { url: '/stage/sim/review', label: 'sim-review' },
  { url: '/stage/verify', label: 'verify' },
  // J-HW-CONFIG-UNIFY — Stage 6 is one component-mount workspace. Its
  // configure/assemble/bench/firmware/review intents are query modes, not
  // separate page routes; sweep the canonical workspace exactly once.
  { url: '/stage/hardware/configurator', label: 'hardware-configurator' },
  { url: '/stage/validate', label: 'validate' },
  { url: '/stage/burn/target', label: 'burn-target' },
  { url: '/stage/burn/build', label: 'burn-build' },
  { url: '/stage/burn/cert', label: 'burn-cert' },
  { url: '/library', label: 'library' },
  { url: '/compare?rockets=Qabthah1,aim9_lite', label: 'compare' },
  { url: '/compliance', label: 'compliance' },
  { url: '/audit', label: 'audit' },
  { url: '/mdb', label: 'mdb' },
  { url: '/design-studio', label: 'design-studio' },
  { url: '/replay', label: 'replay' },
  { url: '/guidance', label: 'guidance' },
  { url: '/gcs', label: 'gcs-list' },
  { url: '/gcs/cockpit', label: 'gcs-cockpit' },
]

async function login(page: Page, request: { post: (url: string, opts: { data: unknown }) => Promise<{ json: () => Promise<{ token: string }> }> }): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token
  await page.addInitScript((t: string) => {
    try {
      localStorage.setItem('jihad.auth.token.v1', t)
    } catch {
      /* ignore */
    }
  }, tok)
  await page.goto('/', { waitUntil: 'domcontentloaded' })
}

test.describe('A10 — full UI sweep', () => {
  test.setTimeout(15 * 60 * 1000)

  test('walk every major view, record errors', async ({ page, request }) => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true })

    await login(page, request)

    const results: ViewResult[] = []

    for (const view of VIEWS) {
      const consoleErrors: string[] = []
      const consoleWarnings: string[] = []
      const pageErrors: string[] = []
      const networkFailures: { url: string; status: number }[] = []

      const onConsole = (msg: ConsoleMessage) => {
        if (msg.type() === 'error') consoleErrors.push(msg.text().slice(0, 500))
        else if (msg.type() === 'warning') consoleWarnings.push(msg.text().slice(0, 200))
      }
      const onPageError = (err: Error) => {
        pageErrors.push(`${err.name}: ${err.message}`.slice(0, 500))
      }
      const onResponse = (r: { status: () => number; url: () => string }) => {
        const s = r.status()
        if (s >= 400 && r.url().includes('/api/')) {
          networkFailures.push({ url: r.url().replace('http://127.0.0.1:8000', ''), status: s })
        }
      }
      page.on('console', onConsole)
      page.on('pageerror', onPageError)
      page.on('response', onResponse)

      const t0 = Date.now()
      let status: 'ok' | 'error' = 'ok'
      let visible = false
      try {
        await page.goto(view.url, { waitUntil: 'domcontentloaded', timeout: 30_000 })
        await page.waitForLoadState('networkidle', { timeout: 10_000 }).catch(() => {})
        visible = await page.locator('body').isVisible({ timeout: 2000 }).catch(() => false)
      } catch (e) {
        status = 'error'
        pageErrors.push(`goto-failed: ${(e as Error).message}`.slice(0, 200))
      }
      const loadMs = Date.now() - t0

      try {
        await page.screenshot({
          path: path.join(SCREENSHOT_DIR, `${view.label}.png`),
          fullPage: false,
          timeout: 5000,
        })
      } catch {
        /* screenshot failure non-fatal */
      }

      page.off('console', onConsole)
      page.off('pageerror', onPageError)
      page.off('response', onResponse)

      if (pageErrors.length > 0) status = 'error'

      results.push({
        url: view.url,
        status,
        loadMs,
        consoleErrors,
        consoleWarnings,
        pageErrors,
        networkFailures,
        visible,
      })

      // eslint-disable-next-line no-console
      console.log(
        `[A10] ${view.label.padEnd(22)} ${status} (${loadMs}ms) ` +
          `console=${consoleErrors.length} pageerr=${pageErrors.length} netfail=${networkFailures.length}`,
      )
    }

    const summary = {
      timestamp: new Date().toISOString(),
      viewsVisited: results.length,
      okCount: results.filter((r) => r.status === 'ok').length,
      errorCount: results.filter((r) => r.status === 'error').length,
      results,
    }
    fs.writeFileSync('/tmp/a10_sweep.json', JSON.stringify(summary, null, 2))

    expect(results.length).toBe(VIEWS.length)
  })
})
