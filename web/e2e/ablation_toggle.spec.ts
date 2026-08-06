/**
 * E2E — R3.8.8 TPS Ablation toggle end-to-end.
 *
 * Verifies the contract that:
 *   1. POST /api/runs with `enable_ablation=false` returns no
 *      ablation block on the response (Rule #1: absence is visible).
 *   2. Setting the toggle to true returns a populated AblationReport
 *      with non-trivial mass loss + recession + CG shift.
 *   3. The material picker actually changes the integrated mass loss
 *      (carbon-carbon vs silica-phenolic vs PICA produce different
 *      numbers — not just labels).
 *   4. PICA below the pyrolysis threshold reports zero mass loss
 *      (charring vs sublimation is honoured by the model).
 *   5. Out-of-range thickness produces HTTP 422 — Pydantic rejects
 *      values outside [1, 50] mm.
 *   6. Bit-exact regression: with toggle off, a repeat of the run
 *      yields identical `max_altitude` and `final_time` (no random).
 *
 * @req SR-AER-ABL-003
 */
import { test, expect, type APIRequestContext } from '@playwright/test'

const API_BASE = 'http://127.0.0.1:8000'

function hypersonicBody(overrides: Record<string, unknown> = {}) {
  return {
    preset: 'single_stage_tactical',
    dt: 0.005,
    duration: 8.0,
    history_min_dt: 0.05,
    launch_pitch_deg: 90.0,
    launch_heading_deg: 0.0,
    initial_speed_m_s: 2500.0,   // ≈ Mach 7.3 at sea level
    stop_on_ground_impact: false,
    ...overrides,
  }
}

async function postRun(req: APIRequestContext, body: object) {
  return req.post(`${API_BASE}/api/runs`, { data: body })
}

test.describe('R3.8.8 — TPS Ablation toggle end-to-end', () => {
  test('toggle off omits the ablation block on the response', async ({ request }) => {
    const r = await postRun(request, hypersonicBody({ enable_ablation: false }))
    expect(r.status()).toBe(200)
    const j = await r.json()
    expect(j.ablation).toBeNull()
  })

  test('toggle on returns a populated AblationReport', async ({ request }) => {
    const r = await postRun(request, hypersonicBody({
      enable_ablation: true,
      ablation_material: 'carbon-carbon',
      tps_thickness_mm: 5.0,
      nose_radius_m: 0.05,
    }))
    expect(r.status()).toBe(200)
    const j = await r.json()
    expect(j.ablation).not.toBeNull()
    expect(j.ablation.material).toBe('carbon-carbon')
    expect(j.ablation.final_mass_loss_kg).toBeGreaterThan(0)
    expect(j.ablation.final_recession_m).toBeGreaterThan(0)
    // Nose moves aft → negative body-X.
    expect(j.ablation.final_cg_shift_x_m).toBeLessThan(0)
    expect(j.ablation.fraction_remaining).toBeGreaterThanOrEqual(0)
    expect(j.ablation.fraction_remaining).toBeLessThanOrEqual(1)
    expect(typeof j.ablation.burn_through).toBe('boolean')
  })

  test('material picker actually changes the integrated mass loss', async ({ request }) => {
    const carbon = await postRun(request, hypersonicBody({
      enable_ablation: true,
      ablation_material: 'carbon-carbon',
    }))
    const silica = await postRun(request, hypersonicBody({
      enable_ablation: true,
      ablation_material: 'silica-phenolic',
    }))
    expect(carbon.status()).toBe(200)
    expect(silica.status()).toBe(200)
    const jc = await carbon.json()
    const js = await silica.json()
    // Different Q × ρ × efficiency → different mass loss.
    expect(jc.ablation.final_mass_loss_kg).not.toBe(
      js.ablation.final_mass_loss_kg,
    )
  })

  test('PICA below pyrolysis threshold reports zero mass loss', async ({ request }) => {
    const r = await postRun(request, hypersonicBody({
      enable_ablation: true,
      ablation_material: 'pica',
      initial_speed_m_s: 50.0,    // subsonic — wall T ≪ 870 K
      duration: 2.0,
    }))
    expect(r.status()).toBe(200)
    const j = await r.json()
    expect(j.ablation.final_mass_loss_kg).toBe(0)
  })

  test('out-of-range thickness returns 422', async ({ request }) => {
    const r1 = await postRun(request, hypersonicBody({
      enable_ablation: true,
      tps_thickness_mm: 0.0,    // below floor of 1
    }))
    expect(r1.status()).toBe(422)

    const r2 = await postRun(request, hypersonicBody({
      enable_ablation: true,
      tps_thickness_mm: 100.0,  // above cap of 50
    }))
    expect(r2.status()).toBe(422)
  })

  test('toggle off is bit-exact across repeated runs (no random)', async ({ request }) => {
    const a = await postRun(request, hypersonicBody({ enable_ablation: false }))
    const b = await postRun(request, hypersonicBody({ enable_ablation: false }))
    expect(a.status()).toBe(200)
    expect(b.status()).toBe(200)
    const ja = await a.json()
    const jb = await b.json()
    expect(ja.max_altitude).toBe(jb.max_altitude)
    expect(ja.final_time).toBe(jb.final_time)
    expect(ja.ablation).toBeNull()
    expect(jb.ablation).toBeNull()
  })
})
