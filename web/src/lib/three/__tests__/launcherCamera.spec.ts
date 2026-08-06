// SPDX-License-Identifier: Apache-2.0
// J-LPL Phase 6 — auto-adaptive launcher camera framing.
//
// Pins the two acceptance properties from the plan:
//   * full mesh visible at extremes (50 m rail / 40 m silo never clipped)
//   * no swamping at small values (0.3 m tube fills >= 30% of the frame)
// plus the linear-distance invariant, byte-identical landscape framing
// (Rule #20 — the prior inline autoFitCamera heuristic is preserved for
// real launcher sizes), and adversarial NaN/degenerate safety (Rule #12).

import * as THREE from 'three'
import { describe, expect, it } from 'vitest'

import {
  AIRCRAFT_SILHOUETTE_COVERAGE,
  DEFAULT_FILL_FRACTION,
  DEGENERATE_DISTANCE_M,
  bindingHalfAngleRad,
  frameDistance,
  frameLauncher,
  frameLauncherInspection,
  launcherPresetPose,
} from '../launcherCamera'

const FOV = 32

/** Linear fill: silhouette radius / half-screen-extent at the target plane. */
function linearFill(
  radius: number,
  distance: number,
  halfAngle: number,
): number {
  return radius / (distance * Math.tan(halfAngle))
}

describe('bindingHalfAngleRad', () => {
  it('binds on the vertical axis for a landscape viewport (aspect > 1)', () => {
    const vHalf = (FOV * Math.PI) / 360
    expect(bindingHalfAngleRad(FOV, 4 / 3)).toBeCloseTo(vHalf, 10)
  })

  it('binds on the horizontal axis for a portrait viewport (aspect < 1)', () => {
    const vHalf = (FOV * Math.PI) / 360
    const hHalf = Math.atan(Math.tan(vHalf) * 0.5)
    expect(bindingHalfAngleRad(FOV, 0.5)).toBeCloseTo(hHalf, 10)
    expect(bindingHalfAngleRad(FOV, 0.5)).toBeLessThan(vHalf)
  })

  it('is symmetric at aspect = 1 (vertical == horizontal)', () => {
    const vHalf = (FOV * Math.PI) / 360
    expect(bindingHalfAngleRad(FOV, 1)).toBeCloseTo(vHalf, 10)
  })

  it('falls back to a sane FOV/aspect on non-finite inputs', () => {
    expect(Number.isFinite(bindingHalfAngleRad(NaN, NaN))).toBe(true)
    expect(bindingHalfAngleRad(NaN, NaN)).toBeGreaterThan(0)
  })
})

describe('frameDistance — linear-in-radius invariant', () => {
  it('doubles the distance when the radius doubles (constant fill)', () => {
    const d1 = frameDistance(1, FOV, 4 / 3)
    const d2 = frameDistance(2, FOV, 4 / 3)
    expect(d2).toBeCloseTo(d1 * 2, 10)
  })

  it('reproduces the legacy landscape heuristic byte-for-byte (Rule #20)', () => {
    // Legacy autoFitCamera: distance = radius / sin(vfov/2) / 0.7
    const radius = 3.5
    const vHalf = (FOV * Math.PI) / 360
    const legacy = radius / Math.sin(vHalf) / 0.7
    expect(frameDistance(radius, FOV, 4 / 3, 0.7)).toBeCloseTo(legacy, 10)
  })
})

describe('frameDistance — acceptance: full mesh visible at extremes', () => {
  // sin(subtended half-angle) = radius/distance must stay strictly under
  // sin(bind) so the whole bounding sphere is inside the frustum.
  for (const radius of [25 /* 50 m rail */, 20 /* 40 m silo */, 0.55, 0.15]) {
    it(`bounding sphere r=${radius} m fits inside the frustum with margin`, () => {
      const d = frameDistance(radius, FOV, 4 / 3)
      const bind = bindingHalfAngleRad(FOV, 4 / 3)
      // radius/distance == fillFraction * sin(bind) < sin(bind)
      expect(radius / d).toBeLessThan(Math.sin(bind))
      expect(radius / d).toBeCloseTo(DEFAULT_FILL_FRACTION * Math.sin(bind), 10)
    })
  }
})

describe('frameDistance — acceptance: no swamping at small values', () => {
  for (const radius of [0.15 /* 0.3 m tube */, 0.3, 0.55, 1.0]) {
    it(`r=${radius} m fills well over 30% of the binding axis`, () => {
      const d = frameDistance(radius, FOV, 4 / 3)
      const bind = bindingHalfAngleRad(FOV, 4 / 3)
      const fill = linearFill(radius, d, bind)
      expect(fill).toBeGreaterThan(0.3)
      // The constant-fill property: fill == fillFraction * cos(bind),
      // independent of radius (this is what kills the swamping bug).
      expect(fill).toBeCloseTo(DEFAULT_FILL_FRACTION * Math.cos(bind), 10)
    })
  }

  it('keeps the same fill fraction across a 300x size span', () => {
    const bind = bindingHalfAngleRad(FOV, 4 / 3)
    const small = linearFill(0.15, frameDistance(0.15, FOV, 4 / 3), bind)
    const big = linearFill(45, frameDistance(45, FOV, 4 / 3), bind)
    expect(small).toBeCloseTo(big, 10)
  })
})

