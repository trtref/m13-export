// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest'
import {
  CALIBRATION_AXIS_DOMAIN_FLOOR,
  formatCalibrationNumber,
  SOFT_IRON_DOMAIN_FLOOR,
  projectCalibrationVector,
  projectSoftIronMatrix,
} from '../calibrationVisuals'

describe('calibrationVisuals', () => {
  it('projects signed XYZ deviations around the requested baseline', () => {
    const bias = projectCalibrationVector('gyroBias', [-0.2, 0, 0.1], 0)
    expect(bias.domain).toBe(0.2)
    expect(bias.axes.map((axis) => axis.sign)).toEqual(['negative', 'zero', 'positive'])
    expect(bias.axes.map((axis) => axis.normalizedDeviation)).toEqual([-1, 0, 0.5])

    const scale = projectCalibrationVector('accelScale', [0.98, 1, 1.01], 1)
    expect(scale.baseline).toBe(1)
    expect(scale.axes.map((axis) => axis.deviation)).toEqual([
      expect.closeTo(-0.02),
      0,
      expect.closeTo(0.01),
    ])
    expect(formatCalibrationNumber(0.10000000000000009)).toBe('0.1')
    expect(formatCalibrationNumber(1.0704360000000004)).toBe('1.070436')
    expect(formatCalibrationNumber(1.234567891234e-12)).toBe('1.234567891e-12')
    expect(formatCalibrationNumber(-0)).toBe('0')
    expect(formatCalibrationNumber(Number.NaN)).toBe('invalid')
  })

  it('uses named domain floors and isolates non-finite values from geometry', () => {
    const projection = projectCalibrationVector(
      'accelBias',
      [Number.NaN, Number.POSITIVE_INFINITY, 0],
      0,
    )
    expect(projection.domain).toBe(CALIBRATION_AXIS_DOMAIN_FLOOR.accelBias)
    expect(projection.axes.map((axis) => axis.sign)).toEqual(['invalid', 'invalid', 'zero'])
    expect(projection.axes.map((axis) => axis.normalizedDeviation)).toEqual([0, 0, 0])
  })

  it('keeps row-major soft-iron order and derives identity deviations', () => {
    const matrix = [
      [1.10, -0.12, 0.03],
      [0.04, 0.91, -0.07],
      [-0.02, 0.05, 1.06],
    ]
    const projection = projectSoftIronMatrix(matrix)
    expect(projection.cells.map((cell) => cell.key)).toEqual([
      'Mxx', 'Mxy', 'Mxz',
      'Myx', 'Myy', 'Myz',
      'Mzx', 'Mzy', 'Mzz',
    ])
    expect(projection.cells.map((cell) => cell.value)).toEqual(matrix.flat())
    expect(projection.cells.find((cell) => cell.key === 'Mxy')).toMatchObject({
      row: 0,
      col: 1,
      outputAxis: 'x',
      inputAxis: 'y',
      baseline: 0,
      deviation: -0.12,
    })
    expect(projection.cells.find((cell) => cell.key === 'Myy')?.deviation).toBeCloseTo(-0.09)
    expect(projection.diagnostics?.determinant).toBeCloseTo(1.070436)
    expect(projection.diagnostics?.maxAbsOffDiagonal).toBe(0.12)
  })

  it('withholds diagnostics for malformed/non-finite matrices', () => {
    const projection = projectSoftIronMatrix([
      [1, Number.NaN, 0],
      [0, 1, 0],
      [0, 0, Number.POSITIVE_INFINITY],
    ])
    expect(projection.domain).toBe(SOFT_IRON_DOMAIN_FLOOR)
    expect(projection.diagnostics).toBeNull()
    expect(projection.cells.filter((cell) => !cell.finite).map((cell) => cell.key)).toEqual([
      'Mxy',
      'Mzz',
    ])
  })
})
