// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5J -- camera frame driver contract.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as THREE from "three";
import { describe, expect, it } from "vitest";

import { createPreviewCinematicCameraFrameDriver } from "@/components/preview/usePreviewCinematicCameraFrame";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/usePreviewCinematicCameraFrame.ts"),
  "utf-8",
);

describe("usePreviewCinematicCameraFrame", () => {
  it("centralizes camera mode application and crash shake overlay", () => {
    expect(SRC).toMatch(/from ["']@\/components\/playground\/cinemaCamera["']/);
    expect(SRC).toMatch(
      /from ["']@\/components\/playground\/crashDetector["']/,
    );
    expect(SRC).toMatch(/from ["']@\/lib\/three\/launcherCamera["']/);
    expect(SRC).toMatch(/applyCameraMode\(\s*\n\s*camera,/);
    expect(SRC).toContain("rocketFrameRadiusSceneUnits(rocketGroup)");
    expect(SRC).toContain("trackingDistanceForRadius");
    expect(SRC).toContain("MIN_TRACKING_RADIUS_M");
    expect(SRC).toContain("MIN_TRACKING_LIFT_M");
    expect(SRC).toContain(
      "followBobHeight: DEFAULT_CINEMA_CAMERA.followBobHeight * sceneUnitsPerMeter",
    );
    expect(SRC).toContain("CLOSE_CAMERA_FOV_DEG");
    expect(SRC).toContain("DIRECTOR_CAMERA_FOV_DEG");
    expect(SRC).toContain("FLYBY_CAMERA_FOV_DEG");
    for (const mode of ["close", "fins", "director", "flyby", "target"]) {
      expect(SRC).toMatch(new RegExp(`cameraMode === ["']${mode}["']`));
    }
    expect(SRC).toContain("cameraNearPlaneForScale(sceneUnitsPerMeter)");
    expect(SRC).toContain("cameraFovForMode(cameraMode)");
    expect(SRC).toMatch(
      /const smoothFactor\s*=\s*targetResetThisFrame \|\| scaleChanged \|\| modeChanged/,
    );
    expect(SRC).toMatch(/cameraShakeOffset\(tSinceImpact,\s*0\.35,\s*1\.2\)/);
  });

  it("keeps raw model nose as +Y local for effect geometry", () => {
    expect(SRC).toMatch(/rocketPosition\.copy\(rocketGroup\.position\)/);
    expect(SRC).toMatch(
      /rocketForward\.set\(0,\s*1,\s*0\)\.applyQuaternion\(rocketGroup\.quaternion\)/,
    );
    expect(SRC).toContain("position: cameraTargetPosition");
    expect(SRC).toMatch(
      /forward:\s*cameraMode === ["']fins["']\s*\? rocketForward\s*:\s*cameraTargetForward/,
    );
    expect(SRC).toContain(
      "positionDelta.copy(rocketPosition).sub(previousRocketPosition)",
    );
  });

  it("returns stable per-frame rocket geometry vectors", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera();
    const rocket = new THREE.Group();
    rocket.position.set(1, 2, 3);

    const frame = driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "chase",
      elapsedSec: 4,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(frame).toBe(driver.frame);
    expect(frame?.rocketPosition.toArray()).toEqual([1, 2, 3]);
    expect(frame?.rocketForward.x).toBeCloseTo(0);
    expect(frame?.rocketForward.y).toBeCloseTo(1);
    expect(frame?.rocketForward.z).toBeCloseTo(0);
  });

  it("decouples chase camera tracking from raw attitude oscillation", () => {
    const stableDriver = createPreviewCinematicCameraFrameDriver();
    const wobbleDriver = createPreviewCinematicCameraFrameDriver();
    const stableCamera = new THREE.PerspectiveCamera();
    const wobbleCamera = new THREE.PerspectiveCamera();
    const stableRocket = new THREE.Group();
    const wobbleRocket = new THREE.Group();

    stableDriver.applyFrame({
      camera: stableCamera,
      rocketGroup: stableRocket,
      cameraMode: "chase",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    wobbleDriver.applyFrame({
      camera: wobbleCamera,
      rocketGroup: wobbleRocket,
      cameraMode: "chase",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    stableRocket.position.set(1, 0, 0);
    wobbleRocket.position.set(1, 0, 0);
    stableRocket.quaternion.identity();
    wobbleRocket.quaternion.setFromAxisAngle(
      new THREE.Vector3(0, 0, 1),
      Math.PI * 0.5,
    );

    stableDriver.applyFrame({
      camera: stableCamera,
      rocketGroup: stableRocket,
      cameraMode: "chase",
      elapsedSec: 0.1,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    wobbleDriver.applyFrame({
      camera: wobbleCamera,
      rocketGroup: wobbleRocket,
      cameraMode: "chase",
      elapsedSec: 0.1,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(
      wobbleCamera.position.distanceTo(stableCamera.position),
    ).toBeLessThan(1e-9);
    expect(wobbleDriver.frame.rocketForward.x).toBeCloseTo(-1);
    expect(wobbleDriver.frame.rocketForward.y).toBeCloseTo(0);
  });

  it("scales camera offsets and clipping with the vehicle scene scale", () => {
    const defaultDriver = createPreviewCinematicCameraFrameDriver();
    const scaledDriver = createPreviewCinematicCameraFrameDriver();
    const defaultCamera = new THREE.PerspectiveCamera();
    const scaledCamera = new THREE.PerspectiveCamera();
    const rocket = new THREE.Group();

    defaultCamera.position.set(0, 0, 0);
    scaledCamera.position.set(0, 0, 0);

    defaultDriver.applyFrame({
      camera: defaultCamera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    scaledDriver.applyFrame({
      camera: scaledCamera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 0.01,
    });

    expect(scaledCamera.position.length()).toBeCloseTo(
      defaultCamera.position.length() * 0.01,
    );
    expect(scaledCamera.near).toBeCloseTo(0.0002);
  });

  it("uses a narrower optical lens for tracking modes without changing the mesh scale", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38);
    const rocket = new THREE.Group();

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    expect(camera.fov).toBe(18);

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "ground",
      elapsedSec: 0.1,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    expect(camera.fov).toBe(38);
  });

  it("uses a medium cinema lens for Director mode", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38);
    const rocket = new THREE.Group();

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "director",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(camera.fov).toBe(24);
    expect(camera.position.y).toBeGreaterThan(0);
    expect(Math.abs(camera.position.z)).toBeGreaterThan(0);
  });

  it("uses a close inspection lens near the rocket body", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const closeCamera = new THREE.PerspectiveCamera(38);
    const chaseCamera = new THREE.PerspectiveCamera(38);
    const rocket = new THREE.Group();

    driver.applyFrame({
      camera: chaseCamera,
      rocketGroup: rocket,
      cameraMode: "chase",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    driver.applyFrame({
      camera: closeCamera,
      rocketGroup: rocket,
      cameraMode: "close",
      elapsedSec: 0.1,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(closeCamera.fov).toBe(34);
    expect(closeCamera.position.length()).toBeLessThan(
      chaseCamera.position.length(),
    );
    expect(Math.abs(closeCamera.position.z)).toBeGreaterThan(0);
  });

  it("focuses Fins mode on the active control-surface envelope", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38);
    const rocket = new THREE.Group();
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 2, 0.2));
    rocket.add(body);
    const hinge = new THREE.Group();
    hinge.position.y = -0.75;
    hinge.add(new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.3, 0.04)));
    rocket.add(hinge);

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      controlSurfaces: [hinge],
      cameraMode: "fins",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(camera.fov).toBe(32);
    const direction = new THREE.Vector3();
    camera.getWorldDirection(direction);
    const targetDirection = hinge
      .getWorldPosition(new THREE.Vector3())
      .sub(camera.position)
      .normalize();
    expect(direction.dot(targetDirection)).toBeGreaterThan(0.99);
  });

  it("uses a wider side-pass lens for Flyby mode", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38);
    const rocket = new THREE.Group();

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "flyby",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });

    expect(camera.fov).toBe(30);
    expect(camera.position.y).toBeGreaterThan(0);
    expect(Math.abs(camera.position.z)).toBeGreaterThan(
      Math.abs(camera.position.x),
    );
  });

  it("frames the actual rocket bounds in Follow instead of using only a metre offset", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38, 16 / 9);
    const rocket = new THREE.Group();
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 2.0, 0.2));
    rocket.add(body);
    rocket.scale.setScalar(0.001);

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 0.001,
    });

    const oldFixedRadius = 3.2 * 0.001;
    const horizontalStandOff = Math.hypot(camera.position.x, camera.position.z);
    expect(horizontalStandOff).toBeGreaterThan(oldFixedRadius * 1.5);
    expect(horizontalStandOff).toBeLessThan(oldFixedRadius * 2.5);
    expect(camera.fov).toBe(18);
    expect(rocket.scale.x).toBeCloseTo(0.001);
  });

  it("snaps the camera target after a large scrubber jump", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera(38, 16 / 9);
    const rocket = new THREE.Group();
    rocket.add(new THREE.Mesh(new THREE.BoxGeometry(0.2, 2.0, 0.2)));
    rocket.scale.setScalar(0.001);

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 0.001,
    });

    rocket.position.y = 2;
    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0.016,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 0.001,
    });

    expect(camera.position.y).toBeGreaterThan(1.9);
  });

  it("snaps into the scaled camera frame instead of lerping from the old unscaled pose", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera();
    const rocket = new THREE.Group();
    camera.position.set(3.2, 1.4, 3.2);

    driver.applyFrame({
      camera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 0.01,
    });

    expect(camera.position.length()).toBeLessThan(0.11);
    expect(camera.position.y).toBeGreaterThan(0.01);
  });

  it("applies impact shake after the nominal camera mode pose", () => {
    const noShakeDriver = createPreviewCinematicCameraFrameDriver();
    const shakeDriver = createPreviewCinematicCameraFrameDriver();
    const noShakeCamera = new THREE.PerspectiveCamera();
    const shakeCamera = new THREE.PerspectiveCamera();
    const rocket = new THREE.Group();
    rocket.position.set(1, 2, 3);

    noShakeDriver.applyFrame({
      camera: noShakeCamera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0.1,
      shakeStartSec: -Infinity,
      sceneUnitsPerMeter: 1,
    });
    shakeDriver.applyFrame({
      camera: shakeCamera,
      rocketGroup: rocket,
      cameraMode: "follow",
      elapsedSec: 0.1,
      shakeStartSec: 0,
      sceneUnitsPerMeter: 1,
    });

    expect(
      shakeCamera.position.distanceTo(noShakeCamera.position),
    ).toBeGreaterThan(0.01);
  });

  it("returns null when the camera or rocket is unavailable", () => {
    const driver = createPreviewCinematicCameraFrameDriver();
    const camera = new THREE.PerspectiveCamera();
    const rocket = new THREE.Group();

    expect(
      driver.applyFrame({
        camera: null,
        rocketGroup: rocket,
        cameraMode: "follow",
        elapsedSec: 0,
        shakeStartSec: -Infinity,
        sceneUnitsPerMeter: 1,
      }),
    ).toBeNull();
    expect(
      driver.applyFrame({
        camera,
        rocketGroup: null,
        cameraMode: "follow",
        elapsedSec: 0,
        shakeStartSec: -Infinity,
        sceneUnitsPerMeter: 1,
      }),
    ).toBeNull();
  });
});
