/**
 * Vitest unit tests for the /api/gnc-config client + the Stage 3
 * useGncStore validation integration.
 *
 * Phase 12.6 J-12.6.3 — Stage 3 wizard binds to ``server/gnc.py``.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../client'
import {
  validateGncConfig,
  compileGncConfig,
  fetchGncTemplates,
  type ValidateResult,
  type CompileResult,
  type TemplatesResponse,
} from '../gnc'
import {
  normalizeGncDraftForStore,
  useGncStore,
} from '@/stores/useGncStore'
import { freshGncDraft } from '@/types/gnc'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  if (typeof localStorage !== 'undefined') {
    // Current storage key (J-ARCH-SEEKER-MOVE bump). Older `v1` left here
    // for transitional-cleanup hygiene — useGncStore reads `v3` only, so
    // a stale `v1` cannot pollute the test, but clearing both is cheap.
    localStorage.removeItem('jihad.gnc.draft.v3')
    localStorage.removeItem('jihad.gnc.draft.v1')
  }
})

function mockGet<T>(payload: T) {
  return vi.spyOn(api, 'get').mockResolvedValue({ data: payload } as never)
}
function mockPost<T>(payload: T) {
  return vi.spyOn(api, 'post').mockResolvedValue({ data: payload } as never)
}

// ---------------------------------------------------------------------------
// 1. /validate plumbing
// ---------------------------------------------------------------------------

describe('validateGncConfig', () => {
  it('POSTs /gnc-config/validate and unwraps the body', async () => {
    const fake: ValidateResult = {
      valid: true,
      config: freshGncDraft(),
      errors: [],
      readiness: { isReady: false, gaps: ['sensors'] },
    }
    const spy = mockPost(fake)
    const out = await validateGncConfig(freshGncDraft())
    expect(spy).toHaveBeenCalledWith('/gnc-config/validate', expect.any(Object))
    expect(out).toStrictEqual(fake)
  })

  it("forwards the predicted flight horizon as validation context", async () => {
    const fake: ValidateResult = {
      valid: true,
      config: freshGncDraft(),
      errors: [],
      warnings: [],
      readiness: { isReady: true, gaps: [] },
    };
    const spy = mockPost(fake);
    await validateGncConfig(freshGncDraft(), {
      expectedFlightEndS: 13.73,
      expectedFlightEndSource: "latest current-run result",
      expectedFlightEndBasis: "closed_loop_current",
    });
    expect(spy).toHaveBeenCalledWith(
      "/gnc-config/validate",
      expect.any(Object),
      {
        params: {
          expected_flight_end_s: 13.73,
          expected_flight_end_source: "latest current-run result",
          expected_flight_end_basis: "closed_loop_current",
        },
      },
    );
  });

  it('forwards the draft verbatim (camelCase keys)', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = freshGncDraft()
    draft.guidance = {
      perPhase: { boost: 'pitch-program', coast: 'lambert', terminal: 'apn' },
      pnGain: 4,
    }
    await validateGncConfig(draft)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    expect(sent).toMatchObject({
      guidance: {
        perPhase: { boost: 'pitch-program' },
        pnGain: 4,
      },
    })
  })

  // J-ATH-PERSIST-DRIFT (2026-06-03) — `autothrottle` is a run-wire-only
  // field on `RunRequest` (consumed by `useSimStore.runSim` → `POST /api/runs`),
  // NOT part of `gnc_config.GncConfig`. Page 3.3 authors it on the GncDraft
  // for UI convenience; without the strip the Page 3.7 auto-validate POST
  // surfaces "autothrottle — Extra inputs are not permitted" because the
  // server schema is StrictModel (extra="forbid"). Rule #14 cross-language
  // schema parity — same drift class as the pitot legacy keys.
  //
  // J-ATH-STRIP-DELETE-NOT-NULL (2026-06-08) — pre-fix the strip set
  // `autothrottle = null`; Pydantic `extra="forbid"` rejects the KEY
  // regardless of value, so the server still returned 422. Verified
  // via live curl. The strip now DELETES the key so the wire body
  // matches the Pydantic shape exactly.
  it('strips autothrottle from the validate body (run-wire-only field, J-ATH)', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = freshGncDraft()
    draft.autothrottle = {
      enabled: true,
      targetMach: 0.8,
      kp: 2.0,
      ki: 0.5,
    }
    await validateGncConfig(draft)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    // The key MUST be absent (not present-with-null) so Pydantic's
    // `extra="forbid"` is happy.
    expect('autothrottle' in sent).toBe(false)
  })

  it('strips control.gainScheduleEnabled from the validate body', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = freshGncDraft()
    draft.control = {
      backend: 'three-loop',
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
      gainScheduleEnabled: false,
    }
    await validateGncConfig(draft)
    const sent = spy.mock.calls[0][1] as {
      control?: Record<string, unknown>
    }
    expect(sent.control?.gainScheduleEnabled).toBeUndefined()
    expect(sent.control?.gains).toEqual({ kp: 1.5, ki: 0.05, kd: 0.4 })
  })

  it('projects a normalized catalog-fork control onto strict ControlConfig fields', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = normalizeGncDraftForStore({
      control: {
        backend: 'pid-cascade',
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: {
          kp_roll: 0,
          k_att_roll: 0,
          omega_lpf_alpha: 0.7,
          alpha_trim_ff_gain: 0.8,
          alt_hold_kp_per_qbar: 0.2,
          alt_hold_direct_fin_output: true,
        },
      },
    })

    // Normalization materializes the complete operator/run view.
    expect(draft.control?.altHold?.directFinOutput).toBe(true)
    expect(draft.control?.perAxisGains?.kpRoll).toBe(0)
    await validateGncConfig(draft)

    const sent = spy.mock.calls[0][1] as {
      control?: Record<string, unknown>
    }
    expect(sent.control).toStrictEqual({
      backend: 'pid-cascade',
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
    })
    // Projection is non-mutating: run/lock state stays on the source draft.
    expect(
      (draft.control as unknown as { params?: Record<string, unknown> }).params
        ?.alt_hold_direct_fin_output,
    ).toBe(true)
    expect(draft.control?.altHold?.directFinOutput).toBe(true)
  })

  // J-GNC-STRIP-FAULTS (2026-06-08) — the Live Lab Fault panel writes 10
  // optional fault-injection holders onto GncDraft (`pogoFault`,
  // `recontactFault`, `plumeImpingementFault`, `tumbleFault`,
  // `separationFault`, `engineFaults`, `fcsFault`, `commsFault`,
  // `powerFault`, `environmentFault`). All 10 are RunRequest-only (aliases
  // in `schemas.py:3623-3914`); none of them appear on `GncConfig`
  // (StrictModel + `extra="forbid"` at `gnc_config.py`). Pre-strip, the
  // operator saw 10 stacked "Extra inputs are not permitted" errors on
  // Page 3.7 Review the moment the wizard auto-validated the draft
  // (operator screenshot 2026-06-08 — the founding incident for this
  // test). Same F10 schema-parity drift as autothrottle, same Rule #23
  // shared-projection fix. The strip MUST delete (not null) each key
  // because `extra="forbid"` rejects the KEY regardless of value.
  it('strips the 10 fault-injection holders from the validate body (J-GNC-STRIP-FAULTS)', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = freshGncDraft() as unknown as Record<string, unknown>
    // Author non-null sentinel values on every fault holder so the
    // strip is exercised on the same shape the wizard's Live Lab Fault
    // panel would write. Each sentinel uses a non-trivial shape so a
    // regression that silently keeps the key would be caught even if
    // the value were preserved.
    const FAULT_SENTINEL = { armed: true, t_start_s: 5.0 }
    draft.pogoFault = FAULT_SENTINEL
    draft.recontactFault = FAULT_SENTINEL
    draft.plumeImpingementFault = FAULT_SENTINEL
    draft.tumbleFault = FAULT_SENTINEL
    draft.separationFault = FAULT_SENTINEL
    draft.engineFaults = { c1_flameout: FAULT_SENTINEL }
    draft.fcsFault = FAULT_SENTINEL
    draft.commsFault = FAULT_SENTINEL
    draft.powerFault = FAULT_SENTINEL
    draft.environmentFault = FAULT_SENTINEL
    await validateGncConfig(draft as never)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    // Every one of the 10 keys MUST be absent from the wire body.
    // Pydantic's `extra="forbid"` rejects the KEY regardless of value,
    // so present-with-null would not satisfy the contract — the strip
    // must DELETE.
    const FAULT_KEYS = [
      'pogoFault', 'recontactFault', 'plumeImpingementFault',
      'tumbleFault', 'separationFault', 'engineFaults', 'fcsFault',
      'commsFault', 'powerFault', 'environmentFault',
    ] as const
    for (const key of FAULT_KEYS) {
      expect(key in sent, `${key} must be absent from the validate body`).toBe(false)
    }
  })

  // J-FRG / J-NAV-EKF15-STRIP — `frgParams` and the EKF tuning knobs are
  // run-wire-only. `gncMode` is intentionally retained because it selects the
  // server's mode-aware release/readiness contract.
  it('keeps gncMode but strips frgParams + ekf15 nav knobs from the validate body', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = freshGncDraft() as unknown as Record<string, unknown>
    draft.gncMode = 'fused-reserve'
    draft.frgParams = { phases: {}, terminal: { N: 4.5 } }
    const nav = { ...((draft.navigation as Record<string, unknown>) ?? {}) }
    const EKF15_KEYS = [
      'ekf15CovFloorAttRad',
      'ekf15CovFloorGyroBiasRadS',
      'ekf15CovFloorAccelBiasMS2',
      'ekf15VelocityAttitudeAoaTolRad',
      'ekf15VelocityAttitudeMinSpeedMS',
      'ekf15GravityLevelingAccelTolMS2',
      'ekf15GravityLevelingSigmaMS2',
      'ekf15ReacquireAttSigmaRad',
      'ekf15ReacquireGyroBiasSigmaRadS',
      'ekf15ReacquireRejectionAccumThreshold',
      'ekf15ReacquireRejectionDecay',
    ] as const
    for (const key of EKF15_KEYS) nav[key] = 0.01
    draft.navigation = nav
    await validateGncConfig(draft as never)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    expect(sent.gncMode).toBe('fused-reserve')
    expect('frgParams' in sent, 'frgParams must be absent from the validate body').toBe(false)
    const sentNav = (sent.navigation ?? {}) as Record<string, unknown>
    for (const key of EKF15_KEYS) {
      expect(
        key in sentNav,
        `navigation.${key} must be absent from the validate body`,
      ).toBe(false)
    }
  })

  it('strips legacy catalog metadata from the validate body', async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: null,
      errors: [],
      readiness: { isReady: false, gaps: [] },
    })
    const draft = {
      ...freshGncDraft(),
      sourceRocketId: 'Qabthah1',
      recommendedGncStatus: 'pass',
      controlGainTable: { runtime_default: 'static' },
    } as never

    await validateGncConfig(draft)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    expect('sourceRocketId' in sent).toBe(false)
    expect('recommendedGncStatus' in sent).toBe(false)
    expect('controlGainTable' in sent).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// 2. /compile-to-sim
// ---------------------------------------------------------------------------

describe('compileGncConfig', () => {
  it('POSTs and returns the CompileResult body', async () => {
    const fake: CompileResult = {
      summary: ['Nav: ekf15 (Q=15, R=6)'],
      compiled: { 'navigation.backend': 'ekf15' },
    }
    mockPost(fake)
    const out = await compileGncConfig(freshGncDraft())
    expect(out.summary).toContain('Nav: ekf15 (Q=15, R=6)')
    expect(out.compiled['navigation.backend']).toBe('ekf15')
  })

  it('propagates server 422s as rejected promises', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(
      new Error('Request failed with status code 422'),
    )
    await expect(compileGncConfig(freshGncDraft())).rejects.toThrow(/422/)
  })

  // J-GNC-COMPILE-STRIP-PARITY (2026-06-08) — `autothrottle` is a
  // run-wire-only field (consumed by `useSimStore.runSim` → POST
  // /api/runs → `RunRequest.autothrottle`). Pre-fix, `compileGncConfig`
  // sent the GNC draft VERBATIM (no strip), so pressing "Sign" on
  // Page 3.7 surfaced "autothrottle — Extra inputs are not permitted"
  // from the `GncConfig` StrictModel — the EXACT same drift the
  // `/validate` strip was designed to prevent, just on a different
  // button. The fix uses the same shared projection (`stripNavigation
  // RunWireFields`) so both committed entry points are bit-equivalent
  // (Rule #23). This regression test pins the strip on the Sign path.
  it('strips autothrottle from the compile body (J-GNC-COMPILE-STRIP-PARITY)', async () => {
    const spy = mockPost<CompileResult>({
      summary: ['Nav: ekf15'],
      compiled: {},
    })
    const draft = freshGncDraft()
    draft.autothrottle = {
      enabled: true,
      targetMach: 0.85,
      kp: 2.0,
      ki: 0.5,
    }
    await compileGncConfig(draft)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    // The key MUST be absent — Pydantic's `extra="forbid"` rejects
    // present-with-null too (J-ATH-STRIP-DELETE-NOT-NULL 2026-06-08).
    expect('autothrottle' in sent).toBe(false)
  })

  it('uses the strict control projection for catalog forks on compile/sign', async () => {
    const spy = mockPost<CompileResult>({ summary: [], compiled: {} })
    const draft = normalizeGncDraftForStore({
      control: {
        backend: 'pid-cascade',
        gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
        params: {
          alt_hold_kp_per_qbar: 0.2,
          alt_hold_direct_fin_output: true,
        },
      },
    })

    await compileGncConfig(draft)
    const sent = spy.mock.calls[0][1] as {
      control?: Record<string, unknown>
    }
    expect(sent.control).toStrictEqual({
      backend: 'pid-cascade',
      gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
    })
  })

  // J-GNC-STRIP-FAULTS (2026-06-08) — compile-to-sim mirror of the
  // validate-body strip test above. Same 10 fault holders, same Sign-
  // button hazard (the Sign click hits `/compile-to-sim`, which would
  // otherwise re-surface the same 10 "Extra inputs are not permitted"
  // errors that auto-validate already showed). Rule #23 — both
  // committed entry points share the strip via `stripNavigationRun
  // WireFields`; this test pins that contract on the Sign path.
  it('strips the 10 fault-injection holders from the compile body (J-GNC-STRIP-FAULTS)', async () => {
    const spy = mockPost<CompileResult>({
      summary: ['Nav: ekf15'],
      compiled: {},
    })
    const draft = freshGncDraft() as unknown as Record<string, unknown>
    const FAULT_SENTINEL = { armed: true, t_start_s: 5.0 }
    draft.pogoFault = FAULT_SENTINEL
    draft.recontactFault = FAULT_SENTINEL
    draft.plumeImpingementFault = FAULT_SENTINEL
    draft.tumbleFault = FAULT_SENTINEL
    draft.separationFault = FAULT_SENTINEL
    draft.engineFaults = { c1_flameout: FAULT_SENTINEL }
    draft.fcsFault = FAULT_SENTINEL
    draft.commsFault = FAULT_SENTINEL
    draft.powerFault = FAULT_SENTINEL
    draft.environmentFault = FAULT_SENTINEL
    await compileGncConfig(draft as never)
    const sent = spy.mock.calls[0][1] as Record<string, unknown>
    const FAULT_KEYS = [
      'pogoFault', 'recontactFault', 'plumeImpingementFault',
      'tumbleFault', 'separationFault', 'engineFaults', 'fcsFault',
      'commsFault', 'powerFault', 'environmentFault',
    ] as const
    for (const key of FAULT_KEYS) {
      expect(key in sent, `${key} must be absent from the compile body`).toBe(false)
    }
  })
})

// ---------------------------------------------------------------------------
// 3. /templates
// ---------------------------------------------------------------------------

describe('fetchGncTemplates', () => {
  it('GETs /gnc-config/templates and returns the wrapped list', async () => {
    const fake: TemplatesResponse = {
      templates: [
        {
          name: 'single_stage_tactical',
          title: 'Single-stage tactical',
          description: 'Pitch → Lambert → APN. PID + fins.',
          config: freshGncDraft(),
        },
      ],
    }
    const spy = mockGet(fake)
    const out = await fetchGncTemplates()
    expect(spy).toHaveBeenCalledWith('/gnc-config/templates')
    expect(out.templates).toHaveLength(1)
    expect(out.templates[0].name).toBe('single_stage_tactical')
  })
})

// ---------------------------------------------------------------------------
// 4. useGncStore — server validation integration
// ---------------------------------------------------------------------------

describe('useGncStore.validate()', () => {
  it('stashes the server response in lastValidation', async () => {
    const fake: ValidateResult = {
      valid: true,
      config: freshGncDraft(),
      errors: [],
      readiness: { isReady: true, gaps: [] },
    }
    mockPost(fake)
    const gnc = useGncStore()
    await gnc.validate()
    expect(gnc.lastValidation).toStrictEqual(fake)
    expect(gnc.validationError).toBeNull()
    expect(gnc.isReady).toBe(true)
  })

  it('captures network errors via validationError without throwing', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('ECONNREFUSED'))
    const gnc = useGncStore()
    const result = await gnc.validate()
    expect(result).toBeNull()
    expect(gnc.validationError).toMatch(/ECONNREFUSED/)
    expect(gnc.lastValidation).toBeNull()
  })

  it("revalidates with the latest flight-horizon context", async () => {
    const spy = mockPost<ValidateResult>({
      valid: true,
      config: freshGncDraft(),
      errors: [],
      warnings: [],
      readiness: { isReady: true, gaps: [] },
    });
    const gnc = useGncStore();
    gnc.setValidationContext({
      expectedFlightEndS: 13.73,
      expectedFlightEndSource: "latest current-run result",
      expectedFlightEndBasis: "closed_loop_current",
    });
    await gnc.validate();
    expect(spy).toHaveBeenLastCalledWith(
      "/gnc-config/validate",
      expect.any(Object),
      {
        params: {
          expected_flight_end_s: 13.73,
          expected_flight_end_source: "latest current-run result",
          expected_flight_end_basis: "closed_loop_current",
        },
      },
    );
  });

  it('falls back to local readiness when no server response has landed', () => {
    const gnc = useGncStore()
    // Empty draft → no sections → not ready locally either.
    expect(gnc.isReady).toBe(false)
    expect(gnc.readinessGaps).toContain('sensors')
    expect(gnc.readinessGaps).toContain('navigation')
  })

  // F-FE-6/7 (J-GNC-STRUCT.1, Rule #49 + #59) — the `errorsForSection` test was
  // removed alongside the getter it covered. A repo-wide grep proved the getter
  // had ZERO production consumers (no Vue component rendered per-section server
  // errors — components surface validation inline via `useGncFieldValidation`
  // and section-level gaps via `readinessGaps`). A store method whose ONLY
  // reach was this test is a Rule #49 ui_orphan; removing both the getter and
  // its now-dead test is the honest closure (a Rule #59 test must guard a LIVE
  // gate — never a deleted API). `readinessGaps` (below) IS production-wired and
  // keeps its coverage.

  it('readinessGaps prefers the server view when available', async () => {
    // Local view: every section null → 5 gaps.
    const gnc = useGncStore()
    expect(gnc.readinessGaps.length).toBe(5)

    // Server view says only navigation missing — even though local says 5.
    mockPost<ValidateResult>({
      valid: true,
      config: freshGncDraft(),
      errors: [],
      readiness: { isReady: false, gaps: ['navigation'] },
    })
    await gnc.validate()
    expect(gnc.readinessGaps).toStrictEqual(['navigation'])
  })

  it('reset() clears lastValidation and validationError', async () => {
    mockPost<ValidateResult>({
      valid: true,
      config: freshGncDraft(),
      errors: [],
      readiness: { isReady: true, gaps: [] },
    })
    const gnc = useGncStore()
    await gnc.validate()
    expect(gnc.lastValidation).not.toBeNull()
    gnc.reset()
    expect(gnc.lastValidation).toBeNull()
    expect(gnc.validationError).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// 4b. useGncStore.applyTemplate() — J-GNC.G3 (Rule #49) Load-template wire
//
// Closes `ui-orphan-gnc-fetchGncTemplates`: the GncFlowView command-strip
// "Load template" picker calls `gnc.applyTemplate(tpl.config)`. The store
// method OVERWRITES the whole draft with the vetted starting point (the
// backend contract — see `server/gnc.py::_build_templates`) so the
// run-wire-only fields the templates never carry (autothrottle, the 10
// fault holders, visitedPages) reset to clean defaults.
// ---------------------------------------------------------------------------

describe('useGncStore.applyTemplate()', () => {
  it('overwrites the whole draft with the template config', () => {
    const gnc = useGncStore()
    // Seed operator state the template overwrite must discard.
    gnc.update({
      autothrottle: { enabled: true, targetMach: 0.8, kp: 2, ki: 0.5 },
      visitedPages: ['sensors', 'navigation'],
    })

    // A vetted template config (the populated GncConfig the server emits).
    const tpl = freshGncDraft() as unknown as Record<string, unknown>
    tpl.navigation = { backend: 'ekf15' }
    tpl.control = { backend: 'pid-cascade' }
    tpl.allocation = { backend: 'fins' }

    gnc.applyTemplate(tpl as never)

    const draft = gnc.draft as unknown as Record<string, unknown>
    expect((draft.navigation as Record<string, unknown>).backend).toBe('ekf15')
    expect((draft.control as Record<string, unknown>).backend).toBe(
      'pid-cascade',
    )
    expect((draft.allocation as Record<string, unknown>).backend).toBe('fins')
    // Run-wire-only operator state reset to fresh defaults (not carried over).
    expect(draft.autothrottle).toBeNull()
    expect(draft.visitedPages).toStrictEqual([])
    // createdAt stamped so the loaded template is a fresh authoring session.
    expect(typeof draft.createdAt).toBe('string')
  })

  it('clears the prior validation verdict so the loaded template re-validates', async () => {
    mockPost<ValidateResult>({
      valid: true,
      config: freshGncDraft(),
      errors: [],
      readiness: { isReady: true, gaps: [] },
    })
    const gnc = useGncStore()
    await gnc.validate()
    expect(gnc.lastValidation).not.toBeNull()

    gnc.applyTemplate(freshGncDraft())
    expect(gnc.lastValidation).toBeNull()
    expect(gnc.validationError).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// 5. useGncStore.load() — whitelist of known GncDraft top-level keys
//
// J-GNC-LOAD-WHITELIST (2026-06-08) — defends the store hydration path
// against stale `localStorage` payloads from older wizard versions that
// authored top-level keys the current `GncDraft` schema no longer
// recognises. Pre-fix the merge was a permissive spread
// (`{ ...freshGncDraft(), ...parsed }`) so unknown keys (e.g. `pageRoute`,
// `recentlyEdited` from old router / editor-history scaffolding —
// `grep` confirms ZERO references in the codebase today) survived the
// load and reached the server's `GncConfig` validator (StrictModel,
// `extra="forbid"`), tripping HTTP 422 with "Extra inputs are not
// permitted" and jamming the Page 3.7 release-gate with bait noise
// the operator could not deterministically clear. Rule #14 cross-
// language schema parity — F10 drift class. Rule #15 root-cause:
// whitelist scales by construction, deny-list per stale key does not.
// ---------------------------------------------------------------------------

describe('useGncStore.load() — stale-key whitelist (J-GNC-LOAD-WHITELIST)', () => {
  it('drops unknown top-level keys silently (e.g. pageRoute / recentlyEdited)', () => {
    if (typeof localStorage === 'undefined') return
    // Simulate a payload from an older wizard build that carried router /
    // editor-history fields no longer in the GncDraft schema.
    const fresh = freshGncDraft() as unknown as Record<string, unknown>
    const stale = {
      ...fresh,
      pageRoute: '/stage/gnc/page-3-3',
      recentlyEdited: ['guidance', 'control', 'navigation'],
      anotherUnknownKey: { foo: 'bar' },
    }
    localStorage.setItem('jihad.gnc.draft.v3', JSON.stringify(stale))

    // A fresh Pinia instance triggers `load()` on the first `useGncStore()`.
    setActivePinia(createPinia())
    const gnc = useGncStore()
    const draft = gnc.draft as unknown as Record<string, unknown>

    expect(draft.pageRoute).toBeUndefined()
    expect(draft.recentlyEdited).toBeUndefined()
    expect(draft.anotherUnknownKey).toBeUndefined()
  })

  it('preserves every known top-level key (no accidental shrink)', () => {
    if (typeof localStorage === 'undefined') return
    const fresh = freshGncDraft() as unknown as Record<string, unknown>
    // Author at least one canonical key so the test catches a regression
    // where the whitelist accidentally rejects a legitimate field.
    const persisted = {
      ...fresh,
      autothrottle: { enabled: true, targetMach: 0.8, kp: 2.0, ki: 0.5 },
    }
    localStorage.setItem('jihad.gnc.draft.v3', JSON.stringify(persisted))

    setActivePinia(createPinia())
    const gnc = useGncStore()
    const draft = gnc.draft as unknown as Record<string, unknown>

    // Every key the fresh template publishes MUST survive the load.
    for (const key of Object.keys(fresh)) {
      expect(draft).toHaveProperty(key)
    }
    // And the persisted autothrottle wins over the fresh default.
    expect(draft.autothrottle).toMatchObject({
      enabled: true,
      targetMach: 0.8,
    })
  })

  it('returns a fresh draft when localStorage is empty (no crash, no junk)', () => {
    if (typeof localStorage === 'undefined') return
    localStorage.removeItem('jihad.gnc.draft.v3')
    setActivePinia(createPinia())
    const gnc = useGncStore()
    const fresh = freshGncDraft() as unknown as Record<string, unknown>
    const draft = gnc.draft as unknown as Record<string, unknown>
    // Every key matches the fresh template (no extras, no missing).
    expect(new Set(Object.keys(draft))).toStrictEqual(new Set(Object.keys(fresh)))
  })
})
