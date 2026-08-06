// SPDX-License-Identifier: Apache-2.0
//
// J-GNC.2.3 — vitest regression guard for `useGncStore.applyRecommended`.
//
// Locks the "load the verified combo" action: feeding a catalog
// `RecommendedGnc` through `applyRecommended` shallow-merges the catalog-owned
// Stage 3 sections (navigation / control / allocation / guidance, plus
// actuators only when `recommended_gnc.actuator_model` exists) onto the draft
// via the shared `gncSpecToDraft` converter (Rule #23), so applying lands
// the draft on the recommendation exactly.
//
// `validateGncConfig` is mocked so the store's debounced auto-validate watcher
// never fires a real network call after the assertions (Rule #20 determinism —
// the test does not depend on a live server).
//
// @req Rule #14 Rule #20 Rule #23
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { normalizeGncDraftForStore, useGncStore } from '../useGncStore'
import type { RecommendedGnc } from '@/types/gnc'

// Stub the auto-validate POST — keeps the debounced watcher offline.
vi.mock('@/api/gnc', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/gnc')>()
  return {
    ...actual,
    validateGncConfig: vi.fn().mockResolvedValue(null),
  }
})

const SAMPLE_REC: RecommendedGnc = {
  derived: true,
  derived_at: '2026-06-01T00:00:00Z',
  derived_by: 'gnc_design_campaign',
  status: 'pass',
  navigation: 'ekf15',
  control: 'three-loop',
  allocation: 'fins',
  guidance: { boost: 'pitch-program', coast: 'lambert', terminal: 'apn' },
  engagement: { launch_pitch_deg: 80, target_ned: [12000, 3000, 0], success_radius_m: 5 },
  acceptance: {
    intercept: 'pass',
    miss_m: 500,
    gain_margin_db: 8.2,
    phase_margin_deg: 42,
  },
}

