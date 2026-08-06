// SPDX-License-Identifier: Apache-2.0
//
// Engagement-target geodetic → launch-anchored NED conversion.
//
// Bridges the Stage 2.4/2.5 mission target (`mission.draft.target`, authored
// in geodetic lat/lon/alt) to `RunRequest.target_pose` (NED in the launch-
// anchored frame) the closed-loop runner homes on. Before this, `useSimStore`
// built `target_pose` ONLY from the legacy `vehicle.components.
// targetPositionNed` (which has no UI writer), so the operator's mission
// target never reached the simulator — a guided regime (intercept/glide/
// cruise) idled in MissionMode::Standby and flew ballistically regardless of
// the Stage 2.1 regime pick. That was the Rule #16 F12 runtime-reach gap found
// by the Page 2.1 deep inspection (Rule #31): the option reached the wire
// (`mission_type`) but its enabling input (`target_pose`) did not.
//
// Honesty contract (Rule #13 + Rule #36): returns `null` when there is no
// aimable target (none / no launch anchor / unparseable area) so the run stays
// open-loop — it never fabricates an aim point.
//
// @req SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #18
import type { LaunchSiteSpec, TargetSpec } from '@/types/simulationScenario'
import type {
  GeodeticTargetRequest,
  TargetPoseRequest,
} from '@/api/sim'
import { D2R, llaToNed } from '@/lib/cesium-projection'

const ZERO3: [number, number, number] = [0, 0, 0]

/** Geodetic point (degrees, MSL metres) → launch-anchored NED metres. */
function geodeticToNed(
  lat_deg: number,
  lon_deg: number,
  alt_m: number,
  anchor: LaunchSiteSpec,
): [number, number, number] {
  // llaToNed works in radians; the wizard authors degrees (Rule #25 units).
  return llaToNed(
    lat_deg * D2R,
    lon_deg * D2R,
    alt_m,
    anchor.lat_deg * D2R,
    anchor.lon_deg * D2R,
    anchor.alt_m,
  )
}

/** Ground speed (m/s) + compass heading (deg, 0 = north) → NED velocity. */
function headingSpeedToNed(
  speed_mps: number,
  heading_deg: number,
): [number, number, number] {
  const heading_rad = heading_deg * D2R
  const v_north_mps = speed_mps * Math.cos(heading_rad)
  const v_east_mps = speed_mps * Math.sin(heading_rad)
  return [v_north_mps, v_east_mps, 0]
}

/** Standard gravity (m/s²) — g → m/s² for the commanded maneuver (Rule #25). */
const G0_MPS2 = 9.80665

/**
 * Commanded (constant) maneuver → NED acceleration ⊥ to the target velocity.
 *
 * This is the Zarchan Ch.5 homing-loop disturbance (target maneuver → miss
 * distance + acceleration saturation). `maneuver_g` is the magnitude; a `right`
 * turn pushes the target to the right of its heading, `left` to the left. With
 * compass heading h (0 = north, +clockwise) the horizontal velocity unit is
 * (cos h, sin h) in (N, E); the right-hand normal (h + 90°) is (−sin h, cos h)
 * and the left-hand normal is its negation.
 *
 * Honesty / limitation (Rule #34 / Rule #36): the perpendicular direction is
 * FROZEN at the initial heading so the result is a *constant* `accel_ned`,
 * exactly what the runner's `target_state_at` consumes (pos += v·t + ½·a·t²).
 * This is Zarchan's Ch.5 *step* disturbance — the SIMPLEST evasive class. The
 * worst-case time-varying (ramp/parabolic), optimal roll-reversal, barrel-roll,
 * and Vertical-S maneuvers of Ch.6 (which induce far more miss) are NOT modeled
 * here, so an intercept hit is an OPTIMISTIC bound — not proof against an evasive
 * target. A true rotating / time-varying turn needs a C++ target-policy change,
 * tracked in APPROXIMATION_REGISTRY::production_target_maneuver_constant +
 * MOCK_DEBT::production-target-maneuver-constant-only (J-R7.CH6-TARGET-MANEUVER);
 * the server also emits an `info` advisory per homing run
 * (rule-34-target-maneuver-constant). Returns `[0,0,0]` when `maneuver_g ≤ 0`
 * or non-finite (non-maneuvering, bit-exact legacy — Rule #12 / Rule #36: never
 * fabricate a maneuver).
 */
function maneuverAccelNed(
  maneuver_g: number,
  maneuver_dir: 'left' | 'right',
  heading_deg: number,
): [number, number, number] {
  if (!(maneuver_g > 0) || !Number.isFinite(maneuver_g)) return ZERO3
  const heading_rad = heading_deg * D2R
  const sign = maneuver_dir === 'left' ? -1 : 1
  const a_mps2 = maneuver_g * G0_MPS2
  // right-perp (h + 90°) = (−sin h, cos h); left = negated.
  const a_north_mps2 = sign * a_mps2 * -Math.sin(heading_rad)
  const a_east_mps2 = sign * a_mps2 * Math.cos(heading_rad)
  return [a_north_mps2, a_east_mps2, 0]
}

/**
 * Centroid of a flat `[lat, lon, lat, lon, ...]` degree-pair list; `null` when
 * there is not even one complete pair (Rule #13: no fabricated centre).
 */
