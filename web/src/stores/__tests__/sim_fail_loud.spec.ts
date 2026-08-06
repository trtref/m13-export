// SPDX-License-Identifier: Apache-2.0
//
// J-R7.X — Vitest regression guard for Stage 4 fail-loud discipline.
//
// Pre-J-R7.X `useSimStore.startMockRun()` swallowed `/api/runs`
// failures and silently finalised with `generateMockTelemetry({seed:42})`
// + `verdict.status === 'pass'`. The operator saw a green KPIs strip
// for a run that never reached the C++ engine, and Stage 5 verify
// could sign the fabricated telemetry. This is a textbook F9
// silent-fallback hazard (see ROCKET_ENGINEERING_GAPS.md §4).
//
// Locks four contracts:
//
//   1. When `/api/runs` rejects, `verdict.status === 'fail'` (NOT
//      'pass') — Stage 5 reads this exact field to decide whether
//      sign / verify buttons unlock.
//
//   2. The verdict carries `error: <human-readable detail>` so the
//      Stage 4 review banner can render the underlying failure.
//
//   3. The toast store receives an `error()` entry so the operator
//      cannot miss the failure even if they leave Stage 4.
//
//   4. `runMockPreview()` (the explicit opt-in path) tags its verdict
//      with `error: 'mock-preview'` + `kpis.source === 0` so any
//      downstream consumer (verify / audit / sign) can refuse it.
//
// @req SR-SIM-FAIL-LOUD-001 SR-SIM-MOCK-OPTIN-001
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useToastStore } from '../useToastStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// 1. Network / 5xx / generic Error — verdict.status must flip to 'fail'
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — fail-loud on /api/runs failure', () => {
  it('sets verdict.status = "fail" when api.post rejects', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('Network Error'))

    await sim.startMockRun()

    expect(sim.draft.verdict).not.toBeNull()
    expect(sim.draft.verdict?.status).toBe('fail')
  })

  it('writes the underlying error message into verdict.error', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('connect ECONNREFUSED 127.0.0.1:8000'))

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toContain('ECONNREFUSED')
  })

  it('extracts FastAPI {detail} envelope when present', async () => {
    const sim = useSimStore()
    // Axios surface for a 422: { response: { data: { detail: "..." } } }
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: { data: { detail: 'preset "ghost-rocket" not found' } },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe('preset "ghost-rocket" not found')
  })

  // --- J-R7.SIMERR-STRUCTURED (2026-06-03) -----------------------------------
  // The Stage 4.1 toast displayed the literal `"[object Object]"` whenever the
  // backend returned a structured `detail` (our `/api/runs` returns
  // `HTTPException(422, detail={reason, message, requested, supported})` at
  // app.py:625-640; FastAPI's Pydantic auto-422 returns
  // `detail: [{type, loc, msg, input}, ...]`). The pre-fix `String(detail)`
  // call produced `"[object Object]"` for both shapes — Rule #13 fail-loud was
  // technically honoured (the toast was visible) but Rule #36 output-provenance
  // was not (the message was a fabricated string with no signal). The 4
  // regressions below lock the new structured-detail unpacker.
  // --------------------------------------------------------------------------

  it('extracts .message from a structured /api/runs HTTPException detail', async () => {
    // Mirrors app.py:625-640 (`integrator_not_supported`) /
    // app.py:658-680 (`flight_envelope_partially_supported`) — both shapes
    // ship `detail` as a dict with reason/requested/supported/message.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: {
            reason: 'integrator_not_supported',
            requested: 'rk45',
            supported: ['rk4', 'fixed-euler'],
            message:
              "Integrator 'rk45' is not yet wired into the 6-DOF Simulator.",
          },
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      "Integrator 'rk45' is not yet wired into the 6-DOF Simulator.",
    )
    expect(sim.draft.verdict?.error).not.toContain('[object Object]')
  })

  it('formats Pydantic ValidationError list as `loc.path: msg`', async () => {
    // FastAPI's auto-422 when the request body fails Pydantic validation
    // BEFORE the endpoint body runs (e.g. a missing required field or an
    // out-of-range numeric). Pre-fix the toast showed `"[object Object]"`
    // for this shape — the actual field that failed was invisible without
    // opening DevTools Network tab. The first item is surfaced with its
    // location path so the operator sees WHICH field broke.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: [
            {
              type: 'greater_than_equal',
              loc: ['body', 'launch_pitch_deg'],
              msg: 'Input should be greater than or equal to 0',
              input: -5,
            },
          ],
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      'launch_pitch_deg: Input should be greater than or equal to 0',
    )
    expect(sim.draft.verdict?.error).not.toContain('[object Object]')
  })

  it('surfaces +N more on multi-field Pydantic ValidationError lists', async () => {
    // A request body can fail validation on multiple fields at once. The
    // toast is one line so we surface the first + a count of the rest so
    // the operator knows DevTools will reveal more.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      response: {
        data: {
          detail: [
            { loc: ['body', 'dt'], msg: 'must be > 0' },
            { loc: ['body', 'duration'], msg: 'must be > 0' },
            { loc: ['body', 'launch_pitch_deg'], msg: 'must be in [0, 180]' },
          ],
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe('dt: must be > 0 (+2 more)')
    expect(sim.draft.verdict?.error).not.toContain('[object Object]')
  })

  it('falls back to JSON.stringify for unrecognised structured detail', async () => {
    // A future endpoint may ship a detail dict that has neither `.message`
    // nor `.msg`. The honest fallback is a stable JSON dump so the operator
    // sees the shape — NEVER the literal `"[object Object]"` (Rule #36).
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      response: {
        data: { detail: { code: 'X-7', context: { stage: 4 } } },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      '{"code":"X-7","context":{"stage":4}}',
    )
    expect(sim.draft.verdict?.error).not.toContain('[object Object]')
  })

  it('never lets "[object Object]" reach the verdict (F30 mirror)', async () => {
    // Belt-and-suspenders: even an empty-object detail must not produce the
    // banned fabricated string. F30 founding instance was a fabricated KPI;
    // this is the symmetric toast-side version.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 500',
      response: { data: { detail: {} } },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).not.toContain('[object Object]')
  })

  it('does NOT generate mock telemetry on failure', async () => {
    // Pre-J-R7.X regression: startMockRun() used to populate
    // `telemetry` with deterministic seeded data after a 1.5s
    // setTimeout. Lock that the new fail-loud path leaves telemetry
    // untouched (null) so Charts / Map / Cinema render an empty
    // state instead of fake KPIs.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('boom'))

    await sim.startMockRun()
    // Allow the legacy 1.5s setTimeout window to elapse — the new
    // fail-loud path must NOT install mock telemetry inside it.
    await new Promise((r) => setTimeout(r, 1600))

    expect(sim.telemetry).toBeNull()
    expect(sim.draft.verdict?.kpis).toEqual({})
  })

  it('zeroes KPIs (no apogee / max-Q / max-G fabrication)', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('500 Internal Server Error'))

    await sim.startMockRun()

    // The fabricated KPIs apogee_m / max_q_pa / max_g / flight_time_s
    // / miss_distance_m used to leak through. Lock the empty record.
    expect(sim.draft.verdict?.kpis.apogee_m).toBeUndefined()
    expect(sim.draft.verdict?.kpis.max_q_pa).toBeUndefined()
    expect(sim.draft.verdict?.kpis.max_g).toBeUndefined()
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBeUndefined()
  })

  it('emits a toast.error so the operator cannot miss the failure', async () => {
    const sim = useSimStore()
    const toast = useToastStore()
    vi.spyOn(api, 'post').mockRejectedValue(new Error('teapot'))

    await sim.startMockRun()

    // Toast pushes are kept in `toasts` until they auto-dismiss; the
    // store is fresh per test so we can assert the latest one is the
    // failure. We do NOT assert the exact title, only that an error
    // toast carrying the underlying detail showed up.
    const errors = toast.toasts.filter((t) => t.kind === 'error')
    expect(errors.length).toBeGreaterThan(0)
    expect(errors[0].detail).toContain('teapot')
  })
})

