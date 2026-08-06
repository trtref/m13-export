// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncStepCard.spec.ts
//
// J-GNC-LIVE-LAB.2.B.0 — mount/contract tests for the generic GNC
// section card. Pins the v6 mockup behaviour:
//
//   * No selection ⇒ picker visible, essentials + advanced hidden.
//   * Selection set ⇒ picker hidden, essentials visible (always),
//     advanced collapsed by default.
//   * "Change" pill re-opens the picker via emit.
//   * Advanced toggle expands/collapses on click.
//   * No "Advanced" affordance when the slot is empty (Rule #38 —
//     no fake controls on cards that don't carry them).
//   * Active card paints the left-edge accent (cosmetic guard).

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import GncStepCard from '../GncStepCard.vue'

// A tiny stub the picker slot renders so we can assert visibility.
const PICKER_STUB = '<button data-stub="picker">pick-me</button>'
const ESSENTIALS_STUB = '<div data-stub="essentials">basic-slider</div>'
const ADVANCED_STUB = '<div data-stub="advanced">expert-slider</div>'

function makeWrapper(
  props: Partial<{
    title: string
    selectedLabel: string | null
    active: boolean
    pickerOpen: boolean
    changeDisabled: boolean
    changeDisabledTitle: string
  }> = {},
  opts: { withAdvanced?: boolean } = {},
) {
  return mount(GncStepCard, {
    props: { title: 'Control', ...props },
    slots: {
      picker: PICKER_STUB,
      essentials: ESSENTIALS_STUB,
      ...(opts.withAdvanced ? { advanced: ADVANCED_STUB } : {}),
    },
  })
}

describe('GncStepCard — no selection (picker mode)', () => {
  it('renders the picker slot when selectedLabel is null', () => {
    const w = makeWrapper({ selectedLabel: null }, { withAdvanced: true })
    expect(w.find('[data-state="picker-open"]').exists()).toBe(true)
    expect(w.find('[data-stub="picker"]').exists()).toBe(true)
    // Essentials + advanced sections must NOT mount before a pick.
    expect(w.find('[data-state="essentials-open"]').exists()).toBe(false)
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
  })

  it('does NOT render the "Change" pill while the picker is open', () => {
    const w = makeWrapper({ selectedLabel: null }, { withAdvanced: true })
    expect(w.find('[data-action="change-selection"]').exists()).toBe(false)
  })
})

describe('GncStepCard — option selected', () => {
  it('hides the picker + renders essentials + the "Change" pill', () => {
    const w = makeWrapper({ selectedLabel: 'LQR' }, { withAdvanced: true })
    expect(w.find('[data-state="picker-open"]').exists()).toBe(false)
    expect(w.find('[data-stub="picker"]').exists()).toBe(false)
    expect(w.find('[data-state="essentials-open"]').exists()).toBe(true)
    expect(w.find('[data-stub="essentials"]').exists()).toBe(true)

    const changeBtn = w.find('[data-action="change-selection"]')
    expect(changeBtn.exists()).toBe(true)
    expect(changeBtn.text()).toContain('LQR')
  })

  it('keeps the essentials visible even when active=false (corrected v6 — no auto-collapse to summary)', () => {
    // 2026-06-06 correction: parameters of a chosen section must stay
    // editable AT THE SAME TIME as sibling cards. A regression that
    // collapsed essentials to a one-line summary would break the
    // user's explicit requirement.
    const w = makeWrapper({ selectedLabel: 'PID', active: false })
    expect(w.find('[data-stub="essentials"]').exists()).toBe(true)
  })
})

