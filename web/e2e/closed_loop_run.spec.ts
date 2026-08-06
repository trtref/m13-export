/**
 * E2E — Track B (J-TB.8) — Closed-loop run pipeline.
 *
 * Verifies the closure contract for /api/runs end-to-end:
 *
 *   1. POST without GNC fields → legacy open-loop path still works
 *      (backward compatibility for pre-Track-B clients).
 *   2. POST with `control_backend: lqr + allocation_backend: fins`
 *      diverges from passthrough in `fin_deflections` history.
 *   3. POST with an unknown backend id returns HTTP 422 with a
 *      human-readable detail mentioning the offending field.
 *   4. Same payload twice yields byte-identical histories
 *      (SR-CTL-TB-001 determinism via the public REST surface).
 *
 * @req SR-CTL-TB-001 SR-CTL-TB-006
 */
import { test, expect, type APIRequestContext } from '@playwright/test'

const API_BASE = 'http://127.0.0.1:8000'
const RUN_URL  = `${API_BASE}/api/runs`

interface RunResponse {
  preset: string
  duration: number
  steps: number
  final_time: number
  max_altitude: number
  flight_phase_final: number
  history: Array<{
    t: number
    pos_ned: [number, number, number]
    vel_ned: [number, number, number]
    quat: [number, number, number, number]
    fin_deflections: number[]
    altitude: number
    mass: number
  }>
}

const BASE_PAYLOAD = {
  preset: 'single_stage_tactical',
  dt: 0.01,
  duration: 1.0,
  history_min_dt: 0.02,
  launch_pitch_deg: 75,
  launch_heading_deg: 0,
  initial_speed_m_s: 30,
  stop_on_ground_impact: false,
}

async function postRun(req: APIRequestContext, body: object) {
  return req.post(RUN_URL, {
    data: { ...BASE_PAYLOAD, ...body },
  })
}

test.describe('Track B — closed-loop /api/runs', () => {
  test('legacy open-loop path still works without GNC fields',
    async ({ request }) => {
      const r = await postRun(request, {})
      expect(r.status()).toBe(200)
      const data = (await r.json()) as RunResponse
      expect(data.steps).toBeGreaterThan(0)
      expect(data.history.length).toBe(data.steps)
    })

  test('LQR + fins chain diverges from passthrough', async ({ request }) => {
    const baseR = await postRun(request, {
      navigation_backend: 'truth',
      guidance_backend: 'passthrough',
      control_backend: 'passthrough',
      allocation_backend: 'ballistic-passthrough',
    })
    expect(baseR.status()).toBe(200)
    const base = (await baseR.json()) as RunResponse

    const lqrR = await postRun(request, {
      navigation_backend: 'ekf15',
      guidance_backend: 'ballistic',
      control_backend: 'lqr',
      allocation_backend: 'fins',
    })
    expect(lqrR.status()).toBe(200)
    const lqr = (await lqrR.json()) as RunResponse

    expect(base.steps).toBe(lqr.steps)

    let differences = 0
    for (let i = 0; i < base.history.length; i++) {
      const a = base.history[i].fin_deflections
      const b = lqr.history[i].fin_deflections
      for (let k = 0; k < 4; k++) {
        if (a[k] !== b[k]) {
          differences++
          break
        }
      }
    }
    expect(differences).toBeGreaterThan(0)
  })

  test('unknown control backend returns 422', async ({ request }) => {
    const r = await postRun(request, {
      control_backend: 'lyapunov',  // legacy vaporware token
    })
    expect(r.status()).toBe(422)
    const detail = await r.text()
    expect(detail.toLowerCase()).toContain('control backend')
  })

  test('repeated runs are deterministic (SR-CTL-TB-001)',
    async ({ request }) => {
      const payload = {
        navigation_backend: 'ekf15',
        guidance_backend: 'ballistic',
        control_backend: 'pid-cascade',
        allocation_backend: 'fins',
      }
      const a = (await (await postRun(request, payload)).json()) as RunResponse
      const b = (await (await postRun(request, payload)).json()) as RunResponse
      expect(a.steps).toBe(b.steps)

      for (let i = 0; i < a.history.length; i++) {
        // Bit-exact JSON comparison — server-side determinism gate.
        expect(a.history[i]).toEqual(b.history[i])
      }
    })
})