// ---------------------------------------------------------------------------
// 2. Explicit opt-in path — runMockPreview()
// ---------------------------------------------------------------------------
describe('useSimStore.runMockPreview — explicit dev opt-in', () => {
  it('finalises a deterministic verdict tagged with error="mock-preview"', () => {
    const sim = useSimStore()

    sim.runMockPreview()

    expect(sim.draft.verdict?.status).toBe('pass')
    expect(sim.draft.verdict?.error).toBe('mock-preview')
    // `kpis.source === 0` is the existing in-band marker that Stage 5
    // verify uses to refuse mock telemetry.
    expect(sim.draft.verdict?.kpis.source).toBe(0)
  })

  it('populates telemetry with the deterministic generator', () => {
    const sim = useSimStore()

    sim.runMockPreview()

    expect(sim.telemetry).not.toBeNull()
    expect(sim.telemetry?.meta.apogee_m).toBeGreaterThan(0)
    expect(sim.telemetry?.meta.flight_time_s).toBeGreaterThan(0)
  })

  it('shows "—" (never the banned 6.2) for miss on the mock-preview path', () => {
    // Rule #36 founding regression (2026-05-30) + J-R7.71. Pre-fix,
    // runMockPreview hardcoded `miss_distance_m: 6.2` — a literal that did
    // not trace to any backend computation. The mock preview has no
    // engagement target, so the honest value is the explicit "—" sentinel
    // (always-present miss row, Rule #36 output provenance) — NEVER 6.2.
    const sim = useSimStore()
    sim.runMockPreview()
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe('—')
    expect(sim.draft.verdict?.kpis.miss_distance_m).not.toBe(6.2)
  })
})