describe('frameDistance — adversarial safety (Rule #12)', () => {
  it('returns the degenerate stand-off for radius <= 0', () => {
    expect(frameDistance(0, FOV, 4 / 3)).toBe(DEGENERATE_DISTANCE_M)
    expect(frameDistance(-5, FOV, 4 / 3)).toBe(DEGENERATE_DISTANCE_M)
  })

  it('returns the degenerate stand-off for non-finite radius', () => {
    expect(frameDistance(NaN, FOV, 4 / 3)).toBe(DEGENERATE_DISTANCE_M)
    expect(frameDistance(Infinity, FOV, 4 / 3)).toBe(DEGENERATE_DISTANCE_M)
  })

  it('never produces a non-finite distance for any finite radius', () => {
    for (const r of [0.001, 0.5, 10, 70]) {
      expect(Number.isFinite(frameDistance(r, NaN, NaN, NaN))).toBe(true)
      expect(frameDistance(r, NaN, NaN, NaN)).toBeGreaterThan(0)
    }
  })

  it('clamps fillFraction to <= 1 (never zooms past the silhouette)', () => {
    const d = frameDistance(1, FOV, 4 / 3, 5)
    const dFull = frameDistance(1, FOV, 4 / 3, 1)
    expect(d).toBeCloseTo(dFull, 10)
  })
})

describe('frameLauncher — full framing solution', () => {
  it('produces a three-quarter pose offset from the centre', () => {
    const center = new THREE.Vector3(0, 5, 0)
    const f = frameLauncher({
      radius: 3.5,
      center,
      fovDeg: FOV,
      aspect: 4 / 3,
    })
    // target is a CLONE (not the same reference as the input centre)
    expect(f.target).not.toBe(center)
    expect(f.target.equals(center)).toBe(true)
    expect(f.position.x).toBeCloseTo(center.x + f.distance * 0.5, 10)
    expect(f.position.z).toBeCloseTo(center.z + f.distance * 0.85, 10)
    expect(f.position.y).toBeGreaterThan(center.y) // lifted above centre
  })

  it('derives OrbitControls clamps that bracket the framing distance', () => {
    const f = frameLauncher({
      radius: 3.5,
      center: new THREE.Vector3(),
      fovDeg: FOV,
      aspect: 4 / 3,
    })
    expect(f.minDistance).toBeLessThan(f.distance)
    expect(f.maxDistance).toBeGreaterThan(f.distance)
    expect(f.minDistance).toBeGreaterThanOrEqual(0.5)
    expect(f.maxDistance).toBeCloseTo(f.distance * 4, 10)
  })

  it('stays finite for a degenerate (zero-size) launcher', () => {
    const f = frameLauncher({
      radius: 0,
      center: new THREE.Vector3(),
      fovDeg: FOV,
      aspect: 4 / 3,
    })
    expect(f.distance).toBe(DEGENERATE_DISTANCE_M)
    expect(Number.isFinite(f.position.x)).toBe(true)
    expect(Number.isFinite(f.position.y)).toBe(true)
    expect(Number.isFinite(f.position.z)).toBe(true)
  })
})

