import { describe, expect, it } from "vitest";
import * as THREE from "three";

import {
  correctReplayQuaternion,
  replayAxisCorrectionQuaternion,
} from "@/lib/replayAxisConvention";

describe("replay axis convention", () => {
  it("keeps canonical Cesium +X and Three +Y noses unchanged", () => {
    const cesium = correctReplayQuaternion(
      [0, 0, 0, 1],
      "ned-frd",
      "cesium-x-forward",
    );
    const three = correctReplayQuaternion(
      [0, 0, 0, 1],
      "ned-frd",
      "three-y-forward",
    );
    const cesiumNose = new THREE.Vector3(1, 0, 0).applyQuaternion(
      new THREE.Quaternion(...cesium),
    );
    const threeNose = new THREE.Vector3(0, 1, 0).applyQuaternion(
      new THREE.Quaternion(...three),
    );
    expect(cesiumNose.x).toBeCloseTo(1);
    expect(threeNose.y).toBeCloseTo(1);
  });

  it("reverses the Cesium entity +X nose by exactly 180 degrees", () => {
    const correction = replayAxisCorrectionQuaternion(
      "ned-frd-reverse-longitudinal",
      "cesium-x-forward",
    );
    const nose = new THREE.Vector3(1, 0, 0).applyQuaternion(
      new THREE.Quaternion(...correction),
    );
    expect(nose.x).toBeCloseTo(-1);
  });

  it("reverses the Three build +Y nose by exactly 180 degrees", () => {
    const correction = replayAxisCorrectionQuaternion(
      "ned-frd-reverse-longitudinal",
      "three-y-forward",
    );
    const nose = new THREE.Vector3(0, 1, 0).applyQuaternion(
      new THREE.Quaternion(...correction),
    );
    expect(nose.y).toBeCloseTo(-1);
  });
});
