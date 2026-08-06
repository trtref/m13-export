// @vitest-environment jsdom

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import ValidateBulletGauge from '../ValidateBulletGauge.vue'
import type { ValidateMeasurement } from '@/types/validate'

function measurement(patch: Partial<ValidateMeasurement> = {}): ValidateMeasurement {
  return {
    name: 'noise_floor',
    value: 0.02,
    unit: 'm/s^2',
    threshold: 0.05,
    comparator: 'lt',
    passed: true,
    ...patch,
  }
}

describe('ValidateBulletGauge', () => {
  it('renders a lower-is-better strict rule and confirmed pass', () => {
    const wrapper = mount(ValidateBulletGauge, { props: { measurement: measurement() } })
    expect(wrapper.attributes('data-status')).toBe('pass')
    expect(wrapper.text()).toContain('< 0.05 m/s^2')
    expect(wrapper.text()).toContain('Within limit')
  })

  it('renders a higher-is-better failure with signed exceedance', () => {
    const wrapper = mount(ValidateBulletGauge, {
      props: {
        measurement: measurement({
          name: 'margin', value: 0.2, unit: 'frac', threshold: 0.3,
          comparator: 'gt', passed: false,
        }),
      },
    })
    expect(wrapper.attributes('data-status')).toBe('fail')
    expect(wrapper.text()).toContain('> 30 %')
    expect(wrapper.text()).toContain('Exceeded by 10 %')
  })

  it('converts only named margin fractions to percentages', () => {
    const margin = mount(ValidateBulletGauge, {
      props: {
        measurement: measurement({
          name: 'link_margin', value: 0.125, unit: 'frac', threshold: 0.1,
          comparator: 'gt', passed: true,
        }),
      },
    })
    expect(margin.text()).toContain('12.5 %')

    const other = mount(ValidateBulletGauge, {
      props: { measurement: measurement({ name: 'ratio', value: 0.125, unit: 'frac' }) },
    })
    expect(other.text()).toContain('0.13 frac')
  })

  it('keeps null-threshold and unknown-direction readings neutral', () => {
    for (const item of [
      measurement({ threshold: null, comparator: 'none', passed: true }),
      measurement({ comparator: 'none', passed: true }),
      measurement({ comparator: undefined as never, passed: true }),
    ]) {
      const wrapper = mount(ValidateBulletGauge, { props: { measurement: item } })
      expect(wrapper.attributes('data-status')).toBe('neutral')
      expect(wrapper.text()).toContain('Acceptance direction unavailable')
      expect(wrapper.text()).not.toContain('Within limit')
    }
  })

  it('does not turn non-finite or contract-inconsistent input green', () => {
    const nonFinite = mount(ValidateBulletGauge, {
      props: { measurement: measurement({ value: Number.NaN, passed: true }) },
    })
    expect(nonFinite.attributes('data-status')).toBe('neutral')
    expect(nonFinite.text()).toContain('Value unavailable')

    const mismatch = mount(ValidateBulletGauge, {
      props: { measurement: measurement({ value: 0.01, passed: false }) },
    })
    expect(mismatch.attributes('data-status')).toBe('neutral')
    expect(mismatch.text()).toContain('Contract mismatch')
    expect(mismatch.text()).toContain('Acceptance unavailable — backend contract mismatch')
    expect(mismatch.text()).not.toContain('headroom')
    expect(mismatch.find('.gauge-track--neutral').exists()).toBe(true)
    expect(mismatch.find('.bg-success\\/20').attributes('style')).toContain('width: 0%')
  })

  it('is keyboard-focusable and exposes the full graphical meaning as text', async () => {
    const wrapper = mount(ValidateBulletGauge, { props: { measurement: measurement() } })
    const button = wrapper.get('button')
    expect(button.attributes('aria-label')).toContain('noise floor')
    expect(button.attributes('aria-label')).toContain('< 0.05 m/s^2')
    await button.trigger('focus')
    await button.trigger('click')
    expect(button.attributes('aria-expanded')).toBe('true')
  })
})
