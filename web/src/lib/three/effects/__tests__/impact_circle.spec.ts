// SPDX-License-Identifier: Apache-2.0
// Vitest unit tests for ImpactCircle (Phase D F45).
//
// The circle is a unit LineLoop scaled to CEP per update. We probe:
//   * Construction yields a visible group rotated onto the XZ ground.
//   * `update()` repositions, scales, and colors per zone state.
//   * Rule #12 — NaN/Inf coords are clamped to "hidden" visibly.
//   * Rule #13 — degenerate radius surfaces (clamped to min) instead
//     of silently disappearing.
//
// @req SR-UX-076

import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { ImpactCircle } from '../ImpactCircle'

describe('ImpactCircle — construction', () => {
  it('builds a visible named group rotated flat onto the XZ plane', () => {
    const ic = new ImpactCircle()
    expect(ic.group).toBeInstanceOf(THREE.Group)
    expect(ic.group.name).toBe('ImpactCircle')
    expect(ic.group.visible).toBe(true)
    // Group should be -π/2 about X so the LineLoop (built on local XY)
    // ends up parallel to scene XZ.
    expect(ic.group.rotation.x).toBeCloseTo(-Math.PI / 2)
    // Default initial state: no impact yet → radius 0, no_target.
    expect(ic.currentRadius_m).toBe(0)
    expect(ic.currentZoneStatus).toBe('no_target')
    ic.dispose()
  })

  it('includes a crosshair by default and skips it when disabled', () => {
    const withCH = new ImpactCircle({ showCrosshair: true })
    // 1 LineLoop + 1 LineSegments crosshair.
    expect(withCH.group.children).toHaveLength(2)
    withCH.dispose()
    const noCH = new ImpactCircle({ showCrosshair: false })
    expect(noCH.group.children).toHaveLength(1)
    noCH.dispose()
  })

  it('honours custom segment count', () => {
    const ic = new ImpactCircle({ segments: 16 })
    // Per buildUnitCircleGeometry: (segments + 1) vertices.
    const line = ic.group.children[0] as THREE.LineLoop
    const pos = line.geometry.getAttribute('position') as THREE.BufferAttribute
    expect(pos.count).toBe(17)
    ic.dispose()
  })
})

describe('ImpactCircle — update positioning & radius', () => {
  let ic: ImpactCircle
  beforeEach(() => {
    ic = new ImpactCircle()
  })
  afterEach(() => {
    ic.dispose()
  })

  it('positions the group at the impact point', () => {
    ic.update([4, 0, -7], 3, null)
    expect(ic.group.position.x).toBeCloseTo(4)
    expect(ic.group.position.y).toBeCloseTo(0)
    expect(ic.group.position.z).toBeCloseTo(-7)
  })

  it('scales the unit circle to the requested CEP radius', () => {
    ic.update([0, 0, 0], 12.5, null)
    expect(ic.currentRadius_m).toBeCloseTo(12.5)
    const line = ic.group.children[0] as THREE.LineLoop
    expect(line.scale.x).toBeCloseTo(12.5)
    expect(line.scale.y).toBeCloseTo(12.5)
    expect(line.scale.z).toBeCloseTo(1)
  })

  it('clamps cepRadius_m = 0 to a small visible minimum', () => {
    ic.update([0, 0, 0], 0, null)
    // Don't pin the exact min, but ensure it's > 0 and < 0.1.
    expect(ic.currentRadius_m).toBeGreaterThan(0)
    expect(ic.currentRadius_m).toBeLessThan(0.1)
    const line = ic.group.children[0] as THREE.LineLoop
    expect(line.visible).toBe(true)
  })

  it('clamps negative cepRadius_m to the same minimum', () => {
    ic.update([0, 0, 0], -3, null)
    expect(ic.currentRadius_m).toBeGreaterThan(0)
    expect(ic.currentRadius_m).toBeLessThan(0.1)
  })
})

