// @vitest-environment jsdom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import GncAllocationGeometry from '../GncAllocationGeometry.vue'
import type { TelemetryDataset } from '@/lib/mock-telemetry'
import type { AllocationBackend } from '@/types/gnc'

function dataset(): TelemetryDataset {
  return {
    samples: [],
    gncTrace: [{
      t: 3.5,
      guidance: {},
      control: { moment_body: [2, -1, 0.5], saturated: false },
      actuator: { fin_cmd: [0.1, -0.1, 0.05, -0.05], tvc_gimbal: [0.02, -0.01], rcs_pulse_count: 4, rcs_pulse_l1: 3 },
      actual: {
        fin_deflections: [0.08, -0.09, 0.04, -0.04],
        fin_pos_saturated: [false, true, false, false],
        fin_rate_saturated: [false, false, false, false],
        dynamic_pressure: 550,
      },
    }],
    meta: {},
  } as unknown as TelemetryDataset
}

function mountMode(backend: AllocationBackend, run: TelemetryDataset | null = dataset()) {
  return mount(GncAllocationGeometry, {
    props: {
      dataset: run,
      backend,
      selectedLabel: backend,
      routeLabel: 'controller → allocator → actuator',
      overviewItems: [{ label: 'Hardware', value: 'configured' }],
      finMaxDeg: 15,
      finQFloorPa: 50,
      tvcMaxDeg: 8,
      rcsMomentPerThrusterNm: 5,
      qLowPa: 100,
      qHighPa: 1000,
      finLayout: 'X',
      finLocation: 'Tail',
    },
  })
}

describe('GncAllocationGeometry', () => {
  it('renders fin command/actual geometry and per-fin saturation', () => {
    const wrapper = mountMode('fins')
    expect(wrapper.findAll('.fin-command')).toHaveLength(4)
    expect(wrapper.findAll('.fin-actual')).toHaveLength(4)
    expect(wrapper.find('[data-authority="fin-travel"]').text()).toContain('F2 POS SAT')
    expect(wrapper.text()).toContain('q̄ 550')
  })

  it('marks TVC as command only and never claims plant response', () => {
    const wrapper = mountMode('tvc')
    expect(wrapper.find('[data-authority="gimbal-travel-command"]').text()).toContain('COMMAND ONLY · NOT REALIZED')
    expect(wrapper.text()).not.toContain('actual gimbal')
  })

  it('shows six fixed RCS positions but only aggregate pulse identity', () => {
    const wrapper = mountMode('rcs')
    expect(wrapper.findAll('.thruster')).toHaveLength(6)
    expect(wrapper.text()).toContain('AGGREGATE ACTIVITY · NO FIRING IDENTITY')
    expect(wrapper.text()).toContain('4')
    expect(wrapper.find('[data-active-thruster]').exists()).toBe(false)
  })

  it('shows bounded q-crossover position and trace-present channels for blended', () => {
    const wrapper = mountMode('blended')
    expect(wrapper.find('[data-testid="q-crossover-position"]').text()).toContain('q̄ 550 Pa')
    expect(wrapper.find('[data-authority="q-crossover-position"]').text()).toContain('50%')
    expect(wrapper.text()).toContain('not an inferred exact split')
    expect(wrapper.text()).toContain('TVC COMMAND ONLY · NOT REALIZED')
  })

  it('renders neutral ballistic geometry and an honest no-trace configuration state', () => {
    const wrapper = mountMode('ballistic-passthrough', null)
    expect(wrapper.attributes('data-source')).toBe('configuration')
    expect(wrapper.text()).toContain('NO ACTIVE')
    expect(wrapper.text()).toContain('No retained run telemetry')
  })

  it('mutes command and actual fin strokes when no retained trace exists', () => {
    const wrapper = mountMode('fins', null)
    expect(wrapper.find('.allocation-schematic').classes()).toContain('is-unavailable')
    expect(wrapper.attributes('data-source')).toBe('configuration')
  })
})
