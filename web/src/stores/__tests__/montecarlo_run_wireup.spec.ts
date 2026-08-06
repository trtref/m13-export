// SPDX-License-Identifier: Apache-2.0
//
// J-R7.MC-RUN.3 — Stage 4 Monte-Carlo run wire-up.
//
// Locks the frontend half of J-R7.MC-RUN: the Stage 4 'monte-carlo' run mode
// must route the SAME built RunRequest to POST /api/runs/montecarlo (not a
// single /api/runs), forward the physical dispersions on the wire (Rule #14
// snake_case parity), and land the aggregated result in `mcResult` + the
// verdict KPIs. A baseline run must still hit /api/runs (no regression).
//
// Mocks at the axios `api.post` level so the real store + buildRunRequestPayload
// + runMonteCarlo code path executes (only the network is faked).
//
// @req SR-MIS-008 Rule #14 Rule #16 Rule #23
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* ignore */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

const RUN_RESPONSE = {
  preset: 'single_stage_tactical',
  duration: 0, steps: 0, final_time: 0,
  max_altitude: 0, flight_phase_final: 0, history: [],
}

const MC_RESPONSE = {
  n_runs: 24, n_valid: 24, base_seed: 42,
  miss_mean_m: 7.3, miss_std_m: 6.1, miss_cep_m: 6.8,
  miss_min_m: 1.2, miss_max_m: 18.9,
  per_run_miss_m: [5, 6, 7],
  intercept_rate: 0.5,
  noise_configured: false,
  note: null,
  sampling_advisory: null,
  dispersions_applied: ['launch_pitch', 'wind'],
}

function mockPost() {
  // Branch on the URL so the baseline path (/runs) and the MC path
  // (/runs/montecarlo) each get the right response shape.
  return vi.spyOn(api, 'post').mockImplementation((url: string) => {
    if (typeof url === 'string' && url.includes('/runs/montecarlo')) {
      return Promise.resolve({ data: MC_RESPONSE } as never)
    }
    return Promise.resolve({ data: RUN_RESPONSE } as never)
  })
}


