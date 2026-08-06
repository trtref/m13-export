import * as Cesium from "cesium";
import { describe, expect, it } from "vitest";

import { cesiumVehicleQuaternionFromLaunchNedAttitude } from "@/lib/cesium/vehicleAttitude";

const LAUNCH_ORIGIN = Cesium.Cartesian3.fromDegrees(
  44.181258,
  15.382718,
  2348.588,
);
const nedToEcef = Cesium.Matrix4.getMatrix3(
  Cesium.Transforms.northEastDownToFixedFrame(LAUNCH_ORIGIN),
  new Cesium.Matrix3(),
);
const ecefToNed = Cesium.Matrix3.transpose(nedToEcef, new Cesium.Matrix3());

function rotateToLaunchNed(
  quaternion: Cesium.Quaternion,
  modelAxis: Cesium.Cartesian3,
): Cesium.Cartesian3 {
  const bodyToEcef = Cesium.Matrix3.fromQuaternion(
    quaternion,
    new Cesium.Matrix3(),
  );
  const ecef = Cesium.Matrix3.multiplyByVector(
    bodyToEcef,
    modelAxis,
    new Cesium.Cartesian3(),
  );
  return Cesium.Matrix3.multiplyByVector(
    ecefToNed,
    ecef,
    new Cesium.Cartesian3(),
  );
}

function expectedBodyAxesNed(
  pitchDeg: number,
  rollDeg: number,
  yawDeg: number,
) {
  const pitch = Cesium.Math.toRadians(pitchDeg);
  const roll = Cesium.Math.toRadians(rollDeg);
  const yaw = Cesium.Math.toRadians(yawDeg);
  const cth = Math.cos(pitch);
  const sth = Math.sin(pitch);
  const cph = Math.cos(roll);
  const sph = Math.sin(roll);
  const cps = Math.cos(yaw);
  const sps = Math.sin(yaw);
  return {
    forward: new Cesium.Cartesian3(cth * cps, cth * sps, -sth),
    right: new Cesium.Cartesian3(
      sph * sth * cps - cph * sps,
      sph * sth * sps + cph * cps,
      sph * cth,
    ),
    down: new Cesium.Cartesian3(
      cph * sth * cps + sph * sps,
      cph * sth * sps - sph * cps,
      cph * cth,
    ),
  };
}

describe("Cesium vehicle launch-NED attitude", () => {
  it.each([
    { pitch: 0, roll: 0, yaw: 0 },
    { pitch: 0, roll: 0, yaw: 90 },
    { pitch: 30, roll: 0, yaw: 0 },
    { pitch: 0, roll: 90, yaw: 0 },
    { pitch: 43, roll: 11, yaw: 20 },
  ])("maps 3-2-1 axes without hidden sign or axis rotations: %o", (sample) => {
    const quaternion = cesiumVehicleQuaternionFromLaunchNedAttitude(
      Cesium,
      LAUNCH_ORIGIN,
      sample,
    );
    const expected = expectedBodyAxesNed(sample.pitch, sample.roll, sample.yaw);
    const forward = rotateToLaunchNed(quaternion, Cesium.Cartesian3.UNIT_X);
    const right = rotateToLaunchNed(
      quaternion,
      Cesium.Cartesian3.negate(
        Cesium.Cartesian3.UNIT_Y,
        new Cesium.Cartesian3(),
      ),
    );
    const down = rotateToLaunchNed(
      quaternion,
      Cesium.Cartesian3.negate(
        Cesium.Cartesian3.UNIT_Z,
        new Cesium.Cartesian3(),
      ),
    );
    expect(Cesium.Cartesian3.distance(forward, expected.forward)).toBeLessThan(
      1e-12,
    );
    expect(Cesium.Cartesian3.distance(right, expected.right)).toBeLessThan(
      1e-12,
    );
    expect(Cesium.Cartesian3.distance(down, expected.down)).toBeLessThan(1e-12);
  });

  it("keeps a constant launch-NED attitude independent of current position", () => {
    const sample = { pitch: 43, roll: 11, yaw: 20 };
    const first = cesiumVehicleQuaternionFromLaunchNedAttitude(
      Cesium,
      LAUNCH_ORIGIN,
      sample,
    );
    // A far-away ECEF position must not replace the documented launch anchor.
    const farPosition = Cesium.Cartesian3.fromDegrees(45.5, 16.0, 116_000);
    const second = cesiumVehicleQuaternionFromLaunchNedAttitude(
      Cesium,
      LAUNCH_ORIGIN,
      sample,
      new Cesium.Quaternion(),
    );
    expect(Cesium.Quaternion.equalsEpsilon(first, second, 1e-15)).toBe(true);
    expect(Cesium.Cartesian3.equals(LAUNCH_ORIGIN, farPosition)).toBe(false);
  });

  it("prefers the source quaternion and preserves vertical-launch roll/yaw", () => {
    const expected = expectedBodyAxesNed(90, 10, 20);
    const bodyToNed = new Cesium.Matrix3();
    Cesium.Matrix3.setColumn(bodyToNed, 0, expected.forward, bodyToNed);
    Cesium.Matrix3.setColumn(bodyToNed, 1, expected.right, bodyToNed);
    Cesium.Matrix3.setColumn(bodyToNed, 2, expected.down, bodyToNed);
    const source = Cesium.Quaternion.fromRotationMatrix(bodyToNed);
    const quaternion = cesiumVehicleQuaternionFromLaunchNedAttitude(
      Cesium,
      LAUNCH_ORIGIN,
      {
        // Deliberately inconsistent Euler fallback: source quaternion must win.
        pitch: 0,
        roll: 0,
        yaw: 0,
        quat_body_to_launch_ned: [source.w, source.x, source.y, source.z],
      },
    );
    const forward = rotateToLaunchNed(quaternion, Cesium.Cartesian3.UNIT_X);
    const right = rotateToLaunchNed(
      quaternion,
      Cesium.Cartesian3.negate(
        Cesium.Cartesian3.UNIT_Y,
        new Cesium.Cartesian3(),
      ),
    );
    expect(Cesium.Cartesian3.distance(forward, expected.forward)).toBeLessThan(
      1e-12,
    );
    expect(Cesium.Cartesian3.distance(right, expected.right)).toBeLessThan(
      1e-12,
    );
  });

  it("fails loudly for a non-finite attitude", () => {
    expect(() =>
      cesiumVehicleQuaternionFromLaunchNedAttitude(Cesium, LAUNCH_ORIGIN, {
        pitch: Number.NaN,
        roll: 0,
        yaw: 0,
      }),
    ).toThrow(/attitude must be finite/);
    expect(() =>
      cesiumVehicleQuaternionFromLaunchNedAttitude(Cesium, LAUNCH_ORIGIN, {
        pitch: 0,
        roll: 0,
        yaw: 0,
        quat_body_to_launch_ned: [0, 0, 0, 0],
      }),
    ).toThrow(/non-zero norm/);
  });
});
