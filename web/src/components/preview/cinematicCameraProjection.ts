// SPDX-License-Identifier: Apache-2.0
//
// Pure true-scale camera composition for the Cesium/Three Cinema hybrid.

export type ProjectedCameraMode =
  | "chase"
  | "close"
  | "fins"
  | "director"
  | "flyby";

export interface CameraVector3 {
  readonly x: number;
  readonly y: number;
  readonly z: number;
}

export interface ProjectedCameraComposition {
  /** Desired vehicle length as a fraction of viewport height. */
  readonly targetFillFraction: number;
  /** Keeps very small vehicles out of near-plane / terrain-intersection trouble. */
  readonly minimumStandoffM: number;
}

export interface CloseCameraComposition {
  /** Euclidean camera-to-vehicle-reference distance. */
  readonly standoffM: number;
  /** Distance behind the body reference along the longitudinal axis. */
  readonly backM: number;
  /** Distance to the side in the body frame. */
  readonly sideM: number;
  /** Distance above the body reference in the body frame. */
  readonly liftM: number;
  /** Guaranteed angle between view direction and longitudinal axis. */
  readonly offAxisAngleRad: number;
}

/** A real three-quarter inspection angle, not an almost tail-on chase view. */
export const CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD = (65 * Math.PI) / 180;
/** Roll the perpendicular component upward so both side and dorsal shape read. */
export const CLOSE_CAMERA_AROUND_AXIS_ANGLE_RAD = (20 * Math.PI) / 180;

/**
 * Each camera composes the same physical vehicle for a different operator task.
 * These are optical framing targets, never mesh-scale multipliers.
 */
export const PROJECTED_CAMERA_COMPOSITION: Readonly<
  Record<ProjectedCameraMode, ProjectedCameraComposition>
> = Object.freeze({
  chase: Object.freeze({ targetFillFraction: 0.19, minimumStandoffM: 5 }),
  close: Object.freeze({ targetFillFraction: 0.46, minimumStandoffM: 1.5 }),
  fins: Object.freeze({ targetFillFraction: 0.34, minimumStandoffM: 0.9 }),
  director: Object.freeze({ targetFillFraction: 0.17, minimumStandoffM: 10 }),
  flyby: Object.freeze({ targetFillFraction: 0.11, minimumStandoffM: 18 }),
});

function requirePositiveFinite(value: number, name: string): void {
  if (!Number.isFinite(value) || value <= 0) {
    throw new RangeError(`${name} must be a positive finite number`);
  }
}

function requireVerticalFov(verticalFovRad: number): void {
  requirePositiveFinite(verticalFovRad, "verticalFovRad");
  if (verticalFovRad >= Math.PI) {
    throw new RangeError("verticalFovRad must be less than PI radians");
  }
}

/**
 * Perspective distance that projects a real vehicle length to a requested
 * fraction of viewport height:
 *
 *   distance = length / (2 * fill * tan(verticalFov / 2))
 */
export function projectedVehicleStandoffM(
  vehicleLengthM: number,
  verticalFovRad: number,
  mode: ProjectedCameraMode,
): number {
  requirePositiveFinite(vehicleLengthM, "vehicleLengthM");
  requireVerticalFov(verticalFovRad);
  const composition = PROJECTED_CAMERA_COMPOSITION[mode];
  const opticalDistanceM =
    vehicleLengthM /
    (2 * composition.targetFillFraction * Math.tan(verticalFovRad / 2));
  return Math.max(composition.minimumStandoffM, opticalDistanceM);
}

/** Exact inverse used by regression tests and camera diagnostics. */
export function projectedVehicleFillFraction(
  vehicleLengthM: number,
  distanceM: number,
  verticalFovRad: number,
): number {
  requirePositiveFinite(vehicleLengthM, "vehicleLengthM");
  requirePositiveFinite(distanceM, "distanceM");
  requireVerticalFov(verticalFovRad);
  return vehicleLengthM / (2 * distanceM * Math.tan(verticalFovRad / 2));
}

function requireAxisProjectionAngle(offAxisAngleRad: number): void {
  requirePositiveFinite(offAxisAngleRad, "offAxisAngleRad");
  if (offAxisAngleRad >= Math.PI) {
    throw new RangeError("offAxisAngleRad must be less than PI radians");
  }
}

/**
 * Exact perspective projection of a centred nose-to-tail segment.
 *
 * Unlike `projectedVehicleFillFraction`, this includes foreshortening and the
 * unequal endpoint depths created by an oblique camera. The result is the
 * fraction of viewport height occupied by the projected longitudinal axis.
 */