describe('GncStepCard — advanced toggle (Rule #94 cognitive load)', () => {
  it('keeps advanced COLLAPSED by default + toggle is rendered', () => {
    const w = makeWrapper({ selectedLabel: 'LQR' }, { withAdvanced: true })
    const toggle = w.find('[data-action="toggle-advanced"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false)
    // Expert slot stub must NOT be rendered while collapsed.
    expect(w.find('[data-stub="advanced"]').exists()).toBe(false)
  })

  it('expands the advanced section on click', async () => {
    const w = makeWrapper({ selectedLabel: 'LQR' }, { withAdvanced: true })
    await w.find('[data-action="toggle-advanced"]').trigger('click')
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(true)
    expect(w.find('[data-stub="advanced"]').exists()).toBe(true)
    expect(w.find('[data-action="toggle-advanced"]').attributes('aria-expanded')).toBe('true')
  })

  it('collapses again on a second click', async () => {
    const w = makeWrapper({ selectedLabel: 'LQR' }, { withAdvanced: true })
    const toggle = w.find('[data-action="toggle-advanced"]')
    await toggle.trigger('click')
    await toggle.trigger('click')
    expect(w.find('[data-state="advanced-open"]').exists()).toBe(false)
  })
})

describe('GncStepCard — no advanced slot (Sensors / Review)', () => {
  it('Rule #38 — omits the "Advanced" toggle entirely when no slot was supplied', () => {
    // A regression that rendered an empty "Advanced" affordance would
    // confuse the operator (they'd click into nothing).
    const w = makeWrapper({ selectedLabel: 'Truth-only' }, { withAdvanced: false })
    expect(w.find('[data-action="toggle-advanced"]').exists()).toBe(false)
  })
})

describe('GncStepCard — change emission (re-open picker)', () => {
  it('emits "change" event when the "Change" pill is clicked', async () => {
    const w = makeWrapper({ selectedLabel: 'LQR' })
    await w.find('[data-action="change-selection"]').trigger('click')
    expect(w.emitted('change')).toBeTruthy()
    expect(w.emitted('change')).toHaveLength(1)
  })

  it('keeps the selected option inspectable but blocks change in read-only mode', async () => {
    const w = makeWrapper({
      selectedLabel: 'EKF15',
      changeDisabled: true,
      changeDisabledTitle: 'Catalog reference is read-only',
    })
    const change = w.find('[data-action="change-selection"]')
    expect(change.exists()).toBe(true)
    expect(change.text()).toContain('EKF15')
    expect(change.attributes('disabled')).toBeDefined()
    expect(change.attributes('data-change-disabled')).toBe('true')
    expect(change.attributes('title')).toBe('Catalog reference is read-only')

    await change.trigger('click')
    expect(w.emitted('change')).toBeFalsy()
  })

  it('honours pickerOpen=true override even when an option IS selected (controlled mode)', () => {
    // Test seam: the layout can force-open the picker (after a Change
    // click) by toggling pickerOpen=true. The card must respect the
    // controlled state.
    const w = makeWrapper({ selectedLabel: 'LQR', pickerOpen: true })
    expect(w.find('[data-state="picker-open"]').exists()).toBe(true)
    expect(w.find('[data-state="essentials-open"]').exists()).toBe(false)
  })
})

describe('GncStepCard — active accent (cosmetic)', () => {
  it('paints the cyan left-edge bar when active=true', () => {
    const w = makeWrapper({ selectedLabel: 'LQR', active: true })
    expect(w.find('[data-active-edge="true"]').exists()).toBe(true)
  })

  it('omits the accent when active=false', () => {
    const w = makeWrapper({ selectedLabel: 'LQR', active: false })
    expect(w.find('[data-active-edge="true"]').exists()).toBe(false)
  })
})

describe('GncStepCard — header + a11y', () => {
  it('renders the title prop verbatim', () => {
    const w = makeWrapper({ title: 'Navigation', selectedLabel: 'EKF15' })
    expect(w.find('[data-card-title]').text()).toBe('Navigation')
  })

  it('tags the surface for the Rule #94 Operator Decision-Support registry', () => {
    const w = makeWrapper({ title: 'Control' })
    const section = w.find('[data-rule94-surface="gnc-step-card"]')
    expect(section.exists()).toBe(true)
    expect(section.attributes('data-section')).toBe('Control')
  })
})
