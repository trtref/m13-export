/**
 * R-PBR.A.2 — Regression tests for the `buildRocket.ts` material refactor.
 *
 * Ensures the legacy factories (`defaultRocketMaterials`,
 * `qabthahMaterials`) still return valid 4-slot palettes after delegating
 * to the canonical archetype library — no consumer should notice a
 * change beyond the materials becoming archetype-tagged.
 */
import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import {
  defaultRocketMaterials,
  qabthahMaterials,
  isQabthahFamily,
} from '../buildRocket'
import { archetypeOf } from '../../lib/three/materials/rocketMaterials'

describe('buildRocket — defaultRocketMaterials', () => {
  it('returns four MeshPhysicalMaterial slots', () => {
    const m = defaultRocketMaterials()
    for (const key of ['body', 'accent', 'dark', 'noseTip'] as const) {
      expect(m[key]).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    }
  })

  it('every slot is archetype-tagged after the refactor', () => {
    const m = defaultRocketMaterials()
    expect(archetypeOf(m.body)).toBe('aluminum')
    expect(archetypeOf(m.accent)).toBe('aluminum')
    expect(archetypeOf(m.dark)).toBe('nozzle_inco')
    expect(archetypeOf(m.noseTip)).toBe('aluminum')
  })

  it('two calls return distinct instances (no singleton sharing)', () => {
    const a = defaultRocketMaterials()
    const b = defaultRocketMaterials()
    expect(a.body).not.toBe(b.body)
  })
})

describe('buildRocket — qabthahMaterials', () => {
  it('returns four MeshPhysicalMaterial slots', () => {
    const m = qabthahMaterials()
    for (const key of ['body', 'accent', 'dark', 'noseTip'] as const) {
      expect(m[key]).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    }
  })

  it('uses the olive-drab archetype on the body', () => {
    const m = qabthahMaterials()
    expect(archetypeOf(m.body)).toBe('olive_drab')
  })

  it('keeps a dark nozzle slot regardless of palette', () => {
    const m = qabthahMaterials()
    expect(archetypeOf(m.dark)).toBe('nozzle_inco')
  })
})

describe('buildRocket — isQabthahFamily', () => {
  it.each([
    ['Qabthah1', true],
    ['qabthah-2',  true],
    ['QABTHAH 9000',  true],
    ['something else', false],
    ['',                false],
  ])('isQabthahFamily(%j) === %s', (id, expected) => {
    expect(isQabthahFamily(id)).toBe(expected)
  })
})
