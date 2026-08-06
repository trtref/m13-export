// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Finding 2 closure (Rule #34 — Approximation Fidelity Contract). The six
// "Design constraints" badges paint red/green/amber verdicts (ConstraintBadge
// status bands) from design-time estimates — static margin via
// `static_margin_barrowman` (±15%) and T/W · range · max-Q via
// `ballistic_estimator_3dof` (±5%), both `advisory_only` in
// docs/system/APPROXIMATION_REGISTRY.yaml. Rule #34 forbids an advisory
// estimate driving a decision surface (red/green verdict) without rendering it
// "as estimate advisory only", so the panel MUST carry an EstimateBadge. This
// guard locks that marker on the registered consumer file so the scheduled
// `tools/check_estimate_labeling.py` gate has a stable target and the label
// cannot silently regress.
//
// F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) — the overlay now
// optionally accepts a `missionEnvelope` prop and forwards per-metric
// truth contexts (T/W liftoff, Range) to the matching ConstraintBadge
// children. The disclosure surfaces the cached 6-DoF envelope value
// alongside the design-time estimate so the operator sees BOTH
// numbers + the scenario gap (peak vs nominal for T/W; optimal-loft
// vs rocket-data Range). The pre-F-5 behaviour stays byte-identical
// when `missionEnvelope` is omitted.
//
// @req SR-UX-045 Rule #34
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'

import ConstraintBadgeOverlay from '../ConstraintBadgeOverlay.vue'
import type { DesignFeedback } from '@/lib/wasm/useDesignFeedback'
import type { RocketProperties } from '@/api/rockets'
import { useI18n } from '@/i18n/useI18n'

beforeEach(() => useI18n().setLocale('en'))
afterEach(() => useI18n().setLocale('en'))

// Minimal DesignFeedback stub — the EstimateBadge renders unconditionally, so
// the badge values are irrelevant to this contract; null refs keep every
// ConstraintBadge in its "loading" state without booting WASM.
function stubFeedback(): DesignFeedback {
  return {
    staticMarginFull: ref(null),
    staticMarginDry: ref(null),
    twRatioLiftoff: ref(7.5), // surfaces the T/W badge as numeric so the
    //                           per-metric tooltip has both an estimate
    //                           AND a truth chunk to render.
    twRatioBurnout: ref(null),
    ballistic: ref({
      apogee_m: 2500,
      burnout_speed_mps: 220,
      max_q_pa: 50_000,
      max_g: 4.2,
      max_mach: 0.95,
      flight_time_s: 6.0,
    }),
    // J-F-G.1 (2026-06-05) — derived trim L/D. `null` exercises the
    // data-only mission-envelope fallback used when the WASM trim-L/D
    // value is not available yet.
    trimLd: ref(null),
    launchAngleDeg: ref(5),
    isReady: ref(true),
    update: () => {},
  } as unknown as DesignFeedback
}

// Qabthah1-class envelope fixture — used as the F-5 founding exemplar
// throughout the disclosure tests so the numbers in the tooltip are
// the real audit numbers, not synthetic values.
const QABTHAH1_ENVELOPE: NonNullable<RocketProperties['mission_envelope']> = {
  status: 'derived',
  allowed_regimes: ['strike', 'intercept'],
  launch_modes: ['ground'],
  air_launch_regime: null,
  air_launch_guidance: null,
  max_range_m: 4513.5,
  max_altitude_m: 2677.7,
  release_altitude_m: null,
  release_speed_mps: null,
  thrust_to_weight: 8.046,
}

