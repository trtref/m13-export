// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5J -- reusable camera frame driver for PreviewCinematic.

import * as THREE from "three";

import {
  DEFAULT_CINEMA_CAMERA,
  applyCameraMode,
  type CinemaCameraConfig,
  type CinemaCameraMode,
} from "@/components/playground/cinemaCamera";
import { cameraShakeOffset } from "@/components/playground/crashDetector";
import { bindingHalfAngleRad } from "@/lib/three/launcherCamera";

export type { CinemaCameraMode } from "@/components/playground/cinemaCamera";

export interface ApplyPreviewCinematicCameraFrameOptions {
  camera: THREE.PerspectiveCamera | null;
  rocketGroup: THREE.Object3D | null;
  controlSurfaces?: readonly THREE.Object3D[];
  cameraMode: CinemaCameraMode;
  elapsedSec: number;
  shakeStartSec: number;
  sceneUnitsPerMeter: number;
}

export interface PreviewCinematicCameraFrameGeometry {
  readonly rocketPosition: THREE.Vector3;
  readonly rocketForward: THREE.Vector3;
}

const CAMERA_POSITION_TAU_S = 0.22;
const CAMERA_FORWARD_TAU_S = 0.32;
const CAMERA_FILTER_RESET_GAP_S = 0.75;
const CAMERA_TARGET_RESET_DISTANCE_M = 120;
const MIN_CAMERA_FORWARD_DELTA_UNITS_SQ = 1e-6;
const CAMERA_NEAR_PLANE_M = 0.02;
const MIN_CAMERA_NEAR_UNITS = 1e-6;
const DEFAULT_CAMERA_FOV_DEG = 38;
const TRACKING_CAMERA_FOV_DEG = 18;
const CLOSE_CAMERA_FOV_DEG = 34;
const FINS_CAMERA_FOV_DEG = 32;
const DIRECTOR_CAMERA_FOV_DEG = 24;
const FLYBY_CAMERA_FOV_DEG = 30;
const TRACKING_FILL_FRACTION = 0.9;
const MIN_TRACKING_RADIUS_UNITS = 1e-9;
const MIN_TRACKING_RADIUS_M = 3;
const MIN_TRACKING_LIFT_M = 1.2;

export interface PreviewCinematicCameraFrameDriver {
  readonly frame: PreviewCinematicCameraFrameGeometry;
  applyFrame: (
    options: ApplyPreviewCinematicCameraFrameOptions,
  ) => PreviewCinematicCameraFrameGeometry | null;
}

function finitePositive(value: number): boolean {
  return Number.isFinite(value) && value > 0;
}

function trackingDistanceForRadius(
  radiusSceneUnits: number,
  fovDeg: number,
  aspect: number,
): number | null {
  if (
    !finitePositive(radiusSceneUnits) ||
    radiusSceneUnits <= MIN_TRACKING_RADIUS_UNITS
  ) {
    return null;
  }
  const bind = bindingHalfAngleRad(fovDeg, aspect);
  const denom = Math.sin(bind) * TRACKING_FILL_FRACTION;
  if (!finitePositive(denom)) return null;
  return radiusSceneUnits / denom;
}

