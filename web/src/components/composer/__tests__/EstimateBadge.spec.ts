// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// EstimateBadge — Rule #34 (Approximation Fidelity Contract) UI primitive.
//
// Pins the contract that an advisory-only estimate surface renders a
// greppable, accessible "estimate" marker so the operator never reads a
// design-time approximation as an authoritative result. Founded by the
// F-2 audit closure (Max-Q envelope verdict labelled as estimate).
//
// F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05): the badge now
// optionally surfaces a cached truth-source value alongside the
// design-time estimate so the operator sees BOTH numbers + the
// scenario gap that explains their difference. The existing tests
// stay byte-identical because all new props are optional.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import EstimateBadge, {
  buildEstimateBadgeTitle,
  buildEstimateBadgeAriaLabel,
} from '../EstimateBadge.vue'

describe('EstimateBadge', () => {
  it('renders the canonical estimate marker by default', () => {
    const w = mount(EstimateBadge)
    const el = w.get('[data-testid="estimate-badge"]')
    expect(el.text()).toContain('estimate')
    // The ≈ glyph signals "approximate" to sighted operators.
    expect(el.text()).toContain('≈')
  })

  it('renders the ± error budget when provided', () => {
    const w = mount(EstimateBadge, { props: { budgetPct: 5 } })
    expect(w.text()).toContain('±5%')
  })

  it('omits the ± budget when null (no fabricated precision)', () => {
    const w = mount(EstimateBadge, { props: { budgetPct: null } })
    expect(w.text()).not.toContain('±')
  })

  it('tooltip names the authoritative truth source + budget', () => {
    const w = mount(EstimateBadge, {
      props: { budgetPct: 5, truthSource: '6-DoF simulation' },
    })
    const title = w.get('[data-testid="estimate-badge"]').attributes('title')
    expect(title).toContain('6-DoF simulation')
    expect(title).toContain('authoritative')
    expect(title).toContain('±5%')
  })

  it('exposes an aria-label for screen readers', () => {
    const w = mount(EstimateBadge, { props: { budgetPct: 5 } })
    const aria = w.get('[data-testid="estimate-badge"]').attributes('aria-label')
    expect(aria).toBeTruthy()
    expect(aria).toContain('authoritative')
    // "±" is not screen-reader friendly — spelled out instead.
    expect(aria).toContain('plus or minus 5 percent')
  })

  it('honours a custom label', () => {
    const w = mount(EstimateBadge, { props: { label: 'preview' } })
    expect(w.text()).toContain('preview')
    expect(w.text()).not.toContain('estimate')
  })

  // ───────────────────────── F-5 disclosure tests ─────────────────────────

  describe('F-5 truth-vs-estimate disclosure', () => {
    it('exposes data-has-truth-value="false" by default (backward-compat)', () => {
      const w = mount(EstimateBadge, { props: { budgetPct: 5 } })
      const el = w.get('[data-testid="estimate-badge"]')
      expect(el.attributes('data-has-truth-value')).toBe('false')
      // Tooltip stays on the legacy template — no truth chunks.
      const title = el.attributes('title') ?? ''
      expect(title).toContain('the 6-DoF simulation run is authoritative')
      expect(title).not.toContain('Both correct under their own assumptions')
    })

    it('renders both numbers + scenarios when full F-5 props are supplied', () => {
      const w = mount(EstimateBadge, {
        props: {
          label: 'T/W liftoff',
          budgetPct: 5,
          truthSource: '6-DoF envelope',
          truthValue: 8.046,
          truthScenario: 'peak at liftoff',
          truthDecimals: 2,
          estimateValue: 6.6,
          estimateScenario: 'nominal thrust',
          estimateDecimals: 1,
        },
      })
      const el = w.get('[data-testid="estimate-badge"]')
      expect(el.attributes('data-has-truth-value')).toBe('true')
      const title = el.attributes('title') ?? ''
      // Both numbers visible.
      expect(title).toContain('8.05')
      expect(title).toContain('6.6')
      // Both scenarios visible.
      expect(title).toContain('peak at liftoff')
      expect(title).toContain('nominal thrust')
      // Authoritative source explicit.
      expect(title).toContain('6-DoF envelope')
      expect(title).toContain('authoritative for flight clearance')
    })

    it('surfaces a unit suffix when the metric is not dimensionless', () => {
      const w = mount(EstimateBadge, {
        props: {
          label: 'Range',
          truthSource: '6-DoF envelope',
          truthValue: 4.5135,
          truthUnit: 'km',
          truthScenario: 'optimal-loft 55°',
          truthDecimals: 1,
          estimateValue: 2.9,
          estimateUnit: 'km',
          estimateScenario: 'ATGM @ 5°',
          estimateDecimals: 1,
        },
      })
      const title = w.get('[data-testid="estimate-badge"]').attributes('title') ?? ''
      expect(title).toContain('4.5 km')
      expect(title).toContain('2.9 km')
      expect(title).toContain('optimal-loft 55°')
      expect(title).toContain('ATGM @ 5°')
    })

    it('falls back to truth-only tooltip when estimateValue is omitted', () => {
      const w = mount(EstimateBadge, {
        props: {
          truthValue: 8.046,
          truthScenario: 'peak at liftoff',
          truthDecimals: 2,
        },
      })
      const title = w.get('[data-testid="estimate-badge"]').attributes('title') ?? ''
      expect(title).toContain('8.05')
      expect(title).toContain('peak at liftoff')
      // No "Both correct" copy — there's no estimate scalar to compare with.
      expect(title).not.toContain('Both correct')
      expect(title).toContain('is authoritative')
    })

    it('aria-label spells out the truth + estimate numbers for screen readers', () => {
      const w = mount(EstimateBadge, {
        props: {
          label: 'T/W liftoff',
          budgetPct: 5,
          truthValue: 8.046,
          truthScenario: 'peak at liftoff',
          truthDecimals: 2,
          estimateValue: 6.6,
          estimateScenario: 'nominal thrust',
        },
      })
      const aria = w.get('[data-testid="estimate-badge"]').attributes('aria-label') ?? ''
      expect(aria).toContain('plus or minus 5 percent')
      expect(aria).toContain('approximately 6.6')
      expect(aria).toContain('approximately 8.05')
      expect(aria).toContain('authoritative')
      // ± and ≈ glyphs are NOT screen-reader friendly — they must not
      // leak into the aria string.
      expect(aria).not.toContain('±')
      expect(aria).not.toContain('≈')
    })

    it('treats truthValue=null + no nudge scenario as legacy fallthrough (byte-identical pre-F-5)', () => {
      const w = mount(EstimateBadge, {
        props: {
          truthValue: null,
          // truthScenario omitted on purpose — no nudge string to
          // surface, so the title falls back to the byte-identical
          // pre-F-5 template.
          estimateValue: 6.6,
          estimateScenario: 'should not appear',
        },
      })
      const title = w.get('[data-testid="estimate-badge"]').attributes('title') ?? ''
      expect(title).toBe(
        'Design-time estimate — the 6-DoF simulation run is authoritative.',
      )
      expect(title).not.toContain('should not appear')
    })

    it('surfaces a nudge clause when truthValue=null + truthScenario is supplied (panel-badge pattern)', () => {
      // Used by ConstraintBadgeOverlay's panel-level <EstimateBadge>
      // to nudge operators at the per-badge tooltips without owning
      // a specific scalar. The nudge string IS surfaced; the
      // estimateValue / estimateScenario chunks remain hidden because
      // there's no truthValue to anchor a "BOTH numbers" comparison.
      const w = mount(EstimateBadge, {
        props: {
          truthValue: null,
          truthSource: '6-DoF mission envelope',
          truthScenario: 'hover each badge for envelope number',
          estimateValue: 6.6,
          estimateScenario: 'should-not-appear-when-no-truth-value',
        },
      })
      const title = w.get('[data-testid="estimate-badge"]').attributes('title') ?? ''
      expect(title).toContain('6-DoF mission envelope')
      expect(title).toContain('hover each badge for envelope number')
      // The estimate scenario must NOT leak — without a truthValue
      // there's no contrast to draw, so the badge stays in nudge mode
      // and ignores the estimateScenario.
      expect(title).not.toContain('should-not-appear-when-no-truth-value')
      // The aria mirrors the nudge.
      const aria = w.get('[data-testid="estimate-badge"]').attributes('aria-label') ?? ''
      expect(aria).toContain('hover each badge for envelope number')
    })

    it('pure title-builder is exported + deterministic (Rule #20 + #59)', () => {
      // Founding numeric exemplar (Qabthah1 T/W liftoff):
      //   estimate = 6.6 (nominal thrust)
      //   truth    = 8.046 (peak at liftoff, from mission_envelope)
      const args = {
        label: 'T/W liftoff',
        budgetPct: 5,
        truthSource: '6-DoF envelope',
        truthValue: 8.046,
        truthUnit: '',
        truthDecimals: 2,
        truthScenario: 'peak at liftoff',
        estimateValue: 6.6,
        estimateUnit: '',
        estimateDecimals: 1,
        estimateScenario: 'nominal thrust',
      }
      const title1 = buildEstimateBadgeTitle(args)
      const title2 = buildEstimateBadgeTitle(args)
      expect(title1).toBe(title2) // Determinism
      expect(title1).toContain('6.6')
      expect(title1).toContain('8.05')
      expect(title1).toContain('Both correct under their own assumptions')
    })

    it('pure aria-builder is exported + deterministic', () => {
      const args = {
        label: 'Range',
        budgetPct: null,
        truthSource: '6-DoF envelope',
        truthValue: 4.5135,
        truthUnit: 'km',
        truthDecimals: 1,
        truthScenario: 'optimal-loft 55°',
        estimateValue: 2.9,
        estimateUnit: 'km',
        estimateDecimals: 1,
        estimateScenario: 'ATGM @ 5°',
      }
      const aria1 = buildEstimateBadgeAriaLabel(args)
      const aria2 = buildEstimateBadgeAriaLabel(args)
      expect(aria1).toBe(aria2)
      expect(aria1).toContain('approximately 4.5 km')
      expect(aria1).toContain('approximately 2.9 km')
    })
  })
})