function polygonCentroidDeg(
  geometry: readonly number[],
): { lat_deg: number; lon_deg: number } | null {
  const pair_count = Math.floor(geometry.length / 2)
  if (pair_count < 1) return null
  let sum_lat_deg = 0
  let sum_lon_deg = 0
  for (let i = 0; i < pair_count; i++) {
    sum_lat_deg += geometry[i * 2]
    sum_lon_deg += geometry[i * 2 + 1]
  }
  return { lat_deg: sum_lat_deg / pair_count, lon_deg: sum_lon_deg / pair_count }
}

/**
 * Convert a mission engagement target into the `target_pose` the run pipeline
 * consumes, anchored at the launch site.
 *
 * Returns `null` (⇒ open-loop, bit-exact legacy) when:
 *   - there is no target, or no launch anchor to convert against;
 *   - the target is a science/test sortie (`none`);
 *   - an area target carries no usable centre coordinate.
 */
export function missionTargetToGeodetic(
  target: TargetSpec | null,
): GeodeticTargetRequest | null {
  if (target === null) return null
  switch (target.type) {
    case 'stationary':
      return {
        lat_deg: target.lat_deg,
        lon_deg: target.lon_deg,
        altitude_m: target.alt_m,
        altitude_reference: 'msl',
        velocity_ned: ZERO3,
        acceleration_ned: ZERO3,
        moving: false,
        // A manually-authored absolute altitude is not automatically terrain.
        // Map-pick provenance promotes this to true in buildTargetPoseForRun.
        is_ground_surface: target.altitudeMode === 'ground',
      }
    case 'moving': {
      const velocity_ned = headingSpeedToNed(
        target.speed_mps,
        target.heading_deg,
      )
      // `maneuverability_g` is a CAPABILITY ceiling and is NEVER turned into a
      // disturbance (that would fabricate one — Rule #36). The operator-authored
      // COMMANDED maneuver (`maneuver_g` + `maneuver_dir`) is the Zarchan Ch.5
      // homing-loop forcing function and maps to a constant `acceleration_ned`
      // ⊥ to the target heading; `maneuver_g = 0` ⇒ ZERO3 (constant velocity,
      // bit-exact legacy). This is the Rule #16 reach: the wizard's maneuver now
      // arrives at the closed-loop runner via `target_pose.acceleration_ned`.
      const acceleration_ned = maneuverAccelNed(
        target.maneuver_g,
        target.maneuver_dir,
        target.heading_deg,
      )
      // Ch.6 "Practical Evasive Maneuvers" (J-R7.CH6.1): `acceleration_ned` is
      // the AMPLITUDE; `maneuver_kind` shapes it over time in the runner's
      // `target_state_at` (constant = Ch.5 step; weave = barrel-roll sinusoid;
      // vertical_s = square wave). ω is only meaningful for the periodic kinds;
      // collapse to constant when the target is non-maneuvering so a zero-g
      // target stays bit-exact legacy (Rule #36: never fabricate a maneuver).
      const maneuvering = target.maneuver_g > 0 && target.maneuver_kind !== 'constant'
      return {
        lat_deg: target.initial_lat_deg,
        lon_deg: target.initial_lon_deg,
        altitude_m: target.initial_alt_m,
        altitude_reference: 'msl',
        velocity_ned,
        acceleration_ned,
        moving: true,
        is_ground_surface: target.altitudeMode === 'ground',
        maneuver_kind: maneuvering ? target.maneuver_kind : 'constant',
        maneuver_freq_rad_s: maneuvering ? target.maneuver_freq_rad_s : 0,
      }
    }
    case 'area': {
      // Aim at the footprint centre. circle = [lat, lon, radius_m];
      // polygon/rectangle = flat [lat, lon, ...] degree pairs (centroid).
      const centre =
        target.shape === 'circle'
          ? target.geometry.length >= 2
            ? { lat_deg: target.geometry[0], lon_deg: target.geometry[1] }
            : null
          : polygonCentroidDeg(target.geometry)
      if (centre === null) return null
      return {
        lat_deg: centre.lat_deg,
        lon_deg: centre.lon_deg,
        altitude_m: target.centerAltM ?? 0,
        altitude_reference: 'msl',
        velocity_ned: ZERO3,
        acceleration_ned: ZERO3,
        moving: false,
        is_ground_surface: target.altitudeMode === 'ground',
      }
    }
    case 'none':
      return null
  }
}

/**
 * Legacy/display adapter. Runtime run builders now send
 * `missionTargetToGeodetic()` and let the backend WGS84 SSOT derive NED; this
 * helper remains for local previews and pre-migration consumers only.
 */
export function missionTargetToPose(
  target: TargetSpec | null,
  launchSite: LaunchSiteSpec | null,
): TargetPoseRequest | null {
  if (launchSite === null) return null
  const geodetic = missionTargetToGeodetic(target)
  if (geodetic === null) return null
  return {
    position_ned: geodeticToNed(
      geodetic.lat_deg,
      geodetic.lon_deg,
      geodetic.altitude_m,
      launchSite,
    ),
    velocity_ned: geodetic.velocity_ned ?? ZERO3,
    acceleration_ned: geodetic.acceleration_ned ?? ZERO3,
    moving: geodetic.moving ?? false,
    maneuver_kind: geodetic.maneuver_kind,
    maneuver_freq_rad_s: geodetic.maneuver_freq_rad_s,
  }
}
