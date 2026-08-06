// @vitest-environment jsdom

import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import CalibrationReceipt from '../CalibrationReceipt.vue'
import type { CalLoadResultFrame, CalLoadResultStatus } from '@/api/gcs'

const expected = {
  pushedGyroBias: [0.001, -0.002, 0.0005] as [number, number, number],
  pushedAccelBias: [0.05, -0.01, 0.1] as [number, number, number],
  pushedMagHardIron: [10, -4, 2] as [number, number, number],
  expectedFingerprint: '7C4A92F1',
}

function receipt(overrides: Partial<CalLoadResultFrame> = {}): CalLoadResultFrame {
  return {
    boot_timestamp_us: 2_500_000,
    status: 'Ok',
    cal_key_fingerprint: '7c4a92f1',
    gyro_applied_bias: [0.001, -0.002, 0.0005],
    accel_applied_bias: [0.05, -0.01, 0.1],
    mag_applied_hard_iron: [10, -4, 2],
    bsp_verifier_name: 'monocypher',
    ...overrides,
  }
}

describe('CalibrationReceipt', () => {
  it('shows a truthful waiting state before any boot acknowledgement', () => {
    const wrapper = mount(CalibrationReceipt, { props: { receipt: null, ...expected } })
    expect(wrapper.find('[data-testid="cal-receipt-waiting"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Waiting for boot acknowledgement')
  })

  it('matches all three coefficient families and fingerprint case-insensitively', () => {
    const wrapper = mount(CalibrationReceipt, { props: { receipt: receipt(), ...expected } })
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).toBe('match')
    expect(wrapper.text()).toContain('all values + fingerprint match')
    expect(wrapper.text()).toContain('Mag hard iron')
    expect(wrapper.text()).toContain('T+2.500 s')
  })

  it('never claims a match when expected values are absent', () => {
    const wrapper = mount(CalibrationReceipt, {
      props: { receipt: receipt(), expectedFingerprint: expected.expectedFingerprint },
    })
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).toBe('unknown')
    expect(wrapper.text()).toContain('no match claimed')
  })

  it.each([
    ['gyro', { gyro_applied_bias: [0.1, -0.002, 0.0005] }],
    ['accel', { accel_applied_bias: [0.05, 0.5, 0.1] }],
    ['mag', { mag_applied_hard_iron: [10, -4, 3] }],
  ])('detects a %s coefficient mismatch', (_name, overrides) => {
    const wrapper = mount(CalibrationReceipt, {
      props: { receipt: receipt(overrides as Partial<CalLoadResultFrame>), ...expected },
    })
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).toBe('coefficients-mismatch')
  })

  it('distinguishes a fingerprint mismatch from coefficient drift', () => {
    const wrapper = mount(CalibrationReceipt, {
      props: { receipt: receipt({ cal_key_fingerprint: 'deadbeef' }), ...expected },
    })
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).toBe('fingerprint-mismatch')
    expect(wrapper.text()).toContain('fingerprint mismatch')
  })

  it.each([Number.NaN, Number.POSITIVE_INFINITY])('rejects non-finite applied values (%s)', (bad) => {
    const wrapper = mount(CalibrationReceipt, {
      props: {
        receipt: receipt({ gyro_applied_bias: [bad, -0.002, 0.0005] }),
        ...expected,
      },
    })
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).not.toBe('match')
  })

  it.each<[CalLoadResultStatus, string]>([
    ['UninitializedFlash', 'CAL NOT LOADED'],
    ['SignatureUnverified', 'CAL REJECTED'],
    ['StructuralInvalid', 'CAL CORRUPT'],
  ])('renders backend failure status %s', (status, label) => {
    const wrapper = mount(CalibrationReceipt, {
      props: { receipt: receipt({ status }), ...expected },
    })
    expect(wrapper.text()).toContain(label)
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('data-comparison')).toBe('load-failure')
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('role')).toBe('alert')
    expect(wrapper.get('[data-testid="cal-receipt"]').attributes('aria-live')).toBe('assertive')
  })

  it('renders an unrecognized wire status as an explicit danger headline', () => {
    const unknown = receipt({ status: 'FutureStatus' as CalLoadResultStatus })
    const wrapper = mount(CalibrationReceipt, {
      props: { receipt: unknown, ...expected },
    })

    expect(wrapper.text()).toContain('CAL STATUS UNKNOWN — FutureStatus')
    expect(wrapper.get('[data-testid="cal-receipt"]').classes().join(' ')).toContain('border-danger')
  })

  it('shows expected, applied, delta, and failing axes for coefficient mismatch', () => {
    const wrapper = mount(CalibrationReceipt, {
      props: {
        receipt: receipt({ accel_applied_bias: [0.05, 0.5, 0.1] }),
        ...expected,
      },
    })

    const diagnostics = wrapper.get('[data-testid="cal-receipt-diagnostics"]')
    expect(diagnostics.text()).toContain('Accelerometer · axes Y')
    expect(diagnostics.text()).toContain('expected')
    expect(diagnostics.text()).toContain('applied')
    expect(diagnostics.text()).toContain('delta')
  })
})
