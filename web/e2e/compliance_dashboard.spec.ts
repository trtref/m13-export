// SPDX-License-Identifier: Apache-2.0
//
// Playwright E2E — J-R3.10.6 Compliance Dashboard.
//
// Two contract layers to lock:
//
//   1. Backend API contract (`/api/compliance/*`). Exercised via direct
//      `request.get(...)` so the test works even if the UI layout
//      shifts — this mirrors the pattern from wind_gload_toggle.spec.ts.
//   2. UI render contract (`/compliance`). The view hits
//      `/api/compliance/aiaa_g077/summary` on mount, renders the
//      heatmap (fleet × 4 blocks), and lets the user expand a row.
//
// @req SR-CMP-DASH-001

import { expect, test, type Page } from '@playwright/test'

const API = 'http://127.0.0.1:8000'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

// Log in via the form and wait for the router guard to let us off
// `/login`. Shared pattern with smoke.spec.ts + live-params.spec.ts.
async function login(page: Page): Promise<void> {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

test.describe('R3.10.6 Compliance Dashboard — API', () => {
  test('GET /api/compliance/standards lists AIAA as available', async ({
    request,
  }) => {
    const r = await request.get(`${API}/api/compliance/standards`)
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    const names = (body.available ?? []).map((s: { standard: string }) => s.standard)
    expect(names).toContain('AIAA G-077-1998')
    const pending = (body.pending ?? []).map((s: { standard: string }) => s.standard)
    // Pending list is empty after 2026-05-11:
    //   * DO-178C + MIL-STD-882E moved to available
    //   * SAE ARP4754A dropped (out of scope: civil airworthiness)
    //   * ECSS-E-ST-40C dropped (out of scope: ESA space-launch)
    // JIHAD's tactical-aerospace DoD/FAA path covers all 3 in-scope standards.
    expect(pending).toEqual([])
    expect(pending).not.toContain('ECSS-E-ST-40C')
    expect(pending).not.toContain('SAE ARP4754A')
  })

  test('GET /api/compliance/aiaa_g077/summary yields 10-rocket heatmap', async ({
    request,
  }) => {
    const r = await request.get(`${API}/api/compliance/aiaa_g077/summary`)
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.fleet_count).toBe(10)
    expect(body.block_names).toEqual([
      'code_verification',
      'solution_verification',
      'validation',
      'uncertainty_quantification',
    ])
    expect(body.summaries).toHaveLength(10)
    const totals = body.block_status_totals
    expect((totals.closed ?? 0) + (totals.partial ?? 0) + (totals.deferred ?? 0)).toBe(40)
  })

  test('every rocket record carries classified 4 blocks', async ({ request }) => {
    const r = await request.get(`${API}/api/compliance/aiaa_g077/summary`)
    const body = await r.json()
    for (const rec of body.summaries) {
      expect(Object.keys(rec.blocks).sort()).toEqual([
        'code_verification',
        'solution_verification',
        'uncertainty_quantification',
        'validation',
      ])
      // The deterministic SHA pin guarantees solution verification
      // reports at least one closed claim.
      expect(rec.blocks.solution_verification.closed_claims).toContain(
        'deterministic_sha256',
      )
    }
  })
})

test.describe('R3.10.6 Compliance Dashboard — UI', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
  })

  test('landing on /compliance renders the heatmap with every fleet rocket', async ({
    page,
  }) => {
    await page.goto('/compliance')

    // Wait for the dashboard to finish loading.
    await expect(page.getByTestId('compliance-dashboard')).toBeVisible()
    await expect(page.getByTestId('compliance-loading')).toHaveCount(0, {
      timeout: 10_000,
    })

    // Strip + standards list + heatmap are all present.
    await expect(page.getByTestId('compliance-strip')).toBeVisible()
    await expect(page.getByTestId('compliance-standards')).toBeVisible()
    await expect(page.getByTestId('compliance-heatmap')).toBeVisible()

    // Exactly 11 fleet-rocket rows — locks the 1-record-per-rocket gate
    // on the UI side.
    const rocketIds = [
      // falcon9_s1_lite REMOVED J-R7.7.5.23 (launch_vehicle out of scope).
      // asmp_lite + x43_lite added J-R7.7.5.23 (were in manifest, now in VV evidence).
      'agm88_lite',
      'aim9_lite',
      'asmp_lite',
      'bm21_lite',
      'dart_lite',
      'iskander_lite',
      'meteor_lite',
      'patriot_lite',
      'sm6_lite',
      'tow_lite',
      'x43_lite',
    ]
    for (const id of rocketIds) {
      await expect(page.getByTestId(`row-${id}`)).toBeVisible()
    }
  })

  test('expanding a row reveals deferred-claim chips', async ({ page }) => {
    await page.goto('/compliance')
    await expect(page.getByTestId('compliance-dashboard')).toBeVisible()

    const row = page.getByTestId('row-aim9_lite')
    await expect(row).toBeVisible()
    await row.click()

    // Monte-Carlo is the canonical deferred claim on the UQ block; every
    // rocket must surface it in the expanded detail view.
    await expect(
      page.getByTestId('deferred-aim9_lite-monte_carlo_n'),
    ).toBeVisible()
  })

  test('the freshness chip reports a non-negative age', async ({ page }) => {
    await page.goto('/compliance')
    await expect(page.getByTestId('compliance-dashboard')).toBeVisible()
    const freshness = page.getByTestId('freshness')
    await expect(freshness).toBeVisible()
    const text = await freshness.textContent()
    expect(text).toMatch(/days old/)
  })
})

