// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_rule85_matrix.spec.ts
//
// J-PARTS.S3 closure — the Rule #85 compatibility matrix
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §6, §7 S3 exit criterion).
//
// `buildRocket` is the single geometry path for every rocket (in-house AR-1/AR-2
// and reference alike), and each slot tag is derived purely from spec fields.
// So proving the invariants across the whole spec space — every nose type, fins
// present/absent, varied dimensions — proves them for every named rocket, no
// matter the id. The matrix asserts the two ways a part could LIE are both
// structurally impossible:
//
//   1. A silhouette swap that doesn't match the spec shape (shape-parametric
//      slots must carry partId === shapeFamily, so isSwapSafe only ever permits
//      a same-family swap; fins are overlay-only and never swap a silhouette).
//   2. A slot pointing at a part the library can't actually serve — the
//      manifest-integrity gate (Rule #68) ties every referenced part id to a
//      real shipped GLB on disk.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket, NOSE_PART_BY_TYPE } from '../buildRocket'
import type { SlotMeta } from '../applyParts'
import type { NoseSpec, RocketSpec } from '@/types/rocket'

const __dirname = dirname(fileURLToPath(import.meta.url))
const MANIFEST_PATH = resolve(
  __dirname,
  '../../../public/data/parts/parts_manifest.json',
)

interface ManifestPart {
  category: string
  id: string
}
function manifestIds(): Set<string> {
  const raw = JSON.parse(readFileSync(MANIFEST_PATH, 'utf-8')) as {
    parts: ManifestPart[]
  }
  return new Set(raw.parts.map((p) => `${p.category}/${p.id}`))
}

function slotsOf(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

function makeSpec(over: Partial<RocketSpec> = {}): RocketSpec {
  return {
    id: 'matrix_rocket',
    name: 'Matrix',
    mass_dry_kg: 100,
    propellant_mass_kg: 50,
    cg_dry_body_m: [0.55, 0, 0],
    cg_propellant_body_m: [0.6, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.2,
    ref_length_m: 1.2,
    ref_area_m2: Math.PI * 0.1 ** 2,
    nozzle_exit_area_m2: 0.01,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.2, base_radius_m: 0.1 },
    body: { length_m: 1.0, radius_m: 0.1 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.5,
      case_radius_m: 0.1,
      exit_radius_m: 0.04,
      throat_radius_m: 0.018,
      length_m: 0.15,
    },
    ...over,
  }
}

const NOSE_TYPES: NoseSpec['type'][] = [
  'ogive',
  'conical',
  'parabolic',
  'haack',
  'hemispherical',
]

const finSet = () => ({
  count: 4,
  root_chord_m: 0.2,
  tip_chord_m: 0.08,
  span_m: 0.12,
  sweep_deg: 20,
  thickness_m: 0.01,
  position_from_tail_m: 0.05,
  roll_phase_rad: 0,
})

describe('Rule #85 matrix — nose silhouette swaps never lie', () => {
  for (const type of NOSE_TYPES) {
    it(`nose '${type}': any swap is family-matched (partId === shapeFamily)`, () => {
      const spec = makeSpec({ nose: { type, length_m: 0.2, base_radius_m: 0.1 } })
      const { group } = buildRocket(spec)
      const nose = slotsOf(group).find((s) => s.slot === 'nose')!
      expect(nose).toBeDefined()
      // The gate the engine checks (isSwapSafe) only fires when these match.
      expect(nose.partId).toBe(nose.shapeFamily)
      // Every mapped family points to a same-family part; this is the gate
      // `isSwapSafe` later enforces before a shape-parametric swap.
      if (NOSE_PART_BY_TYPE[type]) {
        expect(nose.partId).toBe(NOSE_PART_BY_TYPE[type])
      } else {
        expect(nose.partId).toBe(type)
      }
    })
  }
})

describe('Rule #85 matrix — fins are overlay-only (silhouette stays spec-owned)', () => {
  it('every fin slot (tail/canard/mid) is mode=overlay, never a swap', () => {
    const spec = makeSpec({
      tailFins: finSet(),
      canardFins: { ...finSet(), position_from_tail_m: 0.7 },
      midBodyFins: { ...finSet(), position_from_tail_m: 0.45 },
    })
    const { group } = buildRocket(spec)
    const finSlots = slotsOf(group).filter((s) =>
      ['tailFins', 'canardFins', 'midBodyFins'].includes(s.slot),
    )
    expect(finSlots.length).toBe(12) // 4 fins × 3 sets
    for (const s of finSlots) {
      expect(s.mode).toBe('overlay')
      expect(s.category).toBe('greebles')
    }
  })
})

describe('Rule #85 matrix — pure-scale slots carry no family gate', () => {
  it('body + nozzle are unconditional swaps (shape is physically neutral)', () => {
    const { group } = buildRocket(makeSpec())
    const body = slotsOf(group).find((s) => s.slot === 'body')!
    const noz = slotsOf(group).find((s) => s.slot === 'nozzle')!
    expect(body.shapeFamily).toBeUndefined()
    expect(noz.shapeFamily).toBeUndefined()
    expect(body.mode ?? 'swap').toBe('swap')
    expect(noz.mode ?? 'swap').toBe('swap')
  })
})

describe('Rule #85 matrix — manifest integrity (Rule #68)', () => {
  const ids = manifestIds()

  it('every nose family this build references is a shipped part', () => {
    for (const partId of Object.values(NOSE_PART_BY_TYPE)) {
      expect(ids.has(`nosecones/${partId}`)).toBe(true)
    }
  })

  it('every slot buildRocket can request exists on disk (no permanent 404)', () => {
    // Build a fully-featured rocket so all slot kinds are emitted, then assert
    // each referenced `${category}/${partId}` is in the manifest.
    const spec = makeSpec({
      nose: { type: 'hemispherical', length_m: 0.2, base_radius_m: 0.1 },
      tailFins: finSet(),
      midBodyFins: { ...finSet(), position_from_tail_m: 0.45 }, // → wing_spar
    })
    const { group } = buildRocket(spec)
    for (const s of slotsOf(group)) {
      expect(ids.has(`${s.category}/${s.partId}`)).toBe(true)
    }
  })
})
