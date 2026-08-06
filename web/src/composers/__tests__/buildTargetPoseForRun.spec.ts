// SPDX-License-Identifier: Apache-2.0
// Regression coverage for the official Mission-target + GNC-seeker composer.
// Historical vehicle/components target fields must never affect a run.

import { describe, expect, it } from 'vitest'

import {
  buildTargetPoseForRun,
  type TargetPoseInputs,
} from '../buildTargetPoseForRun'
import type { LaunchSiteSpec, StationaryTargetSpec } from '@/types/simulationScenario'
import type { SeekerOverrideRequest, TargetPoseRequest } from '@/api/sim'

const LAUNCH_SITE: LaunchSiteSpec = {
  country: null,
  siteName: 'test',
  lat_deg: 30,
  lon_deg: 45,
  alt_m: 100,
}

const STATIONARY_TARGET: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 30.01,
  lon_deg: 45.01,
  alt_m: 0,
  facility: 'test',
  radius_m: 10,
  cep_m: 5,
  tot_s: null,
}

const CATALOG_POSE: TargetPoseRequest = {
  position_ned: [3500, 0, 0],
  velocity_ned: [0, 0, 0],
  acceleration_ned: [0, 0, 0],
  moving: false,
}

const SEEKER_IR: SeekerOverrideRequest = {
  kind: 'IR',
  fov_half_angle_rad: 0.035,
  max_range_m: 5000,
}

describe('buildTargetPoseForRun — official target authority', () => {
  it('uses the immutable catalog-native Mission pose when present', () => {
    const result = buildTargetPoseForRun({
      missionTargetPose: CATALOG_POSE,
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: SEEKER_IR,
    })

    expect(result.targetPose).toBe(CATALOG_POSE)
    expect(result.targetGeodetic).toBeNull()
    expect(result.seekerOverrideForRun).toBe(SEEKER_IR)
  })

  it('uses the Stage 2 geographic target when no catalog-native pose exists', () => {
    const result = buildTargetPoseForRun({
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: SEEKER_IR,
    })

    expect(result.targetPose).toBeNull()
    expect(result.targetGeodetic).toMatchObject({
      lat_deg: STATIONARY_TARGET.lat_deg,
      lon_deg: STATIONARY_TARGET.lon_deg,
      altitude_reference: 'msl',
      moving: false,
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
    })
    expect(result.seekerOverrideForRun).toBe(SEEKER_IR)
  })

  it('returns no target when a geographic target has no launch authority', () => {
    const result = buildTargetPoseForRun({
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: null,
      seekerOverride: null,
    })

    expect(result.targetPose).toBeNull()
    expect(result.targetGeodetic).toBeNull()
  })

  it('returns an honest open-loop result when Mission has no target', () => {
    const result = buildTargetPoseForRun({
      missionTarget: null,
      missionLaunchSite: null,
      seekerOverride: null,
    })

    expect(result).toEqual({
      targetPose: null,
      targetGeodetic: null,
      seekerOverrideForRun: null,
    })
  })
})

describe('buildTargetPoseForRun — historical fields have no authority', () => {
  it('ignores an injected legacy components target completely', () => {
    const inputs = {
      missionTarget: null,
      missionLaunchSite: null,
      seekerOverride: SEEKER_IR,
      legacyComponents: {
        seekerKind: 'IR',
        targetPositionNed: [1500, 0, -450],
        targetVelocityNed: [10, 0, 0],
        targetAccelerationNed: [0, 20, 0],
      },
    } as TargetPoseInputs & { legacyComponents: unknown }

    const result = buildTargetPoseForRun(inputs)

    expect(result.targetPose).toBeNull()
    expect(result.targetGeodetic).toBeNull()
    expect(result.seekerOverrideForRun).toBeNull()
  })

  it('cannot overrule the official geographic target', () => {
    const inputs = {
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: null,
      legacyComponents: { targetPositionNed: [9999, 9999, -100] },
    } as TargetPoseInputs & { legacyComponents: unknown }

    const result = buildTargetPoseForRun(inputs)

    expect(result.targetPose).toBeNull()
    expect(result.targetGeodetic?.lat_deg).toBe(STATIONARY_TARGET.lat_deg)
    expect(result.targetGeodetic?.lon_deg).toBe(STATIONARY_TARGET.lon_deg)
  })
})

describe('buildTargetPoseForRun — seeker pairing', () => {
  it('drops an official seeker when no official target exists', () => {
    const result = buildTargetPoseForRun({
      missionTarget: null,
      missionLaunchSite: null,
      seekerOverride: SEEKER_IR,
    })

    expect(result.seekerOverrideForRun).toBeNull()
  })

  it('preserves an official seeker when an official target exists', () => {
    const result = buildTargetPoseForRun({
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: SEEKER_IR,
    })

    expect(result.seekerOverrideForRun).toBe(SEEKER_IR)
  })

  it('keeps the target when no seeker is enabled', () => {
    const result = buildTargetPoseForRun({
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: null,
    })

    expect(result.targetGeodetic).not.toBeNull()
    expect(result.seekerOverrideForRun).toBeNull()
  })
})

describe('buildTargetPoseForRun — purity and determinism', () => {
  it('returns equal outputs for equal inputs without mutating them', () => {
    const inputs: TargetPoseInputs = {
      missionTarget: STATIONARY_TARGET,
      missionLaunchSite: LAUNCH_SITE,
      seekerOverride: SEEKER_IR,
    }
    const before = JSON.stringify(inputs)

    const first = buildTargetPoseForRun(inputs)
    const second = buildTargetPoseForRun(inputs)

    expect(first).toEqual(second)
    expect(JSON.stringify(inputs)).toBe(before)
  })
})