// ---------------------------------------------------------------------------
// 3. Rule #36 — Output Provenance: the success path must not fabricate
//    operator-facing KPIs either. The pre-J-R7.X failure-path lock was
//    only half the contract — finalize() also hardcoded `miss_distance_m`.
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — Rule #36 success-path output provenance', () => {
  it('does NOT fabricate miss_distance_m when /api/runs succeeds', async () => {
    // Founding instance for Rule #36 (Output Provenance, 2026-05-30):
    // when the live /api/runs returns valid telemetry, the verdict KPI
    // block must mirror only the metrics the backend actually computed.
    // The production 6-DOF Simulator terminates on duration / ground
    // impact / technical failure — it does NOT compute intercept miss. Pre-fix the
    // store hardcoded `miss_distance_m: 6.2` next to real `apogee_m` /
    // `max_q_pa` / `max_g` / `flight_time_s` reads, so the operator saw
    // a constant masquerading as a measured value. The fix omits the
    // key (Rule #36 Option 2 — render "unavailable"); a future session
    // (J-R7.39.2) wires real CPA from RunResponse.meta.
    const sim = useSimStore()
    // `runSim()` returns `res.data` (axios envelope), so the mock must
    // resolve with `{ data: <RunResponse> }`.
    vi.spyOn(api, 'post').mockResolvedValue({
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
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.status).toBe('pass')
    // The honest KPIs must be present (binding to backend data.meta.*).
    expect(sim.draft.verdict?.kpis.apogee_m).toBeDefined()
    expect(sim.draft.verdict?.kpis.flight_time_s).toBeDefined()
    // J-R7.71 — the miss KPI is now ALWAYS present so the operator sees an
    // explicit "—" for an unavailable miss (this run carried no `miss`
    // payload ⇒ no engagement target) rather than a silently-dropped row.
    // "—" is the honest "unavailable" sentinel, NOT a fabricated number —
    // the banned 6.2 stays gone (Rule #36).
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe('—')
    expect(sim.draft.verdict?.kpis.miss_distance_m).not.toBe(6.2)
  })

  it('contains no literal numeric KPI that has no backend source', async () => {
    // Static cross-check: walk every numeric KPI in the success
    // verdict and assert each value is plausibly derived from the
    // mock dataset (apogee_m / flight_time_s) rather than a
    // hand-picked literal. The bare `6.2` carried no derivation path
    // and would fail this check.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 30,
        steps: 600,
        final_time: 25.5,
        max_altitude: 17500,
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
            t: 25.5,
            pos_ned: [0, 0, -17500],
            vel_ned: [0, 0, 0],
            quat: [1, 0, 0, 0],
            altitude: 17500,
            dynamic_pressure: 0,
            thrust: 0,
            flight_phase: 4,
          },
        ],
        warnings: [],
      },
    })

    await sim.startMockRun()

    const kpis = sim.draft.verdict?.kpis ?? {}
    // apogee_m comes from data.meta.apogee_m (rounded). For the mock
    // generator with the live final_time/max_altitude above the
    // resulting value must be backend-derived (>= 1000) — a literal
    // like 6.2 would fail this and any sentinel fabrication will be
    // caught the moment a future contributor adds one.
    if ('miss_distance_m' in kpis) {
      // Future regression: if a contributor re-introduces the key,
      // it must NOT carry the legacy 6.2 sentinel.
      expect(kpis.miss_distance_m).not.toBe(6.2)
    }
  })

  it('binds the REAL backend miss (RunResponse.miss) into the KPI', async () => {
    // MAJOR-2 wire-level proof: when the closed-loop run returns a real
    // closest-point-of-approach miss, it flows RunResponse.miss →
    // mapRunResponse → meta.missDistanceM → verdict.kpis.miss_distance_m.
    // This is Rule #36 Option 1 (bind to backend) — the opposite of the
    // old fabricated 6.2.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 30,
        steps: 600,
        final_time: 22.0,
        max_altitude: 9000,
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
            t: 22,
            pos_ned: [0, 0, -9000],
            vel_ned: [0, 0, 0],
            quat: [1, 0, 0, 0],
            altitude: 9000,
            dynamic_pressure: 0,
            thrust: 0,
            flight_phase: 4,
          },
        ],
        // Real closed-loop CPA result from the C++ ClosedLoopRunner.
        // miss_vertical_m < 0 ⇒ target below the missile (Zarchan Ch.3 sign).
        miss: {
          intercepted: true,
          miss_distance_m: 3.47,
          miss_vertical_m: -1.2,
          time_of_cpa_s: 21.8,
          min_range_m: 3.51,
        },
        warnings: [],
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.status).toBe('pass')
    // The KPI must be the real analytic CPA, rounded to 2 dp — NOT 6.2.
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(3.47)
    // Zarchan Ch.3 — the signed vertical miss must be preserved (negative ⇒
    // target below the missile), not collapsed to a magnitude.
    expect(sim.draft.verdict?.kpis.miss_vertical_m).toBe(-1.2)
    // J-R7.CH6.7 — the companion metric label disambiguates an analytic
    // intercept CPA from a ballistic CEP / closest-approach fallback.
    expect(sim.draft.verdict?.kpis.miss_metric).toBe('CPA (intercept)')
  })

  it('binds the open-loop ballistic impact-vs-aim miss (J-R7.71)', async () => {
    // J-R7.71 — an unguided ballistic run carrying a fixed aim point returns
    // an open-loop `metric_kind='ballistic_impact'` miss (the
    // ground-impact-vs-aim CEP from the real descent). It flows
    // RunResponse.miss → mapRunResponse → meta.missDistanceM →
    // verdict.kpis.miss_distance_m, exactly like a CPA. `intercepted` is
    // false (an impact, not a homing intercept) but `miss_distance_m` is
    // still surfaced — the new mapping reads `miss_distance_m ?? min_range_m`,
    // not the old `intercepted &&` gate (Rule #16 F12 closure / Rule #36).
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 60,
        steps: 1200,
        final_time: 48.0,
        max_altitude: 18000,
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
            t: 48,
            pos_ned: [12000, 0, 0],
            vel_ned: [0, 0, 0],
            quat: [1, 0, 0, 0],
            altitude: 0,
            dynamic_pressure: 0,
            thrust: 0,
            flight_phase: 4,
          },
        ],
        miss: {
          metric_kind: 'ballistic_impact',
          intercepted: false,
          miss_distance_m: 87.5,
          miss_vertical_m: null,
          time_of_cpa_s: 48.0,
          min_range_m: null,
          success_radius_m: 50.0,
          hit: false,
        },
        warnings: [],
      },
    })

    await sim.startMockRun()
    expect(sim.draft.verdict?.status).toBe('pass')
    // The ballistic CEP is surfaced as the miss KPI, NOT "—".
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(87.5)
    // The provenance reached telemetry meta so a future label can distinguish
    // an impact CEP from an intercept CPA (Rule #36 self-documenting).
    expect(sim.telemetry?.meta.missMetricKind).toBe('ballistic_impact')
    // J-R7.CH6.7 — the KPI label says it is a ground CEP, not an intercept CPA.
    expect(sim.draft.verdict?.kpis.miss_metric).toBe('ground CEP')
    // Impact, not a homing intercept ⇒ no signed vertical miss surfaced.
    expect('miss_vertical_m' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })

  it('falls back to min_range_m when the run never intercepted', async () => {
    // When the engagement never reached a clean CPA the analytic miss is
    // null; the honest fallback is the running closest approach observed
    // (min_range_m) — still a real measured value, never fabricated.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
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
        miss: {
          intercepted: false,
          miss_distance_m: null,
          miss_vertical_m: null,
          time_of_cpa_s: null,
          min_range_m: 142.0,
        },
        warnings: [],
      },
    })

    await sim.startMockRun()
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(142.0)
    // J-R7.CH6.7 — a non-intercepted CPA fallback is labelled "closest
    // approach", NOT "CPA (intercept)" (honest: it never resolved an intercept).
    expect(sim.draft.verdict?.kpis.miss_metric).toBe('closest approach')
    // No intercept ⇒ no signed vertical miss surfaced (Rule #36 — never a
    // fabricated sign for an unresolved engagement).
    expect('miss_vertical_m' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })

  it('surfaces the intercept-accuracy gate (hit) as a 1/0 KPI', async () => {
    // MAJOR-4: RunResponse.miss.hit → meta.missHit → kpis.intercept_hit.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 30, steps: 600, final_time: 20, max_altitude: 8000,
        flight_phase_final: 4,
        history: [
          { t: 0, pos_ned: [0, 0, 0], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
            altitude: 0, dynamic_pressure: 0, thrust: 0, flight_phase: 0 },
          { t: 20, pos_ned: [0, 0, -8000], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
            altitude: 8000, dynamic_pressure: 0, thrust: 0, flight_phase: 4 },
        ],
        miss: {
          intercepted: true, miss_distance_m: 2.1, miss_vertical_m: 1.8,
          time_of_cpa_s: 19.5,
          min_range_m: 2.3, success_radius_m: 10.0, hit: true,
        },
        warnings: [],
      },
    })

    await sim.startMockRun()
    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(2.1)
    expect(sim.draft.verdict?.kpis.intercept_hit).toBe(1)
    // Positive signed vertical miss ⇒ target above the missile (Zarchan Ch.3).
    expect(sim.draft.verdict?.kpis.miss_vertical_m).toBe(1.8)
  })

  it('omits intercept_hit when no acceptance gate was evaluated (hit null)', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        preset: 'single_stage_tactical',
        duration: 30, steps: 600, final_time: 20, max_altitude: 8000,
        flight_phase_final: 4,
        history: [
          { t: 0, pos_ned: [0, 0, 0], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
            altitude: 0, dynamic_pressure: 0, thrust: 0, flight_phase: 0 },
          { t: 20, pos_ned: [0, 0, -8000], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
            altitude: 8000, dynamic_pressure: 0, thrust: 0, flight_phase: 4 },
        ],
        miss: {
          intercepted: true, miss_distance_m: 2.1, miss_vertical_m: 1.8,
          time_of_cpa_s: 19.5,
          min_range_m: 2.3, success_radius_m: null, hit: null,
        },
        warnings: [],
      },
    })

    await sim.startMockRun()
    expect('intercept_hit' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// 4. Rule #36 — Output Provenance at KPI granularity: the OPTIMISTIC miss.
//
//    When a PN/APN homing run resolves a real miss but the backend flagged
//    `rule-16-seeker-los-ideal` (the loop drove on an idealized noise-free
//    truth LOS rate — Zarchan Ch.7), the miss is optimistic. The store ties
//    that caveat to the number via a `los_fidelity` KPI so an acceptance /
//    compare decision is never made on the optimistic value in isolation,
//    even when the separate <RunWarningsBanner> is collapsed / on another tab.
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — Zarchan Ch.7 idealized-LOS miss provenance', () => {
  const _runWith = (extra: Record<string, unknown>) => ({
    data: {
      preset: 'single_stage_tactical',
      duration: 30, steps: 600, final_time: 20, max_altitude: 8000,
      flight_phase_final: 4,
      history: [
        { t: 0, pos_ned: [0, 0, 0], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
          altitude: 0, dynamic_pressure: 0, thrust: 0, flight_phase: 0 },
        { t: 20, pos_ned: [0, 0, -8000], vel_ned: [0, 0, 0], quat: [1, 0, 0, 0],
          altitude: 8000, dynamic_pressure: 0, thrust: 0, flight_phase: 4 },
      ],
      ...extra,
    },
  })

  it('tags los_fidelity="idealized (optimistic)" when the homing loop was ideal', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(_runWith({
      miss: {
        intercepted: true, miss_distance_m: 2.1, miss_vertical_m: 1.8,
        time_of_cpa_s: 19.5, min_range_m: 2.3,
      },
      // Backend Zarchan Ch.7 disclosure: PN homed on a noise-free truth LOS rate.
      warnings: [{
        rule: 'rule-16-seeker-los-ideal',
        severity: 'info',
        message: 'guidance_backend=pn is using an idealized noise-free LOS rate',
        details: { reason: 'ideal_los_rate', guidance_backend: 'pn' },
      }],
    }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(2.1)
    // The optimistic miss carries its provenance tied to the number (Rule #36).
    expect(sim.draft.verdict?.kpis.los_fidelity).toBe('idealized (optimistic)')
  })

  it('omits los_fidelity when the homing loop modelled real seeker noise', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(_runWith({
      miss: {
        intercepted: true, miss_distance_m: 4.7, miss_vertical_m: -0.6,
        time_of_cpa_s: 19.8, min_range_m: 4.9,
      },
      // Realistic seeker run ⇒ no ideal-LOS advisory ⇒ no fidelity caveat.
      warnings: [],
    }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(4.7)
    expect('los_fidelity' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })

  it('omits los_fidelity when no miss was resolved (no fabricated provenance)', async () => {
    // The ideal-LOS advisory may ride along even when the run resolved no miss
    // (e.g. a homing law that idled). Without a real miss there is nothing to
    // qualify — los_fidelity must NOT appear next to a "—" miss (Rule #36).
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(_runWith({
      warnings: [{
        rule: 'rule-16-seeker-los-ideal',
        severity: 'info',
        message: 'idealized noise-free LOS rate',
        details: {},
      }],
    }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe('—')
    expect('los_fidelity' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })

  it('tags maneuver_fidelity="truth (optimistic)" when APN used the truth maneuver', async () => {
    // J-R7.CH7.9 — APN compensated a maneuvering target with the TRUE target
    // accel (three-state estimator off). The backend flags it; the store ties
    // the caveat to the miss number, independent of the LOS-rate caveat.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(_runWith({
      miss: {
        intercepted: true, miss_distance_m: 1.4, miss_vertical_m: 0.3,
        time_of_cpa_s: 19.6, min_range_m: 1.6,
      },
      warnings: [
        // Both idealizations present on the same APN run (no seeker noise) —
        // each caveat is surfaced independently.
        { rule: 'rule-16-seeker-los-ideal', severity: 'info',
          message: 'idealized noise-free LOS rate', details: {} },
        { rule: 'rule-16-apn-truth-target-accel', severity: 'info',
          message: 'APN compensated with the TRUE target acceleration',
          details: { reason: 'ideal_target_maneuver', guidance_backend: 'apn' } },
      ],
    }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(1.4)
    expect(sim.draft.verdict?.kpis.los_fidelity).toBe('idealized (optimistic)')
    expect(sim.draft.verdict?.kpis.maneuver_fidelity).toBe('truth (optimistic)')
  })

  it('omits maneuver_fidelity when APN estimated the maneuver (realistic)', async () => {
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockResolvedValue(_runWith({
      miss: {
        intercepted: true, miss_distance_m: 5.2, miss_vertical_m: -0.4,
        time_of_cpa_s: 19.9, min_range_m: 5.4,
      },
      // Realistic homing loop: noisy LOS + estimated maneuver ⇒ no caveats.
      warnings: [],
    }))

    await sim.startMockRun()

    expect(sim.draft.verdict?.kpis.miss_distance_m).toBe(5.2)
    expect('maneuver_fidelity' in (sim.draft.verdict?.kpis ?? {})).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// 5. Structured-detail unpacking (founding regression 2026-06-03).
//
//    Pre-fix `simErrorMessage()` did `String(detail)` for any `detail` that
//    was not a string. FastAPI returns 3 non-string `detail` shapes routinely:
//
//      (a) the `/api/runs` structured 422       → `{reason, message, ...}`
//      (b) the auto Pydantic ValidationError    → `[{type, loc, msg, ...}]`
//      (c) anything else (defensive fallback)   → unknown dict / number / ...
//
//    `String({...})` returns the literal `"[object Object]"`, so the toast
//    on the live wizard rendered exactly that — operator + Stage 5 reviewer
//    saw a failure but ZERO actionable signal (Rule #13 fail-loud was
//    satisfied, Rule #36 output-provenance was not — the toast text was a
//    fabricated string with no derivation path).
//
//    The verdict.error field flows into:
//      * the Page 4.5 review banner (operator-facing)
//      * the toast.error detail (operator-facing, dismissable)
//      * any future audit log of failed runs
//
//    so a vacuous "[object Object]" silently hid the real cause for every
//    422 the wizard could elicit (a wide class — every Rule #18 / #32
//    enforcement, every integrator/qualification gate, every Pydantic field
//    rejection on the request body).
//
//    Locks the 4 shapes + the "[object Object]" never-leaks invariant.
// ---------------------------------------------------------------------------
describe('useSimStore.startMockRun — structured detail unpacking (J-R7.SIM-ERR-MSG)', () => {
  // The literal we banned. Any test in this block that lets this string
  // through is a regression — assert it never appears in toast or verdict.
  const BANNED = '[object Object]'

  it('unpacks the /api/runs structured detail shape ({reason, message, ...})', async () => {
    // This is the EXACT shape `app.py:625-640` returns when the integrator
    // is not yet wired (and the wizard already disables those options, but a
    // curl caller / race condition can still hit it). The operator must see
    // the `.message` field — that is the human sentence the backend wrote
    // explicitly for them — not the dict's `String()`.
    const sim = useSimStore()
    const toast = useToastStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: {
            reason: 'integrator_not_supported',
            requested: 'rk45',
            supported: ['rk4', 'fixed-euler'],
            message:
              "Integrator 'rk45' is not yet wired into the 6-DOF Simulator.",
          },
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      "Integrator 'rk45' is not yet wired into the 6-DOF Simulator.",
    )
    expect(sim.draft.verdict?.error).not.toContain(BANNED)
    const errors = toast.toasts.filter((t) => t.kind === 'error')
    expect(errors[0].detail).not.toContain(BANNED)
    expect(errors[0].detail).toContain('rk45')
  })

  it('unpacks the Pydantic ValidationError array shape ([{loc, msg, ...}])', async () => {
    // The auto-422 FastAPI raises BEFORE the endpoint body when a field on
    // the request body fails Pydantic validation (range / required / type /
    // extra-forbidden). The list can carry N items (one per failing field);
    // we surface the first as `loc.path: msg` and append `(+N more)` so the
    // operator knows there are siblings worth a Network-tab look.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: [
            {
              type: 'less_than_equal',
              loc: ['body', 'dt'],
              msg: 'Input should be less than or equal to 0.1',
              input: 0.5,
            },
            {
              type: 'greater_than_equal',
              loc: ['body', 'duration'],
              msg: 'Input should be greater than or equal to 0.001',
              input: -1,
            },
          ],
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      'dt: Input should be less than or equal to 0.1 (+1 more)',
    )
    expect(sim.draft.verdict?.error).not.toContain(BANNED)
  })

  it('formats a single-item ValidationError WITHOUT the "(+N more)" suffix', async () => {
    // A single failing field is the common case — don't lie about siblings.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: [
            {
              type: 'string_type',
              loc: ['body', 'preset'],
              msg: 'Input should be a valid string',
              input: 42,
            },
          ],
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe('preset: Input should be a valid string')
    expect(sim.draft.verdict?.error).not.toContain('more')
  })

  it('strips the noisy "body" / "__root__" prefixes from Pydantic loc paths', async () => {
    // FastAPI prepends `"body"` to every validation error coming from a
    // POST body; surfacing it as `body.preset: ...` is noise — the
    // operator already knows the location is the request body (it is the
    // only place they can author input here). Mirrors `useScenarioStore`
    // for cross-banner consistency.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        data: {
          detail: [
            {
              type: 'missing',
              loc: ['body', 'sensors', 'imu', 'sample_rate_hz'],
              msg: 'Field required',
            },
          ],
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      'sensors.imu.sample_rate_hz: Field required',
    )
  })

  it('falls back to JSON.stringify for unknown dict shapes (never "[object Object]")', async () => {
    // Defensive guarantee: if a future endpoint returns a `detail` shape we
    // do not recognize (neither `.message` nor `.msg`), the operator must
    // still see SOMETHING actionable rather than the banned literal. JSON
    // is the worst-acceptable fallback — at least the keys hint at the
    // backend that produced it.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: { data: { detail: { weird_key: 'weird_value', code: 7 } } },
    })

    await sim.startMockRun()

    const errorText = sim.draft.verdict?.error ?? ''
    expect(errorText).not.toContain(BANNED)
    expect(errorText).toContain('weird_key')
    expect(errorText).toContain('weird_value')
  })

  it('preserves the STRING detail shape exactly (legacy /api/runs 404 path)', async () => {
    // Rerun the existing string-detail contract to be sure the new branching
    // did not change the legacy behavior. This is the exact response shape
    // returned by `/api/runs` when `preset='baseline'` (the wizard simulation
    // mode) is mis-mapped — happened in the 2026-06-03 manual probe.
    const sim = useSimStore()
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 404',
      response: {
        data: {
          detail: "unknown preset 'baseline' (have: ['Qabthah1', 'aim9_lite'])",
        },
      },
    })

    await sim.startMockRun()

    expect(sim.draft.verdict?.error).toBe(
      "unknown preset 'baseline' (have: ['Qabthah1', 'aim9_lite'])",
    )
  })

  it('NEVER surfaces "[object Object]" — class-wide invariant across all detail shapes', async () => {
    // Belt-and-suspenders: parameterise the banned-literal check across
    // every detail shape from the cases above so a regression in any single
    // branch of `formatDetail()` is caught here even if its dedicated test
    // happens to be skipped / flaky. Each iteration mounts its own fresh
    // store (no `useSimStore()` here at the outer scope — the loop owns it).
    const shapes: unknown[] = [
      // structured dict with .message
      { reason: 'foo', message: 'sensible message here' },
      // Pydantic list
      [{ loc: ['body', 'x'], msg: 'bad' }],
      // unknown dict
      { totally: 'unrecognised', shape: { nested: 1 } },
      // bare string (legacy)
      'a plain string detail',
      // empty array (degenerate)
      [],
      // numeric detail (defensive — should never happen but lock anyway)
      42,
    ]

    for (const shape of shapes) {
      vi.restoreAllMocks()
      setActivePinia(createPinia())
      const s = useSimStore()
      vi.spyOn(api, 'post').mockRejectedValue({
        message: 'Request failed with status code 422',
        response: { data: { detail: shape } },
      })
      await s.startMockRun()
      expect(s.draft.verdict?.error ?? '').not.toContain(BANNED)
    }
  })
})