function scaledCameraConfig(
  sceneUnitsPerMeter: number,
  cameraMode: CinemaCameraMode,
  frameRadiusSceneUnits: number | null,
  fovDeg: number,
  aspect: number,
): CinemaCameraConfig {
  const baseFollowRadius =
    Math.max(DEFAULT_CINEMA_CAMERA.followRadius, MIN_TRACKING_RADIUS_M) *
    sceneUnitsPerMeter;
  const baseChaseDistance =
    Math.max(DEFAULT_CINEMA_CAMERA.chaseDistance, MIN_TRACKING_RADIUS_M) *
    sceneUnitsPerMeter;
  const trackingDistance =
    cameraMode === "follow" ||
    cameraMode === "close" ||
    cameraMode === "fins" ||
    cameraMode === "director" ||
    cameraMode === "flyby" ||
    cameraMode === "chase" ||
    cameraMode === "target"
      ? trackingDistanceForRadius(
          frameRadiusSceneUnits ?? Number.NaN,
          fovDeg,
          aspect,
        )
      : null;

  const followRadius = Math.max(
    baseFollowRadius,
    trackingDistance !== null ? trackingDistance * 0.78 : 0,
  );
  const chaseDistance = Math.max(
    baseChaseDistance,
    trackingDistance !== null ? trackingDistance * 0.72 : 0,
  );
  const closeDistance = Math.max(
    DEFAULT_CINEMA_CAMERA.closeDistance * sceneUnitsPerMeter,
    trackingDistance !== null ? trackingDistance * 0.32 : 0,
  );
  const finsDistance = Math.max(
    DEFAULT_CINEMA_CAMERA.finsDistance * sceneUnitsPerMeter,
    trackingDistance !== null ? trackingDistance * 0.95 : 0,
  );
  const directorDistance = Math.max(
    DEFAULT_CINEMA_CAMERA.directorDistance * sceneUnitsPerMeter,
    trackingDistance !== null ? trackingDistance * 0.75 : 0,
  );
  const flybySideOffset = Math.max(
    DEFAULT_CINEMA_CAMERA.flybySideOffset * sceneUnitsPerMeter,
    trackingDistance !== null ? trackingDistance * 0.95 : 0,
  );
  // True-scale rockets need optical stand-off to stay readable. If the camera
  // stays only centimetres/metres above the target while that stand-off grows,
  // the ground is viewed at a grazing angle and real imagery collapses into
  // horizon bands. Lift the tracking cameras as a fraction of their stand-off
  // so the terrain under the vehicle remains legible without scaling the mesh.
  const trackingLift = Math.max(
    MIN_TRACKING_LIFT_M * sceneUnitsPerMeter,
    frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 1.25 : 0,
    trackingDistance !== null ? trackingDistance * 0.24 : 0,
  );

  return {
    ...DEFAULT_CINEMA_CAMERA,
    followRadius,
    followHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.followHeight * sceneUnitsPerMeter,
      trackingLift,
    ),
    followBobHeight: DEFAULT_CINEMA_CAMERA.followBobHeight * sceneUnitsPerMeter,
    chaseDistance,
    chaseHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.chaseHeight * sceneUnitsPerMeter,
      trackingLift,
    ),
    closeDistance,
    closeSideOffset: Math.max(
      DEFAULT_CINEMA_CAMERA.closeSideOffset * sceneUnitsPerMeter,
      closeDistance * 0.18,
    ),
    closeHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.closeHeight * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 0.28 : 0,
      closeDistance * 0.1,
    ),
    closeLookAhead: Math.max(
      DEFAULT_CINEMA_CAMERA.closeLookAhead * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 0.8 : 0,
    ),
    finsDistance,
    finsSideOffset: Math.max(
      DEFAULT_CINEMA_CAMERA.finsSideOffset * sceneUnitsPerMeter,
      trackingDistance !== null ? trackingDistance * 0.58 : 0,
    ),
    finsHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.finsHeight * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 0.5 : 0,
      trackingDistance !== null ? trackingDistance * 0.22 : 0,
    ),
    directorDistance,
    directorSideOffset: Math.max(
      DEFAULT_CINEMA_CAMERA.directorSideOffset * sceneUnitsPerMeter,
      directorDistance * 0.38,
    ),
    directorHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.directorHeight * sceneUnitsPerMeter,
      trackingLift * 0.95,
    ),
    directorLookAhead: Math.max(
      DEFAULT_CINEMA_CAMERA.directorLookAhead * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 1.8 : 0,
    ),
    flybySideOffset,
    flybyBackDistance: Math.max(
      DEFAULT_CINEMA_CAMERA.flybyBackDistance * sceneUnitsPerMeter,
      trackingDistance !== null ? trackingDistance * 0.18 : 0,
    ),
    flybyHeight: Math.max(
      DEFAULT_CINEMA_CAMERA.flybyHeight * sceneUnitsPerMeter,
      trackingLift * 0.9,
    ),
    flybyLookAhead: Math.max(
      DEFAULT_CINEMA_CAMERA.flybyLookAhead * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 1.2 : 0,
    ),
    groundHeight: DEFAULT_CINEMA_CAMERA.groundHeight * sceneUnitsPerMeter,
  };
}

function cameraNearPlaneForScale(sceneUnitsPerMeter: number): number {
  return Math.max(
    MIN_CAMERA_NEAR_UNITS,
    CAMERA_NEAR_PLANE_M * sceneUnitsPerMeter,
  );
}

