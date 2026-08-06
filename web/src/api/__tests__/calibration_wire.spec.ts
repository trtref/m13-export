// SPDX-License-Identifier: Apache-2.0
//
// J-CWE Phase 5 — calibration_wire helper unit tests.
//
// Locks the precedence rules for `autoWireCalibration`:
//   (1) explicit `req.calibration_override !== undefined` ⇒ unchanged
//       (operator typed it; honour their authority)
//   (2) fresh fit (`now - fittedAt ≤ 24 h`) + `passed === true`
//       ⇒ compose + apply
//   (3) all blocks stale ⇒ DO NOT wire; structured warn emitted
//   (4) no fits at all ⇒ DO NOT wire; quiet skip
//
// These are pure-function tests — no pinia, no mock backend. The
// dispatcher integration is verified separately by the backend test
// `test_run_dispatcher_calibration_override.py` (server applies the
// composed coefficients to CalibratedImu) and by the Phase 7 E2E spec.
//
// @req HARDWARE_STAGE6_AUDIT §21
// @req J-CWE Phase 5
// @req Rule #59
import { describe, expect, it, vi } from 'vitest'

import {
  CALIBRATION_FRESHNESS_LIMIT_MS,
  autoWireCalibration,
  composeCalibrationOverride,
  type CalibrationEvidenceProjection,
} from '../calibration_wire'
import type { SensorCalibrationCoefficients } from '../../types/hardware'

const NOW = 1_750_000_000_000 // arbitrary fixed wall-clock
const FRESH_FITTED_AT = new Date(NOW - 60_000).toISOString() // 1 min ago
const STALE_FITTED_AT = new Date(
  NOW - CALIBRATION_FRESHNESS_LIMIT_MS - 60_000,
).toISOString() // 24 h + 1 min ago

function accelFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: 'accel',
    source: 'hardware',
    fittedAt: FRESH_FITTED_AT,
    residualRms: 0.008,
    passed: true,
    bias: [0.1, 0.2, 0.3],
    scale: [1.01, 0.99, 1.0],
    ...overrides,
  }
}

function gyroFit(
  overrides: Partial<SensorCalibrationCoefficients> = {},
): SensorCalibrationCoefficients {
  return {
    sensorId: 'gyro',
    source: 'hardware',
    fittedAt: FRESH_FITTED_AT,
    residualRms: 0.0001,
    passed: true,
    bias: [0.001, 0.002, -0.003],
    scale: [1, 1, 1],
    ...overrides,
  }
}

function projectionWith(
  sensorCalibrations: CalibrationEvidenceProjection['sensorCalibrations'],
): CalibrationEvidenceProjection {
  return { sensorCalibrations }
}

describe('composeCalibrationOverride — pure projection (Phase 5)', () => {
  it('returns null when no useable fits exist', () => {
    expect(composeCalibrationOverride(projectionWith({}), NOW)).toBeNull()
  })

  it('projects accel bias [x,y,z] + scale onto matrix diagonal', () => {
    const draft = projectionWith({ accel: accelFit() })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.accel_bias_x_m_s2).toBeCloseTo(0.1)
    expect(out.accel_bias_y_m_s2).toBeCloseTo(0.2)
    expect(out.accel_bias_z_m_s2).toBeCloseTo(0.3)
    expect(out.accel_matrix).toEqual([
      [1.01, 0, 0],
      [0, 0.99, 0],
      [0, 0, 1.0],
    ])
  })

  it('projects gyro bias [x,y,z] into rad/s wire fields', () => {
    const draft = projectionWith({ gyro: gyroFit() })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.gyro_bias_x_rad_s).toBeCloseTo(0.001)
    expect(out.gyro_bias_y_rad_s).toBeCloseTo(0.002)
    expect(out.gyro_bias_z_rad_s).toBeCloseTo(-0.003)
  })

  it('partial fit: accel useable, gyro absent → wires accel + identity-gyro', () => {
    const draft = projectionWith({ accel: accelFit() })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.accel_bias_x_m_s2).toBeCloseTo(0.1)
    expect(out.gyro_bias_x_rad_s).toBe(0)
    expect(out.gyro_bias_y_rad_s).toBe(0)
    expect(out.gyro_bias_z_rad_s).toBe(0)
  })

  it('partial fit: gyro useable, accel absent → wires identity-accel + gyro', () => {
    const draft = projectionWith({ gyro: gyroFit() })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.accel_bias_x_m_s2).toBe(0)
    expect(out.accel_matrix).toEqual([
      [1, 0, 0],
      [0, 1, 0],
      [0, 0, 1],
    ])
    expect(out.gyro_bias_x_rad_s).toBeCloseTo(0.001)
  })

  it('skips a block where passed=false even when fittedAt is fresh', () => {
    const draft = projectionWith({
      accel: accelFit({ passed: false }),
      gyro: gyroFit(),
    })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.accel_bias_x_m_s2).toBe(0) // accel not useable → identity
    expect(out.gyro_bias_x_rad_s).toBeCloseTo(0.001) // gyro still wires
  })

  it('skips a block whose fittedAt is older than 24 h', () => {
    const draft = projectionWith({
      accel: accelFit({ fittedAt: STALE_FITTED_AT }),
      gyro: gyroFit(),
    })
    const out = composeCalibrationOverride(draft, NOW)!
    expect(out.accel_bias_x_m_s2).toBe(0) // stale → identity
    expect(out.gyro_bias_x_rad_s).toBeCloseTo(0.001) // fresh → wired
  })

  it('returns null when ALL blocks are stale', () => {
    const draft = projectionWith({
      accel: accelFit({ fittedAt: STALE_FITTED_AT }),
      gyro: gyroFit({ fittedAt: STALE_FITTED_AT }),
    })
    expect(composeCalibrationOverride(draft, NOW)).toBeNull()
  })

  it('rejects future-dated fittedAt (treats as non-useable)', () => {
    // A future timestamp is either a clock-skew bug or a tampered draft;
    // either way it should NOT silently override a sim run. Better that
    // the operator sees identity + has to refit (loud failure).
    const future = new Date(NOW + 60_000).toISOString()
    const draft = projectionWith({
      accel: accelFit({ fittedAt: future }),
      gyro: gyroFit({ fittedAt: future }),
    })
    expect(composeCalibrationOverride(draft, NOW)).toBeNull()
  })
})

