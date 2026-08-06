/**
 * E2E — Vehicle wizard Page 1.3 (Stages) journey.
 *
 * J-R7.7.5.24 — Rule #5 Mission Journey founding spec.
 *
 * Pre-J-R7.7.5.24 the audit confirmed zero Playwright tests visited
 * `/stage/vehicle/stages`. `a10_full_sweep` walked vehicle/entry +
 * frame + review but explicitly skipped stages. This spec is the
 * first in `web/e2e/` to exercise Page 1.3's actual DOM:
 *
 *   1. Login + navigate to `/stage/vehicle/stages`.
 *   2. Assert default booster card renders (`ST 01`, "Booster").
 *   3. Click "Canard" → canard panel appears with 6 dimension inputs.
 *   4. Type into root_chord input → confirm the input value updates.
 *   5. Click "Add stage" → a second card renders with `ST 02`.
 *   6. Verify the draft persists in localStorage between page loads
 *      (the wizard's auto-save guarantees the operator doesn't lose
 *      work).
 *
 * The contract this spec pins: Rule #16 wire-through of canard
 * geometry from UI → store → localStorage → (on next session) wizard
 * recovery. The deeper backend reach (`/api/vehicles` + `/api/runs`)
 * is covered by the pytest wire-level suites
 * (`test_vehicles.py::TestFullFidelity*` + `test_run_endpoint
 * _stages_override.py::TestCanardWiring`); this spec ensures the
 * **operator-facing UI** actually surfaces what the backend now
 * accepts.
 *
 * @req SR-MISSION-JOURNEY-001 Rule #5 + Rule #16
 */
import { expect, type Page, test } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

async function login(page: Page, request: Page['request']): Promise<void> {
  const tokRes = await request.post('http://127.0.0.1:8000/api/auth/login', {
    data: { username: DEV_USER, password: DEV_PASS },
  })
  const tok = (await tokRes.json()).token as string
  await page.addInitScript((t: string) => {
    try {
      localStorage.setItem('jihad.auth.token.v1', t)
    } catch {
      /* ignore */
    }
  }, tok)
}

test.describe('Vehicle wizard · Page 1.3 (Stages) — Rule #5 journey', () => {
  test('default state: ST 01 booster, no canard panel, Add stage enabled', async ({
    page, request,
  }) => {
    await login(page, request)
    await page.goto('/stage/vehicle/stages')
    // Page heading.
    await expect(page.getByRole('heading', { name: /^Stages\.$/ })).toBeVisible({
      timeout: 10_000,
    })
    // Booster card stage label.
    await expect(page.getByText('ST 01').first()).toBeVisible()
    // No canard panel visible — tail default.
    await expect(
      page.locator('[data-testid="stage-0-canard-panel"]'),
    ).toHaveCount(0)
    // Add-stage button enabled.
    const addBtn = page.locator('[data-testid="add-stage-button"]')
    await expect(addBtn).toBeVisible()
    await expect(addBtn).toBeEnabled()
  })

  test('click Canard → canard panel renders with 6 dimension inputs', async ({
    page, request,
  }) => {
    await login(page, request)
    // Seed a frame first so freshCanardGeom auto-seeds non-zero defaults.
    await page.addInitScript(() => {
      try {
        localStorage.setItem(
          'jihad.vehicle.draft.v3',
          JSON.stringify({
            name: 'PlaywrightCanard',
            family: null,
            source: 'blank',
            cloneSource: null,
            missionClass: null,
            frame: {
              length_m: 1.5,
              diameter_m: 0.155,
              finenessRatio: 9.677,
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
    })
    await page.goto('/stage/vehicle/stages')
    // Click the Canard fin-location button on stage 0.
    const canardBtn = page.locator('[data-testid="stage-0-fin-location-canard"]')
    await expect(canardBtn).toBeVisible({ timeout: 10_000 })
    await canardBtn.click()
    // Panel + 6 inputs.
    await expect(
      page.locator('[data-testid="stage-0-canard-panel"]'),
    ).toBeVisible()
    for (const f of [
      'root_chord',
      'tip_chord',
      'span',
      'sweep',
      'thickness',
      'position',
    ]) {
      await expect(
        page.locator(`[data-testid="stage-0-canard-${f}"]`),
      ).toBeVisible()
    }
  })

  test('Add stage → second card with ST 02 appears + persists in localStorage', async ({
    page, request,
  }) => {
    await login(page, request)
    await page.goto('/stage/vehicle/stages')
    await expect(page.getByText('ST 01').first()).toBeVisible({ timeout: 10_000 })
    const addBtn = page.locator('[data-testid="add-stage-button"]')
    await addBtn.click()
    await expect(page.getByText('ST 02').first()).toBeVisible({ timeout: 5_000 })
    // The auto-save flushes localStorage on every store mutation; give
    // the watcher a single tick to land.
    await page.waitForTimeout(200)
    const stored = await page.evaluate(() => {
      try {
        return localStorage.getItem('jihad.vehicle.draft.v3')
      } catch {
        return null
      }
    })
    expect(stored).not.toBeNull()
    const parsed = JSON.parse(stored as string) as { stages: { name: string }[] }
    expect(parsed.stages.length).toBeGreaterThanOrEqual(2)
    expect(parsed.stages[1].name).toBe('Sustainer')
  })

  test('canard root_chord input writes through to the draft store', async ({
    page, request,
  }) => {
    await login(page, request)
    await page.addInitScript(() => {
      try {
        localStorage.setItem(
          'jihad.vehicle.draft.v3',
          JSON.stringify({
            name: 'PlaywrightCanard',
            family: null,
            source: 'blank',
            cloneSource: null,
            missionClass: null,
            frame: {
              length_m: 1.5,
              diameter_m: 0.155,
              finenessRatio: 9.677,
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
    })
    await page.goto('/stage/vehicle/stages')
    await page.locator('[data-testid="stage-0-fin-location-canard"]').click()
    const rootChord = page.locator('[data-testid="stage-0-canard-root_chord"]')
    await rootChord.fill('0.123')
    // Trigger the input event so the @input handler fires.
    await rootChord.blur()
    await page.waitForTimeout(200)
    const stored = await page.evaluate(() => {
      try {
        return localStorage.getItem('jihad.vehicle.draft.v3')
      } catch {
        return null
      }
    })
    expect(stored).not.toBeNull()
    const parsed = JSON.parse(stored as string) as {
      stages: { canardGeom?: { root_chord_m: number } }[]
    }
    expect(parsed.stages[0].canardGeom).toBeTruthy()
    expect(parsed.stages[0].canardGeom!.root_chord_m).toBeCloseTo(0.123, 5)
  })
})
