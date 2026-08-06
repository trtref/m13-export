/**
 * Launcher auto-adaptive camera framing — J-LPL Phase 6.
 *
 * A **pure** (no Three.js scene side effects) module that derives the
 * orbit distance + default camera pose + OrbitControls min/max clamps
 * from the launcher's bounding-sphere radius, the camera's vertical
 * FOV, and the viewport aspect. Extracted from the inline
 * `autoFitCamera` heuristic that previously lived in
 * `LauncherComposer.vue` so the framing math is unit-testable in
 * isolation (no WebGL context, no jsdom canvas).
 *
 * Why a dedicated module (Rule #23 SSOT)
 * --------------------------------------
 * Two consumers need identical launcher framing: the Stage-2.3 wizard
 * preview (`LaunchPlatformPreviewRail.vue` → `LauncherComposer.vue`)
 * and the Stage-4 cinematic replay's launcher region. Keeping the math
 * in one tested place means a 0.3 m shoulder tube and a 70 m Falcon-9
 * tower frame the same way in both surfaces without per-archetype or
 * per-surface tuning.
 *
 * The framing invariant (J-LPL Addition C / Rule #85)
 * ---------------------------------------------------
 * The orbit distance is `radius / sin(bind) / fillFraction`, where
 * `bind` is the SMALLER of the half vertical FOV and the half
 * horizontal FOV (so the silhouette fits on the tighter screen axis).
 * Because the distance scales **linearly** with `radius`, the
 * silhouette occupies a CONSTANT fraction (`fillFraction`, default
 * 0.70) of the binding viewport axis at every size. Consequences,
 * both asserted in `launcherCamera.spec.ts`:
 *
 *   1. **Full-mesh-visible at extremes.** At the framing distance the
 *      silhouette subtends `asin(fillFraction · sin(bind)) < bind`, so
 *      the whole bounding sphere is inside the frustum with margin —
 *      a 50 m rail and a 40 m silo are never clipped.
 *   2. **No swamping at small values.** The same constant fraction
 *      means a 0.3 m tube fills `fillFraction` of the frame, never a
 *      sub-pixel speck — comfortably above the ≥30 % acceptance bar.
 *
 * Deliberate non-goal: adapting the FOV (Rule #38 honest scope)
 * -------------------------------------------------------------
 * The plan named "orbit radius + FOV". We adapt the orbit radius ONLY
 * and keep the FOV fixed. Radius scaling already yields a constant fill
 * fraction across the entire schema envelope, so changing the FOV would
 * add nothing but perspective distortion (a wide FOV fish-eyes a small
 * tube; a narrow FOV flattens a tall tower). The honest, world-class
 * choice is a constant cinematic FOV with a distance that tracks size.
 *
 * Adversarial safety (Rule #12)
 * -----------------------------
 * Every input is sanitised: a non-finite / non-positive `radius`,
 * `fovDeg`, `aspect`, or `fillFraction` falls back to a sane default so
 * a degenerate wizard spec (zero-size placeholder mid-authoring) can
 * never produce a NaN distance that blanks the viewport or throws the
 * camera inside the mesh.
 *
 * @req SR-LAUNCH-3D-001
 */
import { Vector3 } from 'three'

import type { LauncherCameraPreset } from '@/components/wizard/launchers/cameraPresetTypes'
import type { LauncherArchetype } from '@/types/rocket'

export type { LauncherCameraPreset }

// ──────────────────────────────────────────────────────────────────────────
// Constants
// ──────────────────────────────────────────────────────────────────────────

/** Fraction of the binding viewport axis the silhouette should fill. */
export const DEFAULT_FILL_FRACTION = 0.7

/**
 * A swept low-poly aircraft occupies less horizontal area than its rectangular
 * X/Z bounds. Browser calibration against the complete representative carrier
 * gives a stable 0.75 silhouette-to-AABB ratio for the default underside view.
 */
export const AIRCRAFT_SILHOUETTE_COVERAGE = 0.75

