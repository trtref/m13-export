// SPDX-License-Identifier: Apache-2.0
//
// Shared semantic + geodesic contract for authored and run-bound target rings.

import { D2R, destinationLla, R2D } from '@/lib/cesium-projection'
import type { MissionTargetView } from '@/lib/missionTargetPreview'

export const TARGET_ACCURACY_RING_SAMPLES = 96

export const TARGET_ACCURACY_RING_STYLE = Object.freeze({
  physical: {
    entityName: 'Target radius',
    fillEntityName: 'Target radius fill',
    color: '#F59E0B',
    fillColor: 'rgba(245,158,11,0.10)',
    semantics: 'physical-hit-extent',
    lineStyle: 'solid',
  },
  accuracy: {
    entityName: 'Required accuracy / CEP gate',
    color: '#38BDF8',
    semantics: 'deterministic-success-radius-gate',
    lineStyle: 'dashed',
    dashLength: 14,
  },
} as const)

export interface TargetAccuracyRingCentre {
  latDeg: number
  lonDeg: number
  altM: number
  altitudeMode: 'ground' | 'absolute'
}

export interface TargetAccuracyRingView {
  centre: TargetAccuracyRingCentre
  physicalRadiusM: number | null
  requiredAccuracyRadiusM: number | null
  physicalHit: boolean | null
  accuracyGatePassed: boolean | null
  source: 'mission-draft' | 'run-snapshot'
}

export interface RunTargetAccuracyMetadata {
  targetSite?: { lat: number; lon: number; alt: number } | null
  missTargetRadiusM?: number | null
  missSuccessRadiusM?: number | null
  missPhysicalHit?: boolean | null
  missHit?: boolean | null
}

export function positiveFiniteMetres(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
    ? value
    : null
}

export function targetAccuracyFromMissionView(
  view: MissionTargetView | null | undefined,
): TargetAccuracyRingView | null {
  if (view?.variant !== 'authored' || view.kind !== 'stationary') return null
  if (!validLatitude(view.lat_deg) || !validLongitude(view.lon_deg)) return null
  const altM = Number.isFinite(view.worldAltitudeHaeM)
    ? (view.worldAltitudeHaeM as number)
    : Number.isFinite(view.alt_m)
      ? view.alt_m
      : 0
  return {
    centre: {
      latDeg: view.lat_deg,
      lonDeg: view.lon_deg,
      altM,
      altitudeMode:
        view.heightMode === 'ground' && !Number.isFinite(view.worldAltitudeHaeM)
          ? 'ground'
          : 'absolute',
    },
    physicalRadiusM: positiveFiniteMetres(view.targetRadiusM),
    requiredAccuracyRadiusM: positiveFiniteMetres(view.cepM),
    physicalHit: null,
    accuracyGatePassed: null,
    source: 'mission-draft',
  }
}

/**
 * Build the simulation view only from immutable telemetry metadata. Deliberately
 * accepts no mission-store input so later draft edits cannot relabel a replay.
 */
export function targetAccuracyFromRunMetadata(
  metadata: RunTargetAccuracyMetadata | null | undefined,
): TargetAccuracyRingView | null {
  const site = metadata?.targetSite
  if (!site || !validLatitude(site.lat) || !validLongitude(site.lon)) return null
  const physicalRadiusM = positiveFiniteMetres(metadata?.missTargetRadiusM)
  const requiredAccuracyRadiusM = positiveFiniteMetres(
    metadata?.missSuccessRadiusM,
  )
  const physicalHit = booleanOrNull(metadata?.missPhysicalHit)
  const accuracyGatePassed = booleanOrNull(metadata?.missHit)
  if (
    physicalRadiusM === null &&
    requiredAccuracyRadiusM === null &&
    physicalHit === null &&
    accuracyGatePassed === null
  ) {
    return null
  }
  return {
    centre: {
      latDeg: site.lat,
      lonDeg: site.lon,
      altM: Number.isFinite(site.alt) ? site.alt : 0,
      altitudeMode: Number.isFinite(site.alt) ? 'absolute' : 'ground',
    },
    physicalRadiusM,
    requiredAccuracyRadiusM,
    physicalHit,
    accuracyGatePassed,
    source: 'run-snapshot',
  }
}

/** Closed geodesic ring, flattened as `[lonDeg, latDeg, ...]`. */
export function sampleTargetRingDegrees(
  centre: Pick<TargetAccuracyRingCentre, 'latDeg' | 'lonDeg'>,
  radiusM: number,
  samples = TARGET_ACCURACY_RING_SAMPLES,
): number[] {
  const validRadiusM = positiveFiniteMetres(radiusM)
  if (
    validRadiusM === null ||
    !validLatitude(centre.latDeg) ||
    !validLongitude(centre.lonDeg) ||
    !Number.isInteger(samples) ||
    samples < 8
  ) {
    return []
  }
  const degrees: number[] = []
  for (let index = 0; index <= samples; index += 1) {
    const point = destinationLla(
      centre.latDeg * D2R,
      centre.lonDeg * D2R,
      (index / samples) * Math.PI * 2,
      validRadiusM,
    )
    degrees.push(point.lon * R2D, point.lat * R2D)
  }
  return degrees
}

export function withTargetRingHeights(
  degrees: readonly number[],
  altitudeM: number,
): number[] {
  const height = Number.isFinite(altitudeM) ? altitudeM : 0
  const result: number[] = []
  for (let index = 0; index + 1 < degrees.length; index += 2) {
    result.push(degrees[index] as number, degrees[index + 1] as number, height)
  }
  return result
}

function booleanOrNull(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function validLatitude(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= 90
}

function validLongitude(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && Math.abs(value) <= 180
}
