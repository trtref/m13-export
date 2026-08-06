// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// ConstraintBadge — per-metric design-constraint card.
//
// F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) added the
// optional `truthContext` prop so each badge can disclose the
// higher-fidelity 6-DoF envelope value alongside the design-time
// estimate. This spec locks down both the legacy (pre-F-5) and the
// new (post-F-5) tooltip shapes so a future refactor cannot silently
// drop the disclosure or fabricate units / decimals.
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ConstraintBadge from '../ConstraintBadge.vue'

describe('ConstraintBadge — render contract', () => {
  it('renders the formatted estimate value + unit', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'T/W liftoff',
        value: 6.6,
        unit: '',
        decimals: 1,
        range: { ok: [3, 30] as const, warn: [1, 60] as const },
      },
    })
    expect(w.text()).toContain('T/W liftoff')
    expect(w.text()).toContain('6.6')
  })

  it('renders the placeholder dash when the value is null (loading state)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'Range',
        value: null,
        unit: 'km',
        decimals: 1,
        range: { ok: [1, 10] as const },
      },
    })
    expect(w.text()).toContain('—')
  })

  it('falls back to the SR tooltip when no truth-context is supplied (pre-F-5)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'T/W liftoff',
        value: 6.6,
        unit: '',
        decimals: 1,
        range: { ok: [3, 30] as const },
        formulaSr: 'SR-UX-045',
      },
    })
    expect(w.attributes('data-has-truth-context')).toBe('false')
    // Legacy tooltip ("SR: SR-UX-045") byte-identical to pre-F-5.
    expect(w.attributes('title')).toBe('SR: SR-UX-045')
    // No inline envelope line either.
    expect(w.find('[data-testid="constraint-badge-truth-line"]').exists()).toBe(false)
  })

  it('renders the envelope inline line + tooltip when truth-context is supplied (F-5)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'T/W liftoff',
        value: 6.6,
        unit: '',
        decimals: 1,
        range: { ok: [3, 30] as const },
        formulaSr: 'SR-UX-045',
        truthContext: {
          value: 8.046,
          scenario: 'peak at liftoff',
          decimals: 2,
          estimateScenario: 'nominal thrust',
          sourceLabel: '6-DoF envelope',
        },
      },
    })
    expect(w.attributes('data-has-truth-context')).toBe('true')

    // Inline disclosure line (visible WITHOUT a hover) shows the
    // envelope number + scenario — the operator sees both numbers
    // without leaving the page.
    const inline = w.find('[data-testid="constraint-badge-truth-line"]')
    expect(inline.exists()).toBe(true)
    expect(inline.text()).toContain('8.05')
    expect(inline.text()).toContain('peak at liftoff')

    // Hover tooltip carries the long-form gap explanation + the SR
    // tag — both signals coexist on the same surface.
    const tip = w.attributes('title') ?? ''
    expect(tip).toContain('Design-time T/W liftoff (nominal thrust) ≈ 6.6')
    expect(tip).toContain('6-DoF envelope (peak at liftoff) ≈ 8.05')
    expect(tip).toContain('authoritative for flight clearance')
    expect(tip).toContain('SR: SR-UX-045')
  })

  it('uses the badge unit when the truth-context omits its own unit (Range, km)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'Range',
        value: 2.9,
        unit: 'km',
        decimals: 1,
        range: { ok: [1, 10] as const },
        truthContext: {
          value: 4.5135,
          scenario: 'optimal-loft 55°',
          estimateScenario: 'ATGM @ 5°',
          sourceLabel: '6-DoF envelope',
          // unit / decimals omitted → inherit from the badge.
        },
      },
    })
    const inline = w.find('[data-testid="constraint-badge-truth-line"]').text()
    expect(inline).toContain('4.5 km')
    expect(inline).toContain('optimal-loft 55°')

    const tip = w.attributes('title') ?? ''
    expect(tip).toContain('2.9 km') // estimate
    expect(tip).toContain('4.5 km') // truth
    expect(tip).toContain('ATGM @ 5°')
    expect(tip).toContain('optimal-loft 55°')
  })

  it('renders truth-only tooltip when the estimate is still loading (value=null)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'T/W liftoff',
        value: null, // WASM hasn't computed yet
        unit: '',
        decimals: 1,
        range: { ok: [3, 30] as const },
        truthContext: {
          value: 8.046,
          scenario: 'peak at liftoff',
          decimals: 2,
          sourceLabel: '6-DoF envelope',
        },
      },
    })
    const tip = w.attributes('title') ?? ''
    expect(tip).toContain('6-DoF envelope (peak at liftoff) ≈ 8.05')
    expect(tip).toContain('is authoritative for flight clearance')
    // No "Both correct" copy — there's no estimate value to compare with.
    expect(tip).not.toContain('Both correct')
  })

  it('respects a custom truth-context unit (e.g. truth shown in different unit)', () => {
    const w = mount(ConstraintBadge, {
      props: {
        label: 'Apogee',
        value: 2500,
        unit: 'm',
        decimals: 0,
        range: { ok: [1000, 10000] as const },
        truthContext: {
          value: 2.6777, // envelope value happens to be in km
          scenario: 'optimal launch',
          unit: 'km',
          decimals: 2,
          sourceLabel: '6-DoF envelope',
        },
      },
    })
    const inline = w.find('[data-testid="constraint-badge-truth-line"]').text()
    expect(inline).toContain('2.68 km')
  })
})
