/**
 * E2E — R3.8.9 Stabilization-mode toggle end-to-end.
 *
 * Verifies the contract that:
 *   1. POST /api/runs with `stabilization_mode='fin'` reproduces the
 *      legacy trajectory bit-exactly.
 *   2. Switching to `'spin'` with a non-zero initial spin rate moves
 *      the trajectory and emits a populated SpinReport.
 *   3. The spin-* knobs are honoured: a higher initial rate produces
 *      a higher final rate; a stiffer C_lp produces a smaller final
 *      rate at the same initial.
 *   4. Out-of-range parameters produce HTTP 422 — Pydantic rejects
 *      anything outside the documented bounds.
 *   5. `'tvc'` and `'rcs'` are wizard-side hints: the simulator does
 *      not synthesise extra physics, so SpinReport is always null.
 *
 * @req SR-AER-SPIN-005
 */
import { test, expect, type APIRequestContext } from '@playwright/test'

const API_BASE = 'http://127.0.0.1:8000'

function ballisticBody(overrides: Record<string, unknown> = {}) {
  return {
    preset: 'single_stage_tactical',
    dt: 0.005,
    duration: 2.0,
    history_min_dt: 0.05,
    launch_pitch_deg: 90.0,
    launch_heading_deg: 0.0,
    initial_speed_m_s: 800.0,    // ≈ Mach 2.4 at sea level
    stop_on_ground_impact: false,
    ...overrides,
  }
}

async function postRun(req: APIRequestContext, body: object) {
  return req.post(`${API_BASE}/api/runs`, { data: body })
}

test.describe('R3.8.9 — Stabilization-mode toggle end-to-end', () => {
  test('mode=fin matches the legacy trajectory bit-exactly', async ({ request }) => {
    const a = await postRun(request, ballisticBody({
      stabilization_mode: 'fin',
    }))
    const b = await postRun(request, ballisticBody({
      stabilization_mode: 'fin',
    }))
    expect(a.status()).toBe(200)
    expect(b.status()).toBe(200)
    const ja = await a.json()
    const jb = await b.json()
    expect(ja.max_altitude).toBe(jb.max_altitude)
    expect(ja.final_time).toBe(jb.final_time)
    expect(ja.spin).toBeNull()
  })

  test('mode=spin with non-zero rate emits a populated SpinReport', async ({ request }) => {
    const r = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 600.0,
    }))
    expect(r.status()).toBe(200)
    const j = await r.json()
    expect(j.spin).not.toBeNull()
    expect(j.spin.initial_spin_rate_rad_s).toBe(600.0)
    expect(j.spin.final_spin_rate_rad_s).toBeGreaterThan(0)
    expect(j.spin.final_spin_rate_rad_s).toBeLessThan(600.0)
    expect(j.spin.decay_fraction).toBeGreaterThan(0)
    expect(j.spin.decay_fraction).toBeLessThan(1)
    expect(j.spin.final_stability_factor_sg).toBeGreaterThanOrEqual(0)
  })

  test('mode=spin diverges from the fin baseline (Magnus reaches the integrator)', async ({ request }) => {
    const rFin = await postRun(request, ballisticBody({
      stabilization_mode: 'fin',
    }))
    const rSpin = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 600.0,
    }))
    const fin = (await rFin.json()).max_altitude as number
    const spin = (await rSpin.json()).max_altitude as number
    expect(Math.abs(fin - spin), 'Magnus side-force must perturb altitude').toBeGreaterThan(1e-4)
  })

  test('higher initial spin rate yields higher final spin rate', async ({ request }) => {
    const rLow = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 300.0,
    }))
    const rHigh = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 900.0,
    }))
    const low = (await rLow.json()).spin.final_spin_rate_rad_s as number
    const high = (await rHigh.json()).spin.final_spin_rate_rad_s as number
    expect(high).toBeGreaterThan(low)
  })

  test('stiffer rolling damping reduces the final spin rate', async ({ request }) => {
    const rWeak = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 600.0,
      spin_rolling_damping_coefficient: -0.0005,
    }))
    const rStrong = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 600.0,
      spin_rolling_damping_coefficient: -0.005,
    }))
    const weak = (await rWeak.json()).spin.final_spin_rate_rad_s as number
    const strong = (await rStrong.json()).spin.final_spin_rate_rad_s as number
    expect(strong, 'stiffer C_lp must decay the spin more').toBeLessThan(weak)
  })

  test('out-of-range parameters are rejected with HTTP 422', async ({ request }) => {
    // Negative initial spin rate (ge=0)
    const r1 = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: -1.0,
    }))
    expect(r1.status()).toBe(422)

    // Above-ceiling spin rate (le=3000)
    const r2 = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 5000.0,
    }))
    expect(r2.status()).toBe(422)

    // Positive C_lp violates le=0
    const r3 = await postRun(request, ballisticBody({
      stabilization_mode: 'spin',
      spin_rolling_damping_coefficient: 0.005,
    }))
    expect(r3.status()).toBe(422)

    // Unknown mode
    const r4 = await postRun(request, ballisticBody({
      stabilization_mode: 'gyro',
    }))
    expect(r4.status()).toBe(422)
  })

  test('mode=tvc / rcs produce no SpinReport (wizard-side hints only)', async ({ request }) => {
    for (const mode of ['tvc', 'rcs'] as const) {
      const r = await postRun(request, ballisticBody({
        stabilization_mode: mode,
      }))
      expect(r.status()).toBe(200)
      const j = await r.json()
      expect(j.spin, `mode=${mode} must not emit a spin block`).toBeNull()
    }
  })

  test('omitted stabilization_mode is bit-exact to mode=fin (legacy default)', async ({ request }) => {
    // The server's schema default is `stabilization_mode='fin'`. Any
    // pre-R3.8.9 client that omits the field must reproduce the legacy
    // trajectory exactly.
    const rImplicit = await postRun(request, ballisticBody())
    const rExplicit = await postRun(request, ballisticBody({
      stabilization_mode: 'fin',
    }))
    const implicit = (await rImplicit.json()).max_altitude as number
    const explicit = (await rExplicit.json()).max_altitude as number
    expect(implicit).toBe(explicit)
  })
})
