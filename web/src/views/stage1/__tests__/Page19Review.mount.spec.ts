// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 1.9 Review — mount-level tests (Rule #5 + Rule #31 deep inspection).
//
// Covers the gaps identified in the J-R7.31 Page 1.9 audit:
//
//   Finding #2  — inject(designFeedbackKey) resolves at runtime, not just
//                 in a source-grep. A mounted Page19Review under a provider
//                 that supplies the key MUST read from the injected instance,
//                 not spawn a second WASM load.
//   Finding #9  — catalog fetch failure surfaces a visible warning banner
//                 instead of silently setting componentCatalog=[].
//   Finding #11 — readiness banners split blocking vs advisory correctly;
//                 sign-error path renders the backend reason verbatim.
//
// Pattern follows Page13Stages.mount.spec.ts (J-R7.7.5.24 founding mount).
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #5 + Rule #31 + Rule #13 + Rule #30
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref, readonly } from 'vue'

import Page19Review from '@/views/stage1/Page19Review.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useScenarioStore } from '@/stores/useScenarioStore'
import {
  designFeedbackKey,
  type DesignFeedback,
} from '@/lib/wasm/useDesignFeedback'
import {
  staticStabilityAuthorityKey,
  type ResolvedStaticStability,
} from '@/composers/staticStabilityAuthority'
import { useI18n } from '@/i18n/useI18n'

// ---------------------------------------------------------------------------
// Mock heavy dependencies so the mount stays fast + deterministic.
// ---------------------------------------------------------------------------

// WASM composables — return inert values so the WASM module never loads.
vi.mock('@/composers/controlAuthority', () => ({
  // vi.fn so individual tests can override the return (e.g. the
  // "awaiting servo" case needs a non-null result with a hinge moment).
  // Default null keeps the control-authority + actuator cards hidden.
  evaluateControlAuthorityForDraftSync: vi.fn(() => null),
  warmUpControlAuthority: () => {},
}))
// J-ACTUATOR-STAGE-MOVE (2026-05-30) — the actuator-sizing chain (catalog
// fetch + sizing/awaiting cards) was removed from the vehicle review; fin
// servos are configured in GNC (Stage 3.5) + picked at Stage 6, not here.
// `@/composers/actuatorSizing` + `@/api/components` are no longer imported
// by Page19Review, so their mocks (and the tests that drove them) are gone.
vi.mock('@/composers/qEnvelope', () => ({
  evaluateQEnvelopeSync: () => null,
  qClassDescription: () => '',
  qClassLabel: () => '',
  qVerdictLabel: () => '',
  warmUpQEnvelope: () => {},
  QEnvelopeVerdict: { Safe: 0, Marginal: 1, Danger: 2, NotEvaluated: 3 },
  StructuralClass: { Hobby: 0 },
  STRUCTURAL_CLASSES: [0],
}))
vi.mock('@/composers/couplingRules', () => ({
  evaluateCouplingsSync: () => [],
  warmUpCouplingRules: () => {},
}))
vi.mock('@/api/templateValidator', () => ({
  validateTemplate: vi.fn(),
}))
vi.mock('@/composables/useStructuralClassPreference', () => ({
  useStructuralClassPreference: () => ref(0),
}))

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeMockFeedback(
  overrides: Partial<DesignFeedback> = {},
): DesignFeedback {
  return {
    staticMarginFull: readonly(ref(null)),
    staticMarginDry: readonly(ref(null)),
    twRatioLiftoff: readonly(ref(null)),
    twRatioBurnout: readonly(ref(null)),
    ballistic: readonly(ref(null)),
    trimLd: readonly(ref(null)),
    launchAngleDeg: readonly(ref(90)),
    isReady: readonly(ref(false)),
    update: vi.fn(),
    ...overrides,
  }
}

