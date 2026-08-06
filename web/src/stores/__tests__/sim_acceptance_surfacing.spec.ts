// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.71-ACCEPT — Regression guard for single-run acceptance surfacing.
//
// Pre-J-R7.71-ACCEPT `useSimStore`'s `finalize()` dropped `run.acceptance`
// (`RunVerdict` had no field for it), so the 8 Rule #17 Jackson §VII metrics
// the backend computed reached only the Stage 4.6 Compare surface — a single
// run's acceptance was invisible until the operator saved it as a scenario and
// added it to a Compare set. This locks:
//   1. a successful /api/runs that returns `acceptance` flows it through to
//      `verdict.acceptance` (so Stage 4.5 AcceptanceReportPanel renders);
//   2. a run with NO acceptance (open-loop / unsupported controller) leaves
//      `verdict.acceptance` null (Rule #36 — panel hides, never fabricated);
//   3. a FAILED run carries acceptance = null;
//   4. the explicit mock-preview path carries acceptance = null.
//
// @req SR-DSN-ACCEPT-001 Rule #16 Rule #17 Rule #36
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  vi.restoreAllMocks()
})

const ACCEPTANCE_FIXTURE = {
  command_kind: 'normal_accel' as const,
  rise_time_s: 0.46,
  settling_time_s: 1.1,
  overshoot_pct: 13.1,
  steady_state_error_pct: 0.4,
  cross_coupling_pct: 0,
  gain_margin_db: 9.6,
  phase_margin_deg: 50,
  command_to_motion_lag_ms: 7,
}

/** Minimal RunResponse history the mock telemetry mapper accepts. */
function runResponse(extra: Record<string, unknown>) {
  return {
    data: {
      preset: 'single_stage_tactical',
      duration: 30,
      steps: 600,
      final_time: 30,
      max_altitude: 12000,
      flight_phase_final: 4,
      history: [
        {
          t: 0,
          pos_ned: [0, 0, 0],
          vel_ned: [0, 0, 0],
          quat: [1, 0, 0, 0],
          altitude: 0,
          dynamic_pressure: 0,
          thrust: 0,
          flight_phase: 0,
        },
        {
          t: 30,
          pos_ned: [0, 0, -12000],
          vel_ned: [0, 0, 0],
          quat: [1, 0, 0, 0],
          altitude: 12000,
          dynamic_pressure: 0,
          thrust: 0,
          flight_phase: 4,
        },
      ],
      warnings: [],
      ...extra,
    },
  }
}

describe('useSimStore — single-run acceptance surfacing (J-R7.71-ACCEPT)', () => {
  it('flows RunResponse.acceptance into verdict.acceptance on a pass', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(runResponse({ acceptance: ACCEPTANCE_FIXTURE }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.status).toBe('pass')
    expect(sim.draft.verdict?.acceptance).toEqual(ACCEPTANCE_FIXTURE)
    // The wire field flows verbatim (Rule #14): the gate-graded GM survives.
    expect(sim.draft.verdict?.acceptance?.gain_margin_db).toBe(9.6)
  })

  it('leaves verdict.acceptance null when the run carries none (Rule #36)', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(runResponse({}))

    await sim.startMockRun()

    expect(sim.draft.verdict?.status).toBe('pass')
    expect(sim.draft.verdict?.acceptance ?? null).toBeNull()
  })

  it('carries acceptance = null on a failed run', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('Network Error'))

    await sim.startMockRun()

    expect(sim.draft.verdict?.status).toBe('fail')
    expect(sim.draft.verdict?.acceptance ?? null).toBeNull()
  })

  it('carries acceptance = null on the explicit mock-preview path', () => {
    const sim = useSimStore()
    sim.runMockPreview()
    expect(sim.draft.verdict?.acceptance ?? null).toBeNull()
  })
})
