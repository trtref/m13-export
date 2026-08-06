// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s5_acs.spec.ts
//
// J-PARTS.S5 — air-to-air + SAM (AR-4/AR-5) ACS thruster band
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S5).
//
// AR-4/AR-5 missiles (aim120, meteor, patriot, sm2/6, agm88) carry an
// attitude-control thruster band around the forward body. It's purely cosmetic
// (not in the FinSpec the C++ physics reads → no Rule #85 risk) and ADDITIVE:
// an invisible anchor carries an overlay tag, so the `greebles/acs_band` part
// mounts there when shipped, and nothing renders when absent (byte-identical).
// This locks the family gate + the anchor/overlay tagging + manifest integrity.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket, isAcsBandFamily, isRamjetDuctFamily } from '../buildRocket'
import type { SlotMeta } from '../applyParts'
import type { RocketSpec } from '@/types/rocket'

const __dirname = dirname(fileURLToPath(import.meta.url))
const MANIFEST_PATH = resolve(__dirname, '../../../public/data/parts/parts_manifest.json')

function slotsOf(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

function makeSpec(id: string): RocketSpec {
  return {
    id,
    name: id,
    mass_dry_kg: 150,
    propellant_mass_kg: 90,
    cg_dry_body_m: [1.5, 0, 0],
    cg_propellant_body_m: [1.6, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.18,
    ref_length_m: 3.6,
    ref_area_m2: Math.PI * 0.09 ** 2,
    nozzle_exit_area_m2: 0.02,
    wall_thickness_m: 0.003,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.4, base_radius_m: 0.09 },
    body: { length_m: 3.2, radius_m: 0.09 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 1.5,
      case_radius_m: 0.09,
      exit_radius_m: 0.06,
      throat_radius_m: 0.03,
      length_m: 0.2,
    },
  }
}

describe('buildRocket — J-PARTS.S5 ACS family gate', () => {
  it('matches AR-4/AR-5 families and not unrelated ones', () => {
    for (const id of ['aim120_amraam_lite', 'meteor_lite', 'patriot_pac3_lite', 'sm6', 'agm88_lite']) {
      expect(isAcsBandFamily(makeSpec(id))).toBe(true)
    }
    for (const id of ['Qabthah1', 'tomahawk_lite', 'Gehad1']) {
      expect(isAcsBandFamily(makeSpec(id))).toBe(false)
    }
  })

  it('matches ramjet/ducted-body families for side duct detail', () => {
    expect(isRamjetDuctFamily(makeSpec('meteor_lite'))).toBe(true)
    expect(isRamjetDuctFamily(makeSpec('asmp_lite'))).toBe(true)
    expect(isRamjetDuctFamily(makeSpec('agm88_lite'))).toBe(false)
  })
})

describe('buildRocket — J-PARTS.S5 ACS band overlay anchor', () => {
  it('adds an acs_band overlay anchor for an AR-4 rocket', () => {
    const { group } = buildRocket(makeSpec('aim120_amraam_lite'))
    const acs = slotsOf(group).filter((s) => s.partId === 'acs_band')
    expect(acs.length).toBe(1)
    const band = acs[0]
    expect(band.mode).toBe('overlay') // additive detail, not a swap
    expect(band.category).toBe('greebles')
    expect(band.radius).toBe(0.09) // wraps to body radius
    // forward body placement: yTail = -(nose 0.4 + body 3.2)/2 = -1.8; band at
    // yTail + body*0.72 = -1.8 + 3.2*0.72 = 0.504
    expect(band.localOffset?.[1]).toBeCloseTo(0.504, 5)
  })

  it('adds a boattail skirt overlay for AR-4/5 rockets', () => {
    const { group } = buildRocket(makeSpec('agm88_lite'))
    const skirts = slotsOf(group).filter((s) => s.partId === 'boattail_skirt')
    expect(skirts.length).toBe(1)
    expect(skirts[0].mode).toBe('overlay')
    expect(skirts[0].category).toBe('nozzles')
  })

  it('adds a ramjet_duct overlay for ducted/ramjet families', () => {
    const { group } = buildRocket(makeSpec('meteor_lite'))
    const ducts = slotsOf(group).filter((s) => s.partId === 'ramjet_duct')
    expect(ducts.length).toBe(1)
    expect(ducts[0].mode).toBe('overlay')
    expect(ducts[0].category).toBe('greebles')
  })

  it('does NOT add an ACS band for a non-AR-4/5 rocket', () => {
    const { group } = buildRocket(makeSpec('Gehad1'))
    expect(slotsOf(group).some((s) => s.partId === 'acs_band')).toBe(false)
  })

  it('the acs_band part is shipped on disk (manifest integrity, Rule #68)', () => {
    const ids = new Set(
      (JSON.parse(readFileSync(MANIFEST_PATH, 'utf-8')).parts as { category: string; id: string }[])
        .map((p) => `${p.category}/${p.id}`),
    )
    for (const id of ['greebles/acs_band', 'greebles/ramjet_duct', 'nozzles/boattail_skirt']) {
      expect(ids.has(id)).toBe(true)
    }
  })
})
