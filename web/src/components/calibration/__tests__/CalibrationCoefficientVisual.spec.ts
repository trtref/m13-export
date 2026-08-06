// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import CalibrationCoefficientVisual from '../CalibrationCoefficientVisual.vue'
import { useI18n } from '@/i18n/useI18n'

const ASYMMETRIC_MATRIX = [
  [1.10, -0.12, 0.03],
  [0.04, 0.91, -0.07],
  [-0.02, 0.05, 1.06],
] as const

function mountVisual(selectedInputId: string | null = null) {
  return mount(CalibrationCoefficientVisual, {
    props: {
      gyroBias: [-0.01, 0, 0.02],
      accelBias: [0.1, -0.2, 0.3],
      accelScale: [1.01, 0.99, 1.02],
      magHardIron: [35, -12, 4],
      magSoftIron: ASYMMETRIC_MATRIX,
      provenance: { mag: '2026-07-17T12:00:00Z' },
      selectedInputId,
    },
  })
}

describe('CalibrationCoefficientVisual', () => {
  beforeEach(() => useI18n().setLocale('en'))

  it('renders exact XYZ values and row-major asymmetric matrix without transpose', () => {
    const wrapper = mountVisual()
    expect(wrapper.get('[data-test="cal-axis-accelScale-x"]').text()).toContain('1.01')
    expect(wrapper.get('[data-test="cal-axis-accelScale-y"]').text()).toContain('0.99')
    expect(wrapper.get('[data-test="cal-axis-accelScale-x"]').text()).toContain('Sxx')
    expect(wrapper.get('[data-test="cal-axis-accelScale-y"]').text()).toContain('Syy')
    expect(wrapper.get('[data-test="cal-axis-accelScale-z"]').text()).toContain('Szz')
    expect(wrapper.get('[data-test="cal-axis-magHardIron-x"]').text()).toContain('35')

    const cells = wrapper.findAll('[data-test^="cal-cell-M"]')
    expect(cells.map((cell) => cell.text())).toEqual([
      'Mxx1.1', 'Mxy-0.12', 'Mxz0.03',
      'Myx0.04', 'Myy0.91', 'Myz-0.07',
      'Mzx-0.02', 'Mzy0.05', 'Mzz1.06',
    ])
    expect(wrapper.get('[data-test="cal-cell-Mxy"]').classes()).toContain('heatmap-cell--negative')
    expect(wrapper.get('[data-test="cal-cell-Myx"]').classes()).toContain('heatmap-cell--positive')
    expect(wrapper.get('[data-test="cal-cell-Mxy"]').attributes('style')).toContain('--heat-strength')
    expect(wrapper.get('[data-test="cal-soft-iron-legend"]').text()).toContain('−0.12')
    expect(wrapper.get('[data-test="cal-soft-iron-diagnostics"]').text()).toContain(
      'Display diagnostics · not an acceptance gate',
    )
    expect(wrapper.get('[data-test="cal-soft-iron-diagnostics"]').text()).toContain('1.070436')
    expect(wrapper.get('[data-test="cal-soft-iron-diagnostics"]').text()).not.toContain(
      '1.0704360000000004',
    )
  })

  it('mouse and keyboard selection emit the exact existing input id', async () => {
    const wrapper = mountVisual()
    await wrapper.get('[data-test="cal-axis-gyroBias-z"]').trigger('click')
    await wrapper.get('[data-test="cal-axis-accelScale-y"]').trigger('keydown', { key: 'Enter' })
    await wrapper.get('[data-test="cal-cell-Mxy"]').trigger('keydown', { key: ' ' })
    expect(wrapper.emitted('selectInput')).toEqual([
      ['cal-gyro-2'],
      ['cal-accel-scale-1'],
      ['cal-mag-soft-0-1'],
    ])
  })

  it('shows selected cell semantics, exact source, row and column', () => {
    const wrapper = mountVisual('cal-mag-soft-0-1')
    const inspector = wrapper.get('[data-test="cal-cell-inspector"]')
    expect(inspector.text()).toContain('Mxy')
    expect(inspector.text()).toContain('Corrected output axis (row)X')
    expect(inspector.text()).toContain('Raw input axis (column)Y')
    expect(inspector.text()).toContain('Stage 6.3 fit · 2026-07-17T12:00:00Z')
  })

  it('retains canonical XYZ row/column ordering in Arabic', () => {
    useI18n().setLocale('ar')
    const wrapper = mountVisual()
    expect(wrapper.findAll('[data-test^="cal-matrix-col-"]').map((node) => node.text())).toEqual([
      'X', 'Y', 'Z',
    ])
    expect(wrapper.findAll('[data-test^="cal-matrix-row-"]').map((node) => node.text())).toEqual([
      'X', 'Y', 'Z',
    ])
    expect(wrapper.get('[data-test="cal-soft-iron-heatmap"]').attributes('dir')).toBe('ltr')
  })
})
