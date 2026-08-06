// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/partsLibrary.spec.ts
//
// J-PARTS.S1 — foundation tests for the parts-library loader
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §5, §6).
//
// The load-or-fallback contract is the bedrock of the whole migration: with no
// parts shipped (CI + today) every `loadPart` resolves to `null` so `buildRocket`
// keeps its procedural primitive and the render stays byte-identical. In jsdom
// there is no static-file server, so `probeAssetExists` fails to fetch and
// resolves false — exactly the production "part absent" path.

import { describe, it, expect, beforeEach } from 'vitest'
import {
  loadPart,
  disposePart,
  defaultContract,
  _clearPartCache,
  type PartCategory,
} from '../partsLibrary'

const CATEGORIES: PartCategory[] = [
  'nosecones',
  'bodies',
  'fins',
  'nozzles',
  'greebles',
  'special',
]

describe('partsLibrary — load-or-fallback foundation', () => {
  beforeEach(() => _clearPartCache())

  it('returns null for every category when no part ships (→ procedural fallback)', async () => {
    for (const cat of CATEGORIES) {
      const part = await loadPart(cat, 'does_not_exist')
      expect(part).toBeNull()
    }
  })

  it('never throws on a missing part (Rule #36 graceful degrade)', async () => {
    await expect(loadPart('fins', 'fin_delta')).resolves.toBeNull()
  })

  it('honors an already-aborted signal by resolving null', async () => {
    const ctrl = new AbortController()
    ctrl.abort()
    const part = await loadPart('bodies', 'body_plain', ctrl.signal)
    expect(part).toBeNull()
  })
})

describe('partsLibrary — default contract (lenient metadata)', () => {
  it('provides a safe pure-scale body contract by default', () => {
    const c = defaultContract()
    expect(c.partClass).toBe('pure-scale')
    expect(c.scaleAxes).toEqual({ y: 'length', xz: 'diameter' })
    expect(c.detailScale).toBe(1)
    // Mount points must at least anchor bottom + top so the assembler can place it.
    const names = c.mountPoints.map((m) => m.name)
    expect(names).toContain('bottom')
    expect(names).toContain('top')
  })

  it('disposePart tolerates an empty group without throwing', () => {
    const part = {
      ...defaultContract(),
      category: 'bodies' as PartCategory,
      id: 'empty',
      group: Object.assign(
        // minimal Group-like stub with a no-op traverse
        { traverse: (_cb: (o: unknown) => void) => {} },
      ) as never,
    }
    expect(() => disposePart(part)).not.toThrow()
  })
})