function makeFeedbackWithResults(
  fullMarginCal = 2.17,
  dryMarginCal = 2.39,
): DesignFeedback {
  return makeMockFeedback({
    isReady: readonly(ref(true)),
    staticMarginFull: readonly(
      ref({
        static_margin_calibers: fullMarginCal,
        x_cp_m_from_nose: 0.514,
        x_cg_m_from_nose: 0.372,
        d_ref_m: 0.065,
        CN_alpha_total_per_rad: 12.5,
      } as any),
    ),
    staticMarginDry: readonly(
      ref({
        static_margin_calibers: dryMarginCal,
        x_cp_m_from_nose: 0.52,
        x_cg_m_from_nose: 0.365,
        d_ref_m: 0.065,
        CN_alpha_total_per_rad: 11.8,
      } as any),
    ),
  })
}

function seedMinimalDraft() {
  const v = useVehicleStore()
  v.draft.name = 'TestRocket'
  v.draft.family = 'single_stage_tactical'
  v.draft.missionClass = 'single-stage'
  v.draft.frame = {
    length_m: 1.06,
    diameter_m: 0.13,
    finenessRatio: 8.15,
    wallThicknessMm: 2.0,
  } as any
  v.draft.stages = [
    {
      index: 0,
      name: 'Booster',
      finConfig: 'cruciform',
      finCount: 4,
      finLocation: 'tail',
      propulsion: {
        name: 'Booster',
        kind: 'solid',
        dry_mass_kg: 50,
        propellant_mass_kg: 25,
        solid: {
          nominal_thrust_N: 6000,
          isp_s: 245,
          burn_time_s: 10,
        },
      },
    } as any,
  ]
  v.draft.massProperties = {
    wet: { mass_kg: 75, cg_x_m: 0.53, inertia_kgm2: [1, 10, 10] },
    dry: { mass_kg: 50, cg_x_m: 0.5, inertia_kgm2: [0.8, 8, 8] },
  }
  v.draft.aerodynamics = { preset: 'tactical-tail' } as any
  v.draft.thermal = {} as any
}

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  useI18n().setLocale('en')
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountPage(
  feedback?: DesignFeedback,
  stubs?: Record<string, any>,
  resolvedStability?: ResolvedStaticStability,
): VueWrapper {
  const fb = feedback ?? makeMockFeedback()
  return mount(Page19Review, {
    global: {
      provide: {
        [designFeedbackKey as symbol]: fb,
        ...(resolvedStability
          ? {
              [staticStabilityAuthorityKey as symbol]: {
                result: computed(() => resolvedStability),
              },
            }
          : {}),
        wizardSigned: computed(() => false),
        draftDiff: {
          hasModifications: ref(false),
          count: ref(0),
          entries: ref([]),
        },
      },
      stubs: {
        ApprovalGate: {
          name: 'ApprovalGate',
          template: '<div data-testid="approval-gate-stub" />',
          props: {
            stageId: { type: String, required: true },
            payload: { type: Object, required: true },
            pageNumber: { type: String, required: true },
            summary: { type: String, required: true },
            serverSign: { type: Function, required: false, default: undefined },
            serverOwnsApproval: { type: Boolean, default: false },
          },
        },
        WizardPageHeader: {
          name: 'WizardPageHeader',
          template: '<div data-testid="page-header-stub"><slot /></div>',
          props: ['page', 'title'],
        },
        EstimateBadge: {
          name: 'EstimateBadge',
          template: '<span data-testid="estimate-badge" />',
          props: ['label', 'budgetPct', 'truthSource'],
        },
        ...stubs,
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

// ---------------------------------------------------------------------------
// Finding #2 — inject(designFeedbackKey) resolves at runtime
// ---------------------------------------------------------------------------
describe('Finding #2 — shared designFeedback inject (Rule #30 + Rule #23)', () => {
  it('uses the injected feedback instance, not a local fallback', async () => {
    seedMinimalDraft()
    const fb = makeFeedbackWithResults()
    wrapper = mountPage(fb)
    await flush(wrapper)

    // The injected feedback has isReady=true + static margin results.
    // If inject resolved, the card should show numeric SM values,
    // NOT "Computing static margin…".
    const status = wrapper.find('[data-testid="static-margin-status"]')
    expect(status.exists()).toBe(true)
    expect(status.text()).not.toContain('Computing')
    expect(status.text()).not.toContain('Awaiting')
    // The card should show the numeric traffic-light label.
    expect(status.text()).toContain('stability')
  })

  it('does NOT call feedback.update() when injected (layout is the sole driver)', async () => {
    seedMinimalDraft()
    const fb = makeFeedbackWithResults()
    wrapper = mountPage(fb)
    await flush(wrapper)

    expect(fb.update).not.toHaveBeenCalled()
  })

  it('shows SM values when feedback is ready', async () => {
    seedMinimalDraft()
    const fb = makeFeedbackWithResults()
    wrapper = mountPage(fb)
    await flush(wrapper)

    const fullCal = wrapper.find('[data-testid="sm-full-cal"]')
    expect(fullCal.exists()).toBe(true)
    expect(fullCal.text()).toContain('2.17')

    const dryCal = wrapper.find('[data-testid="sm-dry-cal"]')
    expect(dryCal.exists()).toBe(true)
    expect(dryCal.text()).toContain('2.39')
  })

  it('renders SAIER catalog aero CP/CG/SM atomically instead of live draft values', async () => {
    seedMinimalDraft()
    const live = makeFeedbackWithResults(-7.0, -5.37)
    wrapper = mountPage(live, undefined, {
      source: 'catalog-aero',
      criticalMach: 5,
      aeroTable: 'aero_coeffs.csv',
      momentReferencePointM: 3.087,
      full: {
        CN_alpha_total_per_rad: 5.369187,
        x_cp_m_from_nose: 3.335387,
        x_cg_m_from_nose: 3.337,
        static_margin_calibers: -0.004969,
        d_ref_m: 0.3245,
      },
      dry: {
        CN_alpha_total_per_rad: 5.369187,
        x_cp_m_from_nose: 3.335387,
        x_cg_m_from_nose: 2.808,
        static_margin_calibers: 1.625231,
        d_ref_m: 0.3245,
      },
    })
    await flush(wrapper)

    expect(
      wrapper
        .get('[data-testid="static-margin-card"]')
        .attributes('data-stability-source'),
    ).toBe('catalog-aero')
    expect(wrapper.get('[data-testid="sm-full-cal"]').text()).toContain('-0.005')
    expect(wrapper.get('[data-testid="sm-dry-cal"]').text()).toContain('1.63')
    expect(
      wrapper.get('[data-testid="static-margin-source"]').text(),
    ).toContain('Mach 5.000')
    expect(wrapper.text()).toContain('CP: 3.335 m from nose')
    expect(wrapper.text()).not.toContain('-7.00')
    expect(wrapper.find('[data-testid="estimate-badge"]').exists()).toBe(false)
  })

  it('classifies the displayed +5.84 cal value as over-stable, never unstable', async () => {
    seedMinimalDraft()
    wrapper = mountPage(makeFeedbackWithResults(5.84, 7.47))
    await flush(wrapper)

    const status = wrapper.get('[data-testid="static-margin-status"]')
    expect(wrapper.get('[data-testid="sm-full-cal"]').text()).toContain('5.84')
    expect(status.text()).toContain('Over-stable')
    expect(status.text()).not.toContain('Unstable')
  })

  it('labels a small positive margin as marginal rather than a tumble condition', async () => {
    seedMinimalDraft()
    wrapper = mountPage(makeFeedbackWithResults(0.5, 1.4))
    await flush(wrapper)

    const status = wrapper.get('[data-testid="static-margin-status"]')
    expect(status.text()).toContain('Marginal')
    expect(status.text()).not.toContain('tumble')
  })
})

// J-ACTUATOR-STAGE-MOVE (2026-05-30) — the "Finding #9 catalog fetch error"
// tests were removed: the component catalog is no longer fetched on the
// vehicle review (the actuator-sizing chain moved to GNC/Stage 6). The
// actuator catalog/banner is verified at the stages that own it.

// ---------------------------------------------------------------------------
// Finding #11 — readiness banners (blocking vs advisory)
// ---------------------------------------------------------------------------
describe('Finding #11 — readiness banners (Rule #3 backend mirror)', () => {
  it('shows blocking banner when required fields are missing', async () => {
    const v = useVehicleStore()
    // Leave name empty — this is a blocking gap.
    v.draft.name = ''
    v.draft.family = null
    v.draft.missionClass = null
    v.draft.frame = null
    v.draft.stages = []

    wrapper = mountPage()
    await flush(wrapper)

    const blocking = wrapper.find('[data-testid="readiness-blocking-banner"]')
    expect(blocking.exists()).toBe(true)
    expect(blocking.text()).toContain('Signing will be rejected')
  })

  it('blocks when executable mass/aero/TPS fields are missing', async () => {
    const v = useVehicleStore()
    v.draft.name = 'TestRocket'
    v.draft.family = 'single_stage_tactical'
    v.draft.missionClass = 'two-stage'
    v.draft.frame = {
      length_m: 1.0,
      diameter_m: 0.13,
      finenessRatio: 7.7,
      wallThicknessMm: 2.0,
    } as any
    v.draft.stages = [
      {
        index: 0,
        name: 'Booster',
        finConfig: 'cruciform',
        finCount: 4,
        finLocation: 'tail',
        propulsion: { type: 'solid', thrust_N: 500, burn_time_s: 3 },
        massProperties: null,
        aerodynamics: null,
        thermal: null,
      } as any,
      {
        index: 1,
        name: 'Sustainer',
        finConfig: 'cruciform',
        finCount: 4,
        finLocation: 'tail',
        propulsion: { type: 'solid', thrust_N: 200, burn_time_s: 5 },
        massProperties: null,
        aerodynamics: null,
        thermal: null,
      } as any,
    ]

    wrapper = mountPage()
    await flush(wrapper)

    const blocking = wrapper.find('[data-testid="readiness-blocking-banner"]')
    const advisory = wrapper.find('[data-testid="readiness-advisory-banner"]')
    expect(blocking.exists()).toBe(true)
    expect(blocking.text()).toContain('Signing will be rejected')
    expect(advisory.exists()).toBe(false)
  })

  it('shows neither banner when all rows pass', async () => {
    seedMinimalDraft()

    wrapper = mountPage()
    await flush(wrapper)

    const blocking = wrapper.find('[data-testid="readiness-blocking-banner"]')
    const advisory = wrapper.find('[data-testid="readiness-advisory-banner"]')
    expect(blocking.exists()).toBe(false)
    expect(advisory.exists()).toBe(false)
  })

  it('localizes readiness rows in Arabic', async () => {
    useI18n().setLocale('ar')
    seedMinimalDraft()

    wrapper = mountPage()
    await flush(wrapper)

    const text = wrapper.text()
    expect(text).toContain('الاسم محدَّد')
    expect(text).toContain('الهيكل محدَّد')
    expect(text).not.toContain('Name set')
    expect(text).not.toContain('Frame defined')
  })
})

describe('J-CAT-SIGNED-BINDING — Page 1.9 sign path', () => {
  it('rebinds the active catalog-customized scenario to the signed VehicleRecord', async () => {
    seedMinimalDraft()
    const vehicle = useVehicleStore()
    const scenario = useScenarioStore()
    // The production sign path only rebinds explicit catalog forks. The
    // mocked `signDraftServer` below bypasses the store method that normally
    // preserves this lineage, so seed it on the fixture itself.
    vehicle.variantOfRocketId = 'Qabthah1'
    scenario.currentScenarioId = 'sc-customized'
    scenario.currentScenarioMode = 'catalog-customized'
    scenario.currentScenarioMeta = {
      id: 'sc-customized',
      name: 'Qabthah1 catalog scenario',
      notes: '',
      createdAt: '2026-07-05T00:00:00Z',
      updatedAt: '2026-07-05T00:00:00Z',
      lastRunId: null,
      kind: 'catalog-customized',
      sourceRocketId: 'Qabthah1',
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: {
        ok: false,
        gaps: ['missing-catalog-input: recommended_mission.launch.site'],
      },
    }
    vi.spyOn(vehicle, 'signDraftServer').mockResolvedValue({
      id: 'veh-signed-fork',
      ownerActor: 'operator',
      draft: vehicle.draft,
      version: 2,
      parentVehicleId: null,
      variantOfRocketId: 'Qabthah1',
      signedAt: '2026-07-05T00:00:00Z',
      signedBy: 'operator',
      signedHash: 'deadbeef',
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    })

    wrapper = mountPage()
    const gate = wrapper.findComponent({ name: 'ApprovalGate' })
    expect(gate.props('serverOwnsApproval')).toBe(true)
    const serverSign = gate.props('serverSign') as (
      summary: string,
    ) => Promise<{ ok: boolean; hash?: string }>

    await expect(serverSign('seal fork')).resolves.toEqual({
      ok: true,
      hash: 'deadbeef',
    })
    expect(scenario.currentScenarioMeta?.sourceVehicleId).toBe(
      'veh-signed-fork',
    )
    expect(scenario.currentScenarioMeta?.sourceRocketId).toBeNull()
    expect(scenario.currentScenarioMeta?.catalogCompleteness).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// Static margin pending reasons (Finding #1 closure — F4)
// ---------------------------------------------------------------------------
describe('Static margin pending reasons (Rule #13 fail-loud)', () => {
  it('shows "Awaiting frame" when no frame geometry', async () => {
    const v = useVehicleStore()
    v.draft.name = 'TestRocket'
    v.draft.family = 'single_stage_tactical'
    v.draft.missionClass = 'single-stage'
    v.draft.frame = null
    v.draft.stages = [
      {
        index: 0,
        name: 'B',
        finConfig: 'cruciform',
        finCount: 4,
        finLocation: 'tail',
      } as any,
    ]

    wrapper = mountPage()
    await flush(wrapper)

    const status = wrapper.find('[data-testid="static-margin-status"]')
    expect(status.exists()).toBe(true)
    expect(status.text()).toContain('Awaiting frame')
  })

  it('shows "Computing…" when frame exists but engine not ready', async () => {
    seedMinimalDraft()
    const fb = makeMockFeedback({ isReady: readonly(ref(false)) })
    wrapper = mountPage(fb)
    await flush(wrapper)

    const status = wrapper.find('[data-testid="static-margin-status"]')
    expect(status.exists()).toBe(true)
    expect(status.text()).toContain('Computing')
  })

  it('shows "unavailable" when engine is ready but no result', async () => {
    seedMinimalDraft()
    const fb = makeMockFeedback({ isReady: readonly(ref(true)) })
    wrapper = mountPage(fb)
    await flush(wrapper)

    const status = wrapper.find('[data-testid="static-margin-status"]')
    expect(status.exists()).toBe(true)
    expect(status.text()).toContain('unavailable')
  })
})

// ---------------------------------------------------------------------------
// Actuator sizing removed from the vehicle review (J-ACTUATOR-STAGE-MOVE)
// ---------------------------------------------------------------------------
//
// Fin servos are configured in GNC (Stage 3.5) + picked at Stage 6, not at
// the vehicle stage. The actuator-sizing + awaiting-servo cards no longer
// render on Page 1.9 (the hinge DEMAND stays in the Control Authority card;
// the demand-vs-capability check moved to the hardware stage — Rule #16).
describe('Actuator sizing removed from vehicle review (J-ACTUATOR-STAGE-MOVE)', () => {
  it('renders neither the sizing card nor the awaiting-servo card', async () => {
    seedMinimalDraft()
    const { evaluateControlAuthorityForDraftSync } =
      await import('@/composers/controlAuthority')
    const caMock = vi.mocked(evaluateControlAuthorityForDraftSync)
    // Even with a real hinge demand, no actuator card appears here.
    caMock.mockReturnValue({
      trim_deflection_deg: 3.0,
      trim_deflection_rad: 0.052,
      delta_max_rad: 0.349,
      maneuvering_margin: 0.6,
      n_max_aero_g: 20,
      n_max_actuator_g: 18,
      n_max_achievable_g: 18,
      hinge_moment_Nm: 4.2,
      control_moment_Nm: 30,
      authority_saturated: false,
    } as never)
    try {
      wrapper = mountPage()
      await flush(wrapper)

      expect(
        wrapper.find('[data-testid="actuator-sizing-card"]').exists(),
      ).toBe(false)
      expect(
        wrapper.find('[data-testid="actuator-awaiting-card"]').exists(),
      ).toBe(false)
      expect(wrapper.find('[data-testid="catalog-fetch-error"]').exists()).toBe(
        false,
      )
      // The hinge-moment DEMAND is still visible in the Control Authority card.
      const hinge = wrapper.find('[data-testid="hinge-moment-nm"]')
      expect(hinge.exists()).toBe(true)
      expect(hinge.text()).toContain('4.20')
    } finally {
      caMock.mockReturnValue(null)
    }
  })
})

// ---------------------------------------------------------------------------
// 14-clause check — clause 7 (fin actuators) deferred to GNC (Rule #16)
// ---------------------------------------------------------------------------
//
// Fin servo models are configured on Stage 3.5 + verified at the GNC review
// (Page 3.7), AFTER this Stage-1 vehicle review. `buildTemplateInput` can
// only see the VehicleDraft, so the C++ validator's clause 7 ("fins without
// actuators") always fires here even though the operator configures the
// servo two stages later. The vehicle-stage view drops clause 7 (graded at
// GNC) and surfaces a "deferred to GNC" note instead of a misleading error.
describe('14-clause check — clause 7 deferred to GNC (Rule #16)', () => {
  async function runCheck(w: VueWrapper): Promise<void> {
    const runBtn = w
      .findAll('button')
      .find((b) => b.text().includes('Run C1..C14'))
    expect(runBtn, 'Run C1..C14 button present').toBeTruthy()
    await runBtn!.trigger('click')
    await flush(w)
    await new Promise((r) => setTimeout(r, 10))
    await flush(w)
  }

  it('drops the C7 actuator error + shows the deferred note (C7 was the only error → PASS)', async () => {
    seedMinimalDraft() // finCount=4, no actuators → C7 would fire server-side
    const { validateTemplate } = await import('@/api/templateValidator')
    vi.mocked(validateTemplate).mockResolvedValueOnce({
      valid: false,
      error_count: 1,
      warning_count: 1,
      info_count: 1,
      results: [
        {
          clause_id: 7,
          severity: 'error',
          code: 'C7_FINS_WITHOUT_ACTUATORS',
          message: 'fin_count = 4 but no actuators declared',
        },
        {
          clause_id: 5,
          severity: 'warning',
          code: 'C5_XCP_UNSET',
          message: 'xcp not provided',
        },
        { clause_id: 1, severity: 'info', code: 'C1_OK', message: 'schema ok' },
      ],
    } as never)

    wrapper = mountPage()
    await flush(wrapper)
    await runCheck(wrapper)

    const body = wrapper.text()
    // C7 must NOT surface as an error at the vehicle stage.
    expect(body).not.toContain('C7_FINS_WITHOUT_ACTUATORS')
    expect(body).not.toContain('fin_count = 4 but no actuators')
    // The deferred note explains where it moved.
    const note = wrapper.find('[data-testid="actuator-clause-deferred-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('Stage 3')
    // The non-actuator C5 warning still surfaces (only C7 is deferred).
    expect(body).toContain('C5_XCP_UNSET')
    // C7 was the only error → the graded verdict is PASS.
    expect(body).toContain('PASS')
    // Graded clause count drops clause 7 (3 server clauses → 2 graded).
    expect(body).toContain('2 clauses')
  })

  it('keeps a real non-actuator error AND defers C7 together', async () => {
    seedMinimalDraft()
    const { validateTemplate } = await import('@/api/templateValidator')
    vi.mocked(validateTemplate).mockResolvedValueOnce({
      valid: false,
      error_count: 2,
      warning_count: 0,
      info_count: 0,
      results: [
        {
          clause_id: 7,
          severity: 'error',
          code: 'C7_FINS_WITHOUT_ACTUATORS',
          message: 'fin_count = 4 but no actuators declared',
        },
        {
          clause_id: 2,
          severity: 'error',
          code: 'C2_MASS_BALANCE',
          message: 'dry mass exceeds wet mass',
        },
      ],
    } as never)

    wrapper = mountPage()
    await flush(wrapper)
    await runCheck(wrapper)

    const body = wrapper.text()
    // The real mass error still blocks; C7 is deferred.
    expect(body).toContain('C2_MASS_BALANCE')
    expect(body).not.toContain('C7_FINS_WITHOUT_ACTUATORS')
    expect(body).toContain('1 error') // only the non-actuator error counts
    expect(
      wrapper.find('[data-testid="actuator-clause-deferred-note"]').exists(),
    ).toBe(true)
  })

  it('shows no deferred note when clause 7 passes (severity info)', async () => {
    seedMinimalDraft()
    const { validateTemplate } = await import('@/api/templateValidator')
    vi.mocked(validateTemplate).mockResolvedValueOnce({
      valid: true,
      error_count: 0,
      warning_count: 0,
      info_count: 2,
      results: [
        {
          clause_id: 7,
          severity: 'info',
          code: 'C7_OK',
          message: 'actuators ok',
        },
        { clause_id: 1, severity: 'info', code: 'C1_OK', message: 'schema ok' },
      ],
    } as never)

    wrapper = mountPage()
    await flush(wrapper)
    await runCheck(wrapper)

    expect(
      wrapper.find('[data-testid="actuator-clause-deferred-note"]').exists(),
    ).toBe(false)
    expect(wrapper.text()).toContain('PASS')
  })

  it('removes a green clause report as soon as the graded vehicle input changes', async () => {
    seedMinimalDraft()
    const { validateTemplate } = await import('@/api/templateValidator')
    vi.mocked(validateTemplate).mockResolvedValueOnce({
      valid: true,
      error_count: 0,
      warning_count: 0,
      info_count: 1,
      results: [
        { clause_id: 1, severity: 'info', code: 'C1_OK', message: 'schema ok' },
      ],
    } as never)
    wrapper = mountPage()
    await flush(wrapper)
    await runCheck(wrapper)
    expect(wrapper.find('[data-testid="vehicle-template-report"]').exists()).toBe(true)

    const vehicle = useVehicleStore()
    vehicle.update({
      frame: { ...vehicle.draft.frame!, diameter_m: 0.25 },
    })
    await flush(wrapper)
    expect(wrapper.find('[data-testid="vehicle-template-report"]').exists()).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// YAML provenance label
// ---------------------------------------------------------------------------
describe('YAML preview provenance (Rule #13 + Rule #15)', () => {
  it('shows "preview of the draft" when unsigned', async () => {
    seedMinimalDraft()
    wrapper = mountPage()
    await flush(wrapper)

    const note = wrapper.find('[data-testid="yaml-provenance-note"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('preview of the draft')
    expect(note.text()).toContain('sealed truth is the server record')
  })
})
