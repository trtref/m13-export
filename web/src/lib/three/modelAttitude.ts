// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/modelAttitude.ts
//
// J-CINEMA-ATTITUDE-FRAME — orient a rocket MODEL (buildRocket convention:
// nose along +Y_local) from the simulator's aerospace 3-2-1 NED Euler angles.
//
// Bug it fixes: Page44Cinema previously oriented the model with
//   group.rotation.set(-pitch, -yaw+90, roll, 'YXZ')
// which assumes the nose is +X_local. But `buildRocket` builds the body along
// +Y_local (tail at -L/2, nose tip at +L/2). The 90° axis mismatch made the
// rocket fly on its SIDE — thrust appearing to come from the flank, the body
// tumbling like a thrown stone. This maps the model's local axes onto the true
// body frame so the nose points along the actual flight attitude.
//
// Frames
// ------
//   * Sim body (NED): x=forward(nose), y=right, z=down. Euler 3-2-1:
//     yaw about Down (from North, + toward East), pitch from horizontal
//     (+ nose-up), roll about the nose.
//   * Scene (Three.js): X=North, Y=Up, Z=East — matches
//     `flightTrail.ts::nedToScenePoint` ([N, E, D] -> [N, -D, E]).
//   * Model local: nose = +Y (buildRocket builds the body along +Y).
//
// Model local -> body frame mapping (right-handed, so the mesh is never
// mirrored): model +X -> body down, model +Y -> nose, model +Z -> body right.

import * as THREE from 'three'

// Reused temporaries — single-threaded JS, safe to share across calls (the
// per-frame Cinema tick must not allocate; Rule #26 RT-bounded).
const _xb = new THREE.Vector3()
const _yb = new THREE.Vector3()
const _zb = new THREE.Vector3()
const _basis = new THREE.Matrix4()
const _sourceQuaternion = new THREE.Quaternion()
const _bodyToNed = new THREE.Matrix4()
const _modelToBody = new THREE.Matrix4().makeBasis(
  new THREE.Vector3(0, 0, 1), // model +X -> body down
  new THREE.Vector3(1, 0, 0), // model +Y -> body forward
  new THREE.Vector3(0, 1, 0), // model +Z -> body right
)
const _nedToScene = new THREE.Matrix4().makeBasis(
  new THREE.Vector3(1, 0, 0), // NED north -> scene +X
  new THREE.Vector3(0, 0, 1), // NED east  -> scene +Z
  new THREE.Vector3(0, -1, 0), // NED down -> scene -Y
)
const _modelToNed = new THREE.Matrix4()

/**
 * Write the model orientation into `out` from NED Euler angles (degrees).
 *
 * The model's local +Y axis (its nose) ends up pointing along the body
 * forward direction in scene space; roll spins the body about that nose axis.
 * Returns `out` for chaining.
 */
export function setModelQuaternionFromNedEuler(
  out: THREE.Quaternion,
  pitchDeg: number,
  rollDeg: number,
  yawDeg: number,
): THREE.Quaternion {
  const th = THREE.MathUtils.degToRad(pitchDeg)
  const ph = THREE.MathUtils.degToRad(rollDeg)
  const ps = THREE.MathUtils.degToRad(yawDeg)
  const cth = Math.cos(th)
  const sth = Math.sin(th)
  const cph = Math.cos(ph)
  const sph = Math.sin(ph)
  const cps = Math.cos(ps)
  const sps = Math.sin(ps)

  // Body axes expressed in NED (aerospace 3-2-1), then permuted into scene
  // coordinates via [N, E, D] -> [x=N, y=-D, z=E].
  // nose (body forward):
  _xb.set(cth * cps, sth, cth * sps)
  // body right:
  _yb.set(
    sph * sth * cps - cph * sps,
    -(sph * cth),
    sph * sth * sps + cph * cps,
  )
  // body down:
  _zb.set(
    cph * sth * cps + sph * sps,
    -(cph * cth),
    cph * sth * sps - sph * cps,
  )

  // makeBasis(xAxis, yAxis, zAxis): model local X/Y/Z -> these scene vectors.
  // model +Y -> nose, +X -> down, +Z -> right (right-handed).
  _basis.makeBasis(_zb, _xb, _yb)
  return out.setFromRotationMatrix(_basis)
}

/**
 * Exact source-quaternion sibling of `setModelQuaternionFromNedEuler`.
 *
 * The wire quaternion is Hamilton scalar-first [w,x,y,z], body→launch-NED.
 * Using it avoids the Euler singularity at a vertical launch while retaining
 * the buildRocket convention (model +Y = nose, +X = body-down, +Z = right).
 */
export function setModelQuaternionFromBodyToLaunchNed(
  out: THREE.Quaternion,
  sourceScalarFirst: readonly number[],
): THREE.Quaternion {
  if (
    sourceScalarFirst.length !== 4 ||
    !sourceScalarFirst.every((component) => Number.isFinite(component))
  ) {
    throw new RangeError(
      `body-to-launch-NED quaternion must contain four finite components; got [${sourceScalarFirst.join(',')}]`,
    )
  }
  const norm = Math.hypot(...sourceScalarFirst)
  if (!Number.isFinite(norm) || norm <= 1e-12) {
    throw new RangeError(
      'body-to-launch-NED quaternion must have non-zero norm',
    )
  }
  _sourceQuaternion
    .set(
      sourceScalarFirst[1],
      sourceScalarFirst[2],
      sourceScalarFirst[3],
      sourceScalarFirst[0],
    )
    .normalize()
  _bodyToNed.makeRotationFromQuaternion(_sourceQuaternion)
  _modelToNed.multiplyMatrices(_bodyToNed, _modelToBody)
  _basis.multiplyMatrices(_nedToScene, _modelToNed)
  return out.setFromRotationMatrix(_basis)
}