describe('ImpactCircle — zone classification', () => {
  let ic: ImpactCircle
  beforeEach(() => {
    ic = new ImpactCircle()
  })
  afterEach(() => {
    ic.dispose()
  })

  it('reports no_target when targetPoint is null', () => {
    ic.update([0, 0, 0], 5, null)
    expect(ic.currentZoneStatus).toBe('no_target')
  })

  it('reports in_zone when distance ≤ targetZoneRadius_m', () => {
    // impact=(0,0,0), target=(10,0,0) → distance=10, zoneR=12 → in.
    ic.update([0, 0, 0], 5, [10, 0, 0], 12)
    expect(ic.currentZoneStatus).toBe('in_zone')
  })

  it('reports out_of_zone when distance > targetZoneRadius_m', () => {
    // impact=(0,0,0), target=(10,0,0) → distance=10, zoneR=5 → out.
    ic.update([0, 0, 0], 5, [10, 0, 0], 5)
    expect(ic.currentZoneStatus).toBe('out_of_zone')
  })

  it('treats default targetZoneRadius_m=0 as out_of_zone for any miss', () => {
    ic.update([0, 0, 0], 5, [3, 0, 0])
    expect(ic.currentZoneStatus).toBe('out_of_zone')
  })

  it('treats exact-target impact as in_zone with default zoneRadius=0', () => {
    ic.update([1, 0, 2], 5, [1, 0, 2])
    expect(ic.currentZoneStatus).toBe('in_zone')
  })

  it('changes circle color between in_zone and out_of_zone updates', () => {
    const line = ic.group.children[0] as THREE.LineLoop
    const mat = line.material as THREE.LineBasicMaterial
    ic.update([0, 0, 0], 5, [10, 0, 0], 12) // in_zone
    const colorInZone = mat.color.getHex()
    ic.update([0, 0, 0], 5, [10, 0, 0], 5) // out_of_zone
    const colorOutZone = mat.color.getHex()
    expect(colorInZone).not.toBe(colorOutZone)
  })

  it('uses no_target color when target coordinates are non-finite', () => {
    ic.update([0, 0, 0], 5, [NaN, 0, 0], 12)
    expect(ic.currentZoneStatus).toBe('no_target')
  })
})

describe('ImpactCircle — Rule #12 NaN survival', () => {
  it('hides the circle when impact point has NaN', () => {
    const ic = new ImpactCircle()
    ic.update([NaN, 0, 0], 5, null)
    const line = ic.group.children[0] as THREE.LineLoop
    expect(line.visible).toBe(false)
    // Crosshair (when present) should also hide so the marker disappears
    // cleanly rather than leaving a stray cross at the origin.
    const crosshair = ic.group.children[1] as THREE.LineSegments | undefined
    if (crosshair) expect(crosshair.visible).toBe(false)
    ic.dispose()
  })

  it('hides the circle when cepRadius is NaN', () => {
    const ic = new ImpactCircle()
    ic.update([0, 0, 0], NaN, null)
    const line = ic.group.children[0] as THREE.LineLoop
    expect(line.visible).toBe(false)
    ic.dispose()
  })

  it('re-shows the circle on the next clean update', () => {
    const ic = new ImpactCircle()
    ic.update([NaN, 0, 0], 5, null) // hidden
    ic.update([0, 0, 0], 5, null) // clean
    const line = ic.group.children[0] as THREE.LineLoop
    expect(line.visible).toBe(true)
    ic.dispose()
  })
})

describe('ImpactCircle — toggle & dispose', () => {
  it('setEnabled toggles group.visible', () => {
    const ic = new ImpactCircle()
    expect(ic.group.visible).toBe(true)
    ic.setEnabled(false)
    expect(ic.group.visible).toBe(false)
    ic.setEnabled(true)
    expect(ic.group.visible).toBe(true)
    ic.dispose()
  })

  it('dispose() releases circle + crosshair geometries cleanly', () => {
    const ic = new ImpactCircle({ showCrosshair: true })
    const line = ic.group.children[0] as THREE.LineLoop
    const crosshair = ic.group.children[1] as THREE.LineSegments
    expect(() => ic.dispose()).not.toThrow()
    // After dispose, calling .dispose() on the geom is safe — Three.js
    // is reference-counted internally. We just confirm no exception.
    expect(line).toBeDefined()
    expect(crosshair).toBeDefined()
  })
})
