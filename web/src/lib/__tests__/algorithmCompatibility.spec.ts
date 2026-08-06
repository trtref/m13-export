// @req SR-UI-CAPABILITY-FILTER-001
import { describe, expect, it } from 'vitest'

import {
  annotateAlgorithms,
  filterCompatibleAlgorithms,
  getBoardProfile,
  getIncompatibilityReason,
  isAlgorithmCompatible,
} from '../algorithmCompatibility'

describe('getBoardProfile', () => {
  it('returns mcu for pixhawk-6x', () => {
    expect(getBoardProfile('pixhawk-6x')).toBe('mcu')
  })

  it('returns mcu for micoair-h743', () => {
    expect(getBoardProfile('micoair-h743')).toBe('mcu')
  })

  it('defaults to mcu for unknown boards', () => {
    expect(getBoardProfile('unknown-board-xyz')).toBe('mcu')
  })
})

describe('isAlgorithmCompatible', () => {
  it('allows lqr on mcu (pixhawk-6x)', () => {
    expect(isAlgorithmCompatible('lqr', 'pixhawk-6x')).toBe(true)
  })

  it('allows ekf15 on mcu', () => {
    expect(isAlgorithmCompatible('ekf15', 'pixhawk-6x')).toBe(true)
  })

  it('allows three-loop on mcu', () => {
    expect(isAlgorithmCompatible('three-loop', 'pixhawk-6x')).toBe(true)
  })

  it('rejects ukf15 on mcu', () => {
    expect(isAlgorithmCompatible('ukf15', 'pixhawk-6x')).toBe(false)
  })

  it('rejects nmpc on mcu', () => {
    expect(isAlgorithmCompatible('nmpc', 'pixhawk-6x')).toBe(false)
  })

  it('rejects lmpc on mcu', () => {
    expect(isAlgorithmCompatible('lmpc', 'pixhawk-6x')).toBe(false)
  })

  it('rejects factor-graph on mcu', () => {
    expect(isAlgorithmCompatible('factor-graph', 'pixhawk-6x')).toBe(false)
  })

  it('permits unknown algorithms (permissive default)', () => {
    expect(isAlgorithmCompatible('some-future-algo', 'pixhawk-6x')).toBe(true)
  })
})

describe('getIncompatibilityReason', () => {
  it('returns null for compatible algorithm', () => {
    expect(getIncompatibilityReason('lqr', 'pixhawk-6x')).toBeNull()
  })

  it('returns a reason string mentioning "linux" for ukf15 on mcu', () => {
    const reason = getIncompatibilityReason('ukf15', 'pixhawk-6x')
    expect(reason).not.toBeNull()
    expect(reason).toContain('linux')
    expect(reason).toContain('ukf15')
    expect(reason).toContain('pixhawk-6x')
    expect(reason).toContain('mcu')
  })

  it('returns null for unknown algorithm', () => {
    expect(getIncompatibilityReason('unknown', 'pixhawk-6x')).toBeNull()
  })
})

describe('filterCompatibleAlgorithms', () => {
  const all = [
    { value: 'ekf15', label: 'EKF-15' },
    { value: 'ukf15', label: 'UKF-15' },
    { value: 'lqr', label: 'LQR' },
    { value: 'nmpc', label: 'NMPC' },
  ]

  it('filters out incompatible algorithms for mcu board', () => {
    const result = filterCompatibleAlgorithms(all, 'pixhawk-6x')
    const ids = result.map((a) => a.value)
    expect(ids).toContain('ekf15')
    expect(ids).toContain('lqr')
    expect(ids).not.toContain('ukf15')
    expect(ids).not.toContain('nmpc')
  })
})

describe('annotateAlgorithms', () => {
  const all = [
    { value: 'ekf15', label: 'EKF-15' },
    { value: 'nmpc', label: 'NMPC' },
  ]

  it('annotates each algorithm with compatible flag and reason', () => {
    const result = annotateAlgorithms(all, 'pixhawk-6x')
    const ekf = result.find((a) => a.value === 'ekf15')!
    const nmpc = result.find((a) => a.value === 'nmpc')!

    expect(ekf.compatible).toBe(true)
    expect(ekf.reason).toBeNull()
    expect(nmpc.compatible).toBe(false)
    expect(nmpc.reason).toContain('linux')
  })
})
