// SPDX-License-Identifier: Apache-2.0
/**
 * Vitest unit tests for SonicCone (R7.35 Phase B, F39).
 *
 * Three.js geometry + material constructors run without a WebGL context,
 * so we verify the cone's physics-coupled state in plain jsdom:
 *
 *   - Mach gate (hidden ≤ 1.0, ramp 1.0→1.5, full > 1.5)
 *   - Half-angle accuracy vs asin(1/M) (SR-UX-072: ±2°)
 *   - IEEE 754 adversarial inputs (Rule #12)
 *   - Master toggle
 *   - Resource disposal (no THREE warnings)
 *
 * @req SR-UX-072
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as THREE from 'three'

import { SonicCone } from '../SonicCone'

const NOSE_TIP: [number, number, number] = [0, 0, 0]
const UP_AXIS: [number, number, number] = [0, 1, 0]
const TOLERANCE_2_DEG_RAD = (2 * Math.PI) / 180

describe('SonicCone — construction', () => {
  it('builds a THREE.Mesh with valid geometry + material', () => {
    const cone = new SonicCone()
    try {
      expect(cone.mesh).toBeInstanceOf(THREE.Mesh)
      expect(cone.mesh.geometry).toBeInstanceOf(THREE.ConeGeometry)
      expect(cone.mesh.material).toBeInstanceOf(THREE.MeshBasicMaterial)
      const mat = cone.mesh.material as THREE.MeshBasicMaterial
      expect(mat.transparent).toBe(true)
      expect(mat.depthWrite).toBe(false)
      expect(mat.side).toBe(THREE.DoubleSide)
      expect(mat.blending).toBe(THREE.AdditiveBlending)
      // Starts hidden — no Mach update yet.
      expect(cone.mesh.visible).toBe(false)
      expect(cone.currentOpacity).toBe(0)
      expect(cone.currentHalfAngle_rad).toBe(0)
    } finally {
      cone.dispose()
    }
  })

  it('respects the custom color override', () => {
    const cone = new SonicCone({ color: 0xff0000 })
    try {
      const mat = cone.mesh.material as THREE.MeshBasicMaterial
      expect(mat.color.getHex()).toBe(0xff0000)
    } finally {
      cone.dispose()
    }
  })
})

describe('SonicCone — Mach gating', () => {
  it('is hidden below Mach 1 (subsonic)', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 0.8)
    expect(cone.mesh.visible).toBe(false)
    expect(cone.currentOpacity).toBe(0)
    expect(cone.currentHalfAngle_rad).toBe(0)
    cone.dispose()
  })

  it('is hidden at Mach 1.0 exactly (boundary)', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 1.0)
    expect(cone.mesh.visible).toBe(false)
    expect(cone.currentOpacity).toBe(0)
    cone.dispose()
  })

  it('mid-fade at Mach 1.25 → opacity ≈ 0.5 × maxOpacity', () => {
    const cone = new SonicCone({ maxOpacity: 0.4 })
    cone.update(NOSE_TIP, UP_AXIS, 1.25)
    expect(cone.mesh.visible).toBe(true)
    // (1.25 - 1.0) / 0.5 = 0.5  →  0.5 × 0.4 = 0.2
    expect(cone.currentOpacity).toBeCloseTo(0.2, 5)
    cone.dispose()
  })

  it('reaches full opacity at Mach 2 (above fadeInRange)', () => {
    const cone = new SonicCone({ maxOpacity: 0.35 })
    cone.update(NOSE_TIP, UP_AXIS, 2.0)
    expect(cone.mesh.visible).toBe(true)
    expect(cone.currentOpacity).toBeCloseTo(0.35, 5)
    const mat = cone.mesh.material as THREE.MeshBasicMaterial
    expect(mat.opacity).toBeCloseTo(0.35, 5)
    cone.dispose()
  })

  it('opacity clamps to maxOpacity at very high Mach', () => {
    const cone = new SonicCone({ maxOpacity: 0.5 })
    cone.update(NOSE_TIP, UP_AXIS, 10.0)
    expect(cone.currentOpacity).toBeCloseTo(0.5, 5)
    cone.dispose()
  })

  it('honors a custom machThreshold', () => {
    const cone = new SonicCone({ machThreshold: 2.0, fadeInRange: 0.5 })
    cone.update(NOSE_TIP, UP_AXIS, 1.8) // below new threshold
    expect(cone.mesh.visible).toBe(false)
    cone.update(NOSE_TIP, UP_AXIS, 2.6) // above new threshold + fade
    expect(cone.mesh.visible).toBe(true)
    expect(cone.currentOpacity).toBeCloseTo(0.18, 5)
    cone.dispose()
  })
})

describe('SonicCone — half-angle accuracy (SR-UX-072: ±2°)', () => {
  it('half-angle matches asin(1/Mach) at Mach 2 (±2°)', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 2.0)
    const expected_rad = Math.asin(1 / 2) // = π/6 ≈ 0.5236 rad ≈ 30°
    expect(Math.abs(cone.currentHalfAngle_rad - expected_rad)).toBeLessThan(
      TOLERANCE_2_DEG_RAD,
    )
    cone.dispose()
  })

  it('half-angle matches asin(1/Mach) at Mach 3 (±2°)', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 3.0)
    const expected_rad = Math.asin(1 / 3) // ≈ 0.3398 rad ≈ 19.47°
    expect(Math.abs(cone.currentHalfAngle_rad - expected_rad)).toBeLessThan(
      TOLERANCE_2_DEG_RAD,
    )
    cone.dispose()
  })

  it('half-angle matches asin(1/Mach) at Mach 5 (±2°)', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 5.0)
    const expected_rad = Math.asin(1 / 5) // ≈ 0.2014 rad ≈ 11.54°
    expect(Math.abs(cone.currentHalfAngle_rad - expected_rad)).toBeLessThan(
      TOLERANCE_2_DEG_RAD,
    )
    cone.dispose()
  })

  it('shrinks (smaller half-angle) as Mach increases', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 1.5)
    const a15 = cone.currentHalfAngle_rad
    cone.update(NOSE_TIP, UP_AXIS, 3.0)
    const a30 = cone.currentHalfAngle_rad
    cone.update(NOSE_TIP, UP_AXIS, 6.0)
    const a60 = cone.currentHalfAngle_rad
    expect(a15).toBeGreaterThan(a30)
    expect(a30).toBeGreaterThan(a60)
    cone.dispose()
  })
})

describe('SonicCone — adversarial inputs (Rule #12)', () => {
  it('hidden + finite state on Mach = NaN, no throw', () => {
    const cone = new SonicCone()
    expect(() => cone.update(NOSE_TIP, UP_AXIS, NaN)).not.toThrow()
    expect(cone.mesh.visible).toBe(false)
    expect(cone.currentHalfAngle_rad).toBe(0)
    expect(cone.currentOpacity).toBe(0)
    cone.dispose()
  })

  it('finite half-angle on Mach = +Infinity, no throw', () => {
    const cone = new SonicCone()
    expect(() =>
      cone.update(NOSE_TIP, UP_AXIS, Number.POSITIVE_INFINITY),
    ).not.toThrow()
    // asin(1/∞) = asin(0) = 0 — finite, cone geometrically collapses.
    expect(Number.isFinite(cone.currentHalfAngle_rad)).toBe(true)
    expect(cone.currentHalfAngle_rad).toBeCloseTo(0, 6)
    // mesh.scale.x is tan(0) = 0 — also finite.
    expect(Number.isFinite(cone.mesh.scale.x)).toBe(true)
    cone.dispose()
  })

  it('hidden on Mach = -1 (negative), no throw', () => {
    const cone = new SonicCone()
    expect(() => cone.update(NOSE_TIP, UP_AXIS, -1)).not.toThrow()
    expect(cone.mesh.visible).toBe(false)
    cone.dispose()
  })

  it('degenerate axisDir (zero vector) does not produce NaN transform', () => {
    const cone = new SonicCone()
    expect(() => cone.update(NOSE_TIP, [0, 0, 0], 2.0)).not.toThrow()
    expect(Number.isFinite(cone.mesh.position.x)).toBe(true)
    expect(Number.isFinite(cone.mesh.position.y)).toBe(true)
    expect(Number.isFinite(cone.mesh.position.z)).toBe(true)
    expect(Number.isFinite(cone.mesh.quaternion.x)).toBe(true)
    expect(Number.isFinite(cone.mesh.quaternion.w)).toBe(true)
    cone.dispose()
  })
})

describe('SonicCone — geometric placement', () => {
  it('positions the mesh center one half-length behind the apex along axis', () => {
    const cone = new SonicCone({ length_m: 2.0 })
    const apex: [number, number, number] = [5, 10, -3]
    const axis: [number, number, number] = [0, 1, 0]
    cone.update(apex, axis, 2.5)
    // mesh.position = apex - axis * length/2 = [5, 9, -3]
    expect(cone.mesh.position.x).toBeCloseTo(5, 5)
    expect(cone.mesh.position.y).toBeCloseTo(9, 5)
    expect(cone.mesh.position.z).toBeCloseTo(-3, 5)
    cone.dispose()
  })

  it('mesh.scale.x = mesh.scale.z = tan(halfAngle) when visible', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 2.0)
    const tanExpected = Math.tan(Math.asin(0.5))
    expect(cone.mesh.scale.x).toBeCloseTo(tanExpected, 5)
    expect(cone.mesh.scale.z).toBeCloseTo(tanExpected, 5)
    expect(cone.mesh.scale.y).toBe(1) // y stays at 1 (length-preserving)
    cone.dispose()
  })

  it('honors a per-frame scene length without changing the Mach half-angle', () => {
    const cone = new SonicCone({ length_m: 2.0 })
    const expected_rad = Math.asin(1 / 2)
    cone.update(NOSE_TIP, UP_AXIS, 2.0, 0.2)
    const tanExpected = Math.tan(expected_rad) * 0.1
    expect(cone.currentHalfAngle_rad).toBeCloseTo(expected_rad, 5)
    expect(cone.mesh.scale.x).toBeCloseTo(tanExpected, 5)
    expect(cone.mesh.scale.y).toBeCloseTo(0.1, 5)
    expect(cone.mesh.scale.z).toBeCloseTo(tanExpected, 5)
    expect(cone.mesh.position.y).toBeCloseTo(-0.1, 5)
    cone.dispose()
  })
})

describe('SonicCone — master toggle', () => {
  it('setEnabled(false) hides the cone even at supersonic Mach', () => {
    const cone = new SonicCone()
    cone.update(NOSE_TIP, UP_AXIS, 3.0)
    expect(cone.mesh.visible).toBe(true)
    cone.setEnabled(false)
    expect(cone.mesh.visible).toBe(false)
    cone.update(NOSE_TIP, UP_AXIS, 5.0)
    expect(cone.mesh.visible).toBe(false)
    cone.dispose()
  })

  it('setEnabled(true) re-enables the cone for the next update', () => {
    const cone = new SonicCone()
    cone.setEnabled(false)
    cone.update(NOSE_TIP, UP_AXIS, 3.0)
    expect(cone.mesh.visible).toBe(false)
    cone.setEnabled(true)
    cone.update(NOSE_TIP, UP_AXIS, 3.0)
    expect(cone.mesh.visible).toBe(true)
    cone.dispose()
  })
})

describe('SonicCone — dispose', () => {
  let warnSpy: ReturnType<typeof vi.spyOn>

  afterEach(() => {
    warnSpy?.mockRestore()
  })

  it('releases geometry + material (calls dispose() on both)', () => {
    const cone = new SonicCone()
    const geomSpy = vi.spyOn(cone.mesh.geometry, 'dispose')
    const matSpy = vi.spyOn(cone.mesh.material as THREE.Material, 'dispose')
    cone.dispose()
    expect(geomSpy).toHaveBeenCalledTimes(1)
    expect(matSpy).toHaveBeenCalledTimes(1)
  })

  it('dispose() does not emit THREE warnings', () => {
    warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const cone = new SonicCone()
    cone.dispose()
    expect(warnSpy).not.toHaveBeenCalled()
  })
})
