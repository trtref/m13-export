// SPDX-License-Identifier: Apache-2.0
// S9 scene assets — procedural sky/ground/cloud world environment.

import { describe, expect, it, vi } from 'vitest'
import * as THREE from 'three'

import {
  SURFACE_CUE_LAUNCH_ORIGIN_CLEAR_RADIUS,
  buildWorldEnvironment,
  esriWorldImageryTileUrl,
  webMercatorTileFraction,
} from '../worldEnvironment'

function objectsNamed(root: THREE.Object3D, name: string): THREE.Object3D[] {
  const out: THREE.Object3D[] = []
  root.traverse((obj) => {
    if (obj.name === name) out.push(obj)
  })
  return out
}

function cloudSignature(root: THREE.Object3D): unknown[] {
  return objectsNamed(root, 'cloud-puff').map((obj) => ({
    parent: obj.parent?.position.toArray().map((n) => Number(n.toFixed(3))),
    position: obj.position.toArray().map((n) => Number(n.toFixed(3))),
    rotationZ: Number(obj.rotation.z.toFixed(6)),
    scale: obj.scale.toArray().map((n) => Number(n.toFixed(3))),
  }))
}

function luminance(color: THREE.Color): number {
  return 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b
}

function objectNamed<T extends THREE.Object3D>(root: THREE.Object3D, name: string): T {
  const obj = root.getObjectByName(name)
  if (!obj) throw new Error(`missing object ${name}`)
  return obj as T
}

