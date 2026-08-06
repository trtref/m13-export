/**
 * E2E — Three-loop "Design from aero" sim journey (J-DFA.1, Wave 1).
 *
 * Rule #5 ladder rung 1 (sim journey): proves the FULL operator path
 * from a click in the GNC Live Lab to the designed gains landing in the
 * /api/runs payload, with a NON-DEFAULT rocket + the three-loop backend
 * + NO mock — the design endpoint and the run both hit the real backend.
 *
 *   1. Login + seed a non-default catalog rocket (Qabthah1, which has
 *      real aero tables) as the wizard's clone source, and pre-select
 *      the three-loop controller in the GNC draft.
 *   2. Open /stage/gnc/live-lab + confirm the sim-settings gate.
 *   3. Open the three-loop Advanced section + click "Design from aero".
 *      → POSTs /api/controls/design/three-loop (real backend, Jackson
 *        §VII pole placement) and fills kA/kQ/kD/kRoll/momentMax.
 *   4. The provenance card appears (Rule #36 — designed, not fabricated).
 *   5. The debounced live run fires; assert the captured /api/runs body
 *      carries control_params.three_loop_k_a (the designed gain reached
 *      the wire — the run-path half of the journey closed by
 *      GncFlowView.buildCurrentRequest's J-DFA.1 extension).
 *
 * Requires Vite :5173 + FastAPI :8000 running.
 *
 * @req SR-WIZARD-THREELOOP-DESIGN-001 Rule #5 Rule #16
 */
import { test, expect, type Page } from '@playwright/test'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

// A catalog rocket with real aero tables (used by the controls_design
// pytest suite). Design-from-aero needs a preset whose aero report the
// backend can read.
const PRESET = 'Qabthah1'

async function login(page: Page): Promise<void> {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

// Seed the wizard drafts BEFORE the app boots: a non-default cloned
// rocket (so `_presetId()` resolves to a real aero preset) + the
// three-loop controller pre-picked (so the card shows the Advanced
// section without depending on the stability-filtered picker).
async function seedDrafts(page: Page): Promise<void> {
  await page.addInitScript(({ preset }: { preset: string }) => {
    try {
      localStorage.setItem(
        'jihad.vehicle.draft.v3',
        JSON.stringify({
          name: 'PlaywrightThreeLoop',
          family: null,
          source: 'clone',
          cloneSource: preset,
          missionClass: null,
          frame: null,
          stages: [],
          components: null,
          pyrotechnics: null,
          seekerConfig: null,
          massProperties: null,
          aerodynamics: null,
          thermal: null,
        }),
      )
      localStorage.setItem(
        'jihad.gnc.draft.v3',
        JSON.stringify({
          control: { backend: 'three-loop', gains: { kp: 0, ki: 0, kd: 0 } },
        }),
      )
    } catch {
      /* ignore */
    }
  }, { preset: PRESET })
}

test.describe('Three-loop Design-from-aero · GNC Live Lab — Rule #5 journey', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
    await seedDrafts(page)
  })

  test('Design from aero fills the gains and they reach the /api/runs payload', async ({
    page,
  }) => {
    await page.goto('/stage/gnc/live-lab')

    // Step 1 — the sim-settings gate is the first thing shown; confirm it
    // to start the Live Lab (Fajwa #2 — settings before the dock).
    const gateConfirm = page.getByTestId('gnc-sim-gate-confirm')
    await expect(gateConfirm).toBeVisible({ timeout: 10_000 })
    await gateConfirm.click()
    await expect(page.getByTestId('gnc-sim-settings-gate')).toHaveCount(0)

    // Step 2 — open the three-loop Advanced section (the Design button
    // lives in the accel-loop panel). The card is pre-selected on
    // three-loop via the seeded draft.
    const advancedToggle = page.locator('[data-action="toggle-advanced"]')
    await expect(advancedToggle.first()).toBeVisible({ timeout: 10_000 })
    await advancedToggle.first().click()

    const designBtn = page.getByTestId('three-loop-design-btn')
    await expect(designBtn).toBeVisible({ timeout: 10_000 })

    // Step 3 — capture the /api/runs request that carries the DESIGNED
    // gains. The debounced live-run watcher fires ~1 s after the design
    // writes the gains into the draft; wait for the request whose body
    // includes three_loop_k_a (the gain only present post-design).
    const runWithDesignedGains = page.waitForRequest(
      (req) => {
        if (!req.url().includes('/api/runs') || req.method() !== 'POST') return false
        try {
          const body = req.postDataJSON() as {
            control_params?: { three_loop_k_a?: number }
          }
          return typeof body?.control_params?.three_loop_k_a === 'number'
        } catch {
          return false
        }
      },
      { timeout: 20_000 },
    )

    // Step 4 — click Design from aero → real backend synthesis.
    await designBtn.click()

    // Provenance appears (Rule #36 — the operator sees the gains are
    // designed from this airframe, not fabricated).
    await expect(page.getByTestId('three-loop-design-provenance')).toBeVisible({
      timeout: 15_000,
    })
    // No error on the happy path.
    await expect(page.getByTestId('three-loop-design-error')).toHaveCount(0)

    // Step 5 — the designed gain reached the run wire.
    const runReq = await runWithDesignedGains
    const body = runReq.postDataJSON() as {
      control_backend?: string
      control_params?: { three_loop_k_a?: number; three_loop_moment_max?: number[] }
    }
    expect(body.control_backend).toBe('three-loop')
    expect(typeof body.control_params?.three_loop_k_a).toBe('number')
    expect(body.control_params!.three_loop_k_a!).toBeGreaterThan(0)
  })
})
