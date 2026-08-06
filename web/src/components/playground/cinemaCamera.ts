// SPDX-License-Identifier: Apache-2.0
// cinemaCamera.ts — R4.5.4 — Camera-mode logic for the Cinema viewer.
//
// Pure-TS module that, given the current rocket scene-position and the
// active mode, computes a camera position + look-at target. The Cinema
// `tick()` calls `applyCameraMode(camera, target, mode, t)` once per
// frame; no Three.js controls are mutated outside this function.
//
// Modes:
//   * Follow  — slow lazy orbit around the rocket, gradual radius pulse.
//   * Close   — tight inspection shot close to the rocket body.
//   * Fins    — hinge-station inspection shot for logged surface motion.
//   * Director — cinematic three-quarter tracking shot with a slight lead.
//   * Flyby   — side-on broadcast tracking shot with a long lateral offset.
//   * Chase   — fixed offset behind+above the rocket. Reads like a
//               drone pursuit shot.
//   * Ground  — camera bolted to the launch pad looking up. Best for
//               liftoff hero shots.
//   * Target  — Cesium-only fixed target-site camera aimed at launch; this
//               shared fallback composes Chase when no run-bound target is available here.
//   * Free    — caller is responsible (typically OrbitControls); this
//               module returns the existing camera state untouched.
//
// The functions are pure given (mode, target, time) — easy to unit test
// without standing up a Three.js scene.
//
// @req SR-UX-067 (Cinema HUD overlay reads same data source as camera)

import * as THREE from "three";

export type CinemaCameraMode =
  | "follow"
  | "close"
  | "fins"
  | "director"
  | "flyby"
  | "chase"
  | "ground"
  | "target"
  | "free";

export interface CameraTarget {
  /** Rocket centroid in scene units (already NED→scene transformed). */
  position: THREE.Vector3;
  /** Optional rocket forward unit vector — used for the chase shot so
   *  the camera trails behind the velocity vector, not the world axis. */
  forward?: THREE.Vector3;
}

/** Tunable parameters per mode — exposed so future R4.6 settings UI
 *  can adjust them without touching the maths. */
export interface CinemaCameraConfig {
  /** Follow mode orbit radius in scene units. */
  followRadius: number;
  /** Follow mode orbit angular velocity (rad/s). */
  followOrbitRate: number;
  /** Follow mode vertical offset above rocket centre. */
  followHeight: number;
  /** Follow mode vertical bob amplitude in scene units. */
  followBobHeight: number;
  /** Chase mode offset behind the rocket (scene units). */
  chaseDistance: number;
  /** Chase mode altitude offset above rocket. */
  chaseHeight: number;
  /** Close mode stand-off behind the rocket body (scene units). */
  closeDistance: number;
  /** Close mode small side offset to avoid a flat tail-on shot. */
  closeSideOffset: number;
  /** Close mode altitude offset above the rocket centerline. */
  closeHeight: number;
  /** Close mode look-ahead distance along the flight path. */
  closeLookAhead: number;
  /** Close mode deterministic body-side drift angular velocity (rad/s). */
  closeDriftRate: number;
  /** Fin-inspection stand-off behind the active hinge station. */
  finsDistance: number;
  /** Fin-inspection lateral offset exposing surface travel. */
  finsSideOffset: number;
  /** Fin-inspection lift above the hinge station. */
  finsHeight: number;
  /** Director mode stand-off behind the rocket (scene units). */
  directorDistance: number;
  /** Director mode side offset for a three-quarter view (scene units). */
  directorSideOffset: number;
  /** Director mode altitude offset above rocket. */
  directorHeight: number;
  /** Director mode look-ahead distance along the flight path. */
  directorLookAhead: number;
  /** Director mode deterministic side-drift angular velocity (rad/s). */
  directorDriftRate: number;
  /** Flyby mode side offset for a broadcast-style pass (scene units). */
  flybySideOffset: number;
  /** Flyby mode small trailing offset behind the rocket (scene units). */
  flybyBackDistance: number;
  /** Flyby mode altitude offset above rocket. */
  flybyHeight: number;
  /** Flyby mode look-ahead distance along the flight path. */
  flybyLookAhead: number;
  /** Flyby mode deterministic side-drift angular velocity (rad/s). */
  flybyDriftRate: number;
  /** Ground mode XY anchor in scene units (launch-pad position). */
  groundAnchor: THREE.Vector3;
  /** Ground mode camera height above the anchor. */
  groundHeight: number;
}