// ──────────────────────────────────────────────────────────────────────────
// J-R3.10.1 DO-178C tab
// ──────────────────────────────────────────────────────────────────────────

test.describe('R3.10.1 Compliance Dashboard — DO-178C tab', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
  })

  test('tabs render and AIAA is active by default', async ({ page }) => {
    await page.goto('/compliance')
    await expect(page.getByTestId('compliance-tabs')).toBeVisible()
    const aiaaTab = page.getByTestId('tab-aiaa')
    const do178cTab = page.getByTestId('tab-do178c')
    await expect(aiaaTab).toBeVisible()
    await expect(do178cTab).toBeVisible()
    // AIAA heatmap visible, DO-178C heatmap hidden.
    await expect(page.getByTestId('compliance-heatmap')).toBeVisible()
    await expect(page.getByTestId('do178c-dal-heatmap')).toHaveCount(0)
  })

  test('switching to DO-178C renders the DAL heatmap + objectives', async ({
    page,
  }) => {
    await page.goto('/compliance')
    await expect(page.getByTestId('compliance-dashboard')).toBeVisible()
    await page.getByTestId('tab-do178c').click()

    // AIAA heatmap hidden, DO-178C heatmaps visible.
    await expect(page.getByTestId('compliance-heatmap')).toHaveCount(0)
    await expect(page.getByTestId('do178c-dal-heatmap')).toBeVisible()
    await expect(page.getByTestId('do178c-objectives-heatmap')).toBeVisible()

    // All four DAL rows rendered.
    for (const dal of ['A', 'B', 'C', 'D']) {
      await expect(page.getByTestId(`dal-row-${dal}`)).toBeVisible()
    }

    // DAL A reviewer warning visible.
    await expect(page.getByTestId('dal-a-reviewer-warn')).toBeVisible()
  })

  test('canonical DO-178C objectives appear in the objectives heatmap', async ({
    page,
  }) => {
    await page.goto('/compliance')
    await page.getByTestId('tab-do178c').click()
    await expect(page.getByTestId('do178c-objectives-heatmap')).toBeVisible()

    // A-7.1 (AIAA-satisfied) + A-7.5 (MCDC deferred) are anchor rows
    // — locked by test_summary_aiaa_g077_objective_is_closed /
    // test_summary_a7_mcdc_objective_is_deferred on the server side.
    for (const id of ['A-1.1', 'A-6.1', 'A-7.1', 'A-7.5']) {
      await expect(page.getByTestId(`obj-row-${id}`)).toBeVisible()
    }
  })

  test('expanding a DAL row reveals closed + deferred claims', async ({
    page,
  }) => {
    await page.goto('/compliance')
    await page.getByTestId('tab-do178c').click()
    await page.getByTestId('dal-row-A').click()
    await expect(page.getByTestId('dal-detail-A')).toBeVisible()
    // MCDC is the canonical DAL-A deferred claim from the classifier.
    await expect(
      page.getByTestId('dal-A-deferred-mcdc_dal_a_reviewer'),
    ).toBeVisible()
  })

  test('switching tabs collapses any expanded detail row', async ({
    page,
  }) => {
    await page.goto('/compliance')
    await page.getByTestId('tab-do178c').click()
    await page.getByTestId('dal-row-A').click()
    await expect(page.getByTestId('dal-detail-A')).toBeVisible()
    // Switch back to AIAA.
    await page.getByTestId('tab-aiaa').click()
    // DO-178C detail vanishes because the whole DO-178C section
    // unmounts + switchTab clears `expanded`.
    await expect(page.getByTestId('dal-detail-A')).toHaveCount(0)
  })
})
