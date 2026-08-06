/**
 * Vitest unit tests for the /api/golden client + the verify store
 * golden-driven Differential suite runner.
 *
 * Phase 11 J-11.4.6 — Stage 5 SuiteRunner + GcsCompareView consume
 * the Fleet Golden manifest end-to-end.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../client'
import {
  fetchGoldenLogCsv,
  fetchGoldenManifest,
  fetchGoldenScenario,
  fetchGoldenScenarios,
  type GoldenScenariosListOut,
  type GoldenScenario,
  type GoldenManifestOut,
} from '../golden'
import { useVerifyStore } from '@/stores/useVerifyStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  // Clear any prior verify draft persisted from a previous test run.
  // Guarded because Vitest's default ``node`` environment doesn't expose
  // ``localStorage`` — the verify store itself wraps every access in
  // try/catch so import-time loading silently falls through.
  if (typeof localStorage !== 'undefined') {
    localStorage.removeItem('jihad.verify.draft.v1')
  }
})

function mockGet<T>(payload: T) {
  return vi.spyOn(api, 'get').mockResolvedValue({ data: payload } as never)
}

// ---------------------------------------------------------------------------
// /api/golden plumbing
// ---------------------------------------------------------------------------

describe('golden API client', () => {
  it('fetchGoldenScenarios hits /golden/scenarios and unwraps the body', async () => {
    const fake: GoldenScenariosListOut = {
      pitches_deg: [45, 75, 85],
      rocket_count: 1,
      scenario_count: 1,
      scenarios: [
        {
          scenario_id: 'Qabthah1__pitch75',
          rocket_id: 'Qabthah1',
          launch_pitch_deg: 75,
          achieved_apogee_m: 1234.5,
          row_count: 360,
          sha256_prefix: 'abcdef012345',
        },
      ],
    }
    const get = mockGet(fake)
    const r = await fetchGoldenScenarios()
    expect(get).toHaveBeenCalledWith('/golden/scenarios')
    expect(r).toEqual(fake)
  })

  it('fetchGoldenScenario URL-encodes the id and hits the metadata route', async () => {
    const fake: GoldenScenario = {
      scenario_id: 'rocket+space__pitch75',
      rocket_id: 'rocket+space',
      rocket_yaml_path: 'rocket+space/rocket_properties.yaml',
      is_multi_stage: false,
      launch_pitch_deg: 75,
      launch_heading_deg: 0,
      duration_s: 180,
      dt: 0.01,
      history_min_dt: 0.5,
      initial_tw: 4.2,
      csv_filename: 'rocket+space__pitch75.csv',
      sha256: '0'.repeat(64),
      row_count: 360,
      final_t_s: 180,
      achieved_apogee_m: 1000,
      final_altitude_m: 0,
    }
    const get = mockGet(fake)
    await fetchGoldenScenario('rocket+space__pitch75')
    // The encoded `+` (`%2B`) proves the binding goes through encodeURIComponent.
    expect(get).toHaveBeenCalledWith('/golden/rocket%2Bspace__pitch75/metadata')
  })

  it('fetchGoldenLogCsv requests text payload (not JSON)', async () => {
    const csv = 't,pos_ned_x\n0,0\n0.01,1\n'
    const get = mockGet(csv)
    const r = await fetchGoldenLogCsv('Qabthah1__pitch75')
    expect(get).toHaveBeenCalledWith(
      '/golden/Qabthah1__pitch75/log.csv',
      { responseType: 'text' },
    )
    expect(r).toBe(csv)
  })

  it('fetchGoldenManifest hits the manifest route', async () => {
    const fake: GoldenManifestOut = {
      schema: 'jihad.golden.fleet',
      schema_version: '1',
      column_count: 101,
      column_names: [],
      pitches_deg: [75],
      rocket_count: 0,
      scenario_count: 0,
      scenarios: [],
    }
    const get = mockGet(fake)
    await fetchGoldenManifest()
    expect(get).toHaveBeenCalledWith('/golden/manifest')
  })
})

// ---------------------------------------------------------------------------
// useVerifyStore — golden scenario picker state
// ---------------------------------------------------------------------------
//
// Phase 13 J-13.4 replaced the legacy ``runDifferentialAgainstGolden``
// path with a real determinism gate that doesn't touch the golden
// manifest. The scenario selector state is preserved as a helper for
// any future page that wants to pin an audit note to a specific
// scenario; we keep one regression test so the contract stays tight.

describe('useVerifyStore — golden scenario picker', () => {
  it('selectGoldenScenario updates the picker state', () => {
    const store = useVerifyStore()
    expect(store.selectedGoldenScenarioId).toBeNull()
    store.selectGoldenScenario('Qabthah1__pitch75')
    expect(store.selectedGoldenScenarioId).toBe('Qabthah1__pitch75')
    store.selectGoldenScenario(null)
    expect(store.selectedGoldenScenarioId).toBeNull()
  })
})