export const DEFAULT_CINEMA_CAMERA: CinemaCameraConfig = {
  followRadius: 2.2,
  followOrbitRate: 0.05,
  followHeight: 0.38,
  followBobHeight: 0.22,
  chaseDistance: 1.55,
  chaseHeight: 0.55,
  closeDistance: 0.72,
  closeSideOffset: 0.2,
  closeHeight: 0.14,
  closeLookAhead: 0.42,
  closeDriftRate: 0.09,
  finsDistance: 1.05,
  finsSideOffset: 0.55,
  finsHeight: 0.34,
  directorDistance: 2.55,
  directorSideOffset: 1.05,
  directorHeight: 0.7,
  directorLookAhead: 1.05,
  directorDriftRate: 0.07,
  flybySideOffset: 2.85,
  flybyBackDistance: 0.55,
  flybyHeight: 0.68,
  flybyLookAhead: 0.8,
  flybyDriftRate: 0.045,
  groundAnchor: new THREE.Vector3(0, 0, 0),
  groundHeight: 0.1,
};

/** Smoothly slerp the camera's *current* position towards its
 *  mode-prescribed pose. Returns the final position the caller should
 *  apply to the camera; the lookAt vector is computed on top. */
export function applyCameraMode(
  camera: THREE.PerspectiveCamera,
  target: CameraTarget,
  mode: CinemaCameraMode,
  elapsedSec: number,
  config: CinemaCameraConfig = DEFAULT_CINEMA_CAMERA,
  smoothFactor: number = 0.12,
): void {
  if (mode === "free") return; // user-driven (OrbitControls); leave alone

  const desired = computeCameraPose(target, mode, elapsedSec, config);
  // Slerp position toward desired so mode switches don't snap.
  camera.position.lerp(desired.position, smoothFactor);
  camera.lookAt(desired.lookAt);
}

interface CameraPose {
  position: THREE.Vector3;
  lookAt: THREE.Vector3;
}

/** Pure compute path — returned values let us unit-test mode logic
 *  without instantiating a renderer. */