describe('ConstraintBadgeOverlay — Rule #34 estimate labeling (Finding 2)', () => {
  it('renders a single EstimateBadge so the red/green verdicts read as design-time', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: null,
        burnTimeS: 5,
      },
    })
    const badges = w.findAll('[data-testid="estimate-badge"]')
    expect(badges).toHaveLength(1)
    expect(badges[0].text()).toContain('design-time')
  })

  it('still renders the six constraint badges under the estimate marker', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: null,
        burnTimeS: 5,
      },
    })
    // The estimate label must accompany the verdict grid, not replace it.
    expect(w.find('[data-testid="constraint-badge-overlay"]').exists()).toBe(true)
    expect(w.findAllComponents({ name: 'ConstraintBadge' }).length).toBeGreaterThanOrEqual(6)
  })

  it('renders natural Arabic labels without Latin letter-spacing', () => {
    useI18n().setLocale('ar')
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        burnTimeS: 5,
        missionEnvelope: {
          ...QABTHAH1_ENVELOPE,
          optimal_range_loft_deg: 55,
        } as unknown as RocketProperties['mission_envelope'],
      },
    })

    expect(w.text()).toContain('قيود التصميم')
    expect(w.text()).toContain('الهامش الساكن')
    expect(w.text()).toContain('نسبة الدفع إلى الوزن عند الإقلاع')
    expect(w.text()).toContain('نسبة الطول إلى القطر')
    expect(w.text()).toContain('زمن الاحتراق')
    expect(w.text()).toContain('زاوية الإطلاق المثلى 55°')
    expect(w.find('[data-metric="static_margin"]').text()).toContain('عيار')
    expect(w.find('[data-metric="range"]').text()).toContain('كم')
    expect(w.find('[data-metric="burn_time"]').text()).toContain('ث')
    expect(w.text()).not.toContain('Design constraints')
    expect(w.text()).not.toContain('Fineness')
    expect(w.text()).not.toContain('Burn time')
    const finenessLabel = w.find('[data-metric="fineness"] > div')
    expect(finenessLabel.classes()).toContain('tracking-normal')
    expect(finenessLabel.classes()).not.toContain('tracking-[0.14em]')
  })
})

describe('ConstraintBadgeOverlay — F-5 truth-vs-estimate disclosure', () => {
  it('pre-F-5 (no missionEnvelope) keeps the legacy EstimateBadge tooltip', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        // missionEnvelope omitted on purpose — drafts from scratch.
      },
    })
    const panelBadge = w.find('[data-testid="estimate-badge"]')
    expect(panelBadge.exists()).toBe(true)
    expect(panelBadge.attributes('data-has-truth-value')).toBe('false')
    const title = panelBadge.attributes('title') ?? ''
    expect(title).toContain('6-DoF mission envelope is authoritative for flight clearance')
  })

  it('surfaces a per-metric truth-line on T/W when the envelope is wired', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        missionEnvelope: QABTHAH1_ENVELOPE,
      },
    })
    const tw = w.find('[data-metric="tw_liftoff"]')
    expect(tw.exists()).toBe(true)
    expect(tw.attributes('data-has-truth-context')).toBe('true')
    const truthLine = tw.find('[data-testid="constraint-badge-truth-line"]')
    expect(truthLine.exists()).toBe(true)
    // The Qabthah1 envelope value (8.046 → "8.05") renders inline so the
    // operator sees both numbers WITHOUT having to hover.
    expect(truthLine.text()).toContain('8.05')
    expect(truthLine.text()).toContain('peak at liftoff')
    // The badge's hover tooltip carries the long-form gap explanation.
    // The tooltip text is "Design-time T/W liftoff (nominal thrust) ≈ ..."
    // — case-sensitive match on the capitalised start so this guard
    // catches a future title rewrite that drops the "Design-time"
    // prefix.
    const tip = tw.attributes('title') ?? ''
    expect(tip).toContain('Design-time')
    expect(tip).toContain('nominal thrust')
    expect(tip).toContain('peak at liftoff')
    expect(tip).toContain('8.05')
    expect(tip).toContain('Both correct under their own assumptions')
  })

  it('surfaces a per-metric truth-line on Range with the optimal-loft scenario', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        // Inject the optional `optimal_range_loft_deg` field so the
        // disclosure says "optimal-loft 55°" instead of the generic
        // "optimal loft". This mirrors the live Qabthah1 envelope.
        missionEnvelope: {
          ...QABTHAH1_ENVELOPE,
          optimal_range_loft_deg: 55,
        } as unknown as RocketProperties['mission_envelope'],
      },
    })
    const rangeBadge = w.find('[data-metric="range"]')
    if (!rangeBadge.exists()) {
      // The fixed rocket-data badge profile includes "range", so this
      // should never miss — fail loud if the profile drifts.
      throw new Error('range badge missing from rocket-data profile')
    }
    expect(rangeBadge.attributes('data-has-truth-context')).toBe('true')
    const truthLine = rangeBadge.find('[data-testid="constraint-badge-truth-line"]')
    expect(truthLine.text()).toContain('4.5')
    expect(truthLine.text()).toContain('km')
    expect(truthLine.text()).toContain('optimal-loft 55°')
    const tip = rangeBadge.attributes('title') ?? ''
    expect(tip).toContain('rocket mission envelope') // estimate scenario
    expect(tip).toContain('optimal-loft 55°') // truth scenario
    expect(tip).toContain('4.5 km')
  })

  it('panel-level EstimateBadge nudges the operator to per-badge tooltips', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        missionEnvelope: QABTHAH1_ENVELOPE,
      },
    })
    const panel = w.find('[data-testid="estimate-badge"]')
    // The panel badge carries a NUDGE rather than a specific scalar
    // (each metric has its own truth scenario — surfacing them all in
    // one panel tooltip would be unreadable). data-has-truth-value
    // is "false" because no numeric truthValue is passed to the
    // panel badge itself; the nudge lives in the aria-label /
    // tooltip text.
    expect(panel.attributes('data-has-truth-value')).toBe('false')
    // Truth-source pointing operator at the envelope card + nudge.
    const aria = panel.attributes('aria-label') ?? ''
    expect(aria).toContain('6-DoF mission envelope')
    expect(aria).toContain('hover each badge for its envelope number')
    // The hover tooltip mirrors the aria copy.
    const title = panel.attributes('title') ?? ''
    expect(title).toContain('6-DoF mission envelope')
    expect(title).toContain('hover each badge for its envelope number')
  })

  it('non-T/W non-Range metrics keep the pre-F-5 single-estimate UI (Rule #38 honest)', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        missionEnvelope: QABTHAH1_ENVELOPE,
      },
    })
    // max_g is in the anti_tank_atgm profile but has no envelope truth
    // source today (Rule #38 honest: don't disclose a number we don't
    // have). The badge must report data-has-truth-context="false".
    const maxG = w.find('[data-metric="max_g"]')
    expect(maxG.exists()).toBe(true)
    expect(maxG.attributes('data-has-truth-context')).toBe('false')
    expect(maxG.find('[data-testid="constraint-badge-truth-line"]').exists()).toBe(false)
  })

  it('envelope with null thrust_to_weight leaves the T/W badge in pre-F-5 mode', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        // Real catalog case: envelope shipped but the tool couldn't
        // measure T/W (e.g. legacy rocket without a thrust curve).
        missionEnvelope: {
          ...QABTHAH1_ENVELOPE,
          thrust_to_weight: null,
        },
      },
    })
    const tw = w.find('[data-metric="tw_liftoff"]')
    expect(tw.attributes('data-has-truth-context')).toBe('false')
  })
})

