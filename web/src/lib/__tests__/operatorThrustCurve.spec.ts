// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the shared operator-thrust-curve integrator (GAP-26).
// Rule #59 (test-the-tester): the helper both the ΔV composer and the
// design-constraint badges rely on gets its own adversarial coverage so a
// regression can't silently desync the two surfaces.
import { describe, expect, it } from 'vitest'
import { integrateOperatorThrustCurve } from '../operatorThrustCurve'
import type { OperatorThrustCurvePoint } from '@/api/propulsionPreview'

describe('integrateOperatorThrustCurve', () => {
  it('impulse-avg of a flat 20 kN plateau ≈ 20 kN, burn = span', () => {
    const curve: OperatorThrustCurvePoint[] = [
      { t_s: 0, thrust_N: 0 },
      { t_s: 0.05, thrust_N: 20_000 },
      { t_s: 2.0, thrust_N: 20_000 },
      { t_s: 2.05, thrust_N: 0 },
    ]
    const r = integrateOperatorThrustCurve(curve)!
    expect(r).not.toBeNull()
    expect(r.burn_time_s).toBeCloseTo(2.05, 6)
    expect(r.peak_thrust_N).toBe(20_000)
    // Trapezoidal impulse = 0.5*20000*0.05 + 20000*1.95 + 0.5*20000*0.05
    //                     = 500 + 39000 + 500 = 40000 N·s → avg = 40000/2.05.
    expect(r.total_impulse_Ns).toBeCloseTo(40_000, 6)
    expect(r.avg_thrust_N).toBeCloseTo(40_000 / 2.05, 6)
    expect(r.avg_thrust_N).toBeGreaterThan(19_000)
    expect(r.avg_thrust_N).toBeLessThan(20_000)
  })

  it('mirrors the backend _preview_from_points formula (avg = impulse / span)', () => {
    // A ramp 0→10 kN over 4 s: impulse = 0.5*10000*4 = 20000 N·s,
    // burn = 4 s, avg = 5000 N. Matches Python trapezoidal math bit-for-bit.
    const curve: OperatorThrustCurvePoint[] = [
      { t_s: 0, thrust_N: 0 },
      { t_s: 4, thrust_N: 10_000 },
    ]
    const r = integrateOperatorThrustCurve(curve)!
    expect(r.total_impulse_Ns).toBeCloseTo(20_000, 6)
    expect(r.burn_time_s).toBeCloseTo(4, 6)
    expect(r.avg_thrust_N).toBeCloseTo(5_000, 6)
  })

  it('burn + avg are start-offset invariant (measured log starting at t>0)', () => {
    const anchored: OperatorThrustCurvePoint[] = [
      { t_s: 0, thrust_N: 1_000 },
      { t_s: 3, thrust_N: 1_000 },
    ]
    const shifted: OperatorThrustCurvePoint[] = [
      { t_s: 0.5, thrust_N: 1_000 },
      { t_s: 3.5, thrust_N: 1_000 },
    ]
    const a = integrateOperatorThrustCurve(anchored)!
    const b = integrateOperatorThrustCurve(shifted)!
    expect(b.burn_time_s).toBeCloseTo(a.burn_time_s, 9)
    expect(b.avg_thrust_N).toBeCloseTo(a.avg_thrust_N, 9)
    expect(b.total_impulse_Ns).toBeCloseTo(a.total_impulse_Ns, 9)
  })

  it('returns null on unusable tables (adversarial)', () => {
    expect(integrateOperatorThrustCurve(null)).toBeNull()
    expect(integrateOperatorThrustCurve([])).toBeNull()
    expect(
      integrateOperatorThrustCurve([{ t_s: 0, thrust_N: 100 }]),
    ).toBeNull() // < 2 samples
    expect(
      integrateOperatorThrustCurve([
        { t_s: 0, thrust_N: 0 },
        { t_s: 1, thrust_N: 0 },
      ]),
    ).toBeNull() // zero impulse
    expect(
      integrateOperatorThrustCurve([
        { t_s: 0, thrust_N: 100 },
        { t_s: 0, thrust_N: 200 },
      ]),
    ).toBeNull() // non-monotonic time (dt = 0)
    expect(
      integrateOperatorThrustCurve([
        { t_s: 0, thrust_N: 100 },
        { t_s: Number.NaN, thrust_N: 200 },
      ]),
    ).toBeNull() // non-finite
    expect(
      integrateOperatorThrustCurve([
        { t_s: 0, thrust_N: 100 },
        { t_s: 1, thrust_N: -50 },
      ]),
    ).toBeNull() // negative thrust
    expect(
      integrateOperatorThrustCurve([
        { t_s: -0.5, thrust_N: 100 },
        { t_s: 1, thrust_N: 100 },
      ]),
    ).toBeNull() // negative start time (before ignition)
  })
})