/**
 * Distance used when the launcher bounds are degenerate (radius ≈ 0,
 * e.g. an empty placeholder while the operator is still filling the
 * form). Keeps the camera a sane stand-off so the next valid rebuild
 * tweens from a reasonable pose rather than from inside the origin.
 */
export const DEGENERATE_DISTANCE_M = 3.0

/** Below this the bounds are treated as degenerate. */
const MIN_RADIUS_M = 1e-3

// ──────────────────────────────────────────────────────────────────────────
// Inputs / outputs
// ──────────────────────────────────────────────────────────────────────────

export interface LauncherFrameInput {
  /** Bounding-sphere radius of the launcher silhouette [m]. */
  radius: number
  /** Geometric centre of the launcher [world metres]. */
  center: Vector3
  /** Vertical field of view of the perspective camera [deg]. */
  fovDeg: number
  /** Viewport aspect ratio (width / height). */
  aspect: number
  /** Fraction of the binding axis to fill (0, 1]. Default 0.70. */
  fillFraction?: number
}

export interface LauncherFrame {
  /** Orbit distance from `target` to the camera [m]. */
  distance: number
  /** Camera focus point (== launcher centre). */
  target: Vector3
  /** Default three-quarter camera position. */
  position: Vector3
  /** OrbitControls lower clamp [m] (stops the camera entering the mesh). */
  minDistance: number
  /** OrbitControls upper clamp [m]. */
  maxDistance: number
}

export interface LauncherInspectionFrameInput {
  archetype: LauncherArchetype
  /** Tight procedural-hardware bounds (terrain/pads/hidden anchors excluded). */
  size: Vector3
  center: Vector3
  fovDeg: number
  aspect: number
  /** Desired horizontal occupancy. Defaults to the 70% inspection contract. */
  horizontalFillFraction?: number
}

export type LauncherInspectionProfile =
  | 'horizontal-side'
  | 'vertical-ground'
  | 'handheld-three-quarter'
  | 'aircraft-station-three-quarter'
  | 'installation-three-quarter'