describe('ConstraintBadgeOverlay — GAP-26 multi-stage liftoff disclosure', () => {
  it('surfaces the liftoff-motor hint when stageCount >= 2', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        burnTimeS: 5,
        stageCount: 2,
      },
    })
    const hint = w.find('[data-testid="constraint-badge-multistage-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('liftoff motor')
  })

  it('hides the liftoff-motor hint for single-stage drafts', () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        burnTimeS: 5,
        stageCount: 1,
      },
    })
    expect(w.find('[data-testid="constraint-badge-multistage-hint"]').exists()).toBe(false)
  })
})

describe('ConstraintBadgeOverlay — family label is ignored', () => {
  it('does not change the bottom badge metrics or verdicts when family prop changes', async () => {
    const w = mount(ConstraintBadgeOverlay, {
      props: {
        feedback: stubFeedback(),
        finenessRatio: 8,
        family: 'anti_tank_atgm',
        burnTimeS: 5,
        missionEnvelope: QABTHAH1_ENVELOPE,
      },
    })

    const snapshot = () =>
      w.findAll('[data-metric]').map((badge) => ({
        metric: badge.attributes('data-metric'),
        status: badge.attributes('data-status'),
        truth: badge.attributes('data-has-truth-context'),
        text: badge.text(),
        title: badge.attributes('title') ?? '',
      }))

    const before = snapshot()
    await w.setProps({ family: 'tactical_ballistic_missile' })

    expect(snapshot()).toEqual(before)
  })
})
