import { describe, expect, it } from 'vitest'
import {
  G0_MS2,
  PROPULSION_BURN_OVERSHOOT_TOLERANCE,
  realizedSolidBurnTimeS,
} from '@/lib/realizedSolidBurnTime'

describe('realizedSolidBurnTimeS — Python parity (J-GAP25)', () => {
  it('returns requested burn when propellant budget is sufficient', () => {
    expect(realizedSolidBurnTimeS(4500, 240, 5.5, 10.7)).toBe(5.5)
  })

  it('clips when consumed exceeds propellant × tolerance (Qabthah1 anchor)', () => {
    const thrust = 5000
    const isp = 248
    const requested = 39
    const prop = 1.63
    const expected = prop / (thrust / (isp * G0_MS2))
    expect(realizedSolidBurnTimeS(thrust, isp, requested, prop)).toBeCloseTo(
      expected,
      12,
    )
    expect(realizedSolidBurnTimeS(thrust, isp, requested, prop)).toBeLessThan(
      requested,
    )
  })

  it('does not clip when overshoot is within tolerance band', () => {
    const thrust = 10_000
    const isp = 250
    const requested = 30
    const mdot = thrust / (isp * G0_MS2)
    const consumed = mdot * requested
    const prop = consumed / PROPULSION_BURN_OVERSHOOT_TOLERANCE
    expect(realizedSolidBurnTimeS(thrust, isp, requested, prop)).toBe(requested)
  })

  it('clips to ~29 s for the GAP-25 regression triple (requested 30 s)', () => {
    const thrust = 10_000
    const isp = 250
    const requested = 30
    const prop = 118.3
    const realized = realizedSolidBurnTimeS(thrust, isp, requested, prop)
    expect(realized).toBeCloseTo(29.0, 1)
    expect(realized).toBeLessThan(requested)
  })

  it('passes through requested burn when propellant mass is zero', () => {
    expect(realizedSolidBurnTimeS(5000, 248, 30, 0)).toBe(30)
  })
})
