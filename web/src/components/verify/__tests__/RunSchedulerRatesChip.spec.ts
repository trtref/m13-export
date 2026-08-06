// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/__tests__/RunSchedulerRatesChip.spec.ts
//
// J-PIPELINE.E2E.13.3 - scheduler-rate provenance display.

import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import RunSchedulerRatesChip from '../RunSchedulerRatesChip.vue'

const RATES = {
  nav_rate_hz: 1000,
  guidance_rate_hz: 150,
  control_rate_hz: 250,
  telemetry_rate_hz: 50,
  health_rate_hz: 10,
}

describe('<RunSchedulerRatesChip> - J-PIPELINE.E2E.13.3', () => {
  it('renders nothing when the run snapshot has no scheduler_rates echo', () => {
    const wrapper = mount(RunSchedulerRatesChip, { props: { rates: null } })
    expect(wrapper.find('[data-testid="run-scheduler-rates-chip"]').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
  })

  it('renders all five scheduler rates when present', () => {
    const wrapper = mount(RunSchedulerRatesChip, { props: { rates: RATES } })
    const chip = wrapper.find('[data-testid="run-scheduler-rates-chip"]')

    expect(chip.exists()).toBe(true)
    expect(chip.attributes('role')).toBe('status')
    expect(chip.attributes('aria-label')).toContain('guidance 150 Hz')
    expect(wrapper.find('[data-testid="run-scheduler-nav-rate"]').text()).toContain('1000')
    expect(wrapper.find('[data-testid="run-scheduler-guidance-rate"]').text()).toContain('150')
    expect(wrapper.find('[data-testid="run-scheduler-control-rate"]').text()).toContain('250')
    expect(wrapper.find('[data-testid="run-scheduler-telemetry-rate"]').text()).toContain('50')
    expect(wrapper.find('[data-testid="run-scheduler-health-rate"]').text()).toContain('10')
  })
})
