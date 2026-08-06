// SPDX-License-Identifier: Apache-2.0
// scene-scaling.ts — J-CINEMA.3.1 (F-EXPERT-3) adaptive Cinema scene scale.
//
// The Cinema renders the rocket's NED trajectory into a fixed Three.js scene.
// The legacy `DEFAULT_NED_TO_SCENE` hard-coded `altitudeScale = 1/500`, tuned
// for a ~1500 m hobby-rocket apogee. A 15 km tactical rocket then drew a
// trajectory 10× past the camera far plane; a 150 km ICBM flew entirely out of
// the frame; and a sub-km apogee was a dot. The 3D scene contradicted the run.
//
// The fix normalises the trajectory to a FIXED apparent size: whatever the
// real apogee, it maps to ~`SCENE_APOGEE_UNITS` scene units. Because the
// apogee is always normalised, the existing camera near/far + fog + starfield
// already frame every vehicle — only the NED→scene scale changes. The apogee
// is sourced from the actual run (telemetry max altitude), so the scale tracks
// the vehicle the operator is actually viewing.
//
// Pure logic (no Three.js, no Vue) so the scale law is unit-testable.
//
// @req SR-UX-067

import type { NedToScene } from '@/components/playground/flightTrail'

/** Scene units the apogee maps to. Chosen so 1500 m → 1/500 (the legacy
 *  default), keeping every prior hobby-rocket replay bit-identical. */
export const SCENE_APOGEE_UNITS = 3.0

/** Apogee used when no run telemetry is available yet (first paint / idle). */
export const DEFAULT_APOGEE_M = 1500

/**
 * Scene scale for a given apogee. `altitudeScale = SCENE_APOGEE_UNITS / apogee`
 * keeps the apogee at a constant apparent height regardless of envelope.
 * Non-finite / non-positive apogees fall back to the default so the scene
 * never collapses to NaN or a zero-scale singularity.
 */
export function scaleForApogee(apogeeM: number): NedToScene {
  const a = Number.isFinite(apogeeM) && apogeeM > 0 ? apogeeM : DEFAULT_APOGEE_M
  const altitudeScale = SCENE_APOGEE_UNITS / a
  return { altitudeScale, horizontalScale: altitudeScale }
}

/** Scalar used for vehicle meshes and metre-based visual offsets inside the
 * same Cinema scene as the scaled NED trajectory. */
export function sceneScalarFromNedScale(scale: NedToScene): number {
  if (Number.isFinite(scale.horizontalScale) && scale.horizontalScale > 0) {
    return scale.horizontalScale
  }
  if (Number.isFinite(scale.altitudeScale) && scale.altitudeScale > 0) {
    return scale.altitudeScale
  }
  return SCENE_APOGEE_UNITS / DEFAULT_APOGEE_M
}

/** Deep equality on the two scale factors — lets the Cinema skip a trail
 *  rebuild when the apogee (hence scale) is unchanged (no thrash). */
export function sameScaling(a: NedToScene, b: NedToScene): boolean {
  return a.altitudeScale === b.altitudeScale && a.horizontalScale === b.horizontalScale
}

/** Largest altitude (m) seen across a telemetry sample list, or the default
 *  when the list is empty/absent. The apogee is the natural scale reference:
 *  it is the highest point the trajectory must keep in frame. */
export function apogeeFromSamples(
  samples: ReadonlyArray<{ alt?: number }> | null | undefined,
): number {
  if (!samples || samples.length === 0) return DEFAULT_APOGEE_M
  let max = 0
  for (const s of samples) {
    const a = s.alt ?? 0
    if (a > max) max = a
  }
  return max > 0 ? max : DEFAULT_APOGEE_M
}
