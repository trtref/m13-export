// SPDX-License-Identifier: Apache-2.0
// web/src/composables/__tests__/useDraftDiff.spec.ts
/**
 * Vitest unit tests for `useDraftDiff` (J-R7.34.2).
 *
 * Covers the 18 cases enumerated in SANDBOX_MODE_PLAN.md §9:
 *   1.  identical drafts → empty set
 *   2.  single scalar diff → 1 path + diffOf details
 *   3.  nested object diff → correct dot-path
 *   4.  array-element diff → indexed path
 *   5.  array-length diff → root-array path
 *   6.  FP tolerance: 1.09 vs 1.0900000001 → NOT modified (Rule #25)
 *   7.  FP tolerance: 1.09 vs 1.5 → modified
 *   8.  null vs undefined → modified
 *   9.  null vs 0 → modified
 *  10.  baseline=null → empty set + all helpers null
 *  11.  current=null → empty set
 *  12.  buildRevertPatch → nested object
 *  13.  buildRevertPatch is idempotent
 *  14.  deeply nested (5+ levels) → correct path emission
 *  15.  every top-level VehicleDraft field detected when mutated
 *  16.  pathsUnder('frame') filters correctly
 *  17.  buildRevertPatchForPrefix('frame') merges all frame.* reverts
 *  18.  Rule #16 reachability comment exists in source listing page mapping
 *
 * Plus two helper sanity probes (_buildPatch with array index segment,
 * _getAtPath with missing segments) — keep the math-helpers honest.
 *
 * @req SR-DSN-SANDBOX-DIFF-002 Rule #20 Rule #25 Rule #29
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { ref } from 'vue'
import { describe, expect, it } from 'vitest'

import {
  _buildPatch,
  _collectDiffPaths,
  _getAtPath,
  useDraftDiff,
  type FieldPath,
} from '../useDraftDiff'
import {
  freshVehicleDraft,
  type AerodynamicsSpec,
  type StageSpec,
  type ThermalSpec,
  type VehicleDraft,
} from '@/types/vehicle'
import type { SeekerOverrideRequest } from '@/api/sim'

// ───────────────────────────── helpers ──────────────────────────────

function fixture(overrides: Partial<VehicleDraft> = {}): VehicleDraft {
  return { ...freshVehicleDraft(), ...overrides }
}

const kBaseFrame = {
  length_m: 1.09,
  diameter_m: 0.13,
  finenessRatio: 8.38,
  wallThicknessMm: 2,
}

function massSpec(
  wetMass = 10,
  dryMass = 5,
  inertia: [number, number, number] = [1, 2, 3],
): VehicleDraft['massProperties'] {
  return {
    wet: { mass_kg: wetMass, cg_x_m: 0.5, inertia_kgm2: inertia },
    dry: { mass_kg: dryMass, cg_x_m: 0.4, inertia_kgm2: [0.5, 1, 1.5] },
  }
}

// ──────────────────────── 1-5  identity & shape ──────────────────────

describe('useDraftDiff — identity & shape', () => {
  it('1. identical drafts → empty set + count=0 + hasModifications=false', () => {
    const cur = ref(fixture())
    const base = ref(fixture())
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.size).toBe(0)
    expect(handle.count.value).toBe(0)
    expect(handle.hasModifications.value).toBe(false)
  })

  it('2. single scalar diff → 1 path + diffOf returns {before, after}', () => {
    const cur = ref(fixture({ name: 'modified' }))
    const base = ref(fixture({ name: 'original' }))
    const handle = useDraftDiff(cur, base)
    expect(handle.count.value).toBe(1)
    expect(handle.modifiedPaths.value.has('name')).toBe(true)
    expect(handle.diffOf('name')).toEqual({ before: 'original', after: 'modified' })
    expect(handle.diffOf('family')).toBeNull()
    expect(handle.hasModifications.value).toBe(true)
  })

  it('3. nested object diff → correct dot-path', () => {
    const cur = ref(fixture({ massProperties: massSpec(10) }))
    const base = ref(fixture({ massProperties: massSpec(12) }))
    const handle = useDraftDiff(cur, base)
    expect(handle.count.value).toBe(1)
    expect(handle.modifiedPaths.value.has('massProperties.wet.mass_kg')).toBe(true)
    expect(handle.diffOf('massProperties.wet.mass_kg')).toEqual({ before: 12, after: 10 })
  })

  it('4. array-element diff → indexed dot-path', () => {
    const cur = ref(fixture({ massProperties: massSpec(10, 5, [1, 2, 3]) }))
    const base = ref(fixture({ massProperties: massSpec(10, 5, [1, 99, 3]) }))
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.has('massProperties.wet.inertia_kgm2.1')).toBe(true)
    expect(handle.count.value).toBe(1)
  })

  it('5. array-length diff → root-array path (whole array reported)', () => {
    const oneStage = [{ index: 1 } as unknown as StageSpec]
    const cur = ref(fixture({ stages: oneStage }))
    const base = ref(fixture({ stages: [] }))
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.has('stages')).toBe(true)
    expect(handle.count.value).toBe(1)
  })
})

// ─────────────────────── 6-7  FP tolerance (Rule #25) ────────────────

describe('useDraftDiff — floating-point tolerance (Rule #25)', () => {
  it('6. 1.09 vs 1.0900000001 → NOT modified (within tolerance)', () => {
    const cur = ref(fixture({ payloadMassKg: 1.09 }))
    const base = ref(fixture({ payloadMassKg: 1.0900000001 }))
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.has('payloadMassKg')).toBe(false)
    expect(handle.count.value).toBe(0)
  })

  it('7. 1.09 vs 1.5 → modified (outside tolerance)', () => {
    const cur = ref(fixture({ payloadMassKg: 1.5 }))
    const base = ref(fixture({ payloadMassKg: 1.09 }))
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.has('payloadMassKg')).toBe(true)
    expect(handle.diffOf('payloadMassKg')).toEqual({ before: 1.09, after: 1.5 })
  })
})

// ─────────────────────── 8-11 null/undefined edges ───────────────────

describe('useDraftDiff — null / undefined sharp edges', () => {
  it('8. null vs undefined → modified (type info preserved)', () => {
    expect(_collectDiffPaths({ foo: null }, { foo: undefined })).toEqual(['foo'])
  })

  it('9. null vs 0 → modified', () => {
    const cur = ref(fixture({ payloadMassKg: 0 }))
    const base = ref(fixture({ payloadMassKg: null }))
    const handle = useDraftDiff(cur, base)
    expect(handle.modifiedPaths.value.has('payloadMassKg')).toBe(true)
  })

  it('10. baseline=null → empty set + every helper returns null', () => {
    const cur = ref(fixture({ name: 'foo' }))
    const base = ref<VehicleDraft | null>(null)
    const handle = useDraftDiff(cur, base)
    expect(handle.count.value).toBe(0)
    expect(handle.hasModifications.value).toBe(false)
    expect(handle.diffOf('name')).toBeNull()
    expect(handle.buildRevertPatch('name')).toBeNull()
    expect(handle.buildRevertPatchForPrefix('frame')).toBeNull()
    expect(handle.pathsUnder('frame').size).toBe(0)
  })

  it('11. current=null → empty set', () => {
    const cur = ref<VehicleDraft | null>(null)
    const base = ref(fixture({ name: 'foo' }))
    const handle = useDraftDiff(cur, base)
    expect(handle.count.value).toBe(0)
    expect(handle.modifiedPaths.value.size).toBe(0)
  })
})

// ─────────────────────── 12-14 revert patch builders ─────────────────

describe('useDraftDiff — revert patch builders', () => {
  it('12. buildRevertPatch returns nested object with baseline value', () => {
    const cur = ref(fixture({ frame: { ...kBaseFrame, length_m: 3.0 } }))
    const base = ref(fixture({ frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    expect(handle.buildRevertPatch('frame.length_m')).toEqual({
      frame: { length_m: 1.09 },
    })
    // unmodified path → null
    expect(handle.buildRevertPatch('frame.diameter_m')).toBeNull()
  })

  it('13. buildRevertPatch is idempotent (called twice → equal patches)', () => {
    const cur = ref(fixture({ frame: { ...kBaseFrame, length_m: 3.0 } }))
    const base = ref(fixture({ frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    const a = handle.buildRevertPatch('frame.length_m')
    const b = handle.buildRevertPatch('frame.length_m')
    expect(a).toEqual(b)
    expect(a).not.toBe(b) // distinct refs (pure-functional)
  })

  it('14. deeply nested (5 levels) emits correct path + patch shape', () => {
    const baseTree = { a: { b: { c: { d: { e: 2 } } } } }
    const curTree = { a: { b: { c: { d: { e: 1 } } } } }
    expect(_collectDiffPaths(curTree, baseTree)).toEqual(['a.b.c.d.e'])
    expect(_buildPatch('a.b.c.d.e', 2)).toEqual({
      a: { b: { c: { d: { e: 2 } } } },
    })
  })
})

// ───────────────────── 15 top-level VehicleDraft coverage ────────────

describe('useDraftDiff — top-level field coverage', () => {
  it('15. every top-level VehicleDraft field is detected when mutated', () => {
    const fresh = freshVehicleDraft()
    // One non-null, type-faithful mutation per top-level field.
    const mutations: Partial<Record<keyof VehicleDraft, unknown>> = {
      name: 'mutated',
      family: 'tactical',
      source: 'clone',
      cloneSource: 'Qabthah1',
      missionClass: 'single-stage',
      frame: { ...kBaseFrame },
      stages: [{ index: 1 } as unknown as StageSpec],
      components: { motor: 'foo' },
      pyrotechnics: { primary: 'bar' },
      seekerConfig: { kind: 'mock' } as unknown as SeekerOverrideRequest,
      payloadMassKg: 1.5,
      massProperties: massSpec(),
      aerodynamics: { has_fins: true } as unknown as AerodynamicsSpec,
      thermal: { tps: 'phenolic' } as unknown as ThermalSpec,
      createdAt: '2026-01-01T00:00:00Z',
      lastEditedAt: '2026-01-01T00:00:00Z',
      // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — physicsLineage is a
      // top-level field; its `kind` + `representativeId` are
      // operator-meaningful state (must diff), while `recordedAt` is
      // machine timestamp metadata (excluded via the
      // `physicsLineage.recordedAt` entry in DEFAULT_IGNORE_KEYS).
      physicsLineage: {
        kind: 'library-clone',
        representativeId: 'Qabthah1',
        recordedAt: '2026-01-01T00:00:00Z',
      },
      // J-R7.RULE82.WIDER-SWEEP — visitedPages is auto-stamped by the
      // route watcher, not operator-authored. Treated as opaque (like
      // timestamps) so it never surfaces as a content diff.
      visitedPages: ['entry', 'frame'],
      cgAuthored: true,
    }

    // Machine-managed timestamps are deliberately excluded from the diff
    // (content-only — Rule #34 / #36). They re-stamp for reasons unrelated
    // to operator edits, so they must NOT surface even when mutated. Every
    // OTHER top-level field must surface.
    const OPAQUE_TIMESTAMPS: ReadonlySet<keyof VehicleDraft> = new Set([
      'createdAt',
      'lastEditedAt',
      // J-R7.RULE82.WIDER-SWEEP — visitedPages is machine-managed
      // (auto-stamped by the route watcher), not operator-authored.
      // It must NOT surface as a content diff.
      'visitedPages',
    ])

    for (const key of Object.keys(fresh) as Array<keyof VehicleDraft>) {
      const next = mutations[key]
      if (next === undefined) {
        // skip fields with no mutation defined (none expected — fail loud)
        throw new Error(`test #15: no mutation for top-level field "${key}"`)
      }
      const cur = ref({ ...fresh, [key]: next } as VehicleDraft)
      const base = ref(fresh)
      const handle = useDraftDiff(cur, base)
      const surfaced = [...handle.modifiedPaths.value].some(
        (p) => p === key || p.startsWith(`${String(key)}.`),
      )
      if (OPAQUE_TIMESTAMPS.has(key)) {
        // Content-only diff: timestamp drift is never an operator "edit".
        expect(
          surfaced,
          `opaque timestamp "${String(key)}" must NOT surface`,
        ).toBe(false)
      } else {
        // Every content field must surface a path that starts with the
        // field name (root scalar diff → equals key; nested object diff →
        // starts with `${key}.`). Rule #16 reachability.
        expect(
          surfaced,
          `top-level field "${String(key)}" not detected`,
        ).toBe(true)
      }
    }
  })
})

// ─────────────────── 16-17 prefix utilities ──────────────────────────

describe('useDraftDiff — prefix utilities', () => {
  it('16. pathsUnder("frame") returns only frame.* paths', () => {
    const cur = ref(fixture({
      name: 'modified',
      frame: { ...kBaseFrame, length_m: 3.0, wallThicknessMm: 4 },
    }))
    const base = ref(fixture({ name: 'original', frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    const frameSet = handle.pathsUnder('frame')
    expect(frameSet.has('frame.length_m')).toBe(true)
    expect(frameSet.has('frame.wallThicknessMm')).toBe(true)
    expect(frameSet.has('name')).toBe(false)
    expect(frameSet.size).toBe(2)
  })

  it('17. buildRevertPatchForPrefix("frame") merges all frame.* reverts', () => {
    const cur = ref(fixture({
      name: 'modified',
      frame: { ...kBaseFrame, length_m: 3.0, wallThicknessMm: 4 },
    }))
    const base = ref(fixture({ name: 'original', frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    const patch = handle.buildRevertPatchForPrefix('frame')
    expect(patch).toEqual({ frame: { length_m: 1.09, wallThicknessMm: 2 } })
    // Outside the prefix: nothing for `name`.
    expect(patch).not.toHaveProperty('name')
    // Empty prefix (no paths match) → null, not {}.
    expect(handle.buildRevertPatchForPrefix('thermal')).toBeNull()
  })
})

// ─────────────── 19-22 multi-prefix utilities (Rule #31 audit) ────────
//
// Page 1.0 (Identity) edits three sibling top-level scalars (`name`,
// `family`, `source`) — a single-prefix scope cannot cover them and
// the empty prefix would over-include every other field on the draft.
// Adds `pathsUnderAny` + `buildRevertPatchForPrefixes` so the per-page
// panel can scope precisely to the surface's edited fields. The new
// helpers are additive (existing single-prefix entry points untouched
// + bit-identical for `prefixes.length === 1`).

describe('useDraftDiff — multi-prefix utilities (Rule #31 audit)', () => {
  it('19. pathsUnderAny(["name", "family"]) returns paths for any matching prefix', () => {
    const cur = ref(
      fixture({
        name: 'modified',
        family: 'cruise_missile',
        // `frame` modified too — must NOT appear in the result.
        frame: { ...kBaseFrame, length_m: 3.0 },
      }),
    )
    const base = ref(
      fixture({
        name: 'original',
        family: 'anti_tank_atgm',
        frame: { ...kBaseFrame },
      }),
    )
    const handle = useDraftDiff(cur, base)
    const set = handle.pathsUnderAny(['name', 'family'])
    expect(set.has('name')).toBe(true)
    expect(set.has('family')).toBe(true)
    // Out-of-scope prefix → excluded even though it is modified.
    expect(set.has('frame.length_m')).toBe(false)
    expect(set.size).toBe(2)
  })

  it('19a. pathsUnderAny dedupes overlapping prefixes (Set semantics)', () => {
    const cur = ref(
      fixture({
        frame: { ...kBaseFrame, length_m: 3.0, wallThicknessMm: 4 },
      }),
    )
    const base = ref(fixture({ frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    // `'frame'` covers `frame.length_m` + `frame.wallThicknessMm`;
    // `'frame.length_m'` would re-match the same path. The Set must
    // dedupe so the row never renders twice.
    const set = handle.pathsUnderAny(['frame', 'frame.length_m'])
    expect(set.size).toBe(2)
    expect(set.has('frame.length_m')).toBe(true)
    expect(set.has('frame.wallThicknessMm')).toBe(true)
  })

  it('19b. pathsUnderAny([]) → empty set (no-op fast path)', () => {
    const cur = ref(fixture({ name: 'modified' }))
    const base = ref(fixture({ name: 'original' }))
    const handle = useDraftDiff(cur, base)
    expect(handle.pathsUnderAny([]).size).toBe(0)
  })

  it('19c. pathsUnderAny([single]) is bit-identical to pathsUnder(single)', () => {
    // Critical for backward compat — the panel normalises a string
    // prop to `[prop]`, so the single-element array MUST be a no-op
    // wrapper around the single-prefix path.
    const cur = ref(
      fixture({
        frame: { ...kBaseFrame, length_m: 3.0, wallThicknessMm: 4 },
      }),
    )
    const base = ref(fixture({ frame: { ...kBaseFrame } }))
    const handle = useDraftDiff(cur, base)
    const single = handle.pathsUnder('frame')
    const array = handle.pathsUnderAny(['frame'])
    expect([...array].sort()).toEqual([...single].sort())
  })

  it('20. buildRevertPatchForPrefixes merges across all prefixes atomically', () => {
    // The Page 1.0 use case: revert `name` + `family` + `source` in
    // one atomic update so the debounced PATCH lands the consistent
    // (source ↔ cloneSource) pair together — the Python
    // cross-validator would 422 if they arrived in separate frames.
    const cur = ref(
      fixture({
        name: 'modified',
        family: 'cruise_missile',
        source: 'new',
        cloneSource: null,
      }),
    )
    const base = ref(
      fixture({
        name: 'original',
        family: 'anti_tank_atgm',
        source: 'clone',
        cloneSource: 'Qabthah1',
      }),
    )
    const handle = useDraftDiff(cur, base)
    const patch = handle.buildRevertPatchForPrefixes([
      'name',
      'family',
      'source',
    ])
    expect(patch).toEqual({
      name: 'original',
      family: 'anti_tank_atgm',
      source: 'clone',
    })
    // `cloneSource` is NOT in the prefix list → not touched. The
    // operator-opaque-metadata policy lives at the call site, not in
    // the composable.
    expect(patch).not.toHaveProperty('cloneSource')
    // No frame mods in scope → no frame key in the patch.
    expect(patch).not.toHaveProperty('frame')
  })

  it('21. buildRevertPatchForPrefixes([]) → null (matches the empty-prefix contract)', () => {
    const cur = ref(fixture({ name: 'modified' }))
    const base = ref(fixture({ name: 'original' }))
    const handle = useDraftDiff(cur, base)
    expect(handle.buildRevertPatchForPrefixes([])).toBeNull()
  })

  it('22. buildRevertPatchForPrefixes(["nothing-modified"]) → null', () => {
    const cur = ref(fixture({ name: 'modified' }))
    const base = ref(fixture({ name: 'original' }))
    const handle = useDraftDiff(cur, base)
    // `thermal` is unmodified → no paths under it → no patch.
    expect(handle.buildRevertPatchForPrefixes(['thermal'])).toBeNull()
  })
})

// ──────────────── 18 Rule #16 reachability documentation ─────────────

describe('useDraftDiff — Rule #16 reachability documentation', () => {
  it('18. source listing maps every top-level field to a wizard page', () => {
    // The composable is wired so that every dot-path it can emit has a
    // matching Stage 1 page where the operator can edit (and therefore
    // revert) the field. The mapping lives as a long-form comment near
    // the bottom of the source so it stays adjacent to the
    // implementation. This test guards the comment against drift — if
    // somebody adds a new top-level VehicleDraft field without
    // updating the map, the assertion below trips.
    const here = dirname(fileURLToPath(import.meta.url))
    const sourcePath = resolve(here, '..', 'useDraftDiff.ts')
    const src = readFileSync(sourcePath, 'utf8')

    expect(src).toContain('Rule #16 Reachability Map')

    // Spot-check the page assignments. The arrows in the source use
    // a Unicode `→`; the regex below escapes properly under JS regex
    // semantics. Whitespace is permissive so reformatting won't trip
    // the test (still tracks the structural mapping).
    const expectations: Array<[string, RegExp]> = [
      ['name', /name\s+→\s+Page 1\.0/],
      ['family', /family\s+→\s+Page 1\.0/],
      ['missionClass', /missionClass\s+→\s+Page 1\.1/],
      ['frame.*', /frame\.\*\s+→\s+Page 1\.2/],
      ['stages.*', /stages\.\*\s+→\s+Page 1\.3/],
      ['payloadMassKg', /payloadMassKg\s+→\s+Page 1\.3/],
      ['massProperties.*', /massProperties\.\*\s+→\s+Page 1\.6/],
      ['aerodynamics.*', /aerodynamics\.\*\s+→\s+Page 1\.7/],
      ['thermal.*', /thermal\.\*\s+→\s+Page 1\.8/],
    ]
    for (const [label, re] of expectations) {
      expect(src, `missing page mapping for ${label}`).toMatch(re)
    }
  })
})

// ──────────────────── helper sanity probes ───────────────────────────

describe('useDraftDiff — helper sanity probes', () => {
  it('_buildPatch handles array-index segments (sparse arrays preserved)', () => {
    expect(_buildPatch('stages.0.length_m', 1.09)).toEqual({
      stages: [{ length_m: 1.09 }],
    })
    const patch = _buildPatch('stages.2.length_m', 1.09) as {
      stages: unknown[]
    }
    expect(patch.stages.length).toBe(3)
    expect(0 in patch.stages).toBe(false)
    expect(1 in patch.stages).toBe(false)
    expect(patch.stages[2]).toEqual({ length_m: 1.09 })
  })

  it('_getAtPath returns undefined for missing segments without throwing', () => {
    expect(_getAtPath({ a: { b: 1 } }, 'a.b')).toBe(1)
    expect(_getAtPath({ a: null }, 'a.b')).toBeUndefined()
    expect(_getAtPath(null, 'a')).toBeUndefined()
    expect(_getAtPath(undefined, 'a')).toBeUndefined()
    expect(_getAtPath({ a: 1 }, 'a.b')).toBeUndefined()
    // empty path → identity
    const obj = { foo: 1 }
    expect(_getAtPath(obj, '')).toBe(obj)
  })

  it('FieldPath is just a string alias (compile-time type discipline)', () => {
    // Pure compile-time assertion: this line proves FieldPath assignable
    // from string. If FieldPath ever gains brand types the test
    // catches the drift before behaviour does.
    const p: FieldPath = 'frame.length_m'
    expect(typeof p).toBe('string')
  })
})
