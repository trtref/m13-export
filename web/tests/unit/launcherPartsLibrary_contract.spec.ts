// SPDX-License-Identifier: Apache-2.0
// web/tests/unit/launcherPartsLibrary_contract.spec.ts
//
// J-LPL Phase 1 — foundation tests for the launcher parts library
// loader + manifest. Mirrors `partsLibrary.spec.ts` (rocket) so the
// load-or-fallback contract is exercised the same way for launchers.
//
// The load-or-fallback contract is the bedrock of the whole launcher
// kitbash migration: with no GLBs shipped (CI + today) every
// `loadLauncherPart` resolves to `null`, the enhancer becomes a no-op,
// and `buildLauncher` keeps its procedural primitive render
// byte-identical to the pre-J-LPL baseline (Rule #20).

import { describe, it, expect, beforeEach } from 'vitest'
import * as THREE from 'three'

import {
  loadLauncherPart,
  disposeLauncherPart,
  defaultLauncherContract,
  _clearLauncherPartCache,
} from '@/composers/launcherPartsLibrary'
import {
  emptyManifest,
  hostIdFor,
  launcherManifestFor,
  type LauncherPartCategory,
} from '@/composers/launcherPartsManifest'
import { LAUNCHER_ARCHETYPES } from '@/types/rocket'
import {
  enhanceLauncherWithParts,
  _validateStagedLauncherAssemblyForTest,
  tagLauncherPartSlot,
} from '@/composers/applyLauncherParts'
import { buildLauncher } from '@/composers/buildLauncher'

const CATEGORIES: LauncherPartCategory[] = [
  'hosts',
  'rails',
  'tubes',
  'masts',
  'erectors',
  'lids',
  'hardware',
  'detail',
]

describe('launcherPartsLibrary — load-or-fallback foundation', () => {
  beforeEach(() => _clearLauncherPartCache())

  it('returns null for every category when no part ships (→ procedural fallback)', async () => {
    for (const cat of CATEGORIES) {
      const part = await loadLauncherPart(cat, 'does_not_exist')
      expect(part).toBeNull()
    }
  })

  it('never throws on a missing part (Rule #36 graceful degrade)', async () => {
    await expect(loadLauncherPart('rails', 'rail_square_beam')).resolves.toBeNull()
  })

  it('honors an already-aborted signal by resolving null', async () => {
    const ctrl = new AbortController()
    ctrl.abort()
    const part = await loadLauncherPart('tubes', 'tube_bore', ctrl.signal)
    expect(part).toBeNull()
  })

  it('classifies every missing authored asset as an explicit fallback', async () => {
    const group = new THREE.Group()
    const anchor = new THREE.Group()
    tagLauncherPartSlot(anchor, {
      slot: 'detail',
      mode: 'overlay',
      category: 'detail',
      partId: 'does_not_exist',
      axialBase: 0,
      axialLength: 0,
      radius: 0,
      assemblyPolicy: 'validated-overlay',
    })
    group.add(anchor)

    await expect(enhanceLauncherWithParts(group)).resolves.toEqual({
      enhanced: 0,
      slots: 1,
      fallbacks: [
        {
          category: 'detail',
          partId: 'does_not_exist',
          reason: 'required detailed asset unavailable',
        },
      ],
    })
  })

  it('keeps rail fully procedural with zero delayed visible GLB candidates', async () => {
    const { group } = buildLauncher('rail', {
      rail_length_m: 1.6,
      rail_effective_length_m: 0.82,
    })
    const result = await enhanceLauncherWithParts(group)
    expect(result.enhanced).toBe(0)
    expect(result.slots).toBe(5)
    expect(result.fallbacks).toHaveLength(5)
    expect(result.fallbacks.every((entry) => entry.reason.includes('axis/mount'))).toBe(
      true,
    )
    expect(
      group.getObjectByName('manifest:primary:rail_beam')?.children,
    ).toHaveLength(0)
  })
})

describe('launcher enhancement — atomic coherence gate', () => {
  function partAt(x: number) {
    const group = new THREE.Group()
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.4, 0.2))
    group.add(mesh)
    group.position.x = x
    group.updateMatrixWorld(true)
    return {
      ...defaultLauncherContract(),
      category: 'detail' as const,
      id: `part-${x}`,
      group,
    }
  }

  it('accepts a finite attached detail and rejects a detached far component', () => {
    const launcher = new THREE.Group()
    launcher.add(new THREE.Mesh(new THREE.BoxGeometry(1, 1, 2)))
    launcher.updateMatrixWorld(true)
    const proceduralBounds = new THREE.Box3().setFromObject(launcher)

    expect(
      _validateStagedLauncherAssemblyForTest(launcher, proceduralBounds, [
        { part: partAt(0.3) },
      ]),
    ).toBeNull()
    expect(
      _validateStagedLauncherAssemblyForTest(launcher, proceduralBounds, [
        { part: partAt(100) },
      ]),
    ).toMatch(/detached|envelope/)
  })
})

describe('launcherPartsLibrary — default contract (lenient metadata)', () => {
  it('provides a safe pure-scale rail-like contract by default', () => {
    const c = defaultLauncherContract()
    expect(c.partClass).toBe('pure-scale')
    expect(c.scaleAxes).toEqual({ y: 'rail_length', xz: 'bore_diameter' })
    expect(c.detailScale).toBe(1)
    // Mount points must at least anchor pad_origin so the assembler can place it.
    const names = c.mountPoints.map((m) => m.name)
    expect(names).toContain('pad_origin')
  })

  it('disposeLauncherPart tolerates an empty group without throwing', () => {
    const part = {
      ...defaultLauncherContract(),
      category: 'hosts' as LauncherPartCategory,
      id: 'empty',
      group: Object.assign(
        { traverse: (_cb: (o: unknown) => void) => {} },
      ) as never,
    }
    expect(() => disposeLauncherPart(part)).not.toThrow()
  })
})

describe('launcherPartsManifest — authored runtime manifests', () => {
  it('consumes all five authored roles for every physical archetype', () => {
    for (const a of LAUNCHER_ARCHETYPES) {
      const m = launcherManifestFor(a)
      expect(m.archetype).toBe(a)
      if (a === 'free_body') {
        expect(m.parts).toEqual([])
        expect(m.host).toBeNull()
        continue
      }

      expect(m.parts).toHaveLength(5)
      expect(m.parts.map((part) => part.role)).toEqual(
        expect.arrayContaining(['host', 'primary', 'hardware', 'hardware', 'detail']),
      )
      expect(m.host).not.toBeNull()
      expect(m.host?.id).toBe(hostIdFor(a))
    }
  })

  it('emptyManifest is pure (idempotent across calls)', () => {
    const a = emptyManifest('rail')
    const b = emptyManifest('rail')
    expect(a).toEqual(b)
    expect(a).not.toBe(b) // fresh object each time → safe to mutate downstream
  })
})
