// SPDX-License-Identifier: Apache-2.0
//
// Source-attitude → Cesium orientation bridge.
//
// Simulator quaternions/Euler telemetry are body→launch-NED. Even on the ECEF
// run path, position/velocity are exposed through a constant launch-NED→ECEF
// transform; the attitude frame does not silently become current-local NED as
// the vehicle moves over Earth curvature. This helper keeps that provenance
// explicit and shared by every Cesium vehicle representation.

import type { TelemetrySample } from "@/lib/mock-telemetry";

type CesiumNS = typeof import("cesium");

export type VehicleAttitudeSample = Pick<
  TelemetrySample,
  "pitch" | "roll" | "yaw" | "quat_body_to_launch_ned"
>;

function quaternionFromSourceBodyToLaunchNed(
  C: CesiumNS,
  launchFrameOriginEcef: import("cesium").Cartesian3,
  source: readonly number[],
  result?: import("cesium").Quaternion,
): import("cesium").Quaternion {
  if (
    source.length !== 4 ||
    !source.every((component) => Number.isFinite(component))
  ) {
    throw new RangeError(
      `quat_body_to_launch_ned must contain four finite components; got [${source.join(",")}]`,
    );
  }
  const sourceNorm = Math.hypot(source[0], source[1], source[2], source[3]);
  if (!Number.isFinite(sourceNorm) || sourceNorm <= 1e-12) {
    throw new RangeError("quat_body_to_launch_ned must have non-zero norm");
  }

  const bodyToNedQuaternion = C.Quaternion.normalize(
    new C.Quaternion(source[1], source[2], source[3], source[0]),
    new C.Quaternion(),
  );
  const bodyToNed = C.Matrix3.fromQuaternion(
    bodyToNedQuaternion,
    new C.Matrix3(),
  );
  const modelToBody = C.Matrix3.fromRotationX(C.Math.PI, new C.Matrix3());
  const modelToNed = C.Matrix3.multiply(
    bodyToNed,
    modelToBody,
    new C.Matrix3(),
  );
  const nedToEcef = C.Matrix4.getMatrix3(
    C.Transforms.northEastDownToFixedFrame(
      launchFrameOriginEcef,
      C.Ellipsoid.WGS84,
      new C.Matrix4(),
    ),
    new C.Matrix3(),
  );
  const modelToEcef = C.Matrix3.multiply(
    nedToEcef,
    modelToNed,
    new C.Matrix3(),
  );
  return C.Quaternion.fromRotationMatrix(modelToEcef, result);
}

/**
 * Convert aerospace 3-2-1 body→launch-NED Euler angles to an ECEF quaternion.
 *
 * Cesium's north-west-up local frame has +X=north, +Y=west and +Z=up. Its HPR
 * rotations (heading about -Z, pitch about -Y, roll about +X) therefore match
 * NED yaw/pitch/roll exactly for a model whose entity +X is the nose.
 */
export function cesiumVehicleQuaternionFromLaunchNedAttitude(
  C: CesiumNS,
  launchFrameOriginEcef: import("cesium").Cartesian3,
  sample: VehicleAttitudeSample,
  result?: import("cesium").Quaternion,
): import("cesium").Quaternion {
  if (sample.quat_body_to_launch_ned !== undefined) {
    return quaternionFromSourceBodyToLaunchNed(
      C,
      launchFrameOriginEcef,
      sample.quat_body_to_launch_ned,
      result,
    );
  }
  if (
    !Number.isFinite(sample.pitch) ||
    !Number.isFinite(sample.roll) ||
    !Number.isFinite(sample.yaw)
  ) {
    throw new RangeError(
      `vehicle attitude must be finite; got pitch=${sample.pitch}, roll=${sample.roll}, yaw=${sample.yaw}`,
    );
  }
  const hpr = C.HeadingPitchRoll.fromDegrees(
    sample.yaw,
    sample.pitch,
    sample.roll,
  );
  return C.Transforms.headingPitchRollQuaternion(
    launchFrameOriginEcef,
    hpr,
    C.Ellipsoid.WGS84,
    C.Transforms.northWestUpToFixedFrame,
    result,
  );
}
