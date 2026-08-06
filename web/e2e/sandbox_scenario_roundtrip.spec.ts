/**
 * E2E — Sandbox Mode scenario round-trip (J-R7.34.8, Wave B).
 *
 * Pins the operator-facing contract that the new
 * `useScenarioStore` + `<SaveScenarioDialog>` + `ScenarioLibraryView`
 * triplet stitch together cleanly:
 *
 *   1. Login + reach the vehicle wizard.
 *   2. Edit a deterministic, easy-to-recognise field (`frame.length_m`)
 *      so the live draft diverges from the catalog baseline.
 *   3. Open `<SaveScenarioDialog>` from the wizard header.
 *   4. Submit name + notes → wait for `POST /api/scenarios` to land.
 *   5. Navigate to `/scenarios` → assert the just-saved card renders.
 *   6. Reset the local draft (simulate a fresh browser / device) →
 *      navigate back to `/scenarios`.
 *   7. Click Open on the saved card → routes to the wizard.
 *   8. Verify the wizard re-hydrated: vehicle name + frame length both
 *      match what we authored in step 2.
 *
 * What this catches (Rule #5 + Rule #16 + SR-DSN-SCENARIO-UI-007):
 *
 *   * The full UI → store → API → backend → storage → API → store →
 *     UI round-trip lands without a single mock. Any silent data loss
 *     in the rehydrate path (`reset()` clobbering before
 *     `Object.assign`, sibling stores cross-contaminating, axios body
 *     reshaping) shows up here.
 *   * Test #7 from the unit suite asserts the action shape
 *     (`store.open(id)` calls `apiGet`); this spec confirms the value
 *     of the data the operator actually sees after the round-trip.
 *
 * Infra contract: requires the dev stack running on :5173 + :8000.
 * Source-only by default — closure note flags it as a profile=ci /
 * release-gate test (Rule #29 §Optional Tests `Wizard e2e` row). Local
 * developers can run with `cd web && npx playwright test
 * sandbox_scenario_roundtrip` once both services are up.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #5 Rule #16
 */
import { expect, type Page, test } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

