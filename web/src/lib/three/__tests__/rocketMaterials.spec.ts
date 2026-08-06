/**
 * Vitest unit tests for the PBR material library (R-PBR.A1).
 *
 * Three.js material constructors don't need a WebGL context, so we
 * can verify every archetype's PBR parameter envelope in plain Node.
 */
import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import {
  archetypeOf,
  createPBR,
  defaultRocketMaterialSet,
  disposeRocketMaterialSet,
  tacticalODGreenMaterialSet,
  type MaterialArchetype,
} from '../materials/rocketMaterials'

describe('rocketMaterials — createPBR', () => {
  const ARCHETYPES: MaterialArchetype[] = [
    'aluminum',
    'brushed_steel',
    'carbon_fiber',
    'ceramic',
    'olive_drab',
    'white_paint',
    'nozzle_inco',
  ]

  it.each(ARCHETYPES)('archetype %s yields a fresh MeshPhysicalMaterial', (a) => {
    const m = createPBR(a)
    expect(m).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    expect(archetypeOf(m)).toBe(a)
    // Two calls return distinct instances (no singleton sharing).
    expect(createPBR(a)).not.toBe(m)
  })

  it('respects a color override', () => {
    const m = createPBR('aluminum', { color: 0xff0000 })
    expect(m.color.getHex()).toBe(0xff0000)
  })

  it('respects emissive overrides', () => {
    const m = createPBR('nozzle_inco', {
      emissive: 0x00ffaa,
      emissiveIntensity: 1.5,
    })
    expect(m.emissive.getHex()).toBe(0x00ffaa)
    expect(m.emissiveIntensity).toBeCloseTo(1.5)
  })

  it('throws on an unknown archetype', () => {
    // Use a runtime-cast since TS forbids the literal at compile time.
    expect(() => createPBR('bogus' as MaterialArchetype)).toThrow(
      /unknown material archetype/,
    )
  })

  it('aluminum has plausibly metallic params', () => {
    const m = createPBR('aluminum')
    expect(m.metalness).toBeGreaterThanOrEqual(0.9)
    expect(m.roughness).toBeLessThan(0.5)
  })

  it('ceramic has plausibly dielectric params', () => {
    const m = createPBR('ceramic')
    expect(m.metalness).toBeLessThan(0.1)
    expect(m.roughness).toBeGreaterThan(0.7)
  })

  it('archetypeOf returns null for unmarked materials', () => {
    const plain = new THREE.MeshPhysicalMaterial({ color: 0x123456 })
    expect(archetypeOf(plain)).toBeNull()
  })
})

describe('rocketMaterials — slot sets', () => {
  it('defaultRocketMaterialSet has body / accent / dark / noseTip', () => {
    const set = defaultRocketMaterialSet()
    expect(set.body).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    expect(set.accent).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    expect(set.dark).toBeInstanceOf(THREE.MeshPhysicalMaterial)
    expect(set.noseTip).toBeInstanceOf(THREE.MeshPhysicalMaterial)
  })

  it('tacticalODGreenMaterialSet uses olive_drab archetype', () => {
    const set = tacticalODGreenMaterialSet()
    expect(archetypeOf(set.body)).toBe('olive_drab')
    expect(archetypeOf(set.dark)).toBe('nozzle_inco')
  })

  it('disposeRocketMaterialSet calls dispose on every slot', () => {
    const set = defaultRocketMaterialSet()
    let disposeCount = 0
    for (const key of Object.keys(set)) {
      const slot = set[key as keyof typeof set]
      slot.dispose = () => {
        disposeCount += 1
      }
    }
    disposeRocketMaterialSet(set)
    expect(disposeCount).toBe(4)
  })
})