describe('useSimStore.runMonteCarloRun', () => {
  it('posts to /api/runs/montecarlo with run + n_runs + base_seed + dispersions', async () => {
    const sim = useSimStore()
    const post = mockPost()

    await sim.runMonteCarloRun({
      nRuns: 24,
      baseSeed: 42,
      dispersions: {
        wind_sigma_mps: 15,
        launch_pitch_sigma_deg: 2,
        launch_heading_sigma_deg: 0,
        mass_sigma_pct: 0,
        cg_sigma_m: 0,
        isp_sigma_pct: 3,
        burn_duration_sigma_pct: 5,
        cy_beta_sigma_pct: 12,
        cl_p_sigma_pct: 13,
        cn_r_sigma_pct: 14,
        cn_delta_sigma_pct: 15,
        cm_delta_sigma_pct: 16,
        cp_shift_sigma_m: 0.02,
        magnus_sigma_pct: 17,
        base_drag_sigma_pct: 18,
        compressibility_sigma_pct: 19,
        fin_effectiveness_sigma_pct: 20,
      },
    })

    expect(post).toHaveBeenCalledTimes(1)
    const [url, body] = post.mock.calls[0] as [string, Record<string, unknown>]
    expect(url).toContain('/runs/montecarlo')
    expect(body.n_runs).toBe(24)
    expect(body.base_seed).toBe(42)
    // The embedded run is a fully-built RunRequest (SSOT via buildRunRequestPayload).
    expect(body.run).toBeTypeOf('object')
    expect((body.run as Record<string, unknown>).preset).toBeDefined()
    // Dispersions forwarded snake_case on the wire (Rule #14).
    const disp = body.dispersions as Record<string, number>
    expect(disp.wind_sigma_mps).toBe(15)
    expect(disp.launch_pitch_sigma_deg).toBe(2)
    expect(disp).toMatchObject({
      isp_sigma_pct: 3,
      burn_duration_sigma_pct: 5,
      cy_beta_sigma_pct: 12,
      cl_p_sigma_pct: 13,
      cn_r_sigma_pct: 14,
      cn_delta_sigma_pct: 15,
      cm_delta_sigma_pct: 16,
      cp_shift_sigma_m: 0.02,
      magnus_sigma_pct: 17,
      base_drag_sigma_pct: 18,
      compressibility_sigma_pct: 19,
      fin_effectiveness_sigma_pct: 20,
    })
  })

  it('lands the aggregated result in mcResult + the verdict KPIs', async () => {
    const sim = useSimStore()
    mockPost()

    await sim.runMonteCarloRun({ nRuns: 24, baseSeed: 42 })

    expect(sim.mcResult).not.toBeNull()
    expect(sim.mcResult!.miss_cep_m).toBe(6.8)
    expect(sim.mcResult!.dispersions_applied).toEqual(['launch_pitch', 'wind'])
    expect(sim.draft.verdict?.status).toBe('pass')
    expect(sim.draft.verdict?.kpis?.mc_cep_m).toBe(6.8)
    expect(sim.draft.verdict?.kpis?.mc_valid).toBe(24)
  })

  it('passes dispersions = null when omitted', async () => {
    const sim = useSimStore()
    const post = mockPost()

    await sim.runMonteCarloRun({ nRuns: 10, baseSeed: 7 })

    const [, body] = post.mock.calls[0] as [string, Record<string, unknown>]
    expect(body.dispersions).toBeNull()
  })

  it('binds a signed vehicle before Monte-Carlo dispatch and captures its identity', async () => {
    const vehicle = useVehicleStore()
    vehicle.serverId = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
    vehicle.serverVersion = 12
    vehicle.signedAt = '2026-07-31T00:00:00Z'
    vehicle.signedHash = 'f'.repeat(64)
    vehicle.draft.frame = {
      length_m: 8,
      diameter_m: 0.8,
      finenessRatio: 10,
      wallThicknessMm: 8,
      wingSet: null,
    }
    const response = {
      ...MC_RESPONSE,
      run_snapshot: {
        request_hash: 'a'.repeat(64),
        submitted_request_hash: 'b'.repeat(64),
        vehicle_draft_version: 12,
        mission_draft_version: null,
        captured_at: '2026-07-31T00:00:00Z',
        ground_surface_kind: 'flat_ned_pad_plane',
        vehicle_id: vehicle.serverId,
        vehicle_execution_mode: 'signed',
        signed_vehicle_hash: vehicle.signedHash,
        catalog_snapshot_sha256: 'c'.repeat(64),
        resolver_version: 1,
        launch_mode_at_run: null,
        scheduler_rates: null,
        preset_source: 'signed-vehicle',
      },
      trial_request_hashes: ['a'.repeat(64), 'd'.repeat(64)],
    }
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: response } as never)

    const sim = useSimStore()
    await sim.runMonteCarloRun({ nRuns: 2, baseSeed: 99 })

    const [, body] = post.mock.calls[0] as [string, Record<string, unknown>]
    const run = body.run as Record<string, unknown>
    expect(run.vehicle_id).toBe(vehicle.serverId)
    expect(run.vehicle_draft_version).toBe(12)
    expect(run.geometry_override).toBeNull()
    expect(run.mass_override).toBeNull()
    expect(run.stages_override).toBeNull()
    expect(run.propulsion_override).toBeNull()
    expect(sim.lastRunSnapshot?.vehicleIdAtRun).toBe(vehicle.serverId)
    expect(sim.runVehicleProvenance).toBe('signed')
  })
})

describe('regression — baseline run still hits /api/runs', () => {
  it('startMockRun posts to /runs (not montecarlo) and leaves mcResult null', async () => {
    const sim = useSimStore()
    const post = mockPost()

    await sim.startMockRun()

    const [url] = post.mock.calls[0] as [string]
    expect(url).toContain('/runs')
    expect(url).not.toContain('/montecarlo')
    expect(sim.mcResult).toBeNull()
  })

  it('a baseline run after an MC run clears the stale mcResult', async () => {
    const sim = useSimStore()
    mockPost()

    await sim.runMonteCarloRun({ nRuns: 10, baseSeed: 1 })
    expect(sim.mcResult).not.toBeNull()

    await sim.startMockRun()
    expect(sim.mcResult).toBeNull()   // cleared at the start of the single run
  })
})