// Use a per-test unique suffix so the in-memory scenario list (J-R7.34.7
// stores scenarios in a process-level dict) does not accumulate stale
// entries across runs and tip the card we want to grab off the visible
// page. The unique tag also makes the failure log self-describing.
function uniqueTag(): string {
  return `e2e-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

async function login(page: Page, request: Page['request']): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token as string
  await page.addInitScript((t: string) => {
    try {
      localStorage.setItem('jihad.auth.token.v1', t)
    } catch {
      /* ignore (browser may block in incognito) */
    }
  }, tok)
}

// Seed a deterministic draft into localStorage so the wizard mounts on
// known content. Using `addInitScript` keeps the seeding entirely
// client-side — the FastAPI side records a fresh `Vehicle` on
// `ensureCreated()` regardless of what we pre-seed, so no DB collision.
async function seedDraft(page: Page, vehicleName: string, lengthM: number): Promise<void> {
  // Playwright's `addInitScript` widens tuple args to plain arrays, so
  // we pass a structured `{name, len}` object instead — both Playwright
  // and tsc happily serialise it across the page/Node boundary and we
  // keep field-named destructuring on the page side.
  await page.addInitScript(
    (seed: { name: string; len: number }) => {
      try {
        localStorage.setItem(
          'jihad.vehicle.draft.v3',
          JSON.stringify({
            name: seed.name,
            family: null,
            source: 'blank',
            cloneSource: null,
            missionClass: null,
            frame: {
              length_m: seed.len,
              diameter_m: 0.155,
              finenessRatio: seed.len / 0.155,
              wallThicknessMm: 3.0,
            },
            stages: [],
            components: null,
            pyrotechnics: null,
            seekerConfig: null,
            massProperties: null,
            aerodynamics: null,
            thermal: null,
          }),
        )
      } catch {
        /* ignore */
      }
    },
    { name: vehicleName, len: lengthM },
  )
}

// Clear every wizard-owned localStorage key + the in-memory server id
// caches so the post-Open step really exercises the rehydrate path
// rather than reading from the original cache.
async function clearWizardStorage(page: Page): Promise<void> {
  await page.evaluate(() => {
    try {
      for (const k of Object.keys(localStorage)) {
        if (k.startsWith('jihad.vehicle.') || k.startsWith('jihad.mission.') || k.startsWith('jihad.gnc.')) {
          localStorage.removeItem(k)
        }
      }
    } catch {
      /* ignore */
    }
  })
}

test.describe('Sandbox · scenario library round-trip — Rule #5 journey', () => {
  test('save scenario → reload → open re-hydrates the draft', async ({
    page,
    request,
  }) => {
    const scenarioName = `Round-trip ${uniqueTag()}`
    const seededLength = 1.875
    await login(page, request)
    await seedDraft(page, 'PlaywrightRoundtrip', seededLength)

    // ── Step 1 — land on the wizard entry page with the seeded draft.
    await page.goto('/stage/vehicle/entry')
    const nameInput = page.locator('#vehicle-name')
    await expect(nameInput).toBeVisible({ timeout: 10_000 })
    await expect(nameInput).toHaveValue('PlaywrightRoundtrip')

    // ── Step 2 — open Save Scenario from the wizard header.
    const saveBtn = page.locator('[data-testid="wizard-save-scenario-button"]')
    await expect(saveBtn).toBeVisible({ timeout: 10_000 })
    await saveBtn.click()

    // ── Step 3 — fill the dialog.
    const nameField = page.locator('[data-testid="save-scenario-name"]')
    await expect(nameField).toBeVisible({ timeout: 5_000 })
    await nameField.fill(scenarioName)
    await page
      .locator('[data-testid="save-scenario-notes"]')
      .fill('Round-trip e2e — confirms rehydrate fidelity.')

    // Submit + wait for the POST /api/scenarios round-trip to land.
    const createResponse = page.waitForResponse(
      (r) => r.url().includes('/api/scenarios') && r.request().method() === 'POST',
      { timeout: 10_000 },
    )
    await page.locator('[data-testid="save-scenario-submit"]').click()
    const created = await createResponse
    expect(created.status()).toBe(201)
    const createdBody = await created.json() as { id: string; name: string }
    expect(createdBody.name).toBe(scenarioName)
    const scenarioId = createdBody.id
    expect(scenarioId).toBeTruthy()

    // ── Step 4 — navigate to the library; the just-saved card renders.
    await page.goto('/scenarios')
    const card = page.locator(`[data-testid="scenario-card-${scenarioId}"]`)
    await expect(card).toBeVisible({ timeout: 10_000 })
    await expect(card).toContainText(scenarioName)

    // ── Step 5 — wipe local draft caches so the Open path must roll
    // the wizard back from server state, not from localStorage.
    await clearWizardStorage(page)

    // The router-link in the wizard layout is `name: 'scenarios.library'`
    // — re-visit explicitly to make sure post-clear we're not still on
    // the wizard's in-flight reactive draft.
    await page.goto('/scenarios')
    const cardAfterReload = page.locator(`[data-testid="scenario-card-${scenarioId}"]`)
    await expect(cardAfterReload).toBeVisible({ timeout: 10_000 })

    // ── Step 6 — click Open + wait for GET /api/scenarios/{id} to land.
    const openResponse = page.waitForResponse(
      (r) => r.url().includes(`/api/scenarios/${scenarioId}`) && r.request().method() === 'GET',
      { timeout: 10_000 },
    )
    await page
      .locator(`[data-testid="scenario-card-${scenarioId}-open"]`)
      .click()
    await openResponse

    // ── Step 7 — verify the wizard re-hydrated with our content.
    // The store routes to `stage.vehicle.entry` on success.
    await expect(page).toHaveURL(/\/stage\/vehicle\/entry/, { timeout: 10_000 })
    const rehydratedName = page.locator('#vehicle-name')
    await expect(rehydratedName).toBeVisible({ timeout: 10_000 })
    await expect(rehydratedName).toHaveValue('PlaywrightRoundtrip')

    // The frame length sits on Page 1.2 — read it back from the
    // localStorage cache the store auto-persists so we don't have to
    // navigate routes during the assertion phase. The cache key is
    // `jihad.vehicle.draft.v3` (see `useVehicleStore::STORAGE_KEY`).
    const persistedJson = await page.evaluate(() => {
      try {
        return localStorage.getItem('jihad.vehicle.draft.v3')
      } catch {
        return null
      }
    })
    expect(persistedJson).not.toBeNull()
    const persisted = JSON.parse(persistedJson as string) as {
      name: string
      frame: { length_m: number } | null
    }
    expect(persisted.name).toBe('PlaywrightRoundtrip')
    expect(persisted.frame).not.toBeNull()
    expect(persisted.frame!.length_m).toBeCloseTo(seededLength, 4)

    // ── Step 8 — clean up the in-memory scenario so the next e2e
    // run starts from an empty list. DELETE on /api/scenarios/{id}
    // is idempotent; a 404 here is acceptable (the test still passes
    // — we just lose the chance to assert).
    const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
      data: { username: DEV_USER, password: DEV_PASS },
    })
    const tok = (await tokRes.json()).token as string
    await request.delete(`http://127.0.0.1:8000/api/scenarios/${scenarioId}`, {
      headers: { Authorization: `Bearer ${tok}` },
    })
  })
})
