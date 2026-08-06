import { describe, expect, it } from 'vitest'
import type { CalLoadResultFrame, CalLoadResultStatus } from '@/api/gcs'
import { deriveCalibrationReceiptVerdict } from '../calibrationReceipt'

const expected = {
  gyroBias: [0.001, -0.002, 0.0005] as [number, number, number],
  accelBias: [0.05, -0.01, 0.1] as [number, number, number],
  magHardIron: [10, -4, 2] as [number, number, number],
  fingerprint: '7C4A92F1',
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

describe('deriveCalibrationReceiptVerdict', () => {
  it('returns a full match only when all coefficients and fingerprint match', () => {
    const verdict = deriveCalibrationReceiptVerdict(receipt(), expected)
    expect(verdict.comparison).toBe('match')
    expect(verdict.isFullMatch).toBe(true)
    expect(verdict.railLabel).toBe('Expected CAL proven applied')
  })

  it('returns unknown when any expected proof input is missing', () => {
    const verdict = deriveCalibrationReceiptVerdict(receipt(), {
      ...expected,
      magHardIron: null,
    })
    expect(verdict.comparison).toBe('unknown')
    expect(verdict.tone).toBe('warning')
    expect(verdict.isFullMatch).toBe(false)
  })

  it('names failing sensor axes and deltas for coefficient mismatch', () => {
    const verdict = deriveCalibrationReceiptVerdict(receipt({
      accel_applied_bias: [0.05, 0.25, 0.1],
    }), expected)
    expect(verdict.comparison).toBe('coefficients-mismatch')
    expect(verdict.isFullMatch).toBe(false)
    expect(verdict.diagnostics.find((item) => item.sensor === 'Accelerometer')?.failingAxes).toEqual(['Y'])
  })

  it('treats fingerprint mismatch as danger even with matching coefficients', () => {
    const verdict = deriveCalibrationReceiptVerdict(receipt({
      cal_key_fingerprint: 'deadbeef',
    }), expected)
    expect(verdict.comparison).toBe('fingerprint-mismatch')
    expect(verdict.tone).toBe('danger')
    expect(verdict.fingerprintMismatch).toBe(true)
  })

  it('treats an unrecognized backend status as explicit danger', () => {
    const verdict = deriveCalibrationReceiptVerdict(receipt({
      status: 'FutureStatus' as CalLoadResultStatus,
    }), expected)
    expect(verdict.comparison).toBe('unknown-status')
    expect(verdict.tone).toBe('danger')
    expect(verdict.headline).toContain('FutureStatus')
  })
})
