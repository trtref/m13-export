// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/applyParts.spec.ts
//
// J-PARTS.S3 — the parts enhancement engine
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §5, §6; Rule #85 routing in §3.1).
//
// Two invariants the migration depends on:
//   1. With no part shipped, enhancement is a no-op → render byte-identical
//      (every loadPart resolves null in jsdom).
//   2. When a part IS present, the swap (a) only fires when Rule #85-safe and
//      (b) scales the part to the slot's spec-driven dimensions so the
//      silhouette is preserved.

import * as THREE from 'three'
import { describe, it, expect, vi, beforeEach } from 'vitest'

import {
  enhanceRocketWithParts,
  revertParts,
  tagPartSlot,
  type SlotMeta,
} from '../applyParts'
import type { PartModule } from '../partsLibrary'

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** A tagged procedural slot mesh (a unit box stand-in for the real geometry). */
function slotMesh(meta: SlotMeta): THREE.Mesh {
  const m = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
  tagPartSlot(m, meta)
  return m
}

/** A fake loaded part: a 1m-tall, 0.2m-wide box at the origin (native size). */
function fakePart(over: Partial<PartModule>): PartModule {
  const g = new THREE.Group()
  // Box spanning y∈[0,1], x/z∈[-0.1,0.1] → native axial 1, native radial 0.1.
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(0.2, 1, 0.2))
  mesh.position.set(0, 0.5, 0)
  g.add(mesh)
  return {
    group: g,
    category: 'bodies',
    id: 'body_plain',
    partClass: 'pure-scale',
    mountPoints: [],
    scaleAxes: { y: 'length', xz: 'diameter' },
    detailScale: 1,
    ...over,
  }
}

function fakeBodyPartWithoutUv(): PartModule {
  const g = new THREE.Group()
  const geom = new THREE.BufferGeometry()
  geom.setAttribute(
    'position',
    new THREE.BufferAttribute(
      new Float32Array([
        0.1, 0, 0,
        0, 0, 0.1,
        0.1, 1, 0,
        0, 1, 0.1,
      ]),
      3,
    ),
  )
  geom.setIndex([0, 1, 2, 1, 3, 2])
  g.add(new THREE.Mesh(geom))
  return {
    group: g,
    category: 'bodies',
    id: 'body_plain',
    partClass: 'pure-scale',
    mountPoints: [],
    scaleAxes: { y: 'length', xz: 'diameter' },
    detailScale: 1,
    nativeAxial: 1,
    nativeRadius: 0.1,
  }
}

function fakeNosePartWithoutUv(): PartModule {
  return {
    ...fakeBodyPartWithoutUv(),
    category: 'nosecones',
    id: 'conical',
    partClass: 'shape-parametric',
    nativeAxial: 0.3,
    nativeRadius: 0.1,
  }
}

function fakeUpsideDownNosePart(): PartModule {
  const g = new THREE.Group()
  const geom = new THREE.BufferGeometry()
  geom.setAttribute(
    'position',
    new THREE.BufferAttribute(
      new Float32Array([
        0.005, 0, 0,
        0, 0, 0.005,
        0.1, 1, 0,
        0, 1, 0.1,
      ]),
      3,
    ),
  )
  geom.setIndex([0, 1, 2, 1, 3, 2])
  g.add(new THREE.Mesh(geom))
  return {
    group: g,
    category: 'nosecones',
    id: 'conical',
    partClass: 'shape-parametric',
    mountPoints: [],
    scaleAxes: { y: 'length', xz: 'diameter' },
    detailScale: 1,
    nativeAxial: 1,
    nativeRadius: 0.1,
  }
}

const BODY_META: SlotMeta = {
  slot: 'body',
  category: 'bodies',
  partId: 'body_plain',
  axialBase: -0.5,
  axialLength: 2.0,
  radius: 0.15,
}