describe('frameLauncherInspection — compact static hardware framing', () => {
  it('uses the browser-calibrated rail fill for a 470×293 viewport', () => {
    const size = new THREE.Vector3(0.72, 0.55, 1.6)
    const frame = frameLauncherInspection({
      archetype: 'rail',
      size,
      center: new THREE.Vector3(0, 0.3, 0),
      fovDeg: FOV,
      aspect: 470 / 293,
    })
    const horizontalHalfAngle = Math.atan(
      Math.tan((FOV * Math.PI) / 360) * (470 / 293),
    )
    const horizontalStandOff = Math.abs(frame.position.x - frame.target.x)
    const occupancy =
      size.z / (2 * horizontalStandOff * Math.tan(horizontalHalfAngle))
    expect(occupancy).toBeGreaterThanOrEqual(0.82)
    expect(occupancy).toBeLessThanOrEqual(0.88)
    // Long-Z rail is viewed from +X, eliminating three-quarter foreshortening.
    expect(
      Math.abs(frame.position.z - frame.target.z) /
        Math.abs(frame.position.x - frame.target.x),
    ).toBeLessThanOrEqual(0.1)
  })

  it.each(['aircraft_pylon', 'aircraft_rail'] as const)(
    'fills 55–70%% horizontally from a three-quarter underside view for %s',
    (archetype) => {
      const size = new THREE.Vector3(11, 2.4, 16)
      const frame = frameLauncherInspection({
        archetype,
        size,
        center: new THREE.Vector3(),
        fovDeg: FOV,
        aspect: 16 / 10,
      })
      const offset = frame.position.clone().sub(frame.target)
      const horizontalLength = Math.hypot(offset.x, offset.z)
      const rightX = Math.abs(offset.z / horizontalLength)
      const rightZ = Math.abs(offset.x / horizontalLength)
      // The complete swept planform intentionally does not fill the corners
      // of its rectangular X/Z bounds. Apply the browser-calibrated coverage
      // used by the production solver so this assertion models visible fill,
      // not the larger and misleading AABB envelope.
      const projectedWidth =
        (rightX * size.x + rightZ * size.z) *
        AIRCRAFT_SILHOUETTE_COVERAGE
      const horizontalHalfAngle = Math.atan(
        Math.tan((FOV * Math.PI) / 360) * (16 / 10),
      )
      const occupancy =
        projectedWidth /
        (2 * frame.distance * Math.tan(horizontalHalfAngle))

      expect(occupancy).toBeGreaterThanOrEqual(0.55)
      expect(occupancy).toBeLessThanOrEqual(0.7)
      expect(frame.position.x).toBeGreaterThan(frame.target.x)
      expect(frame.position.y).toBeLessThan(frame.target.y)
      expect(frame.position.z).toBeGreaterThan(frame.target.z)
    },
  )

  it('keeps a tall tower at a ground-observer three-quarter pose', () => {
    const center = new THREE.Vector3(0, 35, 0)
    const size = new THREE.Vector3(12, 70, 12)
    const frame = frameLauncherInspection({
      archetype: 'tower',
      size,
      center,
      fovDeg: FOV,
      aspect: 470 / 293,
    })
    const groundY = center.y - size.y / 2
    expect(frame.position.y).toBeGreaterThanOrEqual(groundY + 8)
    expect(frame.position.y).toBeLessThanOrEqual(groundY + 12)
    expect(frame.position.x).toBeGreaterThan(center.x)
    expect(frame.position.z).toBeGreaterThan(center.z)
    expect(frame.target.y).toBeCloseTo(center.y + size.y * 0.17, 10)
  })

  it.each(['tower'] as const)(
    '%s never uses a bird-eye inspection profile',
    (archetype) => {
      const size = new THREE.Vector3(8, 40, 8)
      const center = new THREE.Vector3(0, 20, 0)
      const frame = frameLauncherInspection({
        archetype,
        size,
        center,
        fovDeg: FOV,
        aspect: 16 / 10,
      })
      expect(frame.position.y).toBeLessThan(center.y)
      expect(frame.position.x).not.toBeCloseTo(center.x, 5)
      expect(frame.position.z).not.toBeCloseTo(center.z, 5)
    },
  )

  it.each(['silo', 'canister_vls'] as const)(
    '%s uses an elevated three-quarter installation inspection',
    (archetype) => {
      const center = new THREE.Vector3(0, 1, 0)
      const frame = frameLauncherInspection({
        archetype,
        size: new THREE.Vector3(10, 2, 8),
        center,
        fovDeg: FOV,
        aspect: 16 / 10,
      })
      expect(frame.position.x).toBeGreaterThan(frame.target.x)
      expect(frame.position.y).toBeGreaterThan(frame.target.y)
      expect(frame.position.z).toBeGreaterThan(frame.target.z)
      expect(frame.position.y - frame.target.y).toBeLessThan(
        frame.position.distanceTo(frame.target),
      )
    },
  )
})

describe('launcherPresetPose', () => {
  const target = new THREE.Vector3(0, 2, 0)
  const distance = 10

  it('top preset sits above the target', () => {
    const p = launcherPresetPose('top', target, distance)
    expect(p.position.y).toBeGreaterThan(target.y + distance)
  })

  it('front preset stands off along +z', () => {
    const p = launcherPresetPose('front', target, distance)
    expect(p.position.z).toBeCloseTo(target.z + distance, 10)
  })

  it('side preset stands off along +x', () => {
    const p = launcherPresetPose('side', target, distance)
    expect(p.position.x).toBeCloseTo(target.x + distance, 10)
  })

  it('every preset returns a finite pose', () => {
    for (const preset of ['front', 'side', '3q', 'top', 'operator'] as const) {
      const p = launcherPresetPose(preset, target, distance)
      expect(Number.isFinite(p.position.x)).toBe(true)
      expect(Number.isFinite(p.position.y)).toBe(true)
      expect(Number.isFinite(p.position.z)).toBe(true)
      expect(p.target).not.toBe(target) // never mutates the input
    }
  })
})
