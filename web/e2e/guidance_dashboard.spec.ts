// SPDX-License-Identifier: Apache-2.0
//
// Playwright E2E — R3.3.9 + R3.4.8 — Controls/Guidance preview surface.
//
// Three contract layers locked:
//
//   1. Backend API contract (``/api/{controls,guidance}/preview/*``).
//      Exercised via direct `request.post(...)` so the contract holds
//      even if the UI layout shifts.
//   2. (retired 2026-07-12) the standalone ``/guidance-dashboard`` view
//      was removed per Rule #106 — its per-segment analysis + what-if
//      widgets now live inside the GNC Live Lab's Guidance Analysis
//      rail section (``GncGuidanceAnalysisPanel``); unit coverage in
//      ``src/components/gnc/__tests__/GncGuidanceAnalysisPanel.spec.ts``.
//   3. R3.3.9 controller picker — when the operator picks LQR / MPC /
//      SMC / dynamic-inversion the matching tuning surface appears.
//      Post-J-GNC-LIVE-LAB.HARD-DELETE the standalone ``/stage/gnc/control``
//      page is retired; the picker + per-backend tuning now live in the
//      ``GncControlCard`` inside the single-page Live Lab
//      (``/stage/gnc/live-lab``), reachable after confirming the
//      simulation-settings gate.
//
// @req SR-UX-CTL-PREVIEW-001 SR-UX-GUI-DASHBOARD-001

import { expect, test, type Page } from '@playwright/test'

const API = 'http://127.0.0.1:8000'

const DEV_USER = 'operator'
const DEV_PASS = 'operator'

async function login(page: Page): Promise<void> {
  await page.goto('/login')
  await page.locator('input[autocomplete="username"]').fill(DEV_USER)
  await page.locator('input[autocomplete="current-password"]').fill(DEV_PASS)
  await page.locator('input[autocomplete="current-password"]').press('Enter')
  await expect(page).not.toHaveURL(/\/login/, { timeout: 10_000 })
}

// ─────────────────────────────────────────────────────────────────────
// Backend API — direct contract probes
// ─────────────────────────────────────────────────────────────────────