export function computeCameraPose(
  target: CameraTarget,
  mode: CinemaCameraMode,
  elapsedSec: number,
  config: CinemaCameraConfig = DEFAULT_CINEMA_CAMERA,
): CameraPose {
  switch (mode) {
    case "follow": {
      const angle = elapsedSec * config.followOrbitRate;
      const r = config.followRadius;
      const x = target.position.x + Math.cos(angle) * r;
      const z = target.position.z + Math.sin(angle) * r;
      const y =
        target.position.y +
        config.followHeight +
        config.followBobHeight * Math.sin(elapsedSec * 0.2);
      return {
        position: new THREE.Vector3(x, y, z),
        lookAt: target.position.clone(),
      };
    }
    case "director": {
      const fwd = (target.forward ?? new THREE.Vector3(1, 0, 0))
        .clone()
        .normalize();
      const groundFwd = new THREE.Vector3(fwd.x, 0, fwd.z);
      if (groundFwd.lengthSq() < 1e-9) groundFwd.set(1, 0, 0);
      groundFwd.normalize();
      const side = new THREE.Vector3(-groundFwd.z, 0, groundFwd.x);
      const drift = Math.sin(elapsedSec * config.directorDriftRate);
      const sideOffset = config.directorSideOffset * (0.9 + 0.1 * drift);
      const lift =
        config.directorHeight +
        config.directorSideOffset *
          0.08 *
          Math.sin(elapsedSec * config.directorDriftRate * 0.7);
      const position = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(-config.directorDistance))
        .add(side.multiplyScalar(sideOffset))
        .add(new THREE.Vector3(0, lift, 0));
      const lookAt = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(config.directorLookAhead))
        .add(new THREE.Vector3(0, config.directorHeight * 0.18, 0));
      return {
        position,
        lookAt,
      };
    }
    case "close": {
      const fwd = (target.forward ?? new THREE.Vector3(1, 0, 0))
        .clone()
        .normalize();
      const groundFwd = new THREE.Vector3(fwd.x, 0, fwd.z);
      if (groundFwd.lengthSq() < 1e-9) groundFwd.set(1, 0, 0);
      groundFwd.normalize();
      const side = new THREE.Vector3(-groundFwd.z, 0, groundFwd.x);
      const drift = Math.sin(elapsedSec * config.closeDriftRate);
      const sideOffset = config.closeSideOffset * (1 + 0.08 * drift);
      const lift =
        config.closeHeight +
        config.closeSideOffset *
          0.04 *
          Math.sin(elapsedSec * config.closeDriftRate * 0.75);
      const position = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(-config.closeDistance))
        .add(side.multiplyScalar(sideOffset))
        .add(new THREE.Vector3(0, lift, 0));
      const lookAt = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(config.closeLookAhead))
        .add(new THREE.Vector3(0, config.closeHeight * 0.1, 0));
      return {
        position,
        lookAt,
      };
    }
    case "fins": {
      const fwd = (target.forward ?? new THREE.Vector3(1, 0, 0))
        .clone()
        .normalize();
      const groundFwd = new THREE.Vector3(fwd.x, 0, fwd.z);
      if (groundFwd.lengthSq() < 1e-9) groundFwd.set(1, 0, 0);
      groundFwd.normalize();
      const side = new THREE.Vector3(-groundFwd.z, 0, groundFwd.x);
      return {
        position: target.position
          .clone()
          .add(groundFwd.multiplyScalar(-config.finsDistance))
          .add(side.multiplyScalar(config.finsSideOffset))
          .add(new THREE.Vector3(0, config.finsHeight, 0)),
        lookAt: target.position.clone(),
      };
    }
    case "flyby": {
      const fwd = (target.forward ?? new THREE.Vector3(1, 0, 0))
        .clone()
        .normalize();
      const groundFwd = new THREE.Vector3(fwd.x, 0, fwd.z);
      if (groundFwd.lengthSq() < 1e-9) groundFwd.set(1, 0, 0);
      groundFwd.normalize();
      const side = new THREE.Vector3(-groundFwd.z, 0, groundFwd.x);
      const drift = Math.sin(elapsedSec * config.flybyDriftRate);
      const sideOffset = config.flybySideOffset * (1 + 0.06 * drift);
      const backDistance =
        config.flybyBackDistance *
        (0.92 + 0.08 * Math.cos(elapsedSec * config.flybyDriftRate));
      const position = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(-backDistance))
        .add(side.multiplyScalar(sideOffset))
        .add(new THREE.Vector3(0, config.flybyHeight, 0));
      const lookAt = target.position
        .clone()
        .add(groundFwd.clone().multiplyScalar(config.flybyLookAhead))
        .add(new THREE.Vector3(0, config.flybyHeight * 0.12, 0));
      return {
        position,
        lookAt,
      };
    }
    case "chase": {
      // Position the camera at chaseDistance *behind* the rocket along
      // its forward vector, raised by chaseHeight. If no forward is
      // supplied (e.g. ballistic phase before pose update), fall back
      // to world +X so the shot remains stable.
      const fwd = (target.forward ?? new THREE.Vector3(1, 0, 0))
        .clone()
        .normalize();
      const back = fwd.clone().multiplyScalar(-config.chaseDistance);
      const offsetY = new THREE.Vector3(0, config.chaseHeight, 0);
      return {
        position: target.position.clone().add(back).add(offsetY),
        lookAt: target.position.clone(),
      };
    }
    case "target": {
      // Target-mode's real run-snapshot anchor belongs to Cesium, where WGS84
      // target metadata exists. The shared Three.js path has no target
      // metadata, so it deliberately falls back to the existing Chase pose.
      return computeCameraPose(target, "chase", elapsedSec, config);
    }
    case "ground": {
      const anchor = config.groundAnchor.clone();
      anchor.y += config.groundHeight;
      return {
        position: anchor,
        lookAt: target.position.clone(),
      };
    }
    case "free": {
      // The caller already early-returns for free mode; this branch is
      // here so the switch is exhaustive.
      return {
        position: camera_position_passthrough(target),
        lookAt: target.position.clone(),
      };
    }
  }
}

function camera_position_passthrough(target: CameraTarget): THREE.Vector3 {
  // Used only by the free-mode branch's fallback shape. Returns a
  // stable, harmless pose that won't snap-jump if the caller forgot
  // to early-return.
  return target.position.clone().add(new THREE.Vector3(3, 1.5, 3));
}

/** UI metadata for the built-in modes — used by the toggle. */
export interface CameraModeMeta {
  id: CinemaCameraMode;
  label: string;
  description: string;
}

export const CAMERA_MODE_META: CameraModeMeta[] = [
  { id: "follow", label: "Follow", description: "Slow orbit, eye-of-god view" },
  {
    id: "close",
    label: "Close",
    description: "Tight body-side inspection shot",
  },
  {
    id: "fins",
    label: "Fins",
    description: "Close view of logged control-surface motion",
  },
  {
    id: "director",
    label: "Director",
    description: "Cinematic three-quarter tracking shot",
  },
  {
    id: "flyby",
    label: "Flyby",
    description: "Side-on broadcast tracking pass",
  },
  {
    id: "chase",
    label: "Chase",
    description: "Drone pursuit, behind the rocket",
  },
  { id: "ground", label: "Ground", description: "Bolted to the launch pad" },
  {
    id: "target",
    label: "Target",
    description: "Fixed target-site view toward launch",
  },
  { id: "free", label: "Free", description: "Manual orbit (mouse)" },
];
