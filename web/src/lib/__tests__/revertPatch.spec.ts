// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.3 — vitest spec for `@/lib/revertPatch::mergeRevertPatch`.
//
// Pure-function helper extracted from `<ModifiedBadge>::revert` so that
// `PageDiffPanel` + `WizardDiffModal` (J-R7.34.4) share the same fix.
// Without the merge, `useVehicleStore.update` would perform a shallow
// `Object.assign` and drop every sibling field — the F11 hazard from
// Rule #15.
//
// Twelve contracts pinned:
//
//   1. flat-key patch passes through verbatim (test #4 stub shape)
//   2. nested patch deep-merges sibling object fields
//   3. multi-level nesting deep-merges all the way to the leaf
//   4. patch null leaf clears the target leaf
//   5. patch undefined leaf preserves the target leaf
//   6. sparse array patch preserves untouched indices
//   7. dense array patch merges per-index
//   8. type mismatch (object → array) — patch wins
//   9. type mismatch (scalar → object) — patch wins (target replaced)
//  10. empty patch → empty top-level result
//  11. deterministic: same inputs → same output (Rule #20)
//  12. pure: does not mutate target nor patch
//
// @req SR-DSN-SANDBOX-DIFF-002 Rule #15 Rule #20 Rule #23
import { describe, expect, it } from 'vitest'
import { mergeRevertPatch } from '@/lib/revertPatch'

describe('mergeRevertPatch — flat / shallow shape', () => {
  it('1. flat-key patch passes through verbatim (stub-handle compatibility)', () => {
    const draft = { name: 'foo', frame: { length_m: 3.0, diameter_m: 0.25 } }
    const patch = { 'frame.length_m': 1.094 }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({ 'frame.length_m': 1.094 })
    expect(out).not.toHaveProperty('frame')
    expect(out).not.toHaveProperty('name')
  })

  it('10. empty patch → empty top-level result (no draft leakage)', () => {
    const draft = { name: 'foo', frame: { length_m: 3.0 } }
    const out = mergeRevertPatch(draft, {})
    expect(out).toEqual({})
  })
})

describe('mergeRevertPatch — nested object deep-merge', () => {
  it('2. nested patch preserves sibling object fields', () => {
    const draft = {
      frame: { length_m: 3.0, diameter_m: 0.25, wallThicknessMm: 4 },
      name: 'unchanged',
    }
    const patch = { frame: { length_m: 1.094 } }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({
      frame: { length_m: 1.094, diameter_m: 0.25, wallThicknessMm: 4 },
    })
    expect(out).not.toHaveProperty('name')
  })

  it('3. multi-level nesting deep-merges all the way to the leaf', () => {
    const draft = {
      stages: [
        {
          name: 'Booster',
          propulsion: {
            solid: { nominal_thrust_N: 9000, isp_s: 240, burn_time_s: 30 },
            kind: 'solid',
          },
        },
        { name: 'Sustainer' },
      ],
    }
    const patch = {
      stages: [
        { propulsion: { solid: { nominal_thrust_N: 5000 } } },
      ],
    }
    const out = mergeRevertPatch(draft, patch)
    expect((out.stages as unknown[])[0]).toEqual({
      name: 'Booster',
      propulsion: {
        solid: { nominal_thrust_N: 5000, isp_s: 240, burn_time_s: 30 },
        kind: 'solid',
      },
    })
    expect((out.stages as unknown[])[1]).toEqual({ name: 'Sustainer' })
  })
})

describe('mergeRevertPatch — null / undefined semantics', () => {
  it('4. patch null leaf clears the target leaf', () => {
    const draft = { thermal: { tpsThicknessMm: 5 } }
    const patch = { thermal: { tpsThicknessMm: null } }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({ thermal: { tpsThicknessMm: null } })
  })

  it('5. patch undefined leaf preserves target leaf (no override)', () => {
    const draft = { thermal: { tpsThicknessMm: 5, enableAblation: true } }
    // Patch with undefined as the leaf value — should not override.
    const patch = { thermal: { tpsThicknessMm: undefined } as Record<string, unknown> }
    const out = mergeRevertPatch(draft, patch)
    expect((out.thermal as Record<string, unknown>).tpsThicknessMm).toBe(5)
    expect((out.thermal as Record<string, unknown>).enableAblation).toBe(true)
  })
})

describe('mergeRevertPatch — array semantics', () => {
  it('6. sparse array patch preserves untouched indices', () => {
    const draft = { stages: [{ name: 'A' }, { name: 'B' }, { name: 'C' }] }
    // Sparse array with only index 1 set (mirrors _buildPatch output).
    const patch: Record<string, unknown> = { stages: [] }
    const arr = patch.stages as unknown[]
    arr[1] = { name: 'B-renamed' }
    const out = mergeRevertPatch(draft, patch)
    expect((out.stages as unknown[])[0]).toEqual({ name: 'A' })
    expect((out.stages as unknown[])[1]).toEqual({ name: 'B-renamed' })
    expect((out.stages as unknown[])[2]).toEqual({ name: 'C' })
  })

  it('7. dense array patch merges per-index', () => {
    const draft = { inertia: [1, 2, 3] }
    const patch = { inertia: [10, 20, 30] }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({ inertia: [10, 20, 30] })
  })
})

describe('mergeRevertPatch — type-mismatch leaves the patch winning', () => {
  it('8. object → array: patch wins, target replaced', () => {
    const draft = { stages: { name: 'old' } }
    const patch = { stages: [{ name: 'new' }] }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({ stages: [{ name: 'new' }] })
  })

  it('9. scalar → object: patch wins, target replaced', () => {
    const draft = { frame: 'legacy-string' }
    const patch = { frame: { length_m: 1.0 } }
    const out = mergeRevertPatch(draft, patch)
    expect(out).toEqual({ frame: { length_m: 1.0 } })
  })
})

describe('mergeRevertPatch — Rule #20 determinism + purity', () => {
  it('11. same inputs → same output (deterministic)', () => {
    const draft = { frame: { length_m: 3.0, diameter_m: 0.25 } }
    const patch = { frame: { length_m: 1.094 } }
    const a = mergeRevertPatch(draft, patch)
    const b = mergeRevertPatch(draft, patch)
    expect(a).toEqual(b)
    expect(JSON.stringify(a)).toBe(JSON.stringify(b))
  })

  it('12. does not mutate target nor patch (pure)', () => {
    const draft = { frame: { length_m: 3.0, diameter_m: 0.25 } }
    const patch = { frame: { length_m: 1.094 } }
    const draftSnapshot = JSON.parse(JSON.stringify(draft))
    const patchSnapshot = JSON.parse(JSON.stringify(patch))
    mergeRevertPatch(draft, patch)
    expect(draft).toEqual(draftSnapshot)
    expect(patch).toEqual(patchSnapshot)
  })
})
