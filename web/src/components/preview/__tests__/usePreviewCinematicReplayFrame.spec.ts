// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5I -- replay pose/trail frame driver contract.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

import {
  createPreviewCinematicReplayFrameDriver,
  type PreviewCinematicTrail,
} from "@/components/preview/usePreviewCinematicReplayFrame";
import type { TelemetrySample } from "@/lib/mock-telemetry";

const WEB_ROOT = resolve(__dirname, "..", "..", "..");
const SRC = readFileSync(
  resolve(WEB_ROOT, "components/preview/usePreviewCinematicReplayFrame.ts"),
  "utf-8",
);

function sample(overrides: Partial<TelemetrySample>): TelemetrySample {
  return {
    t: 0,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 0,
    q: 0,
    thrust: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: "boost",
    ...overrides,
  };
}

function trailStub(capacity = 2): PreviewCinematicTrail & {
  points: Array<{ x: number; y: number; z: number; phase: number }>;
} {
  const trail = {
    capacity,
    points: [] as Array<{ x: number; y: number; z: number; phase: number }>,
    clear: vi.fn(() => {
      trail.points = [];
    }),
    push: vi.fn((point: { x: number; y: number; z: number; phase: number }) => {
      trail.points.push(point);
    }),
  };
  return trail;
}

describe("usePreviewCinematicReplayFrame", () => {
  it("centralizes replay rocket attitude, NED positioning, and attitude-based ground clearance", () => {
    expect(SRC).toContain("@/lib/three/modelAttitude");
    expect(SRC).toContain("@/components/playground/flightTrail");
    expect(SRC).toContain("sample.quat_body_to_launch_ned");
    expect(SRC).toMatch(
      /setModelQuaternionFromBodyToLaunchNed\(\s*\n\s*rocketGroup\.quaternion,\s*\n\s*sample\.quat_body_to_launch_ned/,
    );
    expect(SRC).toMatch(
      /else \{[\s\S]*?setModelQuaternionFromNedEuler\(\s*\n\s*rocketGroup\.quaternion,\s*\n\s*sample\.pitch/,
    );
    expect(SRC).toMatch(
      /nedToScenePoint\(\s*\n\s*\[sample\.north_m \?\? 0, sample\.east_m \?\? 0, -sample\.alt\]/,
    );
    expect(SRC).toContain("GROUND_CLEARANCE_M");
    expect(SRC).toContain("GROUND_CLEARANCE_M * sceneUnitsPerMeter");
    expect(SRC).toContain("groundClearanceOffsetForCurrentAttitude(");
    expect(SRC).toContain("finiteBodyGroundContactOffsetFromSupportM(");
    expect(SRC).toContain("sample.ground_clearance_m");
    expect(SRC).toMatch(
      /rocketGroup\.position\.set\(p\.x,\s*p\.y \+ clearanceOffset,\s*p\.z\)/,
    );
  });

  it("centralizes bounded trail catch-up and rewind rebuilds", () => {
    expect(SRC).toContain("@/lib/telemetry-index");
    expect(SRC).toContain("@/components/playground/useSimHud");
    expect(SRC).toMatch(/const idx = closestSampleIndex\(samples, scrubberT\)/);
    expect(SRC).toMatch(/const maxTrailCatchUp = trail\.capacity/);
    expect(SRC).toMatch(/idx > lastTrailSampleIdx/);
    expect(SRC).toMatch(/idx < lastTrailSampleIdx/);
    expect(SRC).toMatch(/phase: phaseStringToInt\(sample\.phase\)/);
  });

  it("moves the rocket from replay sample NED coordinates", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();

    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: sample({
        alt: 120,
        north_m: 40,
        east_m: 20,
        pitch: 12,
        roll: 3,
        yaw: 45,
      }),
      trail: null,
      telemetrySamples: null,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 0.1, horizontalScale: 0.01 },
    });

    expect(rocket.position.x).toBeCloseTo(0.4);
    expect(rocket.position.y).toBeCloseTo(12);
    expect(rocket.position.z).toBeCloseTo(0.2);
    expect(rocket.quaternion.length()).toBeCloseTo(1);
  });

  it("applies the reverse-longitudinal correction to the model, not the path", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const canonical = new THREE.Group();
    const reversed = new THREE.Group();
    const pose = sample({ alt: 120, north_m: 40, east_m: 20 });
    const common = {
      poseSample: pose,
      trail: null,
      telemetrySamples: null,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 0.1, horizontalScale: 0.01 },
    };
    driver.applyFrame({ ...common, rocketGroup: canonical, axisConvention: "ned-frd" });
    driver.applyFrame({
      ...common,
      rocketGroup: reversed,
      axisConvention: "ned-frd-reverse-longitudinal",
    });

    const canonicalNose = new THREE.Vector3(0, 1, 0).applyQuaternion(
      canonical.quaternion,
    );
    const reversedNose = new THREE.Vector3(0, 1, 0).applyQuaternion(
      reversed.quaternion,
    );
    expect(canonicalNose.dot(reversedNose)).toBeCloseTo(-1);
    expect(reversed.position).toEqual(canonical.position);
  });

  it("removes the contact lift once source clearance exceeds the body support", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    rocket.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 2.0, 0.4)));
    rocket.scale.setScalar(0.01);

    const common = {
      rocketGroup: rocket,
      trail: null,
      telemetrySamples: null,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 0.01, horizontalScale: 0.01 },
    };

    driver.applyFrame({
      ...common,
      poseSample: sample({ alt: 0, pitch: 90 }),
    });
    const yAtPad = rocket.position.y;

    driver.applyFrame({
      ...common,
      poseSample: sample({ alt: 10, pitch: 90 }),
    });

    expect(yAtPad).toBeCloseTo(0.0102);
    expect(rocket.position.y).toBeCloseTo(0.1);
    expect(rocket.position.y - yAtPad).toBeCloseTo(0.0898);
  });

  it("computes ground clearance from the scaled physical mesh", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    rocket.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 2.0, 0.4)));
    rocket.scale.setScalar(0.01);

    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: sample({ alt: 0 }),
      trail: null,
      telemetrySamples: null,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 0.01, horizontalScale: 0.01 },
    });

    expect(rocket.position.y).toBeCloseTo(0.0022);
  });

  it("keeps the replay trail on the raw reference path while only the body is contact-corrected", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    rocket.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 2.0, 0.4)));
    const trail = trailStub(4);
    const pose = sample({
      t: 1,
      alt: 0,
      ground_clearance_m: 0,
      north_m: 2,
      east_m: -3,
      pitch: 90,
      roll: 0,
      yaw: 0,
    });

    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: pose,
      trail,
      telemetrySamples: [pose],
      scrubberT: 1,
      adaptiveScale: { altitudeScale: 0.01, horizontalScale: 0.01 },
    });

    expect(trail.push).toHaveBeenCalledTimes(1);
    expect(trail.points[0].x).toBeCloseTo(rocket.position.x);
    expect(trail.points[0].y).toBeCloseTo(0);
    expect(rocket.position.y).toBeGreaterThan(trail.points[0].y);
    expect(trail.points[0].z).toBeCloseTo(rocket.position.z);
  });

  it("places the lowest authored point on the source ground for nose-up and nose-down contact", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    rocket.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 2.0, 0.4)));
    rocket.scale.setScalar(0.01);
    const bounds = new THREE.Box3();
    const common = {
      rocketGroup: rocket,
      trail: null,
      telemetrySamples: null,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 0.01, horizontalScale: 0.01 },
    };

    for (const pitch of [90, -90]) {
      driver.applyFrame({
        ...common,
        poseSample: sample({ alt: 0, ground_clearance_m: 0, pitch }),
      });
      rocket.updateMatrixWorld(true);
      bounds.setFromObject(rocket);
      expect(bounds.min.y).toBeCloseTo(0.0002, 8);
    }
  });

  it("caps forward catch-up to the trail capacity", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    const trail = trailStub(2);

    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: null,
      trail,
      telemetrySamples: [
        sample({ t: 0, alt: 10, north_m: 10 }),
        sample({ t: 1, alt: 20, north_m: 20 }),
        sample({ t: 2, alt: 30, north_m: 30, phase: "coast" }),
      ],
      scrubberT: 2,
      adaptiveScale: { altitudeScale: 1, horizontalScale: 1 },
    });

    expect(trail.push).toHaveBeenCalledTimes(2);
    expect(trail.points.map((point) => point.x)).toEqual([20, 30]);
    expect(driver.lastTrailSampleIdx).toBe(2);
  });

  it("clears and rebuilds the trail on rewind or explicit reset", () => {
    const driver = createPreviewCinematicReplayFrameDriver();
    const rocket = new THREE.Group();
    const trail = trailStub(3);
    const samples = [
      sample({ t: 0, alt: 10 }),
      sample({ t: 1, alt: 20 }),
      sample({ t: 2, alt: 30 }),
    ];

    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: null,
      trail,
      telemetrySamples: samples,
      scrubberT: 2,
      adaptiveScale: { altitudeScale: 1, horizontalScale: 1 },
    });
    driver.applyFrame({
      rocketGroup: rocket,
      poseSample: null,
      trail,
      telemetrySamples: samples,
      scrubberT: 0,
      adaptiveScale: { altitudeScale: 1, horizontalScale: 1 },
    });

    expect(trail.clear).toHaveBeenCalledTimes(1);
    expect(driver.lastTrailSampleIdx).toBe(0);

    driver.resetTrail(trail);
    expect(trail.clear).toHaveBeenCalledTimes(2);
    expect(driver.lastTrailSampleIdx).toBe(-1);
  });
});
