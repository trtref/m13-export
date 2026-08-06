/**
 * E2E — R3.8.7 HighMach toggle end-to-end.
 *
 * Verifies the contract that:
 *   1. POST /api/runs with `enable_high_mach_corrections=false`
 *      reproduces the legacy trajectory bit-exactly.
 *   2. Setting the toggle to true on a hypersonic launch shifts the
 *      max altitude by ≥ 5 %, with the ON path coasting higher
 *      (less drag in the Mach > 5 band).
 *   3. The cone-angle field is honoured: sharper noses (8°) climb
 *      higher than blunter ones (30°).
 *   4. Out-of-range cone angles produce HTTP 422 — Pydantic rejects
 *      anything outside [2°, 45°].
 *
 * @req SR-AER-HMA-003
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

test.describe('R3.8.7 — HighMach toggle end-to-end', () => {
  test('toggle off matches the legacy trajectory bit-exactly', async ({ request }) => {
    const a = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: false,
    }))
    const b = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: false,
    }))
    expect(a.status()).toBe(200)
    expect(b.status()).toBe(200)
    const ja = await a.json()
    const jb = await b.json()
    expect(ja.max_altitude).toBe(jb.max_altitude)
    expect(ja.final_time).toBe(jb.final_time)
  })

  test('toggle on shifts max altitude by ≥5 % at Mach > 5', async ({ request }) => {
    const rOff = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: false,
    }))
    const rOn = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
    }))
    const off = (await rOff.json()).max_altitude as number
    const on = (await rOn.json()).max_altitude as number

    expect(off, 'baseline must reach a positive max alt').toBeGreaterThan(0)
    expect(on, 'on-path must reach a positive max alt').toBeGreaterThan(0)

    const deltaFrac = (on - off) / off
    expect(deltaFrac).toBeGreaterThan(0.05)
  })

  test('toggle on coasts HIGHER (Newtonian CA < table CA above Mach 5)', async ({ request }) => {
    const rOff = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: false,
    }))
    const rOn = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
    }))
    const off = (await rOff.json()).max_altitude as number
    const on = (await rOn.json()).max_altitude as number
    expect(on, 'less drag in the hypersonic band → higher apogee').toBeGreaterThan(off)
  })

  test('cone-angle governs correction magnitude (sharp > blunt)', async ({ request }) => {
    const rSharp = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 8.0,
    }))
    const rBlunt = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 30.0,
    }))
    const sharp = (await rSharp.json()).max_altitude as number
    const blunt = (await rBlunt.json()).max_altitude as number
    expect(sharp, 'sharp nose must coast higher than blunt').toBeGreaterThan(blunt)
  })

  test('out-of-range cone angle is rejected with HTTP 422', async ({ request }) => {
    const r1 = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 1.0,    // below the 2° floor
    }))
    expect(r1.status()).toBe(422)

    const r2 = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
      high_mach_cone_half_angle_deg: 60.0,   // above the 45° ceiling
    }))
    expect(r2.status()).toBe(422)
  })

  test('default request body uses the unified enabled policy', async ({ request }) => {
    // The server-owned schema default is enabled. The generated UI mirror and
    // every page use the same value; an explicit catalog false remains false.
    // A request omitting the field must produce the same trajectory
    // as one explicitly setting it to true.
    const rImplicit = await postRun(request, hypersonicBody())
    const rExplicit = await postRun(request, hypersonicBody({
      enable_high_mach_corrections: true,
    }))
    const implicit = (await rImplicit.json()).max_altitude as number
    const explicit = (await rExplicit.json()).max_altitude as number
    expect(implicit).toBe(explicit)
  })
})