const FUSED_REC: RecommendedGnc = {
  derived: true,
  derived_by: 'emit_m397_frg_gains.py',
  status: 'pending',
  gnc_mode: 'fused_reserve',
  navigation: 'ekf15',
  control: null,
  allocation: null,
  guidance: null,
  engagement: null,
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

describe('useGncStore.applyRecommended (J-GNC.2.3)', () => {
  it('merges the recommended backends into the draft stack sections', () => {
    const gnc = useGncStore()
    // Fresh draft starts with every stack section null.
    expect(gnc.draft.navigation).toBeNull()
    expect(gnc.draft.control).toBeNull()
    expect(gnc.draft.allocation).toBeNull()
    expect(gnc.draft.guidance).toBeNull()

    gnc.applyRecommended(SAMPLE_REC)

    expect(gnc.draft.navigation!.backend).toBe('ekf15')
    expect(gnc.draft.control!.backend).toBe('three-loop')
    expect(gnc.draft.allocation!.backend).toBe('fins')
    // J-GNC-FP — the recommendation lands as an explicit guidance program.
    expect(gnc.draft.guidance!.program).toEqual([
      { lawId: 'pitch-program', guard: 'burnout', guardValue: null },
      { lawId: 'lambert', guard: 'flight_phase_reached', guardValue: 11 },
      { lawId: 'apn', guard: 'manual', guardValue: null },
    ])
  })

  it('switches separated ↔ fused recommendations without retaining the opposite payload', () => {
    const gnc = useGncStore()

    gnc.applyRecommended(SAMPLE_REC)
    expect(gnc.draft.gncMode).toBe('separated')
    expect(gnc.draft.control).not.toBeNull()
    expect(gnc.draft.guidance).not.toBeNull()

    gnc.applyRecommended(FUSED_REC)
    expect(gnc.draft.gncMode).toBe('fused-reserve')
    expect(gnc.draft.navigation?.backend).toBe('ekf15')
    expect(gnc.draft.control).toBeNull()
    expect(gnc.draft.allocation).toBeNull()
    expect(gnc.draft.guidance).toBeNull()
    expect(gnc.draft.frgParams).toBeNull()

    // Simulate an authored fused payload, then re-apply the separated catalog
    // recommendation. The converter must clear it in the same atomic patch.
    gnc.update({ frgParams: {} as never })
    expect(gnc.draft.frgParams).not.toBeNull()
    gnc.applyRecommended(SAMPLE_REC)
    expect(gnc.draft.gncMode).toBe('separated')
    expect(gnc.draft.frgParams).toBeNull()
    expect(gnc.draft.control?.backend).toBe('three-loop')
  })

  it('merges catalog guidance_tuning into the guidance draft', () => {
    const gnc = useGncStore()
    gnc.applyRecommended({
      ...SAMPLE_REC,
      guidance_tuning: {
        pn_gain: 4.25,
        accel_cmd_max: 200,
        los_rate_filter_cutoff_hz: 5,
      },
    })

    expect(gnc.draft.guidance!.pnGain).toBe(4.25)
    expect(gnc.draft.guidance!.accelCmdMax).toBe(200)
    expect(gnc.draft.guidance!.losRateFilterCutoffHz).toBe(5)
  })

  it('merges catalog navigation_tuning into run-wire navigation fields', () => {
    const gnc = useGncStore()
    gnc.applyRecommended({
      ...SAMPLE_REC,
      navigation_tuning: {
        ekf_q_diag: [0.05, 0.005, 0.0001, 0.000001],
        ekf_r_diag: [4.0, 0.04, 1.0],
      },
    })

    expect(gnc.draft.navigation!.ekfQDiag).toEqual([
      0.05,
      0.005,
      0.0001,
      0.000001,
    ])
    expect(gnc.draft.navigation!.ekfRDiag).toEqual([4.0, 0.04, 1.0])
  })

  it('merges catalog actuator_model into the actuator draft when present', () => {
    const gnc = useGncStore()
    gnc.applyRecommended({
      ...SAMPLE_REC,
      actuator_model: {
        has_tvc: false,
        has_rcs: false,
        rcs_config: null,
        fin_servo_model: {
          tau_servo_s: 0.025,
          delta_max_deg: 15,
          delta_min_deg: -15,
          rate_max_dps: 300,
        },
      },
    })

    expect(gnc.draft.actuators).toEqual({
      hasTVC: false,
      hasRCS: false,
      rcsConfig: null,
      finServoModel: {
        source: 'catalog',
        catalogRef: 'recommended_gnc.actuator_model',
        tauServoS: 0.025,
        deltaMaxDeg: 15,
        deltaMinDeg: -15,
        rateMaxDps: 300,
      },
    })
  })

  it('leaves untouched sections (sensors/seeker/actuators) alone', () => {
    const gnc = useGncStore()
    gnc.applyRecommended(SAMPLE_REC)
    // Shallow-merge discipline — no actuator write without catalog actuator_model.
    expect(gnc.draft.sensors).toBeNull()
    expect(gnc.draft.seeker).toBeNull()
    expect(gnc.draft.actuators).toBeNull()
  })

  it('omits a phase the recommendation left null (Rule #36 — no fabrication)', () => {
    const gnc = useGncStore()
    gnc.applyRecommended({
      ...SAMPLE_REC,
      guidance: { boost: null, coast: null, terminal: 'pn' },
    })
    // Only terminal contributes a segment — a single-law program that runs to
    // end-of-flight; boost/coast are NOT fabricated.
    expect(gnc.draft.guidance!.program).toEqual([
      { lawId: 'pn', guard: 'manual', guardValue: null },
    ])
  })

  it('normalizes old catalog draft metadata into a review-valid store draft', () => {
    const draft = normalizeGncDraftForStore({
      sourceRocketId: 'Qabthah1',
      recommendedGncStatus: 'pass',
      controlGainTable: { runtime_default: 'static' },
      navigation: {
        backend: 'ekf15',
        ekfQDiag: [0.05, 0.005, 0.0001, 0.000001],
        ekfRDiag: [4.0, 0.04, 1.0],
      },
      control: { backend: 'three-loop', gainScheduleEnabled: false },
      allocation: { backend: 'fins' },
      guidance: { program: { segments: [] } },
    } as never)

    const draftRecord = draft as unknown as Record<string, unknown>
    expect(draftRecord.sourceRocketId).toBeUndefined()
    expect(draftRecord.recommendedGncStatus).toBeUndefined()
    expect(draftRecord.controlGainTable).toBeUndefined()
    expect(draft.navigation!.q).toHaveLength(15)
    expect(draft.navigation!.r).toHaveLength(6)
    expect(draft.navigation!.ekfQDiag).toEqual([
      0.05,
      0.005,
      0.0001,
      0.000001,
    ])
    expect(draft.navigation!.ekfRDiag).toEqual([4.0, 0.04, 1.0])
    expect(draft.control!.gains).toEqual({ kp: 1.5, ki: 0.05, kd: 0.4 })
    expect(draft.control!.gainScheduleEnabled).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// F-FE-1/2 (J-GNC-STRUCT.1, Rule #94 #1) — seed the verified combo as the
// starting point, but ONLY on a fresh stack (sandbox-safe, Rule #34).
// ---------------------------------------------------------------------------
describe('useGncStore.seedFromRecommendedIfFresh / isStackFresh (F-FE-1/2)', () => {
  it('isStackFresh is true on a fresh draft, false after any stack section set', () => {
    const gnc = useGncStore()
    expect(gnc.isStackFresh).toBe(true)
    gnc.applyRecommended(SAMPLE_REC)
    expect(gnc.isStackFresh).toBe(false)
  })

  it('seeds the verified combo onto a fresh stack and returns true', () => {
    const gnc = useGncStore()
    expect(gnc.draft.navigation).toBeNull()
    const seeded = gnc.seedFromRecommendedIfFresh(SAMPLE_REC)
    expect(seeded).toBe(true)
    expect(gnc.draft.navigation!.backend).toBe('ekf15')
    expect(gnc.draft.control!.backend).toBe('three-loop')
    expect(gnc.draft.allocation!.backend).toBe('fins')
    expect((gnc.draft.guidance!.program ?? []).length).toBeGreaterThan(0)
  })

  it('does NOT clobber an operator-edited stack (returns false, leaves draft)', () => {
    const gnc = useGncStore()
    // Operator has already chosen a control backend (stack no longer fresh).
    gnc.update({ control: { backend: 'pid-cascade' } })
    expect(gnc.isStackFresh).toBe(false)
    const before = JSON.stringify(gnc.draft.control)

    const seeded = gnc.seedFromRecommendedIfFresh(SAMPLE_REC)

    expect(seeded).toBe(false)
    // The operator's choice is untouched — seeding only fills a blank stack.
    expect(gnc.draft.control!.backend).toBe('pid-cascade')
    expect(JSON.stringify(gnc.draft.control)).toBe(before)
    // And it did not partially fill the other sections either.
    expect(gnc.draft.navigation).toBeNull()
    expect(gnc.draft.allocation).toBeNull()
    expect(gnc.draft.guidance).toBeNull()
  })

  it('seeding lands the draft on its baseline (Rule #34 — zero phantom diffs)', () => {
    // applyRecommended uses the canonical gncSpecToDraft mapping, so a seeded
    // stack equals what re-applying the same recommendation produces.
    const gnc = useGncStore()
    gnc.seedFromRecommendedIfFresh(SAMPLE_REC)
    const seededNav = JSON.stringify(gnc.draft.navigation)
    const seededCtrl = JSON.stringify(gnc.draft.control)
    gnc.applyRecommended(SAMPLE_REC) // re-apply (idempotent landing)
    expect(JSON.stringify(gnc.draft.navigation)).toBe(seededNav)
    expect(JSON.stringify(gnc.draft.control)).toBe(seededCtrl)
  })
})
