// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/__tests__/engine_glow.spec.ts
//
// @req SR-UX-071 — EngineGlow intensity ∝ thrust / thrust_max,
//   color shifts cool → hot, cut off at thrust = 0.

import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import * as THREE from 'three'
import { EngineGlow } from '../EngineGlow'
import { defaultSnapshotJs, type SnapshotJs } from '@/lib/wasm/sim-types'

function snap(overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return { ...defaultSnapshotJs(), ...overrides }
}

describe('EngineGlow (R7.35 F40)', () => {
  let glow: EngineGlow

  beforeEach(() => {
    glow = new EngineGlow()
  })

  afterEach(() => {
    glow.dispose()
  })

  // ---------------------------------------------------------------------
  // Lifecycle + structural checks
  // ---------------------------------------------------------------------

  it('constructs a layered flame, shock cells, nozzle ring, and point light', () => {
    expect(glow.group).toBeInstanceOf(THREE.Group)
    expect(glow.group.children.length).toBeGreaterThanOrEqual(8)
    const meshes = glow.group.children.filter((c) => c instanceof THREE.Mesh)
    const ring = meshes.find(
      (c) => (c as THREE.Mesh).geometry instanceof THREE.RingGeometry,
    ) as THREE.Mesh
    const light = glow.group.children.find((c) => c instanceof THREE.PointLight) as THREE.PointLight
    expect(ring).toBeDefined()
    expect(light).toBeDefined()
    expect(ring.geometry).toBeInstanceOf(THREE.RingGeometry)
    expect(ring.material).toBeInstanceOf(THREE.MeshBasicMaterial)
    expect(
      meshes.filter(
        (c) => (c as THREE.Mesh).geometry instanceof THREE.ConeGeometry,
      ),
    ).toHaveLength(3)
    expect(
      meshes.filter(
        (c) => (c as THREE.Mesh).geometry instanceof THREE.OctahedronGeometry,
      ),
    ).toHaveLength(3)
  })

  it('scales the flame from the authored nozzle radius and thrust', () => {
    const s = snap({ thrust: 1000 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000, 0.08)
    const flames = glow.group.children.filter(
      (c) => c instanceof THREE.Mesh && c.geometry instanceof THREE.ConeGeometry,
    ) as THREE.Mesh[]
    expect(flames).toHaveLength(3)
    expect(flames[0].scale.x).toBeCloseTo(0.08 * 1.18)
    expect(flames[0].scale.y).toBeGreaterThan(0.08 * 15)
  })

  it('ring material uses additive blending + double-sided', () => {
    const ring = glow.group.children.find((c) => c instanceof THREE.Mesh) as THREE.Mesh
    const mat = ring.material as THREE.MeshBasicMaterial
    expect(mat.blending).toBe(THREE.AdditiveBlending)
    expect(mat.side).toBe(THREE.DoubleSide)
    expect(mat.transparent).toBe(true)
    expect(mat.depthWrite).toBe(false)
  })

  it('dispose() releases geometry + material without throwing', () => {
    const local = new EngineGlow()
    expect(() => local.dispose()).not.toThrow()
  })

  it('starts hidden + zero intensity', () => {
    expect(glow.group.visible).toBe(false)
    expect(glow.currentIntensity).toBe(0)
  })

  // ---------------------------------------------------------------------
  // Intensity gating
  // ---------------------------------------------------------------------

  it('intensity = 0 when thrust = 0 (group hidden)', () => {
    const s = snap({ thrust: 0 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.currentIntensity).toBe(0)
    expect(glow.group.visible).toBe(false)
  })

  it('intensity > 0 when thrust > 0 (group visible)', () => {
    const s = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.currentIntensity).toBeGreaterThan(0)
    expect(glow.group.visible).toBe(true)
  })

  it('intensity is monotonic in thrust / thrustRef ratio', () => {
    const lowS = snap({ thrust: 100 })
    glow.update([0, 0, 0], [0, -1, 0], lowS, 1000)
    const lowI = glow.currentIntensity

    const midS = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], midS, 1000)
    const midI = glow.currentIntensity

    const highS = snap({ thrust: 1000 })
    glow.update([0, 0, 0], [0, -1, 0], highS, 1000)
    const highI = glow.currentIntensity

    expect(lowI).toBeLessThan(midI)
    expect(midI).toBeLessThan(highI + 1e-9)  // 1000/1000 = 1.0 saturates at midI's neighbour
    expect(highI).toBe(1)  // saturated at thrust = thrustRef
  })

  it('intensity clamps at 1.0 even when thrust > thrustRef', () => {
    const s = snap({ thrust: 5000 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.currentIntensity).toBe(1)
  })

  it('cuts off on next frame after thrust drops to 0', () => {
    const burning = snap({ thrust: 800 })
    glow.update([0, 0, 0], [0, -1, 0], burning, 1000)
    expect(glow.currentIntensity).toBeGreaterThan(0)

    const cutoff = snap({ thrust: 0 })
    glow.update([0, 0, 0], [0, -1, 0], cutoff, 1000)
    expect(glow.currentIntensity).toBe(0)
    expect(glow.group.visible).toBe(false)
  })

  // ---------------------------------------------------------------------
  // Adversarial input handling (Rule #12)
  // ---------------------------------------------------------------------

  it('survives NaN thrust without crashing (Rule #12)', () => {
    const s = snap({ thrust: NaN })
    expect(() => glow.update([0, 0, 0], [0, -1, 0], s, 1000)).not.toThrow()
    expect(glow.currentIntensity).toBe(0)
  })

  it('survives negative thrust (Rule #12)', () => {
    const s = snap({ thrust: -500 })
    expect(() => glow.update([0, 0, 0], [0, -1, 0], s, 1000)).not.toThrow()
    expect(glow.currentIntensity).toBe(0)
  })

  it('survives null snapshot', () => {
    expect(() => glow.update([0, 0, 0], [0, -1, 0], null, 1000)).not.toThrow()
    expect(glow.currentIntensity).toBe(0)
    expect(glow.group.visible).toBe(false)
  })

  it('survives thrustRef = 0 without division crash', () => {
    const s = snap({ thrust: 500 })
    expect(() => glow.update([0, 0, 0], [0, -1, 0], s, 0)).not.toThrow()
    // No coupling — falls back to baseIntensity which defaults to 0.
    // Validation: did not throw, did not produce NaN.
    expect(Number.isFinite(glow.currentIntensity)).toBe(true)
  })

  it('survives NaN thrustRef without division crash', () => {
    const s = snap({ thrust: 500 })
    expect(() => glow.update([0, 0, 0], [0, -1, 0], s, NaN)).not.toThrow()
    expect(Number.isFinite(glow.currentIntensity)).toBe(true)
  })

  it('survives zero-length nozzle direction', () => {
    const s = snap({ thrust: 500 })
    expect(() => glow.update([0, 0, 0], [0, 0, 0], s, 1000)).not.toThrow()
    expect(glow.currentIntensity).toBeGreaterThan(0)
  })

  // ---------------------------------------------------------------------
  // Colour interpolation
  // ---------------------------------------------------------------------

  it('colour interpolates from coolColor (orange) at low thrust', () => {
    const s = snap({ thrust: 10 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    const ring = glow.group.children.find((c) => c instanceof THREE.Mesh) as THREE.Mesh
    const mat = ring.material as THREE.MeshBasicMaterial
    // At ratio = 0.01, the colour should still be close to orange (0xFF6B00).
    // R should be dominant over B.
    expect(mat.color.r).toBeGreaterThan(mat.color.b)
  })

  it('colour interpolates toward hotColor (blue-white) at high thrust', () => {
    const s = snap({ thrust: 1000 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    const ring = glow.group.children.find((c) => c instanceof THREE.Mesh) as THREE.Mesh
    const mat = ring.material as THREE.MeshBasicMaterial
    // At ratio = 1.0, the colour should be exactly hotColor (0x4FC3F7).
    // Blue channel should dominate over red.
    expect(mat.color.b).toBeGreaterThan(mat.color.r)
  })

  it('light colour matches ring colour after update', () => {
    const s = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    const ring = glow.group.children.find((c) => c instanceof THREE.Mesh) as THREE.Mesh
    const light = glow.group.children.find((c) => c instanceof THREE.PointLight) as THREE.PointLight
    const ringMat = ring.material as THREE.MeshBasicMaterial
    expect(light.color.getHex()).toBe(ringMat.color.getHex())
  })

  // ---------------------------------------------------------------------
  // Position tracking
  // ---------------------------------------------------------------------

  it('group follows nozzlePos_m', () => {
    const s = snap({ thrust: 500 })
    glow.update([3, 4, 5], [0, -1, 0], s, 1000)
    expect(glow.group.position.x).toBe(3)
    expect(glow.group.position.y).toBe(4)
    expect(glow.group.position.z).toBe(5)
  })

  it('group position survives NaN nozzlePos (uses 0 fallback)', () => {
    const s = snap({ thrust: 500 })
    glow.update([NaN, NaN, NaN], [0, -1, 0], s, 1000)
    expect(Number.isFinite(glow.group.position.x)).toBe(true)
    expect(Number.isFinite(glow.group.position.y)).toBe(true)
    expect(Number.isFinite(glow.group.position.z)).toBe(true)
  })

  // ---------------------------------------------------------------------
  // setEnabled toggle
  // ---------------------------------------------------------------------

  it('setEnabled(false) hides the group + zeroes the intensity', () => {
    const s = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.group.visible).toBe(true)

    glow.setEnabled(false)
    expect(glow.group.visible).toBe(false)
    expect(glow.currentIntensity).toBe(0)
  })

  it('setEnabled(false) blocks subsequent updates from re-enabling visibility', () => {
    glow.setEnabled(false)
    const s = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.group.visible).toBe(false)
    expect(glow.currentIntensity).toBe(0)
  })

  it('setEnabled(true) restores update behaviour', () => {
    glow.setEnabled(false)
    glow.setEnabled(true)
    const s = snap({ thrust: 500 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.group.visible).toBe(true)
    expect(glow.currentIntensity).toBeGreaterThan(0)
  })

  // ---------------------------------------------------------------------
  // Visibility cutoff
  // ---------------------------------------------------------------------

  it('hides the group when ratio is below the visibility cutoff (0.01)', () => {
    // thrust = 5, thrustRef = 1000 → ratio = 0.005 → below cutoff (0.01)
    const s = snap({ thrust: 5 })
    glow.update([0, 0, 0], [0, -1, 0], s, 1000)
    expect(glow.currentIntensity).toBeLessThan(0.01)
    expect(glow.group.visible).toBe(false)
  })
})
