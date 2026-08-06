/**
 * E2E — J-R12 R12-E2E — Rocket Product Page vertical journey.
 *
 * Validates the canonical Rule #5 vertical slice for R12:
 *
 *   /library/Qabthah1 →
 *     product page hydrates (header + display name + 3D pane + info pane)
 *     → operator clicks camera presets (front / side / 3q / top) and the
 *       active button flips to the accent class
 *     → operator clicks a hotspot dot, the side drawer opens, close
 *       button dismisses it
 *     → operator clicks "Download Datasheet (PDF)" → href points at
 *       /api/rockets/Qabthah1/datasheet.pdf (Rule #1 — backend stands on
 *       its own)
 *     → operator clicks "Open in Wizard" → router lands on
 *       stage.vehicle.entry AND the wizard's name input carries
 *       "Qabthah1" (Rule #9 wiring — the SELECTED rocket flows through,
 *       not a default)
 *     → back-to-library link returns to /library
 *     → unknown rocket id renders the error state without crashing
 *
 * The journey is non-default-by-construction: Qabthah1 is the small
 * rocket sitting at the back of the manifest (not the first one in
 * /library), so a bug where "Open in Wizard" silently fell back to the
 * default vehicle draft would be caught by test #7.
 *
 * Requires the dev stack running EXTERNALLY (playwright.config.ts does
 * not spawn it):
 *
 *   • Vite dev server on :5173 → `cd web && npm run dev`
 *   • FastAPI on :8000 → `cd py_glue && uvicorn m13_py.server.app:app`
 *
 * @req SR-PRODPAGE-007 SR-PRODPAGE-008
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'
// Qabthah1 is the canonical product-page fixture: a single-stage rocket
// shipped with a curated datasheet.yaml + 29 datasheets exist for every
// rocket, but the previous R12 batch's unit tests all pin Qabthah1 so
// the same id flows cleanly through the e2e here.
const ROCKET_ID = 'Qabthah1'

// ---------------------------------------------------------------------------
// Test helpers
// ---------------------------------------------------------------------------

// Mirror smoke.spec.ts: submit by Enter inside the password field so the
// click never races against the intro animation.
async function login(page: Page): Promise<void> {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

// First navigation into a fresh Vite route is slow because the chunk
// compiles on-demand AND because the 3D composer needs one rAF to mount
// the canvas. Bump the timeout so the cold-compile path passes.
async function openProductPage(page: Page): Promise<void> {
  await page.goto(`/library/${ROCKET_ID}`)
  await expect(page.locator('[data-testid="rocket-product-page"]')).toBeVisible({
    timeout: 20_000,
  })
}

// ---------------------------------------------------------------------------
// Tests — 8 cases covering the R12 vertical journey
// ---------------------------------------------------------------------------

test.describe('R12 product page · vertical journey', () => {
  test('1) product page hydrates with header + 3D canvas + info pane', async ({ page }) => {
    await login(page)
    await openProductPage(page)

    // Header: classification badge + display name + back link.
    await expect(page.locator('[data-testid="rocket-product-classification"]')).toBeVisible()
    await expect(page.locator('[data-testid="back-to-library"]')).toBeVisible()
    await expect(page.locator('[data-testid="rocket-product-name"]')).toContainText(/Qabthah/i)

    // 3D pane → RocketComposer mounts a <canvas>.
    await expect(page.locator('[data-testid="rocket-product-3d-pane"]')).toBeVisible()
    await expect(page.locator('[data-testid="rocket-product-3d-pane"] canvas')).toBeVisible({
      timeout: 10_000,
    })

    // Info pane → scrollable column carrying name + specs + actions.
    await expect(page.locator('[data-testid="rocket-product-info"]')).toBeVisible()
    await expect(page.locator('[data-testid="rocket-product-specs"]')).toBeVisible()
  })

  test('2) the 4 camera presets are clickable and the active state flips on click', async ({
    page,
  }) => {
    await login(page)
    await openProductPage(page)

    // Preset group renders bottom-left of the 3D pane.
    await expect(page.locator('[data-testid="rocket-product-presets"]')).toBeVisible()

    // Active-state is communicated via class swap: idle has
    // `border-line bg-graphite-surface/50 text-text-muted`, active has
    // `border-accent bg-accent/10 text-accent`. We assert the accent
    // classes appear after the click.
    for (const preset of ['front', 'side', '3q', 'top'] as const) {
      const btn = page.locator(`[data-testid="preset-${preset}"]`)
      await expect(btn).toBeVisible()
      await btn.click()
      await expect(btn).toHaveClass(/border-accent/, { timeout: 2_000 })
      await expect(btn).toHaveClass(/text-accent/, { timeout: 2_000 })
    }
  })

  test('3) clicking a hotspot opens the side drawer, close button dismisses it', async ({
    page,
  }) => {
    await login(page)
    await openProductPage(page)

    // Wait for canvas + 3D scene + projection rAF to settle so the
    // hotspot screen positions resolve. The overlay renders the dots
    // unconditionally (v-show driven by `visible !== false`) but the
    // first projection needs one frame.
    await expect(page.locator('[data-testid="rocket-product-3d-pane"] canvas')).toBeVisible({
      timeout: 10_000,
    })
    await page.waitForTimeout(800)

    // Overlay container is always mounted (pointer-events-none).
    await expect(page.locator('[data-testid="rocket-3d-hotspots"]')).toBeVisible({
      timeout: 5_000,
    })

    // Dynamic testids — `rocket-3d-hotspot-${hs.id}`. useRocketHotspots
    // emits 4 base dots (nose / avionics / motor / fins) and optionally
    // a 5th (canards) — Qabthah1 has no canards so we get exactly 4.
    const dots = page.locator('[data-testid^="rocket-3d-hotspot-"]')
    const count = await dots.count()
    expect(count).toBeGreaterThanOrEqual(4)

    // Click the first dot — drawer must slide in.
    await dots.first().click()
    const drawer = page.locator('[data-testid="rocket-hotspot-drawer"]')
    await expect(drawer).toBeVisible({ timeout: 2_000 })

    // The drawer carries a title + detail pair sourced from the
    // composable. Asserting visibility of the structural pieces is
    // enough — the copy itself is unit-tested.
    await expect(page.locator('[data-testid="rocket-hotspot-drawer-title"]')).toBeVisible()
    await expect(page.locator('[data-testid="rocket-hotspot-drawer-detail"]')).toBeVisible()

    // Close button dismisses.
    await page.locator('[data-testid="rocket-hotspot-drawer-close"]').click()
    await expect(drawer).not.toBeVisible({ timeout: 2_000 })
  })

  test('4) Download Datasheet (PDF) link points at the correct backend endpoint', async ({
    page,
  }) => {
    await login(page)
    await openProductPage(page)

    const link = page.locator('[data-testid="rocket-product-download-pdf"]')
    await expect(link).toBeVisible()

    // The href is derived from api.defaults.baseURL which defaults to
    // `/api` in dev (vite proxies to :8000). So the href ends with
    // /api/rockets/Qabthah1/datasheet.pdf — regex-match to be agnostic
    // to absolute-vs-relative URLs and to any trailing query string.
    await expect(link).toHaveAttribute(
      'href',
      new RegExp(`/api/rockets/${ROCKET_ID}/datasheet\\.pdf`),
    )
    // target="_blank" so the Save-As dialog fires in a new tab and the
    // 3D scene keeps its WebGL context.
    await expect(link).toHaveAttribute('target', '_blank')
  })

  test('5) PDF endpoint returns application/pdf with valid %PDF- magic + x-datasheet-sha256', async ({
    request,
  }) => {
    // Direct HTTP probe — proves the backend stands on its own
    // (Rule #1). /api/rockets/{id}/datasheet.pdf is unauthenticated.
    const res = await request.get(
      `http://127.0.0.1:8000/api/rockets/${ROCKET_ID}/datasheet.pdf`,
    )
    expect(res.status()).toBe(200)
    expect(res.headers()['content-type']).toContain('application/pdf')

    const body = await res.body()
    expect(body.length).toBeGreaterThan(1_000) // ReportLab output is ~20-40 KB
    // PDF magic bytes — every conformant PDF starts with "%PDF-".
    expect(body.subarray(0, 5).toString('ascii')).toBe('%PDF-')

    // R12.1.4 added a SHA-256 header for cache-busting + integrity.
    expect(res.headers()['x-datasheet-sha256']).toMatch(/^[0-9a-f]{64}$/)
  })

  test('6) Open in Wizard navigates to stage.vehicle.entry', async ({ page }) => {
    await login(page)
    await openProductPage(page)

    const openBtn = page.locator('[data-testid="rocket-product-open-in-wizard"]')
    await expect(openBtn).toBeVisible()
    await openBtn.click()

    // stage.vehicle.entry route is /stage/vehicle/entry (matched in
    // src/types/vehicle.ts wizard children).
    await expect(page).toHaveURL(/\/stage\/vehicle/, { timeout: 5_000 })
  })

  test('7) Rule #9 wiring — wizard name input carries the SELECTED rocket id', async ({
    page,
  }) => {
    await login(page)
    await openProductPage(page)
    await page.locator('[data-testid="rocket-product-open-in-wizard"]').click()
    await expect(page).toHaveURL(/\/stage\/vehicle/, { timeout: 5_000 })

    // Page10Entry's <input id="vehicle-name" type="text"> is bound via
    // :value="vehicle.draft.name" — `vehicleDraftFromSpec(spec, …)`
    // sets draft.name = spec.name || spec.id, which is "Qabthah1".
    //
    // We probe the DOM (NOT the Pinia store) because Playwright is
    // intentionally black-box — Rule #9 says cross-store wiring must
    // be observable through the user-facing surface. A hidden default
    // would manifest as an empty / "Unnamed" input here.
    //
    // Use the stable id selector first; fall back to scanning all
    // text inputs in case a future refactor renames the id.
    const namedInput = page.locator('#vehicle-name')
    if (await namedInput.count() > 0) {
      await expect(namedInput).toHaveValue(/Qabthah/i, { timeout: 5_000 })
      return
    }

    // Robust fallback — scan every text input for a value containing
    // the rocket id. Slower but resilient to id renames.
    await page.waitForTimeout(500) // let the wizard hydrate the draft
    const nameInputs = page.locator('input[type="text"]')
    const inputCount = await nameInputs.count()
    let matched = false
    for (let i = 0; i < inputCount; i++) {
      const v = await nameInputs.nth(i).inputValue()
      if (v && /Qabthah/i.test(v)) {
        matched = true
        break
      }
    }
    expect(matched, 'Wizard should show "Qabthah" in a text input').toBe(true)
  })

  test('8) unknown rocket id renders the error state — no crash, no hang', async ({ page }) => {
    await login(page)
    await page.goto('/library/nonexistent_rocket_xyz_does_not_exist')

    // Either the explicit error testid appears OR the page redirects
    // away from the bad path (404 fallback). Both are acceptable; what
    // we MUST NOT accept is a hung navigation, an unhandled exception
    // boundary, or a blank document.
    await expect(page.locator('body')).toBeVisible()

    // Give the fetch chain time to settle (3 parallel awaits in
    // RocketProductPageView.onMounted, then loadError flips).
    await page.waitForTimeout(2_500)

    const errVisible = await page
      .locator('[data-testid="rocket-product-error"]')
      .isVisible()
      .catch(() => false)
    const urlChanged = !page.url().includes('nonexistent_rocket_xyz_does_not_exist')

    expect(
      errVisible || urlChanged,
      'Bad rocket id must produce a visible error state OR redirect away',
    ).toBe(true)
  })

  test('9) back-to-library link returns to /library', async ({ page }) => {
    await login(page)
    await openProductPage(page)

    await page.locator('[data-testid="back-to-library"]').click()
    // router.push('/library') — exact match (no /:rocketId suffix).
    await expect(page).toHaveURL(/\/library$/, { timeout: 5_000 })
  })
})
