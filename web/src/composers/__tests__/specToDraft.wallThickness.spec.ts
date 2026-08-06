/**
 * Rule #16 + Rule #14 Gap #1 closure — Catalog wall thickness round-trip.
 *
 * Pre-fix, ``specToDraft.ts`` (Library "Clone" path) hard-coded
 * ``wallThicknessMm: 2.0`` regardless of what the
 * catalog YAML said. A 3 mm-wall catalog rocket arrived in the wizard
 * with a 2 mm wall, the live preview's bending-stiffness verdict
 * disagreed with the catalog, and the eventual sim payload's
 * ``geometry_override.wall_thickness_mm`` shipped 2 mm.
 *
 * Today, the composer reads ``spec.wall_thickness_m`` (populated by the
 * loader from ``geometry.wall_thickness_m`` / ``wall_thickness_mm``).
 * These tests pin the contract:
 *
 *   1. v2 YAML carrying ``wall_thickness_m: 0.003`` →
 *      ``spec.wall_thickness_m === 0.003`` →
 *      ``draft.frame.wallThicknessMm === 3.0``  (clone path)
 *
 *   2. v2 YAML carrying ``wall_thickness_mm: 4.0`` (alias) →
 *      ``spec.wall_thickness_m === 0.004`` →
 *      ``draft.frame.wallThicknessMm === 4.0``  (clone path)
 *
 *   3. v2 YAML with neither field →
 *      ``spec.wall_thickness_m === 0.002`` (loader default) →
 *      ``draft.frame.wallThicknessMm === 2.0``  (legacy bit-exact)
 *
 *   4. v2 YAML with BOTH ``wall_thickness_m`` and ``wall_thickness_mm``
 *      prefers ``wall_thickness_m`` (per the canonical schema contract
 *      in ``shared/schemas/universal_spec_v2.json``).
 *
 * @req SR-DSN-WALL-THICKNESS-WIRE-001 (Rule #16 + Rule #14 Gap #1 closure)
 */
import { describe, expect, it } from 'vitest'

import { parseRocketYaml } from '@/api/rockets'
import { vehicleDraftFromSpec } from '@/composers/specToDraft'

// ──────────────────────────────────────────────────────────────────────
// YAML fixtures — minimal v2 payloads that vary only on wall thickness.
// Everything else mirrors Qabthah1's geometry block so the loader picks
// a deterministic family / fin layout and the assertions stay local to
// the wall-thickness contract.
// ──────────────────────────────────────────────────────────────────────

function yamlForWallThickness(block: string): string {
  return `schema_version:
  major: 2
  minor: 0
meta:
  id: wall_thickness_fixture
  display_name: Wall Thickness Fixture
  family: anti_tank_atgm
geometry:
  length_m: 1.094
  diameter_m: 0.13
  ref_area_m2: 0.013273228961416878
${block}  fin_config_type: X
  fin_location_kind: tail
mass:
  mass_dry_kg: 11.11
  mass_propellant_kg: 1.63
stages:
- stage_id: main
  propellant: solid
`
}

describe('Rule #16 + Rule #14 Gap #1 — catalog wall thickness round-trip', () => {
  describe('Clone path (specToDraft / vehicleDraftFromSpec)', () => {
    it('forwards a 3 mm catalog wall (wall_thickness_m: 0.003) → draft 3.0 mm', () => {
      const yaml = yamlForWallThickness('  wall_thickness_m: 0.003\n')

      const spec = parseRocketYaml(yaml, 'wt_3mm')
      expect(spec.wall_thickness_m).toBeCloseTo(0.003, 9)

      const draft = vehicleDraftFromSpec(spec)
      expect(draft.frame?.wallThicknessMm).toBeCloseTo(3.0, 9)
    })

    it('forwards the millimetre alias (wall_thickness_mm: 4.0) → draft 4.0 mm', () => {
      const yaml = yamlForWallThickness('  wall_thickness_mm: 4.0\n')

      const spec = parseRocketYaml(yaml, 'wt_4mm_alias')
      expect(spec.wall_thickness_m).toBeCloseTo(0.004, 9)

      const draft = vehicleDraftFromSpec(spec)
      expect(draft.frame?.wallThicknessMm).toBeCloseTo(4.0, 9)
    })

    it('falls back to 2.0 mm when the catalog omits the field (legacy bit-exact)', () => {
      const yaml = yamlForWallThickness('')

      const spec = parseRocketYaml(yaml, 'wt_absent')
      expect(spec.wall_thickness_m).toBeCloseTo(0.002, 9)

      const draft = vehicleDraftFromSpec(spec)
      expect(draft.frame?.wallThicknessMm).toBeCloseTo(2.0, 9)
    })

    it('prefers wall_thickness_m when both forms are present (schema contract)', () => {
      // Catalog ships an inconsistent pair. The schema (and our loader)
      // says the SI form wins. If this ever flips, all 30 catalog rockets
      // need a coordinated migration — the test exists to surface that.
      const yaml = yamlForWallThickness(
        '  wall_thickness_m: 0.0035\n  wall_thickness_mm: 9.9\n',
      )

      const spec = parseRocketYaml(yaml, 'wt_both')
      expect(spec.wall_thickness_m).toBeCloseTo(0.0035, 9)

      const draft = vehicleDraftFromSpec(spec)
      expect(draft.frame?.wallThicknessMm).toBeCloseTo(3.5, 9)
    })
  })
})
