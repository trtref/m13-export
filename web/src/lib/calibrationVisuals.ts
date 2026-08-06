// SPDX-License-Identifier: Apache-2.0
// Deterministic display-only projections for Stage 9 calibration coefficients.

export type CalibrationAxis = 'x' | 'y' | 'z'
export type CalibrationVectorGroupId =
  | 'gyroBias'
  | 'accelBias'
  | 'accelScale'
  | 'magHardIron'

export type MatrixIndex = 0 | 1 | 2

export const CALIBRATION_AXES: readonly CalibrationAxis[] = ['x', 'y', 'z']

/**
 * A small, unit-appropriate visible-domain floor keeps real near-neutral
 * coefficients legible without inventing substitute values.
 */
export const CALIBRATION_AXIS_DOMAIN_FLOOR: Readonly<Record<CalibrationVectorGroupId, number>> = {
  gyroBias: 0.0001,
  accelBias: 0.001,
  accelScale: 0.001,
  magHardIron: 0.01,
}

export const SOFT_IRON_DOMAIN_FLOOR = 0.001
export const CALIBRATION_DISPLAY_SIGNIFICANT_DIGITS = 10

export interface CalibrationAxisProjection {
  axis: CalibrationAxis
  index: MatrixIndex
  value: number
  baseline: number
  deviation: number
  finite: boolean
  normalizedDeviation: number
  sign: 'negative' | 'zero' | 'positive' | 'invalid'
}

export interface CalibrationVectorProjection {
  groupId: CalibrationVectorGroupId
  baseline: number
  domain: number
  axes: CalibrationAxisProjection[]
}

export interface SoftIronCellProjection {
  key: string
  row: MatrixIndex
  col: MatrixIndex
  outputAxis: CalibrationAxis
  inputAxis: CalibrationAxis
  value: number
  baseline: number
  deviation: number
  finite: boolean
  normalizedDeviation: number
  sign: 'negative' | 'zero' | 'positive' | 'invalid'
}

export interface SoftIronDiagnostics {
  determinant: number
  maxAbsOffDiagonal: number
}

export interface SoftIronProjection {
  domain: number
  cells: SoftIronCellProjection[]
  diagnostics: SoftIronDiagnostics | null
}

function signOf(value: number, finite: boolean): CalibrationAxisProjection['sign'] {
  if (!finite) return 'invalid'
  if (value < 0) return 'negative'
  if (value > 0) return 'positive'
  return 'zero'
}

function clampUnit(value: number): number {
  return Math.max(-1, Math.min(1, value))
}

export function formatCalibrationNumber(value: number): string {
  if (!Number.isFinite(value)) return 'invalid'
  if (Object.is(value, -0)) return '0'
  if (value === 0) return '0'

  // Display projection only: collapse binary IEEE-754 tails without changing
  // the raw coefficient, diagnostic calculation, or CAL payload. Converting
  // the precision string back to Number removes insignificant trailing zeros
  // while retaining scientific notation for very small/large magnitudes.
  return String(Number(value.toPrecision(CALIBRATION_DISPLAY_SIGNIFICANT_DIGITS)))
}

export function formatSignedCalibrationNumber(value: number): string {
  if (!Number.isFinite(value)) return 'invalid'
  if (value > 0) return `+${formatCalibrationNumber(value)}`
  return formatCalibrationNumber(value)
}

export function projectCalibrationVector(
  groupId: CalibrationVectorGroupId,
  values: readonly number[],
  baseline: number,
): CalibrationVectorProjection {
  const deviations = CALIBRATION_AXES.map((_, index) => {
    const value = Number(values[index])
    return Number.isFinite(value) ? value - baseline : Number.NaN
  })
  const finiteMagnitudes = deviations
    .filter(Number.isFinite)
    .map((deviation) => Math.abs(deviation))
  const domain = Math.max(
    CALIBRATION_AXIS_DOMAIN_FLOOR[groupId],
    ...finiteMagnitudes,
  )

  return {
    groupId,
    baseline,
    domain,
    axes: CALIBRATION_AXES.map((axis, index) => {
      const value = Number(values[index])
      const deviation = deviations[index]
      const finite = Number.isFinite(value) && Number.isFinite(deviation)
      return {
        axis,
        index: index as MatrixIndex,
        value,
        baseline,
        deviation,
        finite,
        normalizedDeviation: finite ? clampUnit(deviation / domain) : 0,
        sign: signOf(deviation, finite),
      }
    }),
  }
}

function identityBaseline(row: number, col: number): number {
  return row === col ? 1 : 0
}

function matrixValue(matrix: readonly (readonly number[])[], row: number, col: number): number {
  return Number(matrix[row]?.[col])
}

export function projectSoftIronMatrix(
  matrix: readonly (readonly number[])[],
): SoftIronProjection {
  const source = CALIBRATION_AXES.flatMap((outputAxis, row) =>
    CALIBRATION_AXES.map((inputAxis, col) => {
      const value = matrixValue(matrix, row, col)
      const baseline = identityBaseline(row, col)
      const deviation = value - baseline
      const finite = Number.isFinite(value) && Number.isFinite(deviation)
      return {
        key: `M${outputAxis}${inputAxis}`,
        row: row as MatrixIndex,
        col: col as MatrixIndex,
        outputAxis,
        inputAxis,
        value,
        baseline,
        deviation,
        finite,
      }
    }),
  )
  const finiteMagnitudes = source
    .filter((cell) => cell.finite)
    .map((cell) => Math.abs(cell.deviation))
  const domain = Math.max(SOFT_IRON_DOMAIN_FLOOR, ...finiteMagnitudes)
  const cells: SoftIronCellProjection[] = source.map((cell) => ({
    ...cell,
    normalizedDeviation: cell.finite ? clampUnit(cell.deviation / domain) : 0,
    sign: signOf(cell.deviation, cell.finite),
  }))

  const allFinite = cells.length === 9 && cells.every((cell) => cell.finite)
  if (!allFinite) return { domain, cells, diagnostics: null }

  const a = matrixValue(matrix, 0, 0)
  const b = matrixValue(matrix, 0, 1)
  const c = matrixValue(matrix, 0, 2)
  const d = matrixValue(matrix, 1, 0)
  const e = matrixValue(matrix, 1, 1)
  const f = matrixValue(matrix, 1, 2)
  const g = matrixValue(matrix, 2, 0)
  const h = matrixValue(matrix, 2, 1)
  const i = matrixValue(matrix, 2, 2)
  const determinant = a * (e * i - f * h)
    - b * (d * i - f * g)
    + c * (d * h - e * g)
  const maxAbsOffDiagonal = Math.max(
    Math.abs(b), Math.abs(c), Math.abs(d),
    Math.abs(f), Math.abs(g), Math.abs(h),
  )

  return {
    domain,
    cells,
    diagnostics: { determinant, maxAbsOffDiagonal },
  }
}
