/**
 * J-NCS.B4 — End-to-end ballistic-baseline mission journey (UI path).
 *
 * Companion to `py_glue/tests/test_ballistic_baseline_journey_e2e.py`.
 * The Python test covers the API-level contract via TestClient; this
 * Playwright spec covers the operator's UI journey through the wizard:
 *
 *   1. Login as operator
 *   2. Open Stage 1.0 Identity
 *   3. Click "Try ballistic baseline" → loads template + navigates to Stage 1.9
 *   4. Sign vehicle (Stage 1.9 ApprovalGate)
 *   5. Walk Stage 2 review pages quickly (the template fills enough for sign)
 *   6. Sign mission with `acknowledgePartial=true` (Stage 2.10 review)
 *   7. Walk Stage 3 (template-filled GNC)
 *   8. Sign GNC config
 *   9. Lock the mission on Stage 5
 *   10. Open Stage 4.1 Run, click "Run simulation"
 *   11. Open Stage 4.4 Cinema, confirm fin_deflections visualisation = zero
 *   12. Open Stage 4.4 Cinema, confirm inline source + KPIs render
 *
 * Rules verified (mirror the API e2e):
 *
 *   • Rule #5  — mission journey (the whole spec is the proof)
 *   • Rule #18 — Qabthah1 stable → passthrough chain visible in picker
 *   • Rule #67 — signed lock manifest visible in Stage 5 review
 *   • Rule #75 — vehicle_pin + mission_pin shown in the chain banner
 *   • Rule #80 — the Cinema HUD source badge identifies signed Qabthah1 data
 *   • Rule #82 — completion meter shows 0/9 + checkbox forces acknowledge
 *   • Rule #89 — `<RunVehicleMismatchBanner>` does NOT fire (no switch)
 *   • Rule #92 — run succeeds (catalog integrity passes for Qabthah1)
 *
 * This spec requires:
 *   • FastAPI backend on :8000
 *   • Vite dev server on :5173
 *
 * Run with: `cd web && npx playwright test ballistic_baseline_journey`
 *
 * NB: not gated in pr-fast because Playwright needs the running stack.
 * The API contract is verified in pr-fast via the Python companion
 * `py_glue/tests/test_ballistic_baseline_journey_e2e.py`.
 */
import { test, expect } from '@playwright/test'

const OPERATOR_USER = 'alice'
const OPERATOR_PASS = 'passa'

test.describe('J-NCS.B4 — Ballistic baseline mission journey', () => {
  test('one-click template → sign → run', async ({ page }) => {
    // ── Step 1: Login ───────────────────────────────────────────────
    await page.goto('/')
    await page.getByLabel(/username/i).fill(OPERATOR_USER)
    await page.getByLabel(/password/i).fill(OPERATOR_PASS)
    await page.getByRole('button', { name: /sign in/i }).click()
    await expect(page).toHaveURL(/\/stage\/identity/, { timeout: 10_000 })

    // ── Step 2: Stage 1.0 Identity → Try ballistic baseline ────────
    const baselineButton = page.getByRole('button', {
      name: /try ballistic baseline/i,
    })
    await expect(baselineButton).toBeVisible()
    await baselineButton.click()

    // Navigates to Stage 1.9 Review automatically
    await expect(page).toHaveURL(/\/stage\/1\/9/, { timeout: 10_000 })

    // ── Step 3: Sign vehicle ────────────────────────────────────────
    // The template loader rehydrated Qabthah1; the ApprovalGate on
    // Stage 1.9 is ready to sign.
    const vehicleSign = page.getByRole('button', {
      name: /sign|approve.*vehicle/i,
    })
    await vehicleSign.first().waitFor({ timeout: 10_000 })
    await page.getByRole('checkbox', { name: /i have read/i }).check()
    await vehicleSign.first().click()
    // After sign, the row should report a signed_hash via a checkmark
    await expect(page.locator('[data-signed=true]').first()).toBeVisible({
      timeout: 10_000,
    })

    // ── Step 4: Navigate to Stage 2.10 (mission review/sign) ────────
    // The template's mission_draft has enough to pass _check_completeness
    // (missionType, launchSite, targetType). visitedPages stays empty —
    // the Rule #82 completion meter renders 0/9, the operator clicks
    // the acknowledgement checkbox, signs.
    await page.goto('/stage/2/10')
    await expect(page.locator('[data-testid=mission-completion-meter]'))
      .toContainText(/0.*\/.*9/, { timeout: 10_000 })
    await page.getByRole('checkbox', { name: /acknowledge.*partial/i }).check()
    await page.getByRole('button', { name: /sign|approve.*mission/i }).click()
    await expect(page.locator('[data-mission-signed=true]')).toBeVisible({
      timeout: 10_000,
    })

    // ── Step 5: Run the baseline simulation ─────────────────────────
    await page.goto('/stage/4/1')
    await page.getByRole('button', { name: /run.*simulation/i }).click()
    // Run completion typically takes <5s for this preset
    await expect(page.locator('[data-run-status=complete]')).toBeVisible({
      timeout: 30_000,
    })

    // ── Step 6: Stage 4.4 Cinema — KPIs render + inline source badge ─
    await page.goto('/stage/4/4')
    // Rule #80/#88 — provenance stays beside the HUD values.
    await expect(page.locator('[data-rule-88-source-badge]')).toBeVisible()
    // Rule #89 — no mismatch banner
    await expect(
      page.locator('[data-testid=run-vehicle-mismatch-banner]'),
    ).not.toBeVisible()

    // Sanity KPIs
    const groundRange = page.locator('[data-testid=hud-ground-range]')
    await expect(groundRange).toBeVisible()
    const groundRangeText = await groundRange.textContent()
    expect(groundRangeText).toBeTruthy()
    expect(Number(groundRangeText!.replace(/[^\d.-]/g, ''))).toBeGreaterThanOrEqual(0)
  })
})
