// SPDX-License-Identifier: Apache-2.0
//
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — `vehicleDraftFromSpec`
// is the ONE place in the codebase that writes both `cloneSource` and
// `physicsLineage` atomically (the library-clone arm of the 3-arm
// cross-validator). These tests lock the atomic co-write contract so
// the two fields can never drift apart on the library-clone path.
//
// Companion to:
//   * `useVehicleStore_v3_to_v4_migration.spec.ts` — localStorage
//     legacy-record derivation
//   * `useVehicleStore_lineage_event.spec.ts` — cross-tab publisher
//
// @req SR-DSN-CATALOG-PROP-002 J-CLONESOURCE-SEMANTIC-SPLIT
import { describe, expect, it } from 'vitest'
import type { RocketSpec } from '@/types/rocket'
import { vehicleDraftFromSpec } from '../specToDraft'

function makeSpec(overrides: Partial<RocketSpec> = {}): RocketSpec {
  const ref_diameter_m = 0.13
  const ref_length_m = 1.094
  const ref_area_m2 = Math.PI * (ref_diameter_m / 2) ** 2
  return {
    id: 'qabthah1',
    name: 'Qabthah1',
    mass_dry_kg: 11.11,
    propellant_mass_kg: 1.63,
    cg_dry_body_m: [0.5684, 0, 0],
    cg_propellant_body_m: [0.5972, 0, 0],
    inertia_dry_kgm2: [0.0356, 1.0789, 1.0779],
    inertia_full_kgm2: [0.0389, 1.1651, 1.166],
    ref_diameter_m,
    ref_length_m,
    ref_area_m2,
    nozzle_exit_area_m2: 0.0008,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.1, base_radius_m: ref_diameter_m / 2 },
    body: { length_m: 0.99, radius_m: ref_diameter_m / 2 },
    tailFins: {
      count: 4,
      root_chord_m: 0.05,
      tip_chord_m: 0.025,
      span_m: 0.1,
      sweep_deg: 30,
      thickness_m: 0.003,
      position_from_tail_m: 0.05,
      roll_phase_rad: Math.PI / 4,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.4,
      case_radius_m: 0.06,
      exit_radius_m: 0.016,
      throat_radius_m: 0.007,
      length_m: 0.08,
    },
    ...overrides,
  }
}

describe('vehicleDraftFromSpec — atomic cloneSource + physicsLineage co-write', () => {
  it('writes BOTH fields with EQUAL representative id (library-clone arm)', () => {
    // The library-clone arm of the cross-validator (Workstream B):
    //   kind='library-clone' MUST have source='clone' AND
    //   cloneSource === physicsLineage.representativeId.
    // `vehicleDraftFromSpec` is the only writer that satisfies this
    // arm; any drift here would fail the cross-validator on the very
    // next PATCH.
    const draft = vehicleDraftFromSpec(makeSpec({ id: 'aim9_lite', name: 'AIM-9 Lite' }))
    expect(draft.source).toBe('clone')
    expect(draft.cloneSource).toBe('aim9_lite')
    expect(draft.physicsLineage.kind).toBe('library-clone')
    expect(draft.physicsLineage.representativeId).toBe('aim9_lite')
    // Equality is the load-bearing assertion — the validator refuses
    // any draft where these diverge.
    expect(draft.physicsLineage.representativeId).toBe(draft.cloneSource)
  })

  it('stamps physicsLineage.recordedAt with an ISO-8601 timestamp at clone time', () => {
    const before = new Date().toISOString()
    const draft = vehicleDraftFromSpec(makeSpec())
    const after = new Date().toISOString()
    expect(typeof draft.physicsLineage.recordedAt).toBe('string')
    // Sandwich check — the recordedAt timestamp falls within the test
    // execution window. Anchors the lineage to the moment of the
    // clone (the audit chain needs a wall-clock timestamp for the
    // signed envelope, not the ID alone).
    expect(draft.physicsLineage.recordedAt >= before).toBe(true)
    expect(draft.physicsLineage.recordedAt <= after).toBe(true)
  })

  it('is bit-equal across two calls on the same spec (modulo recordedAt) — Rule #20 determinism', () => {
    // Determinism guard: the only non-deterministic field is
    // `recordedAt` (wall-clock). Every other field — including the
    // lineage `kind` + `representativeId` — must be identical so two
    // operators cloning the same library rocket land on identical
    // drafts.
    const spec = makeSpec({ id: 'tomahawk_lite' })
    const a = vehicleDraftFromSpec(spec)
    const b = vehicleDraftFromSpec(spec)
    expect(a.cloneSource).toBe(b.cloneSource)
    expect(a.physicsLineage.kind).toBe(b.physicsLineage.kind)
    expect(a.physicsLineage.representativeId).toBe(
      b.physicsLineage.representativeId,
    )
    expect(a.source).toBe(b.source)
  })

  it('preserves every catalog aerodynamic semantic represented by the draft', () => {
    const draft = vehicleDraftFromSpec(
      makeSpec({
        _v2: {
          schema_version: { major: 2, minor: 1 },
          aero: {
            reference_diameter_m: 0.1,
            damping_units: 'per_degree',
            sideslip_angle_policy: 'axial_yaw_plane',
            ca_angle_policy: 'pitch_plane_alpha',
            enable_high_mach_corrections: false,
          },
        },
      }),
    )

    expect(draft.aerodynamics?.referenceDiameterM).toBe(0.1)
    expect(draft.aerodynamics?.dampingUnits).toBe('per_degree')
    expect(draft.aerodynamics?.sideslipAnglePolicy).toBe('axial_yaw_plane')
    expect(draft.aerodynamics?.caAnglePolicy).toBe('pitch_plane_alpha')
    expect(draft.aerodynamics?.enableHighMachCorrections).toBe(false)
  })
})
