// SPDX-License-Identifier: Apache-2.0
// cinemaCamera.spec.ts — vitest coverage for the R4.5.4 camera modes.
//
// Locks the contracts:
//   * Each mode emits a predictable position relative to the target.
//   * `free` mode is a no-op for the live camera (caller-driven).
//   * Mode metadata round-trips for the toggle UI.
import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  CAMERA_MODE_META,
  DEFAULT_CINEMA_CAMERA,
  applyCameraMode,
  computeCameraPose,
  type CameraTarget,
} from "../cinemaCamera";

function targetAt(
  x: number,
  y: number,
  z: number,
  fwd?: [number, number, number],
): CameraTarget {
  return {
    position: new THREE.Vector3(x, y, z),
    forward: fwd ? new THREE.Vector3(fwd[0], fwd[1], fwd[2]) : undefined,
  };
}

// ---------------------------------------------------------------------------
// Pose computation
// ---------------------------------------------------------------------------

describe("computeCameraPose — follow", () => {
  it("places the camera at followRadius around the target", () => {
    const t = targetAt(0, 1, 0);
    const p = computeCameraPose(t, "follow", 0);
    const dxz = Math.hypot(
      p.position.x - t.position.x,
      p.position.z - t.position.z,
    );
    expect(dxz).toBeCloseTo(DEFAULT_CINEMA_CAMERA.followRadius, 5);
  });
  it("orbits the target as time advances", () => {
    const t = targetAt(0, 0, 0);
    const a = computeCameraPose(t, "follow", 0);
    const b = computeCameraPose(t, "follow", 60); // 60 s later
    expect(a.position).not.toEqual(b.position);
  });
  it("looks at the target", () => {
    const t = targetAt(5, 2, -3);
    const p = computeCameraPose(t, "follow", 1);
    expect(p.lookAt.x).toBe(5);
    expect(p.lookAt.y).toBe(2);
    expect(p.lookAt.z).toBe(-3);
  });
  it("uses configured follow bob height instead of a fixed scene-unit literal", () => {
    const t = targetAt(0, 0, 0);
    const elapsedAtBobPeak = Math.PI / (2 * 0.2);
    const p = computeCameraPose(t, "follow", elapsedAtBobPeak, {
      ...DEFAULT_CINEMA_CAMERA,
      followHeight: 0.006,
      followBobHeight: 0.004,
      followRadius: 0.032,
    });
    expect(p.position.y).toBeCloseTo(0.01, 6);
  });
});

describe("computeCameraPose — chase", () => {
  it("places the camera behind the rocket along its forward vector", () => {
    const t = targetAt(0, 0, 0, [1, 0, 0]); // moving +X
    const p = computeCameraPose(t, "chase", 0);
    expect(p.position.x).toBeLessThan(0); // behind = -X
  });
  it("falls back to world +X forward when none supplied", () => {
    const t = targetAt(0, 0, 0);
    const p = computeCameraPose(t, "chase", 0);
    expect(Number.isFinite(p.position.x)).toBe(true);
    // Default fallback puts camera behind +X → camera at -chaseDistance, +chaseHeight.
    expect(p.position.x).toBeCloseTo(-DEFAULT_CINEMA_CAMERA.chaseDistance, 5);
    expect(p.position.y).toBeCloseTo(DEFAULT_CINEMA_CAMERA.chaseHeight, 5);
  });
  it("raises the camera by chaseHeight regardless of forward axis", () => {
    const t = targetAt(0, 0, 0, [0, 1, 0]); // upward
    const p = computeCameraPose(t, "chase", 0);
    expect(p.position.y).toBeCloseTo(
      -DEFAULT_CINEMA_CAMERA.chaseDistance + DEFAULT_CINEMA_CAMERA.chaseHeight,
      4,
    );
  });
});

describe("computeCameraPose — close", () => {
  it("frames a tight body-side view that is closer than Chase", () => {
    const t = targetAt(0, 0, 0, [1, 0, 0]);
    const close = computeCameraPose(t, "close", 0);
    const chase = computeCameraPose(t, "chase", 0);
    expect(close.position.x).toBeLessThan(0);
    expect(close.position.y).toBeGreaterThan(0);
    expect(Math.abs(close.position.z)).toBeGreaterThan(0);
    expect(close.position.length()).toBeLessThan(chase.position.length());
    expect(close.lookAt.x).toBeGreaterThan(0);
  });

  it("stays finite when the current forward vector is mostly vertical", () => {
    const t = targetAt(0, 0, 0, [0, 1, 0]);
    const p = computeCameraPose(t, "close", 4);
    expect(Number.isFinite(p.position.x)).toBe(true);
    expect(Number.isFinite(p.position.y)).toBe(true);
    expect(Number.isFinite(p.position.z)).toBe(true);
    expect(Number.isFinite(p.lookAt.x)).toBe(true);
  });
});

describe("computeCameraPose — fins", () => {
  it("centres an aft three-quarter inspection shot on the hinge station", () => {
    const hingeStation = targetAt(4, 2, -3, [1, 0, 0]);
    const p = computeCameraPose(hingeStation, "fins", 0);
    expect(p.lookAt.toArray()).toEqual(hingeStation.position.toArray());
    expect(p.position.x).toBeLessThan(hingeStation.position.x);
    expect(p.position.y).toBeGreaterThan(hingeStation.position.y);
    expect(p.position.z).not.toBe(hingeStation.position.z);
    const back = hingeStation.position.x - p.position.x;
    const lateral = Math.abs(p.position.z - hingeStation.position.z);
    expect(back).toBeGreaterThan(lateral);
    expect(p.position.distanceTo(hingeStation.position)).toBeGreaterThan(1);
  });
});

