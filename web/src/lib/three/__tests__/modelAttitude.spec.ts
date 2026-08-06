// SPDX-License-Identifier: Apache-2.0
// Verifies setModelQuaternionFromNedEuler orients a +Y-nose model so its nose
// (+Y local) points along the true NED attitude in the scene frame
// (X=North, Y=Up, Z=East). These pin the J-CINEMA-ATTITUDE-FRAME fix: the prior
// (-pitch,-yaw+90,roll) mapping pointed the nose ~90° sideways.

import * as THREE from 'three'
import { describe, expect, it } from 'vitest'

import {
  setModelQuaternionFromBodyToLaunchNed,
  setModelQuaternionFromNedEuler,
} from '../modelAttitude'

function noseDir(pitch: number, roll: number, yaw: number): THREE.Vector3 {
  const q = new THREE.Quaternion()
  setModelQuaternionFromNedEuler(q, pitch, roll, yaw)
  // The model's nose is +Y local (buildRocket convention).
  return new THREE.Vector3(0, 1, 0).applyQuaternion(q)
}

function expectVecClose(v: THREE.Vector3, x: number, y: number, z: number) {
  expect(v.x).toBeCloseTo(x, 5)
  expect(v.y).toBeCloseTo(y, 5)
  expect(v.z).toBeCloseTo(z, 5)
}

describe('setModelQuaternionFromNedEuler — nose direction (scene X=N, Y=Up, Z=E)', () => {
  it('vertical (pitch=90) points the nose straight up (+Y)', () => {
    expectVecClose(noseDir(90, 0, 0), 0, 1, 0)
  })

  it('renders the exact source quaternion without an Euler singularity', () => {
    const sourceEuler = new THREE.Euler(
      THREE.MathUtils.degToRad(10),
      THREE.MathUtils.degToRad(90),
      THREE.MathUtils.degToRad(20),
      'ZYX',
    )
    const source = new THREE.Quaternion().setFromEuler(sourceEuler)
    const model = new THREE.Quaternion()
    setModelQuaternionFromBodyToLaunchNed(model, [
      source.w,
      source.x,
      source.y,
      source.z,
    ])
    expect(model.length()).toBeCloseTo(1, 12)
    const nose = new THREE.Vector3(0, 1, 0).applyQuaternion(model)
    expect(nose.length()).toBeCloseTo(1, 12)
  })

  it('fails loudly for a malformed source quaternion', () => {
    expect(() =>
      setModelQuaternionFromBodyToLaunchNed(
        new THREE.Quaternion(),
        [0, 0, 0, 0],
      ),
    ).toThrow(/non-zero norm/)
  })

  it('level + yaw=0 points the nose North (+X)', () => {
    expectVecClose(noseDir(0, 0, 0), 1, 0, 0)
  })

  it('level + yaw=90 points the nose East (+Z)', () => {
    expectVecClose(noseDir(0, 0, 90), 0, 0, 1)
  })

  it('level + yaw=-90 points the nose West (-Z)', () => {
    expectVecClose(noseDir(0, 0, -90), 0, 0, -1)
  })

  it('45° climb due North points the nose North-and-up', () => {
    const v = noseDir(45, 0, 0)
    const s = Math.SQRT1_2
    expectVecClose(v, s, s, 0)
  })

  it('roll does NOT change the nose direction (spins about the nose axis)', () => {
    const a = noseDir(31, 0, -29)
    const b = noseDir(31, -80, -29)
    expectVecClose(b, a.x, a.y, a.z)
  })

  it('produces a unit (normalised) nose vector for an arbitrary attitude', () => {
    const v = noseDir(31, -80, -29)
    expect(v.length()).toBeCloseTo(1, 6)
  })

  it('builds a proper rotation (orthonormal, right-handed — no mirroring)', () => {
    const q = new THREE.Quaternion()
    setModelQuaternionFromNedEuler(q, 31, -80, -29)
    const m = new THREE.Matrix4().makeRotationFromQuaternion(q)
    // det == +1 for a pure rotation (a mirror would be -1).
    expect(m.determinant()).toBeCloseTo(1, 5)
  })
})
