// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import GncClosedLoopPreview from '../GncClosedLoopPreview.vue'
import type { TelemetryDataset } from '@/lib/mock-telemetry'

function dataset(domain: string = 'body_rate', saturated = false): TelemetryDataset {
  return {
    samples: [{ t: 4, omega_body: [0.5, 0, 0] }],
    gncTrace: [{
      t: 4,
      guidance: {
        controller_selected_output_domains: [domain],
        has_omega_cmd: domain === 'body_rate',
        omega_cmd: [1, 0, 0],
        has_accel_cmd: domain === 'acceleration_ned',
        accel_cmd_ned: [0, 0, 8],
      },
      control: { moment_body: [1, 2, 0], saturated },
      actuator: { fin_cmd: [0.1, 0.1, -0.1, -0.1], tvc_gimbal: [], rcs_pulse_count: 0, rcs_pulse_l1: 0 },
      actual: { fin_pos_saturated: [false, saturated, false, false], fin_rate_saturated: [false, false, false, false] },
    }],
    meta: {},
  } as unknown as TelemetryDataset
}

describe('GncClosedLoopPreview', () => {
  it('keeps all five nodes visible with an honest no-trace state', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: { dataset: null, acceptance: null, allocationBackend: 'fins' },
    })
    expect(wrapper.findAll('[data-node]')).toHaveLength(5)
    expect(wrapper.attributes('data-source')).toBe('none')
    expect(wrapper.text()).toContain('NO TRACE')
  })

  it('shows exact matched body-rate evidence and source tooltips', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: { dataset: dataset(), acceptance: null, allocationBackend: 'fins' },
    })
    expect(wrapper.find('[data-node="error"]').text()).toContain('0.50 rad/s')
    expect(wrapper.find('[data-node="error"]').attributes('title')).toContain('omega_cmd − omega_body')
    expect(wrapper.find('[data-node="response"]').text()).toContain('0.50 rad/s')
  })

  it('exposes node sources visibly on focus and shows margin provenance without title-only disclosure', async () => {
    const wrapper = mount(GncClosedLoopPreview, {
      attachTo: document.body,
      props: {
        dataset: dataset(),
        allocationBackend: 'fins',
        acceptance: {
          gain_margin_db: 8,
          phase_margin_deg: 40,
          margin_source: 'vehicle_trajectory',
        } as never,
      },
    })
    await wrapper.find('[data-node="controller"]').trigger('focus')
    expect(wrapper.find('.closed-loop__disclosure').text()).toContain('control.moment_body')
    expect(wrapper.find('.closed-loop__margin-source').text()).toContain('RUN ACCEPTANCE')
    wrapper.unmount()
  })

  it('breaks the TVC actuator-to-response link and mutes feedback because the command is not realized', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: { dataset: dataset(), acceptance: null, allocationBackend: 'tvc' },
    })
    expect(wrapper.findAll('[data-link-state]')[3].attributes('data-link-state')).toBe('not-realized')
    expect(wrapper.find('.closed-loop__feedback').classes()).toContain('is-muted')
    expect(wrapper.find('[data-node="response"]').text()).toContain('CONTEXT ONLY')
    expect(wrapper.find('[data-node="actuator"]').text()).toContain('NOT REALIZED')
  })

  it('mutes every link and feedback return when no retained trace exists', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: { dataset: null, acceptance: null, allocationBackend: 'fins' },
    })
    expect(wrapper.findAll('[data-link-state]').every((link) => link.attributes('data-link-state') === 'unavailable')).toBe(true)
    expect(wrapper.find('.closed-loop__feedback').classes()).toContain('is-muted')
  })

  it('does not fabricate acceleration tracking error from a body-rate response', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: { dataset: dataset('acceleration_ned'), acceptance: null, allocationBackend: 'fins' },
    })
    expect(wrapper.find('[data-node="error"]').text()).toContain('error not observed')
    expect(wrapper.find('[data-node="response"]').text()).toContain('CONTEXT ONLY')
  })

  it('distinguishes real saturation and evaluates GM/PM using existing thresholds', () => {
    const wrapper = mount(GncClosedLoopPreview, {
      props: {
        dataset: dataset('body_rate', true),
        allocationBackend: 'fins',
        acceptance: {
          gain_margin_db: 4,
          phase_margin_deg: 36,
          margin_source: 'vehicle_trajectory',
        } as never,
      },
    })
    expect(wrapper.find('[data-node="controller"]').attributes('data-state')).toBe('saturated')
    expect(wrapper.find('[data-node="actuator"]').attributes('data-state')).toBe('saturated')
    expect(wrapper.find('[data-margin="gain"]').attributes('data-state')).toBe('fail')
    expect(wrapper.find('[data-margin="phase"]').attributes('data-state')).toBe('pass')
  })
})
