// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s4_cruise.spec.ts
//
// J-PARTS.S4 — cruise / wing-body archetype (AR-3) coverage
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S4).
//
// AR-3 (tomahawk, storm_shadow, exocet, lrasm, …) carry mid-body cruise wings
// plus a family-specific intake/turbofan signature. The wings flow through the
// same `addFinSet` overlay path as fins, but a cruise wing wants a flatter
// detail than a round tail conduit — so mid-body fins route to `greebles/wing_spar`.
// This locks: (1) the build never throws with the cruise signature active,
// (2) wings are overlay-tagged with wing_spar (silhouette stays spec-owned,
// Rule #85), (3) tail fins keep the round conduit.

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket } from '../buildRocket'
import type { SlotMeta } from '../applyParts'
import type { RocketSpec } from '@/types/rocket'

function slotsOf(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

const finSet = () => ({
  count: 2,
  root_chord_m: 0.3,
  tip_chord_m: 0.12,
  span_m: 0.25,
  sweep_deg: 25,
  thickness_m: 0.012,
  position_from_tail_m: 0.55,
  roll_phase_rad: 0,
})

/** A Tomahawk-like cruise spec: low-set body, mid wings, small tail fins. The
 *  id triggers `addTomahawkSignatureParts` (intake scoop + turbofan exhaust). */
function makeCruiseSpec(): RocketSpec {
  return {
    id: 'tomahawk_lite',
    name: 'Cruise',
    mass_dry_kg: 1200,
    propellant_mass_kg: 600,
    cg_dry_body_m: [3.0, 0, 0],
    cg_propellant_body_m: [3.2, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.52,
    ref_length_m: 6.0,
    ref_area_m2: Math.PI * 0.26 ** 2,
    nozzle_exit_area_m2: 0.05,
    wall_thickness_m: 0.004,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.6, base_radius_m: 0.26 },
    body: { length_m: 5.4, radius_m: 0.26 },
    tailFins: { ...finSet(), count: 4, root_chord_m: 0.4, span_m: 0.2, position_from_tail_m: 0.2 },
    canardFins: null,
    midBodyFins: finSet(),
    motor: {
      case_length_m: 2.0,
      case_radius_m: 0.26,
      exit_radius_m: 0.12,
      throat_radius_m: 0.05,
      length_m: 0.3,
    },
  }
}

describe('buildRocket — J-PARTS.S4 cruise / wing-body (AR-3)', () => {
  it('builds the cruise signature from reusable intake/fairing part anchors', () => {
    expect(() => buildRocket(makeCruiseSpec())).not.toThrow()
    const { group } = buildRocket(makeCruiseSpec())
    const slots = slotsOf(group)
    expect(slots.some((s) => s.partId === 'intake_scoop')).toBe(true)
    expect(slots.filter((s) => s.partId === 'wing_root_fairing')).toHaveLength(2)
  })

  it('routes mid-body cruise wings to the flat wing_spar overlay (Rule #85)', () => {
    const { group } = buildRocket(makeCruiseSpec())
    const wings = slotsOf(group).filter((s) => s.slot === 'midBodyFins')
    expect(wings.length).toBe(2) // 2 cruise wings
    for (const w of wings) {
      expect(w.mode).toBe('overlay') // wing shape stays spec-owned
      expect(w.category).toBe('greebles')
      expect(w.partId).toBe('wing_spar') // flat strip, not the round conduit
      expect(w.axialLength).toBe(0.3) // wing root chord
    }
  })

  it('keeps the round fin_conduit on tail fins (distinct from wings)', () => {
    const { group } = buildRocket(makeCruiseSpec())
    const tail = slotsOf(group).filter((s) => s.slot === 'tailFins')
    expect(tail.length).toBe(4)
    for (const t of tail) {
      expect(t.partId).toBe('fin_conduit')
    }
  })
})