describe('autoWireCalibration — precedence rules (Phase 5)', () => {
  it('explicit override wins over a fresh draft', () => {
    const draft = projectionWith({ accel: accelFit(), gyro: gyroFit() })
    const explicit = { something: 'opaque' } as unknown
    const req = { calibration_override: explicit }
    const out = autoWireCalibration(req, draft, NOW)
    expect(out).toBe(req) // identity preserved — no clone needed
    expect(out.calibration_override).toBe(explicit)
  })

  it('fresh draft + req.calibration_override absent → wires composed override', () => {
    const draft = projectionWith({ accel: accelFit(), gyro: gyroFit() })
    const req: { calibration_override?: unknown } = {}
    const out = autoWireCalibration(req, draft, NOW)
    expect(req.calibration_override).toBeUndefined() // input not mutated
    const wired = out.calibration_override as Record<string, unknown>
    expect(wired.accel_bias_x_m_s2).toBeCloseTo(0.1)
    expect(wired.gyro_bias_x_rad_s).toBeCloseTo(0.001)
  })

  it('explicit null (operator-typed "use identity") is preserved — NOT auto-wired', () => {
    // `null` is the caller's deliberate signal: "I do not want my lab
    // cal forwarded for this run." If we treated null the same as
    // undefined, we'd silently override their intent.
    const draft = projectionWith({ accel: accelFit(), gyro: gyroFit() })
    const req = { calibration_override: null }
    const out = autoWireCalibration(req, draft, NOW)
    expect(out.calibration_override).toBeNull()
  })

  it('stale fits → req unchanged + structured warn emitted', () => {
    const draft = projectionWith({
      accel: accelFit({ fittedAt: STALE_FITTED_AT }),
      gyro: gyroFit({ fittedAt: STALE_FITTED_AT }),
    })
    const warn = vi.fn()
    const req: { calibration_override?: unknown } = {}
    const out = autoWireCalibration(req, draft, NOW, { warn })
    expect(out.calibration_override).toBeUndefined()
    expect(warn).toHaveBeenCalledTimes(1)
    const event = warn.mock.calls[0][0]
    expect(event.reason).toBe('stale_fits')
    expect(event.sensorsPresent).toEqual(['accel', 'gyro'])
    expect(event.sensorsStale).toEqual(['accel', 'gyro'])
    expect(event.agesSec.accel).toBeGreaterThan(86_400)
    expect(event.agesSec.gyro).toBeGreaterThan(86_400)
  })

  it('no fits at all → req unchanged + NO warn emitted (quiet skip)', () => {
    const draft = projectionWith({})
    const warn = vi.fn()
    const req: { calibration_override?: unknown } = {}
    const out = autoWireCalibration(req, draft, NOW, { warn })
    expect(out.calibration_override).toBeUndefined()
    expect(warn).not.toHaveBeenCalled()
  })

  it('one fresh + one stale → wires the fresh sensor without warn', () => {
    // The composer treats this as a partial wire (fresh sensor's
    // coefficients + identity for the stale one). No skip event
    // fires because we DID auto-wire something — the operator should
    // see the fresh fit applied, not an unrelated warning.
    const draft = projectionWith({
      accel: accelFit(),
      gyro: gyroFit({ fittedAt: STALE_FITTED_AT }),
    })
    const warn = vi.fn()
    const req: { calibration_override?: unknown } = {}
    const out = autoWireCalibration(req, draft, NOW, { warn })
    const wired = out.calibration_override as Record<string, unknown>
    expect(wired.accel_bias_x_m_s2).toBeCloseTo(0.1)
    expect(wired.gyro_bias_x_rad_s).toBe(0) // stale → identity
    expect(warn).not.toHaveBeenCalled()
  })

  it('synthetic source is wired (refusal lives in Stage 9 / cert pack, not the dispatcher)', () => {
    // Phase 3 reader test locked: synthetic IS accepted by the reader.
    // The dispatcher mirrors that policy — refusing synthetic at the
    // dispatcher would silently downgrade sim runs that intentionally
    // use a probe-generated reference fit for sandbox iteration
    // (Rule #34 sandbox philosophy). The refusal point is the Stage 9
    // import button (Phase 4) before the operator FLASHES the board.
    const draft = projectionWith({
      accel: accelFit({ source: 'synthetic' }),
      gyro: gyroFit({ source: 'synthetic' }),
    })
    const req: { calibration_override?: unknown } = {}
    const out = autoWireCalibration(req, draft, NOW)
    expect(out.calibration_override).toBeDefined()
  })
})
