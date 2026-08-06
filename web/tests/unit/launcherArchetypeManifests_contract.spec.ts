// SPDX-License-Identifier: Apache-2.0
// web/tests/unit/launcherArchetypeManifests_contract.spec.ts
//
// J-LPL Phase 2 — contract tests for the per-archetype manifest
// integration. This is the TypeScript-side mirror of the
// `web/blender/launchers/<archetype>.py` authoring scripts: nine
// non-free-body archetypes ship EXACTLY five parts each (one host /
// one primary / two hardware / one detail), and `free_body` is
// intentionally empty.
//
// These tests do NOT load any GLBs — they exercise the manifest
// SSOT only. The runtime load-or-fallback contract is exercised
// separately by `launcherPartsLibrary_contract.spec.ts` (untouched
// by this Phase-2 module per task constraint).
//
// Coverage badge (`ARCHETYPE_MANIFEST_COVERAGE`) is the declarative
// "9 of 10 archetypes have a non-empty manifest; free_body is
// intentionally empty" assertion the test (f) pins.

import { describe, expect, it } from 'vitest'

import {
  ARCHETYPE_MANIFEST_COVERAGE,
  ARCHETYPE_MANIFESTS,
  getArchetypeManifest,
  type LauncherArchetypeManifest,
  type LauncherManifestRole,
} from '@/composers/launcherArchetypeManifests'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

// ---------------------------------------------------------------------------
// (a) every LauncherArchetype in LAUNCHER_ARCHETYPES has a manifest entry
// ---------------------------------------------------------------------------

describe('launcherArchetypeManifests :: SSOT coverage', () => {
  it('every LauncherArchetype in LAUNCHER_ARCHETYPES has a manifest entry', () => {
    for (const archetype of LAUNCHER_ARCHETYPES) {
      // Must not throw — accessor is total over the enum.
      const fetch = () => getArchetypeManifest(archetype)
      expect(fetch).not.toThrow()

      const manifest: LauncherArchetypeManifest = fetch()
      expect(manifest).toBeDefined()
      expect(manifest.archetype).toBe(archetype)
      // Defensive: the frozen record must agree with the accessor.
      expect(manifest).toBe(ARCHETYPE_MANIFESTS[archetype])
    }
  })
})

// ---------------------------------------------------------------------------
// (b) free_body manifest is empty
// ---------------------------------------------------------------------------

describe('launcherArchetypeManifests :: free_body is intentionally empty', () => {
  it('free_body manifest is empty (no host, no parts)', () => {
    const m = getArchetypeManifest('free_body')
    expect(m.host).toBeNull()
    expect(m.parts.length).toBe(0)
  })
})

// ---------------------------------------------------------------------------
// (c) + (d) + (e) per non-free-body archetype shape contract
// ---------------------------------------------------------------------------

const NON_FREE_BODY: LauncherArchetype[] = LAUNCHER_ARCHETYPES.filter(
  (a) => a !== 'free_body',
)

describe('launcherArchetypeManifests :: per-archetype shape contract', () => {
  it('the 9 non-free-body archetypes are present', () => {
    expect(NON_FREE_BODY.length).toBe(9)
  })

  for (const archetype of NON_FREE_BODY) {
    describe(`archetype = ${archetype}`, () => {
      const m = getArchetypeManifest(archetype)

      // (c) each non-free-body manifest has exactly 5 parts
      it('has exactly 5 parts', () => {
        expect(m.parts.length).toBe(5)
      })

      // (d) each non-free-body manifest has exactly one 'host', one
      //     'primary', two 'hardware', one 'detail'
      it("has one 'host', one 'primary', two 'hardware', one 'detail'", () => {
        const counts: Record<LauncherManifestRole, number> = {
          host: 0,
          primary: 0,
          hardware: 0,
          detail: 0,
        }
        for (const p of m.parts) counts[p.role] += 1
        expect(counts).toEqual({
          host: 1,
          primary: 1,
          hardware: 2,
          detail: 1,
        })
      })

      // (d-extra) host pointer mirrors the host-role part (sanity:
      // applyLauncherParts.ts will consume `manifest.host` directly).
      it("manifest.host mirrors the host-role part", () => {
        const hostPart = m.parts.find((p) => p.role === 'host')
        expect(hostPart).toBeDefined()
        expect(m.host).toEqual({
          category: hostPart!.category,
          id: hostPart!.id,
        })
      })

      // (e) every part id is unique within its archetype
      it('every part id is unique within its archetype', () => {
        const ids = m.parts.map((p) => p.id)
        const unique = new Set(ids)
        expect(unique.size).toBe(ids.length)
      })
    })
  }
})

// ---------------------------------------------------------------------------
// (f) ARCHETYPE_MANIFEST_COVERAGE matches reality
// ---------------------------------------------------------------------------

describe('launcherArchetypeManifests :: coverage badge', () => {
  it('ARCHETYPE_MANIFEST_COVERAGE.authored === 9 (non-empty manifests)', () => {
    expect(ARCHETYPE_MANIFEST_COVERAGE.authored).toBe(9)
    // Cross-check the badge against the actual non-empty manifests.
    const nonEmpty = LAUNCHER_ARCHETYPES.filter(
      (a) => getArchetypeManifest(a).parts.length > 0,
    )
    expect(nonEmpty.length).toBe(ARCHETYPE_MANIFEST_COVERAGE.authored)
  })

  it('ARCHETYPE_MANIFEST_COVERAGE.expected === 10 (full SSOT enum)', () => {
    expect(ARCHETYPE_MANIFEST_COVERAGE.expected).toBe(10)
    expect(LAUNCHER_ARCHETYPES.length).toBe(ARCHETYPE_MANIFEST_COVERAGE.expected)
  })
})
