import { describe, expect, it } from 'vitest'

import { D2R, greatCircleRangeM } from '@/lib/cesium-projection'
import {
  sampleTargetRingDegrees,
  targetAccuracyFromMissionView,
  targetAccuracyFromRunMetadata,
} from '@/lib/targetAccuracyRings'

describe('targetAccuracyRings', () => {
  it('keeps authored stationary radius and CEP exact', () => {
    expect(
      targetAccuracyFromMissionView({
        kind: 'stationary',
        lat_deg: 15.4,
        lon_deg: 44.2,
        alt_m: 2200,
        heightMode: 'absolute',
        variant: 'authored',
        targetRadiusM: 37.5,
        cepM: 12.25,
      }),
    ).toMatchObject({
      physicalRadiusM: 37.5,
      requiredAccuracyRadiusM: 12.25,
      source: 'mission-draft',
    })
  })

  it('suppresses unsupported and invalid authored values', () => {
    expect(
      targetAccuracyFromMissionView({
        kind: 'moving',
        lat_deg: 15.4,
        lon_deg: 44.2,
        alt_m: 2200,
        variant: 'authored',
      }),
    ).toBeNull()
    expect(
      targetAccuracyFromMissionView({
        kind: 'stationary',
        lat_deg: 15.4,
        lon_deg: 44.2,
        alt_m: 2200,
        variant: 'authored',
        targetRadiusM: 0,
        cepM: Number.NaN,
      }),
    ).toMatchObject({ physicalRadiusM: null, requiredAccuracyRadiusM: null })
  })

  it('builds simulation semantics only from the run snapshot metadata', () => {
    expect(
      targetAccuracyFromRunMetadata({
        targetSite: { lat: 12.3, lon: 45.6, alt: 120 },
        missTargetRadiusM: 80,
        missSuccessRadiusM: 25,
        missPhysicalHit: true,
        missHit: false,
      }),
    ).toEqual({
      centre: {
        latDeg: 12.3,
        lonDeg: 45.6,
        altM: 120,
        altitudeMode: 'absolute',
      },
      physicalRadiusM: 80,
      requiredAccuracyRadiusM: 25,
      physicalHit: true,
      accuracyGatePassed: false,
      source: 'run-snapshot',
    })
  })

  it('samples a closed geodesic ring at the exact metre radius', () => {
    const ring = sampleTargetRingDegrees(
      { latDeg: 15.4, lonDeg: 44.2 },
      37.5,
    )
    expect(ring).toHaveLength(194)
    expect(ring.slice(0, 2)).toEqual(ring.slice(-2))
    expect(
      greatCircleRangeM(
        15.4 * D2R,
        44.2 * D2R,
        (ring[1] as number) * D2R,
        (ring[0] as number) * D2R,
      ),
    ).toBeCloseTo(37.5, 5)
  })
})
