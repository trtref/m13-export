import { describe, expect, it } from 'vitest'

import {
  projectWindLayers,
  selectAtmosphericLayerSubset,
  windTowardDeg,
} from '@/lib/windProfile'

describe('wind profile visual projection', () => {
  it('preserves source indices, sorts only the projection, and maps FROM to TOWARD', () => {
    const projected = projectWindLayers([
      { altitude_m: 5000, speed_mps: 12, heading_deg: 270 },
      { altitude_m: 0, speed_mps: 3, heading_deg: 450 },
      { altitude_m: 5000, speed_mps: 18, heading_deg: -450 },
    ])

    expect(projected.map((layer) => layer.originalIndex)).toEqual([1, 0, 2])
    expect(projected[0]).toMatchObject({
      from_deg: 90,
      toward_deg: 270,
      from_cardinal: 'E',
      toward_cardinal: 'W',
    })
    expect(projected[1]).toMatchObject({
      from_deg: 270,
      toward_deg: 90,
      from_cardinal: 'W',
      toward_cardinal: 'E',
    })
    expect(projected[2]).toMatchObject({ from_deg: 270, toward_deg: 90 })
    expect(windTowardDeg(359)).toBe(179)
  })

  it('normalizes non-finite display values without mutating source data', () => {
    const source = [
      { altitude_m: Number.NaN, speed_mps: Number.POSITIVE_INFINITY, heading_deg: Number.NaN },
    ]
    expect(projectWindLayers(source)[0]).toMatchObject({
      altitude_m: 0,
      speed_mps: 0,
      from_deg: 0,
      toward_deg: 180,
    })
    expect(Number.isNaN(source[0].altitude_m)).toBe(true)
  })

  it('bounds the Cesium subset at 12 while retaining first, last, and selected', () => {
    const projected = projectWindLayers(
      Array.from({ length: 64 }, (_, index) => ({
        altitude_m: index * 900,
        speed_mps: index,
        heading_deg: index * 10,
      })),
    )
    const subset = selectAtmosphericLayerSubset(projected, 37)
    expect(subset).toHaveLength(12)
    expect(subset.map((layer) => layer.originalIndex)).toEqual(
      expect.arrayContaining([0, 37, 63]),
    )
  })
})
