import type { CalLoadResultFrame } from '@/api/gcs'

export const CAL_RECEIPT_TOLERANCES = Object.freeze({
  gyroRadS: 5e-4,
  accelMS2: 1e-3,
  magUt: 0.5,
})

export type CalibrationReceiptComparison =
  | 'waiting'
  | 'unknown'
  | 'match'
  | 'coefficients-mismatch'
  | 'fingerprint-mismatch'
  | 'coefficients-and-fingerprint-mismatch'
  | 'load-failure'
  | 'unknown-status'

export type CalibrationReceiptTone = 'success' | 'warning' | 'danger' | 'muted'

export interface CalibrationExpectedValues {
  gyroBias?: [number, number, number] | null
  accelBias?: [number, number, number] | null
  magHardIron?: [number, number, number] | null
  fingerprint?: string | null
}

export interface CalibrationVectorDiagnostic {
  sensor: 'Gyro' | 'Accelerometer' | 'Magnetometer'
  unit: 'rad/s' | 'm/s²' | 'µT'
  tolerance: number
  expected: [number, number, number]
  applied: [number, number, number]
  deltas: [number, number, number]
  failingAxes: Array<'X' | 'Y' | 'Z'>
}

export interface CalibrationReceiptVerdict {
  comparison: CalibrationReceiptComparison
  tone: CalibrationReceiptTone
  headline: string
  comparisonLabel: string
  railLabel: string
  isFullMatch: boolean
  diagnostics: CalibrationVectorDiagnostic[]
  fingerprintMismatch: boolean
}

const AXES = ['X', 'Y', 'Z'] as const
const KNOWN_FAILURE_HEADLINES: Record<string, string> = {
  UninitializedFlash: 'CAL NOT LOADED — board booted with identity calibration',
  SignatureUnverified: 'CAL REJECTED — signature did not verify',
  StructuralInvalid: 'CAL CORRUPT — record header / CRC32 invalid',
}

function isFiniteVec3(value: unknown): value is [number, number, number] {
  return Array.isArray(value)
    && value.length === 3
    && value.every((entry) => typeof entry === 'number' && Number.isFinite(entry))
}

function diagnoseVector(
  sensor: CalibrationVectorDiagnostic['sensor'],
  unit: CalibrationVectorDiagnostic['unit'],
  applied: [number, number, number],
  expected: [number, number, number],
  tolerance: number,
): CalibrationVectorDiagnostic {
  const deltas = applied.map((value, index) => value - expected[index]) as [number, number, number]
  const failingAxes = AXES.filter((_, index) => (
    !Number.isFinite(deltas[index]) || Math.abs(deltas[index]) > tolerance
  ))
  return { sensor, unit, tolerance, expected, applied, deltas, failingAxes }
}

export function deriveCalibrationReceiptVerdict(
  receipt: CalLoadResultFrame | null,
  expected: CalibrationExpectedValues,
): CalibrationReceiptVerdict {
  if (!receipt) {
    return {
      comparison: 'waiting',
      tone: 'muted',
      headline: 'Waiting for boot acknowledgement…',
      comparisonLabel: 'not available',
      railLabel: 'Pending receipt',
      isFullMatch: false,
      diagnostics: [],
      fingerprintMismatch: false,
    }
  }

  const status = String(receipt.status)
  if (status !== 'Ok') {
    const knownHeadline = KNOWN_FAILURE_HEADLINES[status]
    return {
      comparison: knownHeadline ? 'load-failure' : 'unknown-status',
      tone: 'danger',
      headline: knownHeadline ?? `CAL STATUS UNKNOWN — ${status}`,
      comparisonLabel: 'not applicable',
      railLabel: knownHeadline ? 'Board rejected CAL' : `Unknown status: ${status}`,
      isFullMatch: false,
      diagnostics: [],
      fingerprintMismatch: false,
    }
  }

  const expectedFingerprint = expected.fingerprint?.trim()
  if (
    !expectedFingerprint
    || !isFiniteVec3(expected.gyroBias)
    || !isFiniteVec3(expected.accelBias)
    || !isFiniteVec3(expected.magHardIron)
  ) {
    return {
      comparison: 'unknown',
      tone: 'warning',
      headline: 'CAL APPLIED — comparison unavailable',
      comparisonLabel: '⚠ expected values unavailable; no match claimed',
      railLabel: 'Applied record not comparable',
      isFullMatch: false,
      diagnostics: [],
      fingerprintMismatch: false,
    }
  }

  const diagnostics: CalibrationVectorDiagnostic[] = []
  if (isFiniteVec3(receipt.gyro_applied_bias)) {
    diagnostics.push(diagnoseVector(
      'Gyro', 'rad/s', receipt.gyro_applied_bias, expected.gyroBias,
      CAL_RECEIPT_TOLERANCES.gyroRadS,
    ))
  }
  if (isFiniteVec3(receipt.accel_applied_bias)) {
    diagnostics.push(diagnoseVector(
      'Accelerometer', 'm/s²', receipt.accel_applied_bias, expected.accelBias,
      CAL_RECEIPT_TOLERANCES.accelMS2,
    ))
  }
  if (isFiniteVec3(receipt.mag_applied_hard_iron)) {
    diagnostics.push(diagnoseVector(
      'Magnetometer', 'µT', receipt.mag_applied_hard_iron, expected.magHardIron,
      CAL_RECEIPT_TOLERANCES.magUt,
    ))
  }

  const actualVectorsValid = diagnostics.length === 3
  const coefficientsMatch = actualVectorsValid
    && diagnostics.every((diagnostic) => diagnostic.failingAxes.length === 0)
  const fingerprintMismatch = receipt.cal_key_fingerprint.trim().toLowerCase()
    !== expectedFingerprint.toLowerCase()

  if (coefficientsMatch && !fingerprintMismatch) {
    return {
      comparison: 'match',
      tone: 'success',
      headline: `CAL APPLIED — fp:${receipt.cal_key_fingerprint}`,
      comparisonLabel: '✓ all values + fingerprint match',
      railLabel: 'Expected CAL proven applied',
      isFullMatch: true,
      diagnostics,
      fingerprintMismatch: false,
    }
  }

  const comparison = fingerprintMismatch
    ? (coefficientsMatch ? 'fingerprint-mismatch' : 'coefficients-and-fingerprint-mismatch')
    : 'coefficients-mismatch'
  const tone = fingerprintMismatch ? 'danger' : 'warning'
  const headline = comparison === 'fingerprint-mismatch'
    ? 'CAL APPLIED — signing-key fingerprint mismatch'
    : comparison === 'coefficients-and-fingerprint-mismatch'
      ? 'CAL APPLIED — coefficients and fingerprint mismatch'
      : 'CAL APPLIED — coefficients differ from pushed values'
  const comparisonLabel = comparison === 'fingerprint-mismatch'
    ? '✕ signing-key fingerprint differs'
    : comparison === 'coefficients-and-fingerprint-mismatch'
      ? '✕ coefficients + fingerprint differ'
      : '⚠ one or more coefficients differ'

  return {
    comparison,
    tone,
    headline,
    comparisonLabel,
    railLabel: fingerprintMismatch ? 'Applied record identity mismatch' : 'Applied coefficients differ',
    isFullMatch: false,
    diagnostics,
    fingerprintMismatch,
  }
}