test.describe('R3.3.9 + R3.4.8 — preview API contract', () => {
  test('GET /api/controls/preview lists 4 controllers', async ({ request }) => {
    const r = await request.get(`${API}/api/controls/preview`)
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    const ids = (body.controllers ?? []).map(
      (c: { id: string }) => c.id,
    )
    expect(ids.sort()).toEqual(['indi', 'lqr', 'mpc', 'smc'])
    expect(body.bindings_ok).toBe(true)
  })

  test('GET /api/guidance/preview lists pn + impact_angle', async ({
    request,
  }) => {
    const r = await request.get(`${API}/api/guidance/preview`)
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    const ids = (body.laws ?? []).map((l: { id: string }) => l.id)
    expect(ids.sort()).toEqual(['impact_angle', 'pn'])
  })

  test('POST /api/controls/preview/lqr returns stable closed-loop', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/controls/preview/lqr`, {
      data: {
        Q_diag: [10, 10, 10, 1, 1, 1],
        R_diag: [0.1, 0.1, 0.1],
        dt: 0.01,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.stable).toBe(true)
    expect(body.K).toHaveLength(3)
    expect(body.closed_loop_poles_re).toHaveLength(6)
  })

  test('POST /api/controls/preview/mpc rolls out N+1 states', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/controls/preview/mpc`, {
      data: {
        Q_diag: [10, 10, 10, 1, 1, 1],
        R_diag: [0.1, 0.1, 0.1],
        horizon: 12,
        moment_max: [5, 5, 5],
        dt: 0.01,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.predicted_state_trajectory).toHaveLength(13)
    expect(body.predicted_input_trajectory).toHaveLength(12)
  })

  test('POST /api/controls/preview/indi flags ill-conditioned G', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/controls/preview/indi`, {
      data: {
        G: [
          [1, 0, 0],
          [0, 0.001, 0],
          [0, 0, 0.0001],
        ],
        g_pinv_damping: 0.001,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(['warning', 'critical']).toContain(body.invertibility)
    expect(body.condition_number).toBeGreaterThan(100)
  })

  test('POST /api/controls/preview/smc samples the surface grid', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/controls/preview/smc`, {
      data: {
        Lambda_diag: [3, 3, 3],
        K_diag: [10, 10, 10],
        Phi_diag: [0.1, 0.1, 0.1],
        eta: 1,
        moment_max: [5, 5, 5],
        axis: 'pitch',
        theta_range_rad: 0.5,
        omega_range_rad_s: 2,
        grid_n: 11,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.surface_samples).toHaveLength(121)
    expect(['low', 'medium', 'high']).toContain(body.chattering_risk)
  })

  test('POST /api/guidance/preview/pn — Zarchan formula', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/guidance/preview/pn`, {
      data: {
        N: 4,
        range_m: 1000,
        closing_velocity_mps: 300,
        los_rate_rad_s: 0.05,
        accel_cmd_max_mps2: 100,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    // a = N · Vc · λ̇ = 4 · 300 · 0.05 = 60
    expect(body.accel_cmd_unsaturated_mps2).toBeCloseTo(60, 6)
    expect(body.accel_in_saturation).toBe(false)
  })

  test('POST /api/guidance/preview/impact_angle propagates γ', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/guidance/preview/impact_angle`, {
      data: {
        N1: 6,
        N2: 4,
        gamma_desired_rad: -1.4,
        gamma_current_rad: -0.5,
        range_m: 2000,
        closing_velocity_mps: 400,
        los_rate_rad_s: 0.02,
        accel_cmd_max_mps2: 150,
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.gamma_error_rad).toBeCloseTo(0.9, 6)
    expect(body.time_to_go_s).toBeCloseTo(5.0, 6)
  })

  test('POST with invalid Q rejected with 422', async ({ request }) => {
    const r = await request.post(`${API}/api/controls/preview/lqr`, {
      data: {
        Q_diag: [-1, 0, 0, 0, 0, 0],
        R_diag: [0.1, 0.1, 0.1],
      },
    })
    expect(r.status()).toBe(422)
  })
})

// ─────────────────────────────────────────────────────────────────────
// R3.3.9 — wizard control page tuning panes
// ─────────────────────────────────────────────────────────────────────

test.describe('R3.3.9 — Stage 3 control page tuning panes', () => {
  test.beforeEach(async ({ page }) => {
    await login(page)
  })

  test('LQR backend reveals the LQR tuning surface', async ({ page }) => {
    // J-GNC-LIVE-LAB.HARD-DELETE — the standalone Page34Control was
    // retired; ``/stage/gnc/control`` now redirects to the Live Lab,
    // whose first (and only) surface at mount is the simulation-settings
    // gate. Confirm the gate to reveal the dock cards, then exercise the
    // GncControlCard's registry-driven controller picker.
    await page.goto('/stage/gnc/live-lab')

    const confirmGate = page.getByTestId('gnc-sim-gate-confirm')
    await expect(confirmGate).toBeVisible({ timeout: 10_000 })
    await confirmGate.click()

    // The controller picker is a chip row inside the control card. When a
    // control backend is already selected (persisted state) the picker
    // collapses behind a "Change" pill — open any collapsed picker so the
    // LQR chip surfaces (clicking Change on sibling cards is harmless).
    const lqrChip = page.locator('[data-chip="lqr"]')
    if (!(await lqrChip.isVisible({ timeout: 2_000 }).catch(() => false))) {
      const changeButtons = page.locator('[data-action="change-selection"]')
      const count = await changeButtons.count()
      for (let i = 0; i < count; i++) {
        await changeButtons.nth(i).click().catch(() => {})
      }
    }
    await expect(lqrChip).toBeVisible({ timeout: 10_000 })
    await lqrChip.click()

    // Selecting LQR reveals its dominant Q/R essentials — the Live Lab
    // equivalent of the retired Page34Control LQR tuning pane.
    await expect(page.locator('[data-essentials="lqr"]')).toBeVisible({
      timeout: 5_000,
    })
  })
})