export function projectedVehicleAxisFillFraction(
  vehicleLengthM: number,
  distanceM: number,
  verticalFovRad: number,
  offAxisAngleRad: number,
): number {
  requirePositiveFinite(vehicleLengthM, "vehicleLengthM");
  requirePositiveFinite(distanceM, "distanceM");
  requireVerticalFov(verticalFovRad);
  requireAxisProjectionAngle(offAxisAngleRad);
  const halfLengthM = vehicleLengthM / 2;
  const axialHalfDepthM = halfLengthM * Math.abs(Math.cos(offAxisAngleRad));
  if (distanceM <= axialHalfDepthM) {
    throw new RangeError(
      "distanceM must keep both vehicle endpoints in front of the camera",
    );
  }
  const projectedHalfSpanM = halfLengthM * Math.sin(offAxisAngleRad);
  const tanHalfFov = Math.tan(verticalFovRad / 2);
  const nearEndpoint =
    projectedHalfSpanM / ((distanceM - axialHalfDepthM) * tanHalfFov);
  const farEndpoint =
    projectedHalfSpanM / ((distanceM + axialHalfDepthM) * tanHalfFov);
  return (nearEndpoint + farEndpoint) / 2;
}

/**
 * Exact camera distance for a requested oblique nose-to-tail occupancy.
 * Solves the inverse of `projectedVehicleAxisFillFraction` analytically.
 */
export function projectedVehicleAxisStandoffM(
  vehicleLengthM: number,
  verticalFovRad: number,
  targetFillFraction: number,
  offAxisAngleRad: number,
  minimumStandoffM: number,
): number {
  requirePositiveFinite(vehicleLengthM, "vehicleLengthM");
  requireVerticalFov(verticalFovRad);
  requirePositiveFinite(targetFillFraction, "targetFillFraction");
  requireAxisProjectionAngle(offAxisAngleRad);
  requirePositiveFinite(minimumStandoffM, "minimumStandoffM");
  const halfLengthM = vehicleLengthM / 2;
  const sinAngle = Math.sin(offAxisAngleRad);
  const cosAngle = Math.cos(offAxisAngleRad);
  const fillTimesTan = targetFillFraction * Math.tan(verticalFovRad / 2);
  const discriminant =
    halfLengthM *
    halfLengthM *
    (sinAngle * sinAngle +
      4 * fillTimesTan * fillTimesTan * cosAngle * cosAngle);
  const opticalDistanceM =
    (halfLengthM * sinAngle + Math.sqrt(discriminant)) / (2 * fillTimesTan);
  return Math.max(minimumStandoffM, opticalDistanceM);
}

/**
 * Body-local Close pose whose screen occupancy remains true after
 * foreshortening. The camera aims at the vehicle reference point; only optics
 * change, never the model scale or geometry.
 */
export function closeCameraCompositionM(
  vehicleLengthM: number,
  verticalFovRad: number,
): CloseCameraComposition {
  const config = PROJECTED_CAMERA_COMPOSITION.close;
  const standoffM = projectedVehicleAxisStandoffM(
    vehicleLengthM,
    verticalFovRad,
    config.targetFillFraction,
    CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD,
    config.minimumStandoffM,
  );
  const perpendicularM = standoffM * Math.sin(CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD);
  return Object.freeze({
    standoffM,
    backM: standoffM * Math.cos(CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD),
    sideM: perpendicularM * Math.cos(CLOSE_CAMERA_AROUND_AXIS_ANGLE_RAD),
    liftM: perpendicularM * Math.sin(CLOSE_CAMERA_AROUND_AXIS_ANGLE_RAD),
    offAxisAngleRad: CLOSE_CAMERA_OFF_AXIS_ANGLE_RAD,
  });
}

/**
 * Unit direction from a live camera position to the vehicle target.
 *
 * Cesium may raise an auto-composed camera after `setView` to keep it outside
 * refined terrain. That safety adjustment changes the position but not the
 * old direction, so a paused vehicle can leave the viewport unless Cinema
 * explicitly re-establishes this target lock from the *actual* camera pose.
 */
export function cameraTargetDirection(
  cameraPosition: CameraVector3,
  targetPosition: CameraVector3,
): CameraVector3 {
  const x = targetPosition.x - cameraPosition.x;
  const y = targetPosition.y - cameraPosition.y;
  const z = targetPosition.z - cameraPosition.z;
  const magnitude = Math.hypot(x, y, z);
  if (!Number.isFinite(magnitude) || magnitude <= 0) {
    throw new RangeError(
      "cameraPosition and targetPosition must be distinct finite vectors",
    );
  }
  return { x: x / magnitude, y: y / magnitude, z: z / magnitude };
}

/** True when the live Cesium direction no longer points at the vehicle. */
export function cameraTargetLockNeedsRefresh(
  cameraPosition: CameraVector3,
  cameraDirection: CameraVector3,
  targetPosition: CameraVector3,
  directionEpsilon: number,
): boolean {
  if (!Number.isFinite(directionEpsilon) || directionEpsilon < 0) {
    throw new RangeError("directionEpsilon must be finite and non-negative");
  }
  const targetDirection = cameraTargetDirection(cameraPosition, targetPosition);
  return (
    Math.abs(targetDirection.x - cameraDirection.x) > directionEpsilon ||
    Math.abs(targetDirection.y - cameraDirection.y) > directionEpsilon ||
    Math.abs(targetDirection.z - cameraDirection.z) > directionEpsilon
  );
}