describe('applyParts — load-or-fallback (no parts shipped)', () => {
  it('is a no-op when every part is absent (byte-identical render)', async () => {
    const group = new THREE.Group()
    const body = slotMesh(BODY_META)
    group.add(body)

    const res = await enhanceRocketWithParts(group)

    // jsdom has no static server → loadPart resolves null → nothing swapped.
    expect(res.enhanced).toBe(0)
    expect(res.slots).toBe(1)
    expect(body.visible).toBe(true)
    expect(group.children).toContain(body)
  })

  it('honours an already-aborted signal without swapping', async () => {
    const group = new THREE.Group()
    group.add(slotMesh(BODY_META))
    const ctrl = new AbortController()
    ctrl.abort()
    const res = await enhanceRocketWithParts(group, undefined, ctrl.signal)
    expect(res.enhanced).toBe(0)
  })
})

describe('applyParts — swap mechanics (mocked loadPart)', () => {
  beforeEach(() => vi.resetModules())

  it('swaps a pure-scale body and scales it to the slot dimensions', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakePart({})),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, BODY_META)
    group.add(body)

    const res = await enhance(group)

    expect(res.enhanced).toBe(1)
    expect(body.visible).toBe(false) // procedural hidden, part mounted
    // Native axial 1 → target 2.0 ⇒ scaleY 2; native radial 0.1 → 0.15 ⇒ 1.5.
    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    expect(part).toBeTruthy()
    expect(part.scale.y).toBeCloseTo(2.0, 5)
    expect(part.scale.x).toBeCloseTo(1.5, 5)
    expect(part.position.y).toBeCloseTo(-0.5, 5) // axialBase
    vi.doUnmock('../partsLibrary')
  })

  it('makes a swapped part adopt the rocket material for its slot', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakePart({})),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, { ...BODY_META, materialKey: 'body' })
    group.add(body)

    const bodyMat = new THREE.MeshStandardMaterial({ name: 'rocket-body' })
    await enhance(group, { body: bodyMat })

    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    let meshMat: THREE.Material | undefined
    part.traverse((o) => {
      const m = o as THREE.Mesh
      if (m.isMesh) meshMat = m.material as THREE.Material
    })
    expect(meshMat).toBe(bodyMat) // flat-GLB part now wears the tuned finish
    vi.doUnmock('../partsLibrary')
  })

  it('adds body UVs before applying mapped rocket materials to flat GLB parts', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakeBodyPartWithoutUv()),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, { ...BODY_META, materialKey: 'body' })
    group.add(body)

    const tex = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1, THREE.RGBAFormat)
    tex.needsUpdate = true
    const bodyMat = new THREE.MeshStandardMaterial({ map: tex })
    await enhance(group, { body: bodyMat })

    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    let partMesh: THREE.Mesh | undefined
    part.traverse((o) => {
      const m = o as THREE.Mesh
      if (m.isMesh) partMesh = m
    })
    const pos = partMesh!.geometry.getAttribute('position')
    const uv = partMesh!.geometry.getAttribute('uv')
    expect(uv).toBeTruthy()
    expect(uv.count).toBe(pos.count)
    expect(uv.getY(0)).toBeCloseTo(0, 5)
    expect(uv.getY(2)).toBeCloseTo(1, 5)
    vi.doUnmock('../partsLibrary')
  })

  it('adds nose UVs before applying mapped rocket materials to flat GLB nosecones', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakeNosePartWithoutUv()),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const nose = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(nose, {
      slot: 'nose',
      category: 'nosecones',
      partId: 'conical',
      axialBase: 0.8,
      axialLength: 0.2,
      radius: 0.09,
      shapeFamily: 'conical',
      materialKey: 'body',
    })
    group.add(nose)

    const tex = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1, THREE.RGBAFormat)
    tex.needsUpdate = true
    const bodyMat = new THREE.MeshStandardMaterial({ map: tex })
    await enhance(group, { body: bodyMat })

    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    let partMesh: THREE.Mesh | undefined
    part.traverse((o) => {
      const m = o as THREE.Mesh
      if (m.isMesh) partMesh = m
    })
    const pos = partMesh!.geometry.getAttribute('position')
    const uv = partMesh!.geometry.getAttribute('uv')
    expect(uv).toBeTruthy()
    expect(uv.count).toBe(pos.count)
    vi.doUnmock('../partsLibrary')
  })

  it('flips an upside-down authored nosecone so its base stays on the body top', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakeUpsideDownNosePart()),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const nose = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(nose, {
      slot: 'nose',
      category: 'nosecones',
      partId: 'conical',
      axialBase: 0.8,
      axialLength: 0.2,
      radius: 0.09,
      shapeFamily: 'conical',
    })
    group.add(nose)

    await enhance(group)

    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    expect(part.scale.y).toBeCloseTo(-0.2, 5)
    expect(part.position.y).toBeCloseTo(1.0, 5)
    // Local base is at y=1 in this bad asset; after the runtime flip it lands
    // back on axialBase, while the local tip at y=0 points forward/up.
    expect(part.position.y + part.scale.y * 1).toBeCloseTo(0.8, 5)
    expect(part.position.y + part.scale.y * 0).toBeCloseTo(1.0, 5)
    vi.doUnmock('../partsLibrary')
  })

  it('keeps the embedded material when the part declares keepMaterial', async () => {
    const ownMat = new THREE.MeshStandardMaterial({ name: 'downloaded-textured' })
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockImplementation(async () => {
        const p = fakePart({ keepMaterial: true })
        p.group.traverse((o) => {
          const m = o as THREE.Mesh
          if (m.isMesh) m.material = ownMat
        })
        return p
      }),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, { ...BODY_META, materialKey: 'body' })
    group.add(body)

    await enhance(group, { body: new THREE.MeshStandardMaterial() })
    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    let meshMat: THREE.Material | undefined
    part.traverse((o) => {
      const m = o as THREE.Mesh
      if (m.isMesh) meshMat = m.material as THREE.Material
    })
    expect(meshMat).toBe(ownMat) // its own textures preserved
    vi.doUnmock('../partsLibrary')
  })

  it('scales by the declared native dims (ignoring proud detail), not the bbox', async () => {
    // Part bbox is axial 1 / radial 0.1, but it declares a nominal radius of
    // 0.08 (e.g. its 0.1 bbox includes a proud bolt ring). The swap must scale
    // by 0.08 so the body silhouette matches spec, not by the ring's 0.1.
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi
        .fn()
        .mockResolvedValue(fakePart({ nativeAxial: 1, nativeRadius: 0.08 })),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, BODY_META) // radius 0.15
    group.add(body)

    await enhance(group)
    const part = group.children.find((c) => c instanceof THREE.Group) as THREE.Group
    // 0.15 / 0.08 = 1.875 (declared), NOT 0.15 / 0.1 = 1.5 (bbox)
    expect(part.scale.x).toBeCloseTo(1.875, 5)
    vi.doUnmock('../partsLibrary')
  })

  it('hides procedural slot details during a swap and restores them on revert', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakePart({})),
      disposePart: vi.fn(),
    }))
    const {
      enhanceRocketWithParts: enhance,
      revertParts: revert,
      tagOccludedByPartSlot: tagOccluded,
      tagPartSlot: tag,
    } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    const seamRing = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.02, 0.22))
    tag(body, BODY_META)
    tagOccluded(seamRing, 'body')
    group.add(body, seamRing)

    await enhance(group)
    expect(body.visible).toBe(false)
    expect(seamRing.visible).toBe(false)

    revert(group)
    expect(body.visible).toBe(true)
    expect(seamRing.visible).toBe(true)
    vi.doUnmock('../partsLibrary')
  })

  it('refuses a shape-parametric swap when the part family mismatches (Rule #85)', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(
        fakePart({ category: 'nosecones', id: 'ogive', partClass: 'shape-parametric' }),
      ),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const nose = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(nose, {
      slot: 'nose',
      category: 'nosecones',
      partId: 'ogive',
      axialBase: 0,
      axialLength: 0.3,
      radius: 0.1,
      shapeFamily: 'conical', // spec is conical, but only an ogive part ships
    })
    group.add(nose)

    const res = await enhance(group)
    expect(res.enhanced).toBe(0) // conical ≠ ogive ⇒ keep procedural, no lie
    expect(nose.visible).toBe(true)
    vi.doUnmock('../partsLibrary')
  })

  it('allows a shape-parametric swap when the family matches', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(
        fakePart({ category: 'nosecones', id: 'ogive', partClass: 'shape-parametric' }),
      ),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    const nose = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(nose, {
      slot: 'nose',
      category: 'nosecones',
      partId: 'ogive',
      axialBase: 0,
      axialLength: 0.3,
      radius: 0.1,
      shapeFamily: 'ogive',
    })
    group.add(nose)

    const res = await enhance(group)
    expect(res.enhanced).toBe(1)
    expect(nose.visible).toBe(false)
    vi.doUnmock('../partsLibrary')
  })
})

