// SPDX-License-Identifier: Apache-2.0
//
// J-R7.59.7 — behaviour tests for `clampEventToBounds` (Rule #15 generalisation
// of the Page 2.2 coordinate clamps to all numeric wizard inputs).
//
// Unlike the source-shape Page 2.2 specs (no @vue/test-utils in this repo),
// this exercises the helper's actual clamp logic with a plain event mock so it
// is env-agnostic (the helper only reads `.value`/`.min`/`.max` off the
// target). Locks the contract that an out-of-range TYPED value is coerced to
// the input's own declared bound BEFORE it can reach the store/wire.
//
// @req Rule #15 + Rule #23 + Rule #32 (UI envelope)
import { describe, expect, it } from 'vitest'
import { clampEventToBounds } from '../clampInput'

/** Build a minimal `@input` Event with only the fields the helper reads. */
function ev(value: string, min = '', max = ''): Event {
  return { target: { value, min, max } } as unknown as Event
}

describe('clampEventToBounds', () => {
  it('returns an in-range finite value unchanged', () => {
    expect(clampEventToBounds(ev('250', '0', '1500'))).toBe(250)
    expect(clampEventToBounds(ev('-30', '-90', '90'))).toBe(-30)
    expect(clampEventToBounds(ev('0', '0', '90'))).toBe(0)
  })

  it('clamps a value above max down to max (the carrier_speed 9999 case)', () => {
    // The exact silent-422 scenario the inspection found: typing 9999 into the
    // carrier-speed field (max 1500) previously reached the wire and 422'd.
    expect(clampEventToBounds(ev('9999', '0', '1500'))).toBe(1500)
    expect(clampEventToBounds(ev('720.5', '-360', '720'))).toBe(720)
  })

  it('clamps a value below min up to min', () => {
    expect(clampEventToBounds(ev('-9999', '-360', '720'))).toBe(-360)
    expect(clampEventToBounds(ev('-1', '0', '200'))).toBe(0)
  })

  it('admits the inclusive bound edges (pole / ceiling values)', () => {
    expect(clampEventToBounds(ev('90', '0', '90'))).toBe(90)
    expect(clampEventToBounds(ev('-360', '-360', '720'))).toBe(-360)
    expect(clampEventToBounds(ev('50000', '0', '50000'))).toBe(50000)
  })

  it('maps NaN (empty / partial input) to 0 — legacy `parseFloat(...) || 0`', () => {
    expect(clampEventToBounds(ev('', '0', '1500'))).toBe(0)
    expect(clampEventToBounds(ev('abc', '0', '1500'))).toBe(0)
  })

  it('leaves a side unbounded when its attribute is blank/malformed (never tighter than markup)', () => {
    // No max attr ⇒ only the min is enforced.
    expect(clampEventToBounds(ev('1e9', '0', ''))).toBe(1e9)
    // No min attr ⇒ only the max is enforced.
    expect(clampEventToBounds(ev('-1e9', '', '90'))).toBe(-1e9)
    // Malformed attr ⇒ that side unbounded (degrades to a plain parse).
    expect(clampEventToBounds(ev('5000', 'abc', 'xyz'))).toBe(5000)
  })

  it('returns 0 defensively when the event target is null', () => {
    expect(clampEventToBounds({ target: null } as unknown as Event)).toBe(0)
  })
})
