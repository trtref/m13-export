// SPDX-License-Identifier: Apache-2.0
// S10 hardening — same RocketSpec must assemble to the same visual tree.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { parseRocketYaml } from '@/api/rockets'
import { buildRocket, disposeRocket } from '../buildRocket'
import type { SlotMeta } from '../applyParts'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PUBLIC_ROOT = resolve(__dirname, '../../../public')
const INDEX_PATH = resolve(PUBLIC_ROOT, 'data/rocket_models/index.json')

interface CatalogIndex {
  rockets: { id: string; name?: string }[]
}

function catalogRockets(): { id: string; name?: string }[] {
  const raw = JSON.parse(readFileSync(INDEX_PATH, 'utf-8')) as CatalogIndex
  return raw.rockets
}

function round(n: number): number {
  return Number.isFinite(n) ? Number(n.toFixed(6)) : n
}

function stable(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stable)
  if (!value || typeof value !== 'object') return value
  const out: Record<string, unknown> = {}
  for (const key of Object.keys(value as Record<string, unknown>).sort()) {
    out[key] = stable((value as Record<string, unknown>)[key])
  }
  return out
}

function geometryFingerprint(geometry?: THREE.BufferGeometry): unknown {
  if (!geometry) return null
  const pos = geometry.getAttribute('position') as THREE.BufferAttribute | undefined
  const sample: number[] = []
  if (pos && pos.count > 0) {
    const indices = Array.from(new Set([0, Math.floor(pos.count / 2), pos.count - 1]))
    for (const i of indices) {
      sample.push(round(pos.getX(i)), round(pos.getY(i)), round(pos.getZ(i)))
    }
  }
  return {
    type: geometry.type,
    indexCount: geometry.index?.count ?? 0,
    positionCount: pos?.count ?? 0,
    sample,
  }
}

function objectFingerprint(obj: THREE.Object3D): unknown {
  const mesh = obj as THREE.Mesh
  const slot = obj.userData?.__partSlot as SlotMeta | undefined
  return {
    type: obj.type,
    name: obj.name,
    visible: obj.visible,
    position: [round(obj.position.x), round(obj.position.y), round(obj.position.z)],
    rotation: [round(obj.rotation.x), round(obj.rotation.y), round(obj.rotation.z), obj.rotation.order],
    scale: [round(obj.scale.x), round(obj.scale.y), round(obj.scale.z)],
    slot: slot ? stable(slot) : null,
    geometry: mesh.isMesh ? geometryFingerprint(mesh.geometry) : null,
  }
}

function buildFingerprint(id: string, name?: string): string {
  const yaml = readFileSync(
    resolve(PUBLIC_ROOT, `data/rocket_models/${id}/rocket_properties.yaml`),
    'utf-8',
  )
  const spec = parseRocketYaml(yaml, id, name)
  const built = buildRocket(spec)
  try {
    const nodes: unknown[] = []
    built.group.traverse((obj) => nodes.push(objectFingerprint(obj)))
    return JSON.stringify({
      metadata: stable(built.metadata),
      nodes,
    })
  } finally {
    disposeRocket(built.group)
  }
}

describe('buildRocket — S10 deterministic assembly', () => {
  for (const rocket of catalogRockets()) {
    it(`${rocket.id}: same spec builds the same visual tree`, () => {
      expect(buildFingerprint(rocket.id, rocket.name)).toBe(buildFingerprint(rocket.id, rocket.name))
    })
  }
})
