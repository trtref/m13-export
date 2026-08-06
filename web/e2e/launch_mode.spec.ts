/**
 * E2E — R3.8.4 + R3.8.5 — Launch-mode dispatcher.
 *
 * Verifies the closure contract for /api/runs `launch_mode`:
 *
 *   1. POST without `launch_mode` → legacy ground-launch path still works
 *      (backward compatibility for pre-R3.8.4 clients; pos_ned ≈ origin).
 *   2. POST with `launch_mode.mode = 'air'` → first snapshot has the
 *      negative carrier altitude and the carrier-frame velocity.
 *   3. POST with `launch_mode.mode = 'ship'` → first snapshot has the
 *      negative deck altitude and a downward-NED velocity (canister-eject
 *      = up in NED → -D component).
 *   4. POST with an out-of-range field returns HTTP 422.
 *
 * @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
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
  duration: 0.5,
  history_min_dt: 0.05,
  launch_pitch_deg: 90,
  launch_heading_deg: 0,
  initial_speed_m_s: 0,
  stop_on_ground_impact: false,
}

async function postRun(req: APIRequestContext, body: object) {
  return req.post(RUN_URL, {
    data: { ...BASE_PAYLOAD, ...body },
  })
}

test.describe('Launch mode — /api/runs dispatcher', () => {
  test('omitting launch_mode runs the legacy ground-launch path',
    async ({ request }) => {
      const r = await postRun(request, {})
      expect(r.status()).toBe(200)
      const body = (await r.json()) as RunResponse
      expect(body.history.length).toBeGreaterThan(0)
      // Pad altitude is 0; first sample should still be very close to it
      // (gravity has only had one dt to act).
      expect(Math.abs(body.history[0].altitude)).toBeLessThan(1.0)
    })

  test('air launch starts the rocket at the carrier altitude',
    async ({ request }) => {
      const r = await postRun(request, {
        launch_mode: {
          mode: 'air',
          carrier_altitude_m: 6000,
          carrier_speed_mps: 250,
          carrier_heading_deg: 0,
          carrier_pitch_deg: 0,
        },
      })
      expect(r.status()).toBe(200)
      const body = (await r.json()) as RunResponse
      const first = body.history[0]
      // pos_ned[2] is the NED-down component; -6000 ⇒ 6 km up.
      expect(first.pos_ned[2]).toBeLessThan(-5999)
      expect(first.pos_ned[2]).toBeGreaterThan(-6001)
      // Inherited carrier velocity along +N (small thrust contribution
      // within ±5 m/s).
      expect(first.vel_ned[0]).toBeGreaterThan(245)
      expect(first.vel_ned[0]).toBeLessThan(260)
    })

  test('ship launch starts the rocket on the deck with an upward eject',
    async ({ request }) => {
      const r = await postRun(request, {
        launch_mode: {
          mode: 'ship',
          deck_altitude_m: 20,
          canister_eject_velocity_mps: 30,
          launcher_elevation_deg: 90,
        },
      })
      expect(r.status()).toBe(200)
      const body = (await r.json()) as RunResponse
      const first = body.history[0]
      // Deck altitude is 20 m → pos_ned[2] = -20 (within 1 m for 1 dt of
      // motion under +30 m/s vertical eject + thrust).
      expect(first.pos_ned[2]).toBeLessThan(-19)
      expect(first.pos_ned[2]).toBeGreaterThan(-21)
      // NED-D < -25 → canister eject is genuinely going up.
      expect(first.vel_ned[2]).toBeLessThan(-25)
    })

  test('an out-of-range carrier_speed_mps returns HTTP 422',
    async ({ request }) => {
      const r = await postRun(request, {
        launch_mode: {
          mode: 'air',
          carrier_altitude_m: 6000,
          carrier_speed_mps: 9999, // > 1500 m/s schema ceiling
        },
      })
      expect(r.status()).toBe(422)
    })

  test('explicit ground mode is wire-equivalent to omitting launch_mode',
    async ({ request }) => {
      const a = await postRun(request, { launch_mode: null })
      const b = await postRun(request, { launch_mode: { mode: 'ground' } })
      expect(a.status()).toBe(200)
      expect(b.status()).toBe(200)
      const aBody = (await a.json()) as RunResponse
      const bBody = (await b.json()) as RunResponse
      // Same number of history entries, same first snapshot (bit-exact).
      expect(aBody.history.length).toBe(bBody.history.length)
      const a0 = aBody.history[0]
      const b0 = bBody.history[0]
      expect(a0.pos_ned).toEqual(b0.pos_ned)
      expect(a0.vel_ned).toEqual(b0.vel_ned)
      expect(a0.quat).toEqual(b0.quat)
    })
})