describe("computeCameraPose — director", () => {
  it("frames a three-quarter trailing view with a look-ahead target", () => {
    const t = targetAt(0, 0, 0, [1, 0, 0]);
    const p = computeCameraPose(t, "director", 0);
    expect(p.position.x).toBeLessThan(0);
    expect(p.position.y).toBeGreaterThan(0);
    expect(Math.abs(p.position.z)).toBeGreaterThan(0);
    expect(p.lookAt.x).toBeGreaterThan(0);
  });

  it("stays finite when the current forward vector is mostly vertical", () => {
    const t = targetAt(0, 0, 0, [0, 1, 0]);
    const p = computeCameraPose(t, "director", 4);
    expect(Number.isFinite(p.position.x)).toBe(true);
    expect(Number.isFinite(p.position.y)).toBe(true);
    expect(Number.isFinite(p.position.z)).toBe(true);
    expect(Number.isFinite(p.lookAt.x)).toBe(true);
  });
});

describe("computeCameraPose — flyby", () => {
  it("frames a side-dominant broadcast pass with a look-ahead target", () => {
    const t = targetAt(0, 0, 0, [1, 0, 0]);
    const p = computeCameraPose(t, "flyby", 0);
    expect(p.position.x).toBeLessThan(0);
    expect(p.position.y).toBeGreaterThan(0);
    expect(Math.abs(p.position.z)).toBeGreaterThan(Math.abs(p.position.x));
    expect(p.lookAt.x).toBeGreaterThan(0);
  });

  it("stays finite when the current forward vector is mostly vertical", () => {
    const t = targetAt(0, 0, 0, [0, 1, 0]);
    const p = computeCameraPose(t, "flyby", 4);
    expect(Number.isFinite(p.position.x)).toBe(true);
    expect(Number.isFinite(p.position.y)).toBe(true);
    expect(Number.isFinite(p.position.z)).toBe(true);
    expect(Number.isFinite(p.lookAt.x)).toBe(true);
  });
});

describe("computeCameraPose — ground", () => {
  it("anchors at the ground reference and looks up at the target", () => {
    const t = targetAt(2, 5, -3);
    const p = computeCameraPose(t, "ground", 0);
    expect(p.position.x).toBe(0); // launch-pad anchor default
    expect(p.position.y).toBeCloseTo(DEFAULT_CINEMA_CAMERA.groundHeight, 5);
    expect(p.position.z).toBe(0);
    expect(p.lookAt.x).toBe(2);
    expect(p.lookAt.y).toBe(5);
    expect(p.lookAt.z).toBe(-3);
  });
});

describe("computeCameraPose — target", () => {
  it("falls back to the existing Chase pose outside the Cesium run-target owner", () => {
    const t = targetAt(3, 2, 1, [1, 0, 0]);
    const target = computeCameraPose(t, "target", 7);
    const chase = computeCameraPose(t, "chase", 7);
    expect(target.position.toArray()).toEqual(chase.position.toArray());
    expect(target.lookAt.toArray()).toEqual(chase.lookAt.toArray());
  });
});

describe("computeCameraPose — free", () => {
  it("returns a valid position even though caller controls the camera", () => {
    const t = targetAt(0, 0, 0);
    const p = computeCameraPose(t, "free", 0);
    expect(Number.isFinite(p.position.x)).toBe(true);
    expect(Number.isFinite(p.position.y)).toBe(true);
    expect(Number.isFinite(p.position.z)).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// applyCameraMode
// ---------------------------------------------------------------------------

describe("applyCameraMode", () => {
  it("does nothing in free mode (caller owns the camera)", () => {
    const cam = new THREE.PerspectiveCamera();
    cam.position.set(7, 7, 7);
    applyCameraMode(cam, targetAt(0, 0, 0), "free", 0);
    expect(cam.position.toArray()).toEqual([7, 7, 7]);
  });

  it("moves the camera toward the desired follow pose (slerp)", () => {
    const cam = new THREE.PerspectiveCamera();
    cam.position.set(0, 0, 0);
    applyCameraMode(cam, targetAt(0, 0, 0), "follow", 0);
    // After one slerp step the camera should have moved.
    const dist = cam.position.length();
    expect(dist).toBeGreaterThan(0);
    // …but not all the way to the target pose (smooth factor < 1).
    expect(dist).toBeLessThan(DEFAULT_CINEMA_CAMERA.followRadius);
  });

  it("snaps closer over multiple frames", () => {
    const cam = new THREE.PerspectiveCamera();
    cam.position.set(0, 0, 0);
    let last = 0;
    for (let i = 0; i < 30; ++i) {
      applyCameraMode(cam, targetAt(0, 0, 0), "follow", 0);
      const d = cam.position.length();
      expect(d).toBeGreaterThanOrEqual(last);
      last = d;
    }
    // 30 steps × 0.12 lerp ≈ 0.978 of the way → camera within 5 % of target.
    expect(last).toBeGreaterThan(DEFAULT_CINEMA_CAMERA.followRadius * 0.85);
  });
});

// ---------------------------------------------------------------------------
// Metadata
// ---------------------------------------------------------------------------

describe("CAMERA_MODE_META", () => {
  it("lists exactly the supported modes in stable order", () => {
    expect(CAMERA_MODE_META.map((m) => m.id)).toEqual([
      "follow",
      "close",
      "fins",
      "director",
      "flyby",
      "chase",
      "ground",
      "target",
      "free",
    ]);
  });
  it("every entry carries label + description", () => {
    for (const m of CAMERA_MODE_META) {
      expect(m.label).toBeTruthy();
      expect(m.description).toBeTruthy();
    }
  });
});
