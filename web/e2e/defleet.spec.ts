/**
 * E2E — J-11.4.5 Defleeting (SR-UX-050).
 *
 * Verifies that no Vue view assumes ``'Qabthah1'`` as the canonical rocket
 * id. After the migration:
 *
 *   • The new-flight + upload pickers in ``/gcs`` render as ``<select>``
 *     elements hydrated from ``/api/rockets`` (≥ 2 options).
 *   • Picking a non-default rocket actually flows through to the created
 *     flight's ``rocketId`` (asserted via REST round-trip).
 *   • ``HomeView`` resolves the hero rocket from the fleet catalog rather
 *     than the legacy hardcoded id — proven by the network request hitting
 *     a ``/data/rocket_models/<id>/rocket_properties.yaml`` URL whose id is
 *     present in ``/api/rockets`` (any catalog id is acceptable).
 *
 * After the ROCKET_DATA_SSOT migration the on-disk YAMLs are
 * UniversalSpec v2 (``schema_version.major === 2``) and the catalog
 * ``display_name`` reflects ``meta.display_name`` from the YAML (e.g.
 * ``"MBDA Meteor (lite)"`` instead of ``"Meteor Lite"``). This suite is
 * id-based so it stays green across schema migrations; richer display-name
 * coverage lives in ``rocket_v2_schema.spec.ts``.
 *
 * Suite is intentionally narrow — broader UI smoke lives in ``smoke.spec.ts``.
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

async function login(page: Page) {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

async function bearer(request: import('@playwright/test').APIRequestContext): Promise<string> {
  const res = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  return (await res.json()).token as string
}

type CatalogEntry = { id: string; display_name?: string }

test.describe('J-11.4.5 · defleet', () => {
  test('GCS list pickers are <select> elements hydrated from /api/rockets', async ({ page, request }) => {
    // Sanity: catalog endpoint reports ≥ 2 rockets so the assertion below isn't vacuous.
    const tok = await bearer(request)
    const cat = await request.get('http://127.0.0.1:8000/api/rockets', {
      headers: { Authorization: `Bearer ${tok}` },
    })
    expect(cat.status()).toBe(200)
    const summaries = (await cat.json()) as CatalogEntry[]
    expect(summaries.length).toBeGreaterThanOrEqual(2)

    // ROCKET_DATA_SSOT Bug #1 guard: every catalog entry must surface a
    // non-empty ``display_name`` derived from ``meta.display_name`` in the
    // v2 YAML (Session 2). A regression here surfaces as the picker
    // labelling rockets by their folder id (e.g. ``meteor_lite``) instead
    // of the human-readable name (e.g. ``MBDA Meteor (lite)``).
    for (const s of summaries) {
      expect(s.display_name, `display_name missing for ${s.id}`).toBeTruthy()
      expect(s.display_name!.length).toBeGreaterThan(0)
    }

    await login(page)
    await page.goto('/gcs')

    // Both pickers exist as native <select>s (not free-form text inputs).
    const newSel = page.locator('[data-testid="new-flight-rocket-select"]')
    const upSel = page.locator('[data-testid="upload-rocket-select"]')
    await expect(newSel).toBeVisible({ timeout: 8_000 })
    await expect(upSel).toBeVisible({ timeout: 8_000 })

    // Each select renders one <option> per catalog entry. A loading
    // placeholder ('catalog loading…') would only render when the catalog
    // is empty — give the store a couple of polls to settle.
    await expect(async () => {
      const newOptions = await newSel.locator('option').count()
      expect(newOptions).toBeGreaterThanOrEqual(summaries.length)
    }).toPass({ timeout: 8_000 })

    // Default selection must be a real catalog id (not the empty placeholder).
    const defaultId = await newSel.inputValue()
    expect(summaries.map((s) => s.id)).toContain(defaultId)
  })

  test('Picking a non-default rocket flows through to the created flight', async ({ page, request }) => {
    const tok = await bearer(request)
    const cat = await request.get('http://127.0.0.1:8000/api/rockets', {
      headers: { Authorization: `Bearer ${tok}` },
    })
    const summaries = (await cat.json()) as CatalogEntry[]
    expect(summaries.length).toBeGreaterThanOrEqual(2)

    await login(page)
    await page.goto('/gcs')

    const sel = page.locator('[data-testid="new-flight-rocket-select"]')
    await expect(sel).toBeVisible({ timeout: 8_000 })
    await expect(async () => {
      const n = await sel.locator('option').count()
      expect(n).toBeGreaterThanOrEqual(summaries.length)
    }).toPass({ timeout: 8_000 })

    // Pick the rocket that is NOT the page's default — proves the dropdown
    // controls the flight payload rather than a hardcoded constant.
    const defaultId = await sel.inputValue()
    const altId = summaries.find((s) => s.id !== defaultId)?.id
    expect(altId).toBeTruthy()
    await sel.selectOption(altId!)
    expect(await sel.inputValue()).toBe(altId)

    // Drive the create flow.
    const missionInput = page.getByPlaceholder('Mission name', { exact: true })
    await missionInput.fill(`E2E defleet ${Date.now().toString().slice(-6)}`)
    await page.getByRole('button', { name: /^create$/i }).first().click()
    await expect(page).toHaveURL(/\/gcs\/[0-9a-f-]{8,}\/preflight/, { timeout: 10_000 })

    // Pull the created flight back via REST and confirm rocketId matches.
    const flightId = page.url().match(/\/gcs\/([0-9a-f-]{8,})\//)?.[1] ?? ''
    expect(flightId).toBeTruthy()
    const flightRes = await request.get(
      `http://127.0.0.1:8000/api/gcs/flights/${flightId}`,
      { headers: { Authorization: `Bearer ${tok}` } },
    )
    expect(flightRes.status()).toBe(200)
    const flight = await flightRes.json()
    expect(flight.rocketId ?? flight.rocket_id).toBe(altId)
  })

  test('HomeView hero rocket id is resolved from the catalog', async ({ page, request }) => {
    // Snapshot the catalog so we can confirm the hero pulls a real id.
    const tok = await bearer(request)
    const cat = await request.get('http://127.0.0.1:8000/api/rockets', {
      headers: { Authorization: `Bearer ${tok}` },
    })
    const summaries = (await cat.json()) as CatalogEntry[]
    const validIds = summaries.map((s) => s.id)
    expect(validIds.length).toBeGreaterThanOrEqual(1)

    // Capture every rocket-spec request the home view emits and check
    // that at least one of them targets a catalog id.
    const hits: string[] = []
    page.on('request', (req) => {
      const m = req.url().match(/\/data\/rocket_models\/([^/]+)\/rocket_properties\.yaml/)
      if (m) hits.push(m[1])
    })

    await login(page)
    await page.goto('/')

    // Wait until at least one spec request fires (or until we time out
    // with a friendlier failure than "page is empty").
    await expect.poll(() => hits.length, { timeout: 8_000 }).toBeGreaterThan(0)
    for (const id of hits) {
      expect(validIds).toContain(id)
    }
  })
})
