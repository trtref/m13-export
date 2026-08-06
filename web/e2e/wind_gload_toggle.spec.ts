// SPDX-License-Identifier: Apache-2.0
//
// Playwright E2E for the R3.x variable-wind + g-load envelope toggles.
//
// Two Rule #1 contracts to lock:
//
//   1. The wizard's Stage 2.7 wind layers must propagate to the engine
//      via /api/runs as ``wind_profile`` and produce a ``wind`` block
//      in the response.
//   2. The wizard's Stage 2.8 max-G must propagate as ``g_load_max``
//      and produce a ``g_load`` block (always populated).
//
// We exercise the API directly because the in-app wizard would require
// a long click sequence (10 pages × multiple radios). The intent here
// is a Rule #1 contract test, not full UI exercise — that lives in
// the vitest suite.
//
// @req SR-AER-WIND-001 SR-CONS-GLOAD-001

import { expect, test } from '@playwright/test'

const API = 'http://127.0.0.1:8000'

const baseRequest = {
  preset: 'single_stage_tactical',
  dt: 0.01,
  duration: 1.5,
  history_min_dt: 0.05,
  stop_on_ground_impact: false,
  launch_pitch_deg: 90.0,
  launch_heading_deg: 0.0,
  initial_speed_m_s: 0.0,
} as const

test.describe('R3.x wind profile + g-load envelope', () => {
  test('legacy run returns null wind block + populated g-load (peak only)', async ({
    request,
  }) => {
    const r = await request.post(`${API}/api/runs`, { data: baseRequest })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.wind).toBeNull()
    expect(body.g_load).not.toBeNull()
    expect(body.g_load.violated).toBe(false)
    expect(body.g_load.g_load_max_configured).toBe(0)
  })

  test('wind profile populates the response wind block', async ({ request }) => {
    const r = await request.post(`${API}/api/runs`, {
      data: {
        ...baseRequest,
        duration: 2.0,
        wind_profile: [
          { altitude_m: 0, north_m_s: 5, east_m_s: 0, down_m_s: 0 },
          { altitude_m: 1000, north_m_s: 30, east_m_s: 0, down_m_s: 0 },
          { altitude_m: 5000, north_m_s: 50, east_m_s: 0, down_m_s: 0 },
        ],
      },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.wind).not.toBeNull()
    expect(body.wind.nodes_supplied).toBe(3)
    expect(body.wind.profile_active).toBe(true)
    expect(body.wind.max_wind_speed_m_s).toBeGreaterThanOrEqual(4)
  })

  test('wind profile changes the trajectory laterally', async ({ request }) => {
    const noWind = await (
      await request.post(`${API}/api/runs`, {
        data: { ...baseRequest, duration: 2.0, initial_speed_m_s: 200 },
      })
    ).json()

    const withWind = await (
      await request.post(`${API}/api/runs`, {
        data: {
          ...baseRequest,
          duration: 2.0,
          initial_speed_m_s: 200,
          wind_profile: [
            { altitude_m: 0, north_m_s: 30, east_m_s: 0, down_m_s: 0 },
            { altitude_m: 5000, north_m_s: 30, east_m_s: 0, down_m_s: 0 },
          ],
        },
      })
    ).json()

    const lastNoWind = noWind.history[noWind.history.length - 1].pos_ned
    const lastWithWind =
      withWind.history[withWind.history.length - 1].pos_ned
    const dx = Math.abs(lastWithWind[0] - lastNoWind[0])
    expect(dx).toBeGreaterThan(0.01) // > 1 cm shift over 2 s
  })

  test('high g-load threshold remains unviolated', async ({ request }) => {
    const r = await request.post(`${API}/api/runs`, {
      data: { ...baseRequest, duration: 2.0, g_load_max: 200.0 },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.g_load.violated).toBe(false)
    expect(body.g_load.g_load_max_configured).toBe(200.0)
    expect(body.g_load.peak_g_load).toBeGreaterThan(0)
  })

  test('low g-load threshold records a violation without ending the run', async ({ request }) => {
    const r = await request.post(`${API}/api/runs`, {
      data: { ...baseRequest, duration: 5.0, g_load_max: 0.1 },
    })
    expect(r.ok()).toBeTruthy()
    const body = await r.json()
    expect(body.g_load.violated).toBe(true)
    expect(body.final_time).toBeGreaterThanOrEqual(4.9)
    expect(body.g_load.peak_g_load).toBeGreaterThan(0.1)
  })

  test('schema validation rejects out-of-range fields', async ({ request }) => {
    // g_load_max > 200 g cap
    const r1 = await request.post(`${API}/api/runs`, {
      data: { ...baseRequest, g_load_max: 1e6 },
    })
    expect(r1.status()).toBe(422)

    // Wind altitude > 60 km cap
    const r2 = await request.post(`${API}/api/runs`, {
      data: {
        ...baseRequest,
        wind_profile: [
          {
            altitude_m: 9_999_999,
            north_m_s: 0,
            east_m_s: 0,
            down_m_s: 0,
          },
        ],
      },
    })
    expect(r2.status()).toBe(422)
  })
})