function cameraFovForMode(mode: CinemaCameraMode): number {
  // J-CINEMA-TRUE-SCALE-FRAMING — keep the mesh true-scale and use optics for
  // inspectability. Tracking-camera views use narrower lenses so the true-size
  // vehicle stays readable without changing its world size.
  if (mode === "close") return CLOSE_CAMERA_FOV_DEG;
  if (mode === "fins") return FINS_CAMERA_FOV_DEG;
  if (mode === "director") return DIRECTOR_CAMERA_FOV_DEG;
  if (mode === "flyby") return FLYBY_CAMERA_FOV_DEG;
  return mode === "follow" || mode === "chase" || mode === "target"
    ? TRACKING_CAMERA_FOV_DEG
    : DEFAULT_CAMERA_FOV_DEG;
}

export function createPreviewCinematicCameraFrameDriver(): PreviewCinematicCameraFrameDriver {
  const rocketBounds = new THREE.Box3();
  const rocketSphere = new THREE.Sphere();
  const rocketPosition = new THREE.Vector3();
  const rocketForward = new THREE.Vector3();
  const cameraFocusPosition = new THREE.Vector3();
  const cameraTargetPosition = new THREE.Vector3();
  const cameraTargetForward = new THREE.Vector3(1, 0, 0);
  const previousRocketPosition = new THREE.Vector3();
  const positionDelta = new THREE.Vector3();
  const frame: PreviewCinematicCameraFrameGeometry = {
    rocketPosition,
    rocketForward,
  };
  let cameraTargetInitialized = false;
  let lastElapsedSec = Number.NaN;
  let lastCameraMode: CinemaCameraMode | null = null;
  let lastSceneUnitsPerMeter = Number.NaN;

  function smoothingAlpha(dt_s: number, tau_s: number): number {
    if (!Number.isFinite(dt_s) || dt_s <= 0) return 1;
    return 1 - Math.exp(-dt_s / tau_s);
  }

  function resetCameraTarget(): void {
    cameraTargetPosition.copy(rocketPosition);
    previousRocketPosition.copy(rocketPosition);
    cameraTargetForward.copy(rocketForward);
    if (cameraTargetForward.lengthSq() <= MIN_CAMERA_FORWARD_DELTA_UNITS_SQ) {
      cameraTargetForward.set(1, 0, 0);
    } else {
      cameraTargetForward.normalize();
    }
    cameraTargetInitialized = true;
  }

  function updateCameraTarget(
    elapsedSec: number,
    resetDistanceSceneUnits: number,
  ): boolean {
    const dt_s = Number.isFinite(lastElapsedSec)
      ? elapsedSec - lastElapsedSec
      : 0;
    const jumpDistanceSq = cameraTargetInitialized
      ? rocketPosition.distanceToSquared(previousRocketPosition)
      : 0;
    const resetDistanceSq = resetDistanceSceneUnits * resetDistanceSceneUnits;
    const shouldReset =
      !cameraTargetInitialized ||
      !Number.isFinite(dt_s) ||
      dt_s < 0 ||
      dt_s > CAMERA_FILTER_RESET_GAP_S ||
      (Number.isFinite(resetDistanceSq) &&
        resetDistanceSq > 0 &&
        jumpDistanceSq > resetDistanceSq);

    if (shouldReset) {
      resetCameraTarget();
      lastElapsedSec = elapsedSec;
      return true;
    }

    const positionAlpha = smoothingAlpha(dt_s, CAMERA_POSITION_TAU_S);
    const forwardAlpha = smoothingAlpha(dt_s, CAMERA_FORWARD_TAU_S);
    cameraTargetPosition.lerp(rocketPosition, positionAlpha);

    positionDelta.copy(rocketPosition).sub(previousRocketPosition);
    if (positionDelta.lengthSq() > MIN_CAMERA_FORWARD_DELTA_UNITS_SQ) {
      positionDelta.normalize();
      cameraTargetForward.lerp(positionDelta, forwardAlpha).normalize();
    }

    previousRocketPosition.copy(rocketPosition);
    lastElapsedSec = elapsedSec;
    return false;
  }

  function rocketFrameRadiusSceneUnits(
    rocketGroup: THREE.Object3D,
  ): number | null {
    rocketBounds.setFromObject(rocketGroup);
    if (rocketBounds.isEmpty()) return null;
    rocketBounds.getBoundingSphere(rocketSphere);
    return finitePositive(rocketSphere.radius) ? rocketSphere.radius : null;
  }

  function controlSurfaceFrame(
    controlSurfaces: readonly THREE.Object3D[] | undefined,
  ): { center: THREE.Vector3; radius: number } | null {
    if (!controlSurfaces || controlSurfaces.length === 0) return null;
    rocketBounds.makeEmpty();
    for (const surface of controlSurfaces) rocketBounds.expandByObject(surface);
    if (rocketBounds.isEmpty()) return null;
    rocketBounds.getBoundingSphere(rocketSphere);
    return finitePositive(rocketSphere.radius)
      ? { center: rocketSphere.center, radius: rocketSphere.radius }
      : null;
  }

  function applyFrame(
    options: ApplyPreviewCinematicCameraFrameOptions,
  ): PreviewCinematicCameraFrameGeometry | null {
    const {
      camera,
      rocketGroup,
      controlSurfaces,
      cameraMode,
      elapsedSec,
      shakeStartSec,
      sceneUnitsPerMeter,
    } = options;

    if (!camera || !rocketGroup) return null;

    rocketPosition.copy(rocketGroup.position);
    rocketForward.set(0, 1, 0).applyQuaternion(rocketGroup.quaternion);
    const finFrame =
      cameraMode === "fins" ? controlSurfaceFrame(controlSurfaces) : null;
    cameraFocusPosition.copy(
      cameraMode === "fins" && finFrame ? finFrame.center : rocketPosition,
    );
    const frameRadiusSceneUnits =
      cameraMode === "fins" && finFrame
        ? finFrame.radius
        : rocketFrameRadiusSceneUnits(rocketGroup);
    const resetDistanceSceneUnits = Math.max(
      CAMERA_TARGET_RESET_DISTANCE_M * sceneUnitsPerMeter,
      frameRadiusSceneUnits !== null ? frameRadiusSceneUnits * 8 : 0,
    );
    rocketPosition.copy(cameraFocusPosition);
    const targetResetThisFrame = updateCameraTarget(
      elapsedSec,
      resetDistanceSceneUnits,
    );
    const scaleChanged = lastSceneUnitsPerMeter !== sceneUnitsPerMeter;
    const modeChanged = lastCameraMode !== cameraMode;
    const smoothFactor =
      targetResetThisFrame || scaleChanged || modeChanged ? 1 : undefined;
    const fovDeg = cameraFovForMode(cameraMode);
    const cameraConfig = scaledCameraConfig(
      sceneUnitsPerMeter,
      cameraMode,
      frameRadiusSceneUnits,
      fovDeg,
      camera.aspect,
    );

    applyCameraMode(
      camera,
      {
        position: cameraTargetPosition,
        // Fin inspection follows the airframe axis itself so the camera keeps
        // a revealing oblique hinge angle during pitch/yaw manoeuvres. Other
        // cinematic modes retain the filtered trajectory-forward direction.
        forward: cameraMode === "fins" ? rocketForward : cameraTargetForward,
      },
      cameraMode,
      elapsedSec,
      cameraConfig,
      smoothFactor,
    );
    lastSceneUnitsPerMeter = sceneUnitsPerMeter;
    lastCameraMode = cameraMode;

    // The public frame remains the vehicle centroid/effect frame. Camera-only
    // fin focus must not relocate plume, trail, or crash anchors.
    rocketPosition.copy(rocketGroup.position);

    const nearPlane = cameraNearPlaneForScale(sceneUnitsPerMeter);
    if (camera.near !== nearPlane || camera.fov !== fovDeg) {
      camera.near = nearPlane;
      camera.fov = fovDeg;
      camera.updateProjectionMatrix();
    }

    if (shakeStartSec > -Infinity) {
      const tSinceImpact = elapsedSec - shakeStartSec;
      const off = cameraShakeOffset(tSinceImpact, 0.35, 1.2);
      camera.position.x += off.x;
      camera.position.y += off.y;
      camera.position.z += off.z;
    }

    return frame;
  }

  return {
    frame,
    applyFrame,
  };
}
