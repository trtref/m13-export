import { describe, expect, it } from 'vitest'

import { defaultCanardFinSet } from '../defaultFinGeometry'

describe('defaultCanardFinSet', () => {
  it('keeps an unauthored catalog canard compact and visibly tapered', () => {
    const canard = defaultCanardFinSet({
      diameter_m: 0.273,
      body_length_m: 4.0875,
      position_from_tail_m: 3.67875,
    })

    expect(canard.root_chord_m).toBeCloseTo(0.40875, 12)
    expect(canard.tip_chord_m).toBeCloseTo(0.24525, 12)
    expect(canard.span_m).toBeCloseTo(0.1638, 12)
    expect(canard.sweep_deg).toBe(25)
    expect(canard.thickness_m).toBeCloseTo(0.006825, 12)
    expect(canard.position_from_tail_m).toBeCloseTo(3.67875, 12)
  })

  it('preserves authored count and plus/X roll semantics', () => {
    const plus = defaultCanardFinSet({
      diameter_m: 0.2,
      body_length_m: 2,
      position_from_tail_m: 1.4,
      count: 3,
      config_type: '+',
    })
    const x = defaultCanardFinSet({
      diameter_m: 0.2,
      body_length_m: 2,
      position_from_tail_m: 1.4,
      config_type: 'X',
    })

    expect(plus.count).toBe(3)
    expect(plus.roll_phase_rad).toBe(0)
    expect(x.count).toBe(4)
    expect(x.roll_phase_rad).toBeCloseTo(Math.PI / 4, 12)
  })
})
