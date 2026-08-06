// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/materials/__tests__/proceduralDetail.spec.ts
//
// J-PARTS.S8 — procedural surface detail (panel lines + edge wear).
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S8).
//
// The detail maps must be deterministic (Rule #20), structurally valid, encode
// real panel grooves, and be SHARED (one upload) across the roster.

import { afterEach, describe, expect, it } from 'vitest'
import * as THREE from 'three'

import {
  buildPanelDetailMaps,
  sharedPanelDetail,
  _resetSharedPanelDetailForTest,
} from '../proceduralDetail'

afterEach(() => _resetSharedPanelDetailForTest())

describe('buildPanelDetailMaps — structure', () => {
  it('produces RGBA DataTextures at the requested resolution', () => {
    const { colorMap, roughnessMap, normalMap, height } = buildPanelDetailMaps({ size: 64 })
    for (const t of [colorMap, roughnessMap, normalMap]) {
      expect(t).toBeInstanceOf(THREE.DataTexture)
      expect(t.image.width).toBe(64)
      expect(t.image.height).toBe(64)
      expect((t.image.data as Uint8Array).length).toBe(64 * 64 * 4)
      expect(t.version).toBeGreaterThan(0) // needsUpdate=true bumped the version
    }
    expect(height.length).toBe(64 * 64)
  })

  it('the albedo map is SRGB with restrained seam contrast', () => {
    const { colorMap } = buildPanelDetailMaps({ size: 128, panelPx: 32 })
    expect(colorMap.colorSpace).toBe(THREE.SRGBColorSpace)
    const data = colorMap.image.data as Uint8Array
    let min = 255
    let max = 0
    for (let i = 0; i < data.length; i += 4) {
      min = Math.min(min, data[i])
      max = Math.max(max, data[i])
    }
    expect(max).toBeGreaterThan(min) // seams and wear remain visible
    expect(min).toBeGreaterThan(190) // no dark grout / kitchen-tile look
    expect(max - min).toBeLessThan(65) // surface detail stays low-contrast
  })

  it('the height field stays in [0,1] with shallow seams and high faces', () => {
    const { height } = buildPanelDetailMaps({ size: 128, panelPx: 32 })
    let min = Infinity
    let max = -Infinity
    for (const h of height) {
      min = Math.min(min, h)
      max = Math.max(max, h)
    }
    expect(min).toBeGreaterThanOrEqual(0)
    expect(max).toBeLessThanOrEqual(1)
    expect(min).toBeGreaterThan(0.72) // seams are shallow, not carved tiles
    expect(min).toBeLessThan(0.92) // but still visible to the normal map
    expect(max).toBeCloseTo(1.0, 5) // panel faces are full height
  })

  it('the normal map is centred on the up-vector (flat z≈+1 over most texels)', () => {
    const { normalMap } = buildPanelDetailMaps({ size: 64 })
    const data = normalMap.image.data as Uint8Array
    // The blue channel encodes nz; on flat panel faces it should be near 255.
    let nearUp = 0
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 2] >= 250) nearUp++
    }
    expect(nearUp).toBeGreaterThan((data.length / 4) * 0.5) // most of the surface is flat
  })
})

describe('buildPanelDetailMaps — determinism (Rule #20)', () => {
  it('same options → byte-identical roughness + normal data', () => {
    const a = buildPanelDetailMaps({ size: 64, wearSeed: 7 })
    const b = buildPanelDetailMaps({ size: 64, wearSeed: 7 })
    expect(Array.from(a.roughnessMap.image.data as Uint8Array)).toEqual(
      Array.from(b.roughnessMap.image.data as Uint8Array),
    )
    expect(Array.from(a.normalMap.image.data as Uint8Array)).toEqual(
      Array.from(b.normalMap.image.data as Uint8Array),
    )
  })

  it('a different wear seed changes the roughness field', () => {
    const a = buildPanelDetailMaps({ size: 64, wearSeed: 1 })
    const b = buildPanelDetailMaps({ size: 64, wearSeed: 2 })
    expect(Array.from(a.roughnessMap.image.data as Uint8Array)).not.toEqual(
      Array.from(b.roughnessMap.image.data as Uint8Array),
    )
  })
})

describe('sharedPanelDetail — shared singleton (VRAM)', () => {
  it('returns the same texture instances on repeat calls (one upload)', () => {
    const a = sharedPanelDetail()
    const b = sharedPanelDetail()
    expect(a.roughnessMap).toBe(b.roughnessMap)
    expect(a.normalMap).toBe(b.normalMap)
  })

  it('uses repeat wrapping without over-amplifying the pattern', () => {
    const { roughnessMap } = sharedPanelDetail()
    expect(roughnessMap.wrapS).toBe(THREE.RepeatWrapping)
    expect(roughnessMap.wrapT).toBe(THREE.RepeatWrapping)
    expect(roughnessMap.repeat.x).toBeLessThanOrEqual(1)
    expect(roughnessMap.repeat.y).toBeLessThanOrEqual(1)
  })
})
