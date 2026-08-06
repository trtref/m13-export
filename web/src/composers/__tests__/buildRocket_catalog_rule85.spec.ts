// SPDX-License-Identifier: Apache-2.0
// S10 slice — catalog-wide visual/parts fidelity smoke.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { parseRocketYaml } from '@/api/rockets'
import type { RocketSpec } from '@/types/rocket'
import { buildRocket, disposeRocket, isLiftingBodyFamily } from '../buildRocket'
import type { SlotMeta } from '../applyParts'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PUBLIC_ROOT = resolve(__dirname, '../../../public')
const INDEX_PATH = resolve(PUBLIC_ROOT, 'data/rocket_models/index.json')
const MANIFEST_PATH = resolve(PUBLIC_ROOT, 'data/parts/parts_manifest.json')
const MAX_MESHES_PER_CATALOG_ROCKET = 320
const MAX_TRIANGLES_PER_CATALOG_ROCKET = 80_000

interface CatalogIndex {
  rockets: { id: string; name?: string }[]
}

function catalogRockets(): { id: string; name?: string }[] {
  const raw = JSON.parse(readFileSync(INDEX_PATH, 'utf-8')) as CatalogIndex
  return raw.rockets
}

function manifestIds(): Set<string> {
  const raw = JSON.parse(readFileSync(MANIFEST_PATH, 'utf-8')) as {
    parts: { category: string; id: string }[]
  }
  return new Set(raw.parts.map((p) => `${p.category}/${p.id}`))
}

function slotsOf(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

function countNamed(group: THREE.Group, prefix: string): number {
  let n = 0
  group.traverse((obj) => {
    if (obj.name.startsWith(prefix)) n++
  })
  return n
}

function expectedBodyLength(spec: RocketSpec): number {
  return spec.stage_geometries && spec.stage_geometries.length >= 2
    ? spec.stage_geometries.reduce((sum, stage) => sum + stage.length_m, 0)
    : spec.body.length_m
}

function geometryStats(group: THREE.Group): { meshes: number; triangles: number } {
  let meshes = 0
  let triangles = 0
  group.traverse((obj) => {
    const mesh = obj as THREE.Mesh
    if (!mesh.isMesh || !mesh.geometry) return
    meshes++
    const geom = mesh.geometry
    const indexCount = geom.index?.count
    const positionCount = geom.getAttribute('position')?.count ?? 0
    triangles += Math.floor((indexCount ?? positionCount) / 3)
  })
  return { meshes, triangles }
}

function expectFiniteSlotGeometry(slot: SlotMeta): void {
  expect(Number.isFinite(slot.axialBase)).toBe(true)
  expect(Number.isFinite(slot.axialLength)).toBe(true)
  expect(Number.isFinite(slot.radius)).toBe(true)
  expect(slot.axialLength).toBeGreaterThan(0)
  expect(slot.radius).toBeGreaterThanOrEqual(0)
  if (slot.localOffset) {
    for (const value of slot.localOffset) {
      expect(Number.isFinite(value)).toBe(true)
    }
  }
}

describe('buildRocket — S10 catalog-wide parts fidelity smoke', () => {
  const ids = manifestIds()

  for (const rocket of catalogRockets()) {
    it(`${rocket.id}: preserves dimensions and references only shipped parts`, () => {
      const yaml = readFileSync(
        resolve(PUBLIC_ROOT, `data/rocket_models/${rocket.id}/rocket_properties.yaml`),
        'utf-8',
      )
      const spec = parseRocketYaml(yaml, rocket.id, rocket.name)
      const built = buildRocket(spec)
      try {
        const expectedBody = expectedBodyLength(spec)
        expect(built.metadata.body_length_m).toBeCloseTo(expectedBody, 6)
        expect(built.metadata.nose_length_m).toBeCloseTo(spec.nose.length_m, 6)
        expect(built.metadata.radius_m).toBeCloseTo(spec.body.radius_m, 6)
        expect(built.metadata.total_length_m).toBeCloseTo(expectedBody + spec.nose.length_m, 6)

        const box = new THREE.Box3().setFromObject(built.group)
        expect(box.max.y - box.min.y).toBeGreaterThan(0)
        expect(Number.isFinite(box.min.y)).toBe(true)
        expect(Number.isFinite(box.max.y)).toBe(true)

        const stages = spec.stage_geometries ?? []
        if (stages.length >= 2 && !isLiftingBodyFamily(spec)) {
          expect(countNamed(built.group, 'stage:')).toBe(stages.length)
          expect(countNamed(built.group, 'interstage:')).toBe(stages.length - 1)
        }

        const slots = slotsOf(built.group)
        if (!isLiftingBodyFamily(spec)) {
          expect(slots.length).toBeGreaterThan(0)
        }
        for (const slot of slots) {
          expectFiniteSlotGeometry(slot)
          expect(ids.has(`${slot.category}/${slot.partId}`)).toBe(true)
        }

        const stats = geometryStats(built.group)
        expect(stats.meshes).toBeLessThanOrEqual(MAX_MESHES_PER_CATALOG_ROCKET)
        expect(stats.triangles).toBeLessThanOrEqual(MAX_TRIANGLES_PER_CATALOG_ROCKET)
      } finally {
        disposeRocket(built.group)
      }
    })
  }
})