describe('buildWorldEnvironment — S9 scene cloud layer', () => {
  it('maps launch-site coordinates to deterministic Esri imagery tiles', () => {
    const origin = webMercatorTileFraction(0, 0, 1)
    expect(origin.x).toBeCloseTo(1, 6)
    expect(origin.y).toBeCloseTo(1, 6)

    const sanaa = webMercatorTileFraction(15.3694, 44.191, 14)
    expect(sanaa.x).toBeGreaterThan(10_000)
    expect(sanaa.y).toBeGreaterThan(7_000)
    expect(esriWorldImageryTileUrl(14, Math.floor(sanaa.x), Math.floor(sanaa.y))).toMatch(
      /^https:\/\/server\.arcgisonline\.com\/ArcGIS\/rest\/services\/World_Imagery\/MapServer\/tile\/14\/\d+\/\d+$/,
    )
  })

  it('builds sky, ground, and procedural cloud banks by default', () => {
    const world = buildWorldEnvironment({ cloudBanks: 3 })
    try {
      expect(world.group.getObjectByName('sky-dome')).toBeDefined()
      expect(world.group.getObjectByName('ground')).toBeDefined()
      expect(world.group.getObjectByName('surface-cues')).toBeDefined()
      expect(world.group.getObjectByName('cloud-layer')).toBeDefined()
      expect(objectsNamed(world.group, 'cloud-bank')).toHaveLength(3)
      expect(objectsNamed(world.group, 'cloud-puff').length).toBeGreaterThan(12)
    } finally {
      world.dispose()
    }
  })

  it('builds an airborne sky without terrain, grid, or surface cues', () => {
    const world = buildWorldEnvironment({
      presentation: 'airborne',
      showClouds: true,
      cloudBanks: 3,
      cloudAltitude: -22,
    })
    try {
      expect(world.group.getObjectByName('sky-dome')).toBeDefined()
      expect(world.group.getObjectByName('cloud-layer')).toBeDefined()
      expect(world.group.getObjectByName('ground')).toBeUndefined()
      expect(world.group.getObjectByName('ground-grid')).toBeUndefined()
      expect(world.group.getObjectByName('surface-cues')).toBeUndefined()
    } finally {
      world.dispose()
    }
  })

  it('can disable clouds for low-detail or test scenes', () => {
    const world = buildWorldEnvironment({ showClouds: false })
    try {
      expect(world.group.getObjectByName('cloud-layer')).toBeUndefined()
      expect(objectsNamed(world.group, 'cloud-puff')).toHaveLength(0)
    } finally {
      world.dispose()
    }
  })

  it('can disable the reference grid for uncluttered cinematic scenes', () => {
    const world = buildWorldEnvironment({ showClouds: false, showGrid: false })
    try {
      expect(world.group.getObjectByName('ground-grid')).toBeUndefined()
    } finally {
      world.dispose()
    }
  })

  it('keeps the default sky, horizon, and ground visually separable', () => {
    const world = buildWorldEnvironment({ showClouds: false })
    try {
      expect(luminance(world.horizonColor) - luminance(world.groundColor)).toBeGreaterThan(0.35)
      expect(world.zenithColor.b).toBeGreaterThan(world.zenithColor.r * 2)
      expect(world.groundColor.g).toBeGreaterThan(world.groundColor.b)
    } finally {
      world.dispose()
    }
  })

  it('builds deterministic terrain detail instead of a flat colour disc', () => {
    const world = buildWorldEnvironment({ showClouds: false, showGrid: false, groundRadius: 120 })
    try {
      const ground = objectNamed<THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>>(
        world.group,
        'ground',
      )
      const position = ground.geometry.getAttribute('position') as THREE.BufferAttribute
      const color = ground.geometry.getAttribute('color') as THREE.BufferAttribute
      let minElevation = Number.POSITIVE_INFINITY
      let maxElevation = Number.NEGATIVE_INFINITY

      for (let i = 0; i < position.count; i += 1) {
        const z = position.getZ(i)
        minElevation = Math.min(minElevation, z)
        maxElevation = Math.max(maxElevation, z)
      }

      expect(position.count).toBeGreaterThan(10_000)
      expect(color.count).toBe(position.count)
      expect(ground.material.vertexColors).toBe(true)
      expect(maxElevation - minElevation).toBeGreaterThan(0.08)
    } finally {
      world.dispose()
    }
  })

  it('adds procedural low-altitude scale cues when no real imagery is available', () => {
    const world = buildWorldEnvironment({ showClouds: false, showGrid: false, groundRadius: 140 })
    try {
      const trunks = objectNamed<THREE.InstancedMesh>(world.group, 'tree-trunks')
      const canopies = objectNamed<THREE.InstancedMesh>(world.group, 'tree-canopies')

      expect(world.group.getObjectByName('road-network')).toBeDefined()
      expect(objectsNamed(world.group, 'road-ribbon-main-segment').length).toBeGreaterThan(20)
      expect(trunks.count).toBe(150)
      expect(canopies.count).toBe(150)
      expect(objectsNamed(world.group, 'distant-ridge-layer')).toHaveLength(2)
    } finally {
      world.dispose()
    }
  })

  it('keeps synthetic road ribbons clear of the launch origin', () => {
    const world = buildWorldEnvironment({ showClouds: false, showGrid: false, groundRadius: 140 })
    try {
      const segments = [
        ...objectsNamed(world.group, 'road-ribbon-main-segment'),
        ...objectsNamed(world.group, 'road-ribbon-service-segment'),
      ] as THREE.Mesh<THREE.BufferGeometry, THREE.Material>[]

      expect(segments.length).toBeGreaterThan(20)
      for (const segment of segments) {
        const position = segment.geometry.getAttribute('position') as THREE.BufferAttribute
        for (let i = 0; i < position.count; i += 1) {
          const x = position.getX(i)
          const z = position.getZ(i)
          expect(Math.hypot(x, z)).toBeGreaterThanOrEqual(
            SURFACE_CUE_LAUNCH_ORIGIN_CLEAR_RADIUS,
          )
        }
      }
    } finally {
      world.dispose()
    }
  })

  it('can disable procedural surface cues for uncluttered replay scenes', () => {
    const world = buildWorldEnvironment({
      showClouds: false,
      showGrid: false,
      showSurfaceCues: false,
      groundRadius: 140,
    })
    try {
      expect(world.group.getObjectByName('surface-cues')).toBeUndefined()
      expect(world.group.getObjectByName('road-network')).toBeUndefined()
      expect(world.group.getObjectByName('tree-field')).toBeUndefined()
      expect(objectsNamed(world.group, 'distant-ridge-layer')).toHaveLength(0)
    } finally {
      world.dispose()
    }
  })

  it('does not overlay synthetic map cues on real launch-site imagery', () => {
    const originalImage = globalThis.Image
    vi.stubGlobal('Image', undefined)
    const world = buildWorldEnvironment({
      showClouds: false,
      groundImagery: { latDeg: 15.3694, lonDeg: 44.191 },
    })
    try {
      const ground = objectNamed<THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>>(
        world.group,
        'ground',
      )

      expect(world.group.getObjectByName('ground-grid')).toBeUndefined()
      expect(world.group.getObjectByName('surface-cues')).toBeUndefined()
      expect(world.group.getObjectByName('cloud-layer')).toBeUndefined()
      expect(ground.material.vertexColors).toBe(false)
      ground.geometry.computeBoundingSphere()
      expect(ground.geometry.boundingSphere?.radius ?? 0).toBeGreaterThan(1000)
    } finally {
      world.dispose()
      vi.stubGlobal('Image', originalImage)
    }
  })

  // J-CINEMA-GROUND-WHITE-FIX regression — with imagery requested but tiles
  // unavailable (offline/CORS), the ground must not read as white. The base
  // material colour has to fall back to the terrain `groundColor` (grass) so
  // the near-white procedural speckle texture tints to green instead of
  // showing through as raw white beneath the rocket in Cinema.
  it('tints the ground base colour with groundColor when imagery is requested', () => {
    const world = buildWorldEnvironment({
      showClouds: false,
      groundImagery: { latDeg: 15.3694, lonDeg: 44.191 },
    })
    try {
      const ground = objectNamed<THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>>(
        world.group,
        'ground',
      )
      // Not raw white — otherwise the failed-imagery fallback shows white.
      expect(ground.material.color.getHex()).not.toBe(0xffffff)
      // Matches the terrain groundColor so the fallback texture reads as grass.
      expect(ground.material.color.getHex()).toBe(world.groundColor.getHex())
      // Vertex colours stay off in imagery mode (no double-tinting satellite).
      expect(ground.material.vertexColors).toBe(false)
    } finally {
      world.dispose()
    }
  })

  it('keeps the procedural ground white-based (vertex-color tinted) when no imagery is requested', () => {
    const world = buildWorldEnvironment({ showClouds: false })
    try {
      const ground = objectNamed<THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>>(
        world.group,
        'ground',
      )
      expect(ground.material.color.getHex()).toBe(0xffffff)
      expect(ground.material.vertexColors).toBe(true)
    } finally {
      world.dispose()
    }
  })

  it('lays out clouds deterministically from the seed', () => {
    const a = buildWorldEnvironment({ cloudBanks: 4, cloudSeed: 1234 })
    const b = buildWorldEnvironment({ cloudBanks: 4, cloudSeed: 1234 })
    try {
      expect(cloudSignature(a.group)).toEqual(cloudSignature(b.group))
    } finally {
      a.dispose()
      b.dispose()
    }
  })

  it('disposes cloud geometry and material through world.dispose()', () => {
    const world = buildWorldEnvironment({ cloudBanks: 1 })
    const puff = objectsNamed(world.group, 'cloud-puff')[0] as THREE.Mesh
    const geometry = puff.geometry
    const material = puff.material as THREE.Material
    const disposeGeometry = vi.spyOn(geometry, 'dispose')
    const disposeMaterial = vi.spyOn(material, 'dispose')

    world.dispose()

    expect(disposeGeometry).toHaveBeenCalledTimes(1)
    expect(disposeMaterial).toHaveBeenCalledTimes(1)
  })
})
