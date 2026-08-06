import { D2R, R2D, greatCircleRangeM, initialBearingRad } from '@/lib/cesium-projection'
import { wrapAzimuthDeg } from '@/lib/launchElevation'
import { missionTargetToGeodetic } from '@/lib/missionTarget'
import type { LaunchSetupSpec, LaunchSiteSpec, TargetSpec } from '@/types/simulationScenario'

export type LaunchAzimuthUnavailableReason =
  | 'launch-site-missing'
  | 'launch-site-invalid'
  | 'target-missing'
  | 'target-invalid'
  | 'same-point'
  | 'manual-value-invalid'

export interface EffectiveLaunchAzimuth {
  mode: 'target' | 'manual'
  azimuthDeg: number | null
  available: boolean
  reason: LaunchAzimuthUnavailableReason | null
}

/** Compile firing-frame azimuth + signed aiming offset to body heading. */
export function physicalLaunchHeadingDeg(
  firingAzimuthDeg: number,
  aimingAzimuthOffsetDeg = 0,
): number {
  if (!Number.isFinite(firingAzimuthDeg) || !Number.isFinite(aimingAzimuthOffsetDeg)) {
    throw new TypeError('launch azimuth and aiming offset must be finite')
  }
  return wrapAzimuthDeg(firingAzimuthDeg - aimingAzimuthOffsetDeg)
}

/**
 * Resolve the operator-facing launch bearing without mutating the draft.
 * Runtime target mode still sends the backend's null sentinel; this resolver
 * exists for reactive display, preview, quick-pick safety and readiness.
 */
export function resolveLaunchAzimuth(
  setup: LaunchSetupSpec | null,
  launchSite: LaunchSiteSpec | null,
  target: TargetSpec | null,
): EffectiveLaunchAzimuth {
  const mode = setup?.azimuth_mode ?? 'manual'
  if (mode === 'manual') {
    const value = setup?.azimuth_deg
    return typeof value === 'number' && Number.isFinite(value)
      ? { mode, azimuthDeg: wrapAzimuthDeg(value), available: true, reason: null }
      : { mode, azimuthDeg: null, available: false, reason: 'manual-value-invalid' }
  }

  if (launchSite === null) {
    return { mode, azimuthDeg: null, available: false, reason: 'launch-site-missing' }
  }
  if (
    !Number.isFinite(launchSite.lat_deg) ||
    !Number.isFinite(launchSite.lon_deg) ||
    Math.abs(launchSite.lat_deg) > 90 ||
    Math.abs(launchSite.lon_deg) > 180
  ) {
    return { mode, azimuthDeg: null, available: false, reason: 'launch-site-invalid' }
  }
  if (target === null || target.type === 'none') {
    return { mode, azimuthDeg: null, available: false, reason: 'target-missing' }
  }
  const point = missionTargetToGeodetic(target)
  if (
    point === null ||
    !Number.isFinite(point.lat_deg) ||
    !Number.isFinite(point.lon_deg) ||
    Math.abs(point.lat_deg) > 90 ||
    Math.abs(point.lon_deg) > 180
  ) {
    return { mode, azimuthDeg: null, available: false, reason: 'target-invalid' }
  }

  const lat1 = launchSite.lat_deg * D2R
  const lon1 = launchSite.lon_deg * D2R
  const lat2 = point.lat_deg * D2R
  const lon2 = point.lon_deg * D2R
  if (greatCircleRangeM(lat1, lon1, lat2, lon2) < 0.01) {
    return { mode, azimuthDeg: null, available: false, reason: 'same-point' }
  }
  return {
    mode,
    azimuthDeg: wrapAzimuthDeg(initialBearingRad(lat1, lon1, lat2, lon2) * R2D),
    available: true,
    reason: null,
  }
}
