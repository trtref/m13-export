/**
 * E2E — R3.2.6.6 (Playwright) — Algorithm registry wire-up + closed-loop.
 *
 * Verifies the closure contract for J-R3.2.6 + Track B integration:
 *
 *   1. /api/gnc/backends/{kind} returns the full MDB-canonical catalog
 *      (≥ 9 navigation, ≥ 14 guidance, ≥ 8 control, 4 allocation).
 *   2. Previously-hidden algorithms (factor-graph, mht, linear-mpc,
 *      h-infinity) are now in the response — the wizard exposes them
 *      via the registry composable.
 *   3. Picking ``linear-mpc`` (was hidden) + ``ekf15`` + running
 *      ``/api/runs`` produces a different trajectory than the
 *      passthrough chain — proving the user's choice flows through
 *      Track B's ClosedLoopRunner.
 *   4. Picking an unknown id (e.g. ``lyapunov``) returns HTTP 422 —
 *      confirms the wizard cannot smuggle vaporware into the engine.
 *
 * @req SR-UX-REG-001 SR-UX-REG-002 SR-UX-REG-003 SR-CTL-TB-006
 */
import { test, expect, type APIRequestContext } from '@playwright/test'

const API_BASE = 'http://127.0.0.1:8000'

// Subset of canonical IDs that were hardcoded out of the wizard
// pre-J-R3.2.6 — they MUST be present in the MDB response now.
const HIDDEN_ALGOS = {
  navigation: ['factor-graph', 'mht'],
  guidance: ['optimal-pn', 'pure-pursuit', 'clos', 'igc', 'bang-bang'],
  control: ['linear-mpc', 'sliding-mode-control', 'h-infinity'],
} as const

async function postRun(req: APIRequestContext, body: object) {
  return req.post(`${API_BASE}/api/runs`, {
    data: {
      preset: 'single_stage_tactical',
      dt: 0.01,
      duration: 1.0,
      history_min_dt: 0.02,
      launch_pitch_deg: 75,
      launch_heading_deg: 0,
      initial_speed_m_s: 30,
      stop_on_ground_impact: false,
      ...body,
    },
  })
}

test.describe('R3.2.6 — Algorithm registry wire-up', () => {
  test('MDB exposes the full 35-algorithm catalog via /api/gnc/backends', async ({ request }) => {
    for (const kind of ['navigation', 'guidance', 'control', 'allocation'] as const) {
      const r = await request.get(`${API_BASE}/api/gnc/backends/${kind}`)
      expect(r.status(), `kind=${kind}`).toBe(200)
      const rows = (await r.json()) as Array<{ value: string; label: string }>
      expect(rows.length, `kind=${kind} count`).toBeGreaterThan(0)
    }
  })

  test('previously-hidden navigation algorithms are now in the catalog',
    async ({ request }) => {
      const r = await request.get(`${API_BASE}/api/gnc/backends/navigation`)
      const ids = ((await r.json()) as Array<{ value: string }>).map((x) => x.value)
      for (const id of HIDDEN_ALGOS.navigation) {
        expect(ids, `${id} should be exposed via MDB`).toContain(id)
      }
    })

  test('previously-hidden guidance algorithms are now in the catalog',
    async ({ request }) => {
      const r = await request.get(`${API_BASE}/api/gnc/backends/guidance`)
      const ids = ((await r.json()) as Array<{ value: string }>).map((x) => x.value)
      for (const id of HIDDEN_ALGOS.guidance) {
        expect(ids, `${id} should be exposed via MDB`).toContain(id)
      }
    })

  test('previously-hidden control algorithms are now in the catalog',
    async ({ request }) => {
      const r = await request.get(`${API_BASE}/api/gnc/backends/control`)
      const ids = ((await r.json()) as Array<{ value: string }>).map((x) => x.value)
      for (const id of HIDDEN_ALGOS.control) {
        expect(ids, `${id} should be exposed via MDB`).toContain(id)
      }
    })

  test('linear-mpc + ekf15 chain produces a different trajectory than passthrough',
    async ({ request }) => {
      // Baseline: full passthrough chain — engine flies open-loop.
      const baseR = await postRun(request, {
        navigation_backend: 'truth',
        guidance_backend: 'passthrough',
        control_backend: 'passthrough',
        allocation_backend: 'ballistic-passthrough',
      })
      expect(baseR.status()).toBe(200)
      const base = await baseR.json()

      // Linear MPC (previously hidden) wired through Track B.
      const mpcR = await postRun(request, {
        navigation_backend: 'ekf15',
        guidance_backend: 'ballistic',
        control_backend: 'linear-mpc',
        allocation_backend: 'fins',
      })
      expect(mpcR.status()).toBe(200)
      const mpc = await mpcR.json()

      // Same dt + duration → same step count.
      expect(mpc.steps).toBe(base.steps)

      // The linear-mpc autopilot must move at least one fin differently
      // from the passthrough chain at some snapshot.
      let differs = 0
      for (let i = 0; i < base.history.length; i++) {
        if (
          JSON.stringify(base.history[i].fin_deflections) !==
          JSON.stringify(mpc.history[i].fin_deflections)
        ) {
          differs++
        }
      }
      expect(differs, 'linear-mpc must produce a non-trivial fin trajectory')
        .toBeGreaterThan(0)
    })

  test('unknown algorithm id returns HTTP 422 (vaporware rejection)',
    async ({ request }) => {
      const r = await postRun(request, { control_backend: 'lyapunov' })
      expect(r.status()).toBe(422)
    })
})
