// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/partsLibrary_normalize.spec.ts
//
// J-PARTS.S4 — download normalization (PARAMETRIC_PARTS_LIBRARY_PLAN.md §3.1).
//
// Lets a raw third-party / downloaded GLB (Z-up, cm-scale, off-origin pivot) be
// dropped in and adopted: the contract's `import` transform bakes a one-time
// normalization to the library convention (Y-up, metres, base mount at origin)
// so the enhancer's later scale/position composes cleanly on a wrapper. Our own
// parts ship normalized and omit `import` ⇒ no wrapper, byte-identical.

import * as THREE from 'three'
import { describe, expect, it } from 'vitest'

import { _normalizeForTest, _parseImportForTest } from '../partsLibrary'

/** A 1×1×1 box authored Z-up in centimetres (100 units), pivoted off-origin. */
function rawDownload(): THREE.Group {
  const g = new THREE.Group()
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(100, 100, 100))
  // Sat so its base is NOT at the origin (pivot in the middle) and offset in X.
  mesh.position.set(50, 0, 0)
  g.add(mesh)
  return g
}

describe('partsLibrary — import transform parsing', () => {
  it('keeps a valid transform and drops malformed fields', () => {
    expect(_parseImportForTest({ rotateDeg: [90, 0, 0], scale: 0.01, recenter: true })).toEqual({
      rotateDeg: [90, 0, 0],
      scale: 0.01,
      recenter: true,
    })
    // Bad shapes are ignored; an all-empty transform collapses to undefined.
    expect(_parseImportForTest({ rotateDeg: [1, 2] })).toBeUndefined()
    expect(_parseImportForTest({ scale: -1 })).toBeUndefined()
    expect(_parseImportForTest(null)).toBeUndefined()
    expect(_parseImportForTest('nope')).toBeUndefined()
  })
})

describe('partsLibrary — normalize()', () => {
  it('returns the scene UNWRAPPED when there is no import transform (identity)', () => {
    const scene = rawDownload()
    expect(_normalizeForTest(scene, undefined)).toBe(scene)
  })

  it('bakes scale to metres so the part is library-sized', () => {
    const wrapper = _normalizeForTest(rawDownload(), { scale: 0.01 })
    const box = new THREE.Box3().setFromObject(wrapper)
    // 100-unit box × 0.01 = 1 m across.
    expect(box.max.x - box.min.x).toBeCloseTo(1, 5)
  })

  it('recenters so the part is axis-centred with its base at y=0', () => {
    const wrapper = _normalizeForTest(rawDownload(), { scale: 0.01, recenter: true })
    const box = new THREE.Box3().setFromObject(wrapper)
    expect(box.min.y).toBeCloseTo(0, 5) // base on the origin plane
    expect((box.min.x + box.max.x) / 2).toBeCloseTo(0, 5) // centred in X
    expect((box.min.z + box.max.z) / 2).toBeCloseTo(0, 5) // centred in Z
  })

  it('rotates a Z-up asset to the Y-up convention', () => {
    // A tall-in-Z box (depth 200, others 100) rotated −90° about X becomes
    // tall-in-Y, i.e. axial along +Y like every library part.
    const g = new THREE.Group()
    g.add(new THREE.Mesh(new THREE.BoxGeometry(100, 100, 200)))
    const wrapper = _normalizeForTest(g, { rotateDeg: [-90, 0, 0] })
    const box = new THREE.Box3().setFromObject(wrapper)
    expect(box.max.y - box.min.y).toBeCloseTo(200, 4) // longest axis now Y
    expect(box.max.z - box.min.z).toBeCloseTo(100, 4)
  })
})