export function launcherInspectionProfile(
  archetype: LauncherArchetype,
): LauncherInspectionProfile {
  switch (archetype) {
    case 'tower':
      return 'vertical-ground'
    case 'silo':
    case 'canister_vls':
      return 'installation-three-quarter'
    case 'tube':
    case 'soft_tube':
    case 'free_body':
      return 'handheld-three-quarter'
    case 'aircraft_pylon':
    case 'aircraft_rail':
      return 'aircraft-station-three-quarter'
    case 'rail':
    case 'tel':
      return 'horizontal-side'
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Sanitisers
// ──────────────────────────────────────────────────────────────────────────

function finitePositive(value: number, fallback: number): number {
  return Number.isFinite(value) && value > 0 ? value : fallback
}

// ──────────────────────────────────────────────────────────────────────────
// Core math
// ──────────────────────────────────────────────────────────────────────────

/**
 * The binding half-angle [rad] — the smaller of the half vertical FOV
 * and the half horizontal FOV. For a landscape viewport (aspect > 1)
 * the vertical axis binds; for a portrait viewport (aspect < 1) the
 * horizontal axis binds. Framing on the binding axis guarantees the
 * silhouette fits on BOTH axes.
 */
export function bindingHalfAngleRad(fovDeg: number, aspect: number): number {
  const fov = finitePositive(fovDeg, 32)
  const asp = finitePositive(aspect, 1)
  const vHalf = (fov * Math.PI) / 360 // = fov/2 in radians
  const hHalf = Math.atan(Math.tan(vHalf) * asp)
  return Math.min(vHalf, hHalf)
}

/**
 * Orbit distance that frames a bounding sphere of `radius` so it fills
 * `fillFraction` of the binding viewport axis. Linear in `radius`, so
 * the fill fraction is identical at every launcher size.
 */
export function frameDistance(
  radius: number,
  fovDeg: number,
  aspect: number,
  fillFraction: number = DEFAULT_FILL_FRACTION,
): number {
  if (!(Number.isFinite(radius) && radius > MIN_RADIUS_M)) {
    return DEGENERATE_DISTANCE_M
  }
  const fill = Math.min(1, finitePositive(fillFraction, DEFAULT_FILL_FRACTION))
  const bind = bindingHalfAngleRad(fovDeg, aspect)
  return radius / Math.sin(bind) / fill
}

/**
 * Full framing solution: distance + default three-quarter pose +
 * OrbitControls clamps. The position offsets (`+x·0.5`, `+z·0.85`,
 * `y = max(radius·0.25, 0.5)`) reproduce the prior `autoFitCamera`
 * three-quarter framing so ground archetypes read as 3D rather than
 * orthographic side-on.
 */
export function frameLauncher(input: LauncherFrameInput): LauncherFrame {
  const distance = frameDistance(
    input.radius,
    input.fovDeg,
    input.aspect,
    input.fillFraction,
  )
  const center = input.center
  const target = center.clone()
  const liftY = Math.max(
    (Number.isFinite(input.radius) ? input.radius : 0) * 0.25,
    0.5,
  )
  const position = new Vector3(
    center.x + distance * 0.5,
    center.y + liftY,
    center.z + distance * 0.85,
  )
  return {
    distance,
    target,
    position,
    minDistance: Math.max(0.5, distance * 0.25),
    maxDistance: distance * 4.0,
  }
}

/**
 * Deterministic side-on framing for compact static launcher inspection.
 *
 * Unlike `frameLauncher`, which conservatively fits a bounding sphere for a
 * live rocket/trajectory, this function fits the launcher's longest ground
 * axis to an explicit horizontal fraction.  The camera stands perpendicular
 * to that axis so a rail does not collapse into a foreshortened speck.
 */
export function frameLauncherInspection(
  input: LauncherInspectionFrameInput,
): LauncherFrame {
  const aspect = finitePositive(input.aspect, 1)
  const fov = finitePositive(input.fovDeg, 32)
  const fill = Math.min(
    0.9,
    finitePositive(
      input.horizontalFillFraction ?? DEFAULT_FILL_FRACTION,
      DEFAULT_FILL_FRACTION,
    ),
  )
  const vHalf = (fov * Math.PI) / 360
  const hHalf = Math.atan(Math.tan(vHalf) * aspect)
  const sizeX = finitePositive(input.size.x, MIN_RADIUS_M)
  const sizeY = finitePositive(input.size.y, MIN_RADIUS_M)
  const sizeZ = finitePositive(input.size.z, MIN_RADIUS_M)
  const target = input.center.clone()
  const position = target.clone()
  const profile = launcherInspectionProfile(input.archetype)

  if (profile === 'vertical-ground') {
    const boundsCenterY = target.y
    // The preview's fixed HUD occupies the upper portion of the WebGL
    // viewport. Aim above the geometric centre so tall infrastructure lands
    // below that overlay while the camera itself remains near the ground.
    target.y += sizeY * 0.17
    const standOff = Math.max(0.6, sizeY / (2 * Math.tan(vHalf) * fill))
    const groundY = boundsCenterY - sizeY / 2
    if (input.archetype === 'tower') {
      position.set(
        target.x + standOff,
        groundY + Math.max(8, Math.min(12, sizeY * 0.22)),
        target.z + standOff * 0.25,
      )
    } else {
      position.set(
        target.x + standOff * 0.72,
        groundY + Math.max(0.35, Math.min(3, sizeY * 0.08)),
        target.z + standOff * 0.72,
      )
    }
  } else if (profile === 'horizontal-side') {
    const span = Math.max(sizeX, sizeZ)
    const occupancyScale =
      input.archetype === 'tel'
        ? 0.72
        : input.archetype === 'rail'
          ? 0.82
          : 1
    const standOff =
      Math.max(0.35, span / (2 * Math.tan(hHalf) * fill)) * occupancyScale
    const lift = Math.max(0.18, sizeY * 0.16)
    if (sizeZ >= sizeX) {
      position.add(new Vector3(standOff, lift, standOff * 0.08))
    } else {
      position.add(new Vector3(standOff * 0.08, lift, standOff))
    }
  } else if (profile === 'aircraft-station-three-quarter') {
    if (input.archetype === 'aircraft_pylon') {
      // Bias the inspected mount below the fixed HUD instead of letting its
      // upper adapter plate disappear under the overlay.
      target.y += sizeY * 0.18
      position.copy(target)
    }
    // Fit the projected X/Z planform, not only its largest axis. A carrier
    // viewed three-quarter underside exposes both span and length; the old
    // per-archetype stand-off multiplier reduced the pylon view below 50%.
    // The 4% perspective-depth margin gives ~67% horizontal occupancy with
    // the default 0.70 contract while keeping both wing tips safely visible.
    const viewDirection = new Vector3(0.56, -0.3, 0.78).normalize()
    const horizontalLength = Math.hypot(viewDirection.x, viewDirection.z)
    const rightX = Math.abs(viewDirection.z / horizontalLength)
    const rightZ = Math.abs(viewDirection.x / horizontalLength)
    const projectedWidth =
      (rightX * sizeX + rightZ * sizeZ) * AIRCRAFT_SILHOUETTE_COVERAGE
    const perspectiveSafety = 1.04
    const distance = Math.max(
      0.35,
      (projectedWidth / (2 * Math.tan(hHalf) * fill)) * perspectiveSafety,
    )
    position.add(viewDirection.multiplyScalar(distance))
  } else if (profile === 'installation-three-quarter') {
    const span = Math.max(sizeX, sizeZ)
    const standOff = Math.max(0.5, span / (2 * Math.tan(hHalf) * fill))
    target.y += sizeY * 0.08
    position.copy(target).add(
      new Vector3(standOff * 0.68, standOff * 0.5, standOff * 0.68),
    )
  } else {
    const bind = Math.min(vHalf, hHalf)
    const span = Math.max(sizeX, sizeY, sizeZ)
    const standOff = Math.max(0.35, span / (2 * Math.tan(bind) * fill))
    position.add(
      new Vector3(standOff * 0.68, standOff * 0.16, standOff * 0.68),
    )
  }
  const distance = position.distanceTo(target)
  return {
    distance,
    target,
    position,
    minDistance: Math.max(0.25, distance * 0.28),
    maxDistance: distance * 4,
  }
}

/**
 * World-space camera pose for a named preset, scaled by the framing
 * `distance` so every preset frames a 1 m tube and a 70 m tower without
 * per-archetype tuning. Ported verbatim from `LauncherComposer`'s
 * inline `computePresetPose` so the presets stay testable.
 */
export function launcherPresetPose(
  preset: LauncherCameraPreset,
  target: Vector3,
  distance: number,
): { position: Vector3; target: Vector3 } {
  const t = target.clone()
  const d = distance
  switch (preset) {
    case 'front':
      return {
        position: t.clone().add(new Vector3(0, d * 0.18, d)),
        target: t,
      }
    case 'side':
      return {
        position: t.clone().add(new Vector3(d, d * 0.18, 0)),
        target: t,
      }
    case '3q':
      return {
        position: t.clone().add(new Vector3(d * 0.74, d * 0.3, d * 0.74)),
        target: t,
      }
    case 'top':
      return {
        position: t.clone().add(new Vector3(0.001, d * 1.15, 0.001)),
        target: t,
      }
    case 'operator':
      return {
        position: t.clone().add(new Vector3(d * 0.55, 0.4, d * 0.55)),
        target: t.clone().add(new Vector3(0, 0.2, 0)),
      }
    default:
      // Exhaustive over LauncherCameraPreset; the default keeps the
      // return type non-optional and gives a sane fallback (3q) if a
      // new preset name is added before this switch is extended.
      return {
        position: t.clone().add(new Vector3(d * 0.74, d * 0.3, d * 0.74)),
        target: t,
      }
  }
}