describe('applyParts — overlay mode (detail, no silhouette swap)', () => {
  beforeEach(() => vi.resetModules())

  it('mounts the detail part as a CHILD and keeps the procedural mesh visible', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(
        fakePart({ category: 'greebles', id: 'fin_conduit', nativeAxial: 0.25, nativeRadius: 0.006 }),
      ),
      disposePart: vi.fn(),
    }))
    const { enhanceRocketWithParts: enhance, tagPartSlot: tag } = await import('../applyParts')

    const group = new THREE.Group()
    // A fin pivot (rotated) carrying an overlay tag, like buildRocket emits.
    const pivot = new THREE.Group()
    pivot.rotation.y = Math.PI / 2
    tag(pivot, {
      slot: 'tailFins',
      mode: 'overlay',
      category: 'greebles',
      partId: 'fin_conduit',
      axialBase: -0.3,
      axialLength: 0.2,
      radius: 0,
      localOffset: [0.1, -0.3, 0],
    })
    group.add(pivot)

    const res = await enhance(group)
    expect(res.enhanced).toBe(1)
    // Detail mounts under the pivot (inherits its rotation), not on the group.
    const child = pivot.children.find((c) => c instanceof THREE.Group) as THREE.Group
    expect(child).toBeTruthy()
    expect(pivot.visible).toBe(true) // procedural fin untouched
    // axial 0.2 / native 0.25 = 0.8; radius 0 ⇒ native cross-section kept (sxz 1)
    expect(child.scale.y).toBeCloseTo(0.8, 5)
    expect(child.scale.x).toBeCloseTo(1, 5)
    expect(child.position.x).toBeCloseTo(0.1, 5)
    vi.doUnmock('../partsLibrary')
  })
})

describe('applyParts — revert', () => {
  beforeEach(() => vi.resetModules())

  it('restores the procedural mesh and removes the mounted part', async () => {
    vi.doMock('../partsLibrary', () => ({
      loadPart: vi.fn().mockResolvedValue(fakePart({})),
      disposePart: vi.fn(),
    }))
    const {
      enhanceRocketWithParts: enhance,
      revertParts: revert,
      tagPartSlot: tag,
    } = await import('../applyParts')

    const group = new THREE.Group()
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.2))
    tag(body, BODY_META)
    group.add(body)

    await enhance(group)
    expect(body.visible).toBe(false)
    const beforeChildren = group.children.length

    revert(group)
    expect(body.visible).toBe(true)
    expect(group.children.length).toBeLessThan(beforeChildren)
    expect(group.children).toContain(body)
    vi.doUnmock('../partsLibrary')
  })

  it('tolerates a group with nothing enhanced', () => {
    const group = new THREE.Group()
    group.add(slotMesh(BODY_META))
    expect(() => revertParts(group)).not.toThrow()
  })
})
