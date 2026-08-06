// @vitest-environment node
// SPDX-License-Identifier: Apache-2.0
//
// J-LPL Phase 7 — launcher parts catalog integrity contract.
//
// Bridges Phase 2 (archetype Blender authoring) + Phase 4 (host
// reconciliation) + the runtime enhance contract (Phase 7-WIRING,
// closed by page44_cinema_resource.spec.ts) by verifying the
// deployment state of the catalog:
//
//   1) For every archetype that has a host id (hostIdFor !== null),
//      the corresponding GLB lives at
//      `web/public/data/launchers/hosts/<id>/model.glb` AND its
//      `part.json` parses against the LauncherPartContract shape.
//
//   2) Every authored archetype Blender script produced its declared
//      5-part set (host + primary + 2 hardware + 1 detail) — surfaces
//      a partial-rendering regression where a script silently emits
//      4 GLBs.
//
//   3) Byte-budget contract — every shipped GLB stays under the
//      200 KB cap from `_blender_helpers.export_glb`.
//
// This is the structural counterpart to the Phase 7-VISUAL Playwright
// golden-diff (cinema pixel comparison) which remains deferred to a
// browser-capable session. With this test green, the only thing
// between today's repo and a Level-2 cinema replay is the browser
// run itself — every artifact the runtime asks for exists, parses,
// and stays within budget.

import { existsSync, readFileSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import { hostIdFor } from '@/composers/launcherPartsManifest'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

// repo root = three levels up from this file
const REPO = resolve(__dirname, '..', '..', '..', '..')
const HOST_DIR = join(REPO, 'web', 'public', 'data', 'launchers', 'hosts')
const GLB_BYTE_CAP = 200_000 // matches export_glb byte_budget_bytes

// Each archetype script authors EXACTLY 5 parts: host + primary +
// 2 hardware + 1 detail. The category slugs match Blender's category
// arg passed to `_out_paths`.
const EXPECTED_PARTS_PER_ARCHETYPE: ReadonlyArray<{ archetype: LauncherArchetype; ids: readonly string[] }> = [
  {
    archetype: 'silo',
    ids: [
      'hosts/silo_apron',
      'tubes/silo_bore_lining',
      'lids/silo_blast_lid',
      'hardware/silo_canister_collar',
      'detail/silo_warning_stripes',
    ],
  },
] as const

function partJsonShapeOk(raw: unknown): { ok: true } | { ok: false; reason: string } {
  if (typeof raw !== 'object' || raw === null) {
    return { ok: false, reason: 'part.json must be a JSON object' }
  }
  const j = raw as Record<string, unknown>
  if (j.partClass !== 'pure-scale' && j.partClass !== 'shape-parametric') {
    return { ok: false, reason: `invalid partClass: ${String(j.partClass)}` }
  }
  if (!Array.isArray(j.mountPoints) || j.mountPoints.length === 0) {
    return { ok: false, reason: 'mountPoints must be a non-empty array' }
  }
  const hasBase = (j.mountPoints as unknown[]).some(
    (mp) =>
      mp !== null &&
      typeof mp === 'object' &&
      (mp as Record<string, unknown>).name === 'base',
  )
  if (!hasBase) return { ok: false, reason: "mountPoints must include a 'base' entry" }
  if (
    typeof j.detailScale !== 'number' ||
    !Number.isFinite(j.detailScale) ||
    j.detailScale <= 0
  ) {
    return { ok: false, reason: 'detailScale must be a positive number' }
  }
  if (
    typeof j.scaleAxes !== 'object' ||
    j.scaleAxes === null ||
    typeof (j.scaleAxes as Record<string, unknown>).xz !== 'string' ||
    typeof (j.scaleAxes as Record<string, unknown>).y !== 'string'
  ) {
    return { ok: false, reason: 'scaleAxes must have string xz + y drivers' }
  }
  return { ok: true }
}

describe('J-LPL Phase 7 — launcher parts catalog integrity', () => {
  describe('host GLBs for the manifest reconciliation are present + valid', () => {
    for (const archetype of LAUNCHER_ARCHETYPES) {
      const hostId = hostIdFor(archetype)
      if (hostId === null) {
        it(`${archetype} → hostless (no GLB expected)`, () => {
          expect(hostId).toBeNull()
        })
        continue
      }

      it(`${archetype} → hosts/${hostId}/model.glb exists`, () => {
        const path = join(HOST_DIR, hostId, 'model.glb')
        expect(existsSync(path), `expected GLB at ${path}`).toBe(true)
      })

      it(`${archetype} → hosts/${hostId}/model.glb under ${GLB_BYTE_CAP} B budget`, () => {
        const path = join(HOST_DIR, hostId, 'model.glb')
        const size = statSync(path).size
        expect(size).toBeGreaterThan(0)
        expect(size).toBeLessThanOrEqual(GLB_BYTE_CAP)
      })

      it(`${archetype} → hosts/${hostId}/part.json validates against contract`, () => {
        const path = join(HOST_DIR, hostId, 'part.json')
        expect(existsSync(path), `expected contract at ${path}`).toBe(true)
        const raw = JSON.parse(readFileSync(path, 'utf-8')) as unknown
        const check = partJsonShapeOk(raw)
        if (!check.ok) throw new Error(`${hostId}: ${check.reason}`)
      })
    }
  })

  describe('Phase 2-AUTHORING — archetype scripts produced their declared 5-part set', () => {
    for (const { archetype, ids } of EXPECTED_PARTS_PER_ARCHETYPE) {
      for (const partPath of ids) {
        it(`${archetype} → data/launchers/${partPath}/model.glb exists`, () => {
          const path = join(REPO, 'web', 'public', 'data', 'launchers', partPath, 'model.glb')
          expect(existsSync(path), `expected ${path}`).toBe(true)
        })

        it(`${archetype} → data/launchers/${partPath}/part.json exists + validates`, () => {
          const path = join(REPO, 'web', 'public', 'data', 'launchers', partPath, 'part.json')
          expect(existsSync(path), `expected ${path}`).toBe(true)
          const raw = JSON.parse(readFileSync(path, 'utf-8')) as unknown
          const check = partJsonShapeOk(raw)
          if (!check.ok) throw new Error(`${partPath}: ${check.reason}`)
        })
      }
    }
  })

  describe('byte-budget contract — every runtime host GLB stays within 200 KB cap', () => {
    it('all hosted archetypes stay under cap', () => {
      let total = 0
      let count = 0
      for (const archetype of LAUNCHER_ARCHETYPES) {
        const hostId = hostIdFor(archetype)
        if (hostId === null) continue
        const path = join(HOST_DIR, hostId, 'model.glb')
        if (!existsSync(path)) continue
        const size = statSync(path).size
        total += size
        count += 1
        expect(size).toBeLessThanOrEqual(GLB_BYTE_CAP)
      }
      expect(count).toBeGreaterThanOrEqual(7)
      // Aggregate budget — 7 runtime hosts × 200 KB = 1.4 MB ceiling.
      // Tube / soft_tube GLBs may still exist in the authored catalog,
      // but runtime does not mount them as environmental bases.
      expect(total).toBeLessThan(1_400_000)
    })
  })
})
