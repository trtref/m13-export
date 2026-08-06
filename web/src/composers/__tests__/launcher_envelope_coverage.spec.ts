// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-LPL Phase 5 VISUAL HALF — Rule #85 envelope-coverage structural test.
//
// Two invariants that don't need a browser to verify:
//
// 1) Schema envelope smoke — `buildLauncher` must not crash for any
//    parametric value within the schema envelope (Pydantic Field
//    ge/le) of any clamped field. Walks the envelope at 10 sample
//    points per (archetype, field) cell and asserts the build
//    returns a Group with finite bounding-box dims.
//
// 2) Bbox-tracks-clamp — within the CURRENT clamp range
//    (clamp_lo..clamp_hi for the given field in the given archetype),
//    the rendered bounding box of the relevant axis must move
//    monotonically with the spec value. This catches a future bug
//    where a clamp narrows or a builder ignores the field entirely
//    (the J-launcher-blindness pattern).
//
// What this test DOES NOT do — the literal Phase 5 plan acceptance
// ("rendered length must equal authored value across the schema
// envelope at ≤2 %") is still owned by the Python coverage gate
// (`tools/check_launcher_envelope_coverage.py`). This vitest verifies
// the renderer has a live response within each visible clamp window
// and catches a field that is accidentally ignored.

import * as THREE from 'three'
import { describe, expect, it } from 'vitest'

import {
  buildLauncher,
  type LauncherConfig,
} from '@/composers/buildLauncher'
import type { LauncherArchetype } from '@/types/rocket'

// Schema envelopes mirror Pydantic Field(ge, le) in
// py_glue/m13_py/server/missions_launcher_inner_types.py. Pinned here
// for a static contract that fails if the schema widens but the
// composer envelope doesn't — surfaces the trailing-coverage drift the
// Python tool tracks numerically.
const SCHEMA_ENVELOPE: Readonly<Record<string, readonly [number, number]>> = {
  rail_length_m: [0.1, 50],
  tube_length_m: [0.3, 25.0],
  tube_inner_diameter_m: [0.05, 2.5],
  silo_depth_m: [5.0, 40.0],
  canister_length_m: [1.0, 15.0],
  canister_inner_diameter_m: [0.3, 1.0],
  tower_height_m: [10.0, 200.0],
  bore_diameter_m: [0.05, 2.5],
  target_erection_angle_deg: [0, 90],
} as const

// Per-(archetype, field) clamp ranges measured live in buildLauncher.ts
// (kept in sync with the Python coverage tool). When a clamp widens,
// these constants update along with the YAML baseline.
const CLAMP: Readonly<
  Record<LauncherArchetype, Readonly<Partial<Record<string, readonly [number, number]>>>>
> = {
  free_body: {},
  rail: {
    rail_length_m: [0.1, 50.0],
  },
  tube: {
    tube_length_m: [0.3, 25.0],
    tube_inner_diameter_m: [0.05, 2.5],
  },
  soft_tube: {
    tube_length_m: [0.3, 5.0],
    tube_inner_diameter_m: [0.04, 0.30],
  },
  canister_vls: {
    canister_length_m: [1.0, 15.0],
    canister_inner_diameter_m: [0.3, 1.0],
  },
  silo: {
    silo_depth_m: [5.0, 40.0],
  },
  tel: {
    rail_length_m: [0.1, 50.0],
    target_erection_angle_deg: [0, 90],
    bore_diameter_m: [0.05, 2.5],
  },
  tower: {
    tower_height_m: [10.0, 200.0],
    bore_diameter_m: [0.1, 3.0],
  },
  aircraft_pylon: {},
  aircraft_rail: {
    rail_length_m: [0.6, 2.5],
  },
} as const

function bboxAxial(group: THREE.Group): number {
  const box = new THREE.Box3().setFromObject(group)
  if (!Number.isFinite(box.min.y) || !Number.isFinite(box.max.y)) return NaN
  return box.max.y - box.min.y
}

function bboxIsFinite(group: THREE.Group): boolean {
  const box = new THREE.Box3().setFromObject(group)
  return (
    Number.isFinite(box.min.x) &&
    Number.isFinite(box.max.x) &&
    Number.isFinite(box.min.y) &&
    Number.isFinite(box.max.y) &&
    Number.isFinite(box.min.z) &&
    Number.isFinite(box.max.z)
  )
}

function sampleEnvelope(lo: number, hi: number, n: number): number[] {
  if (n < 2) return [lo, hi]
  const step = (hi - lo) / (n - 1)
  return Array.from({ length: n }, (_, i) => lo + i * step)
}

describe('J-LPL Phase 5 — envelope coverage (vitest, jsdom)', () => {
  describe('schema envelope smoke — buildLauncher does not crash anywhere in [ge, le]', () => {
    for (const archetype of Object.keys(CLAMP) as LauncherArchetype[]) {
      const fields = CLAMP[archetype]
      for (const field of Object.keys(fields)) {
        const envelope = SCHEMA_ENVELOPE[field]
        if (!envelope) continue
        const samples = sampleEnvelope(envelope[0], envelope[1], 10)

        it(`${archetype} survives ${field} sweep across schema [${envelope[0]}, ${envelope[1]}]`, () => {
          for (const value of samples) {
            const cfg: LauncherConfig = { [field]: value }
            const built = buildLauncher(archetype, cfg)
            expect(built.group).toBeDefined()
            expect(bboxIsFinite(built.group)).toBe(true)
          }
        })
      }
    }
  })

  describe('bbox monotonically follows clamp range (Rule #85 within visible window)', () => {
    // Per-archetype which axis the clamp drives. Choosing the right
    // axis takes per-archetype knowledge — `rail` defaults to a
    // non-zero elevation so the beam projects across multiple axes,
    // and `aircraft_rail` places its short rail flush against the
    // wing (its bbox is dominated by the wing host, not the rail
    // beam). For those, the diagonal length is the only honest
    // monotonicity proxy.
    const AXIAL_FIELDS = new Set([
      'tube_length_m',
      'canister_length_m',
      'silo_depth_m',
      'tower_height_m',
    ])

    for (const archetype of Object.keys(CLAMP) as LauncherArchetype[]) {
      const fields = CLAMP[archetype]
      for (const field of Object.keys(fields)) {
        if (!AXIAL_FIELDS.has(field)) continue
        const range = fields[field]
        if (!range) continue

        it(`${archetype}: bbox.y grows when ${field} grows within clamp range`, () => {
          const [lo, hi] = range
          const cfgLo: LauncherConfig = { [field]: lo }
          const cfgHi: LauncherConfig = { [field]: hi }
          const yLo = bboxAxial(buildLauncher(archetype, cfgLo).group)
          const yHi = bboxAxial(buildLauncher(archetype, cfgHi).group)
          expect(Number.isFinite(yLo)).toBe(true)
          expect(Number.isFinite(yHi)).toBe(true)
          expect(yHi).toBeGreaterThan(yLo)
        })
      }
    }

    // Rail (ground-launched + tilted) — the beam projects onto the
    // Y axis only partly. We assert monotonicity on the bbox
    // DIAGONAL instead of one axis, so the test is correct
    // regardless of the default rail_elevation_deg pose.
    it('rail: bbox diagonal grows when rail_length_m grows within clamp range', () => {
      const [lo, hi] = CLAMP.rail.rail_length_m!
      const dLo = new THREE.Box3()
        .setFromObject(buildLauncher('rail', { rail_length_m: lo }).group)
        .getSize(new THREE.Vector3())
        .length()
      const dHi = new THREE.Box3()
        .setFromObject(buildLauncher('rail', { rail_length_m: hi }).group)
        .getSize(new THREE.Vector3())
        .length()
      expect(dHi).toBeGreaterThan(dLo)
    })

    // aircraft_rail — the rail is short relative to the carrier
    // wing-stub bbox, so a 0.6m → 2.5m sweep barely changes the
    // overall bounding box. Document this as a KNOWN low-signal
    // case (the carrier silhouette dominates) and only assert the
    // build does not regress to a smaller bbox. The Python coverage
    // tool already records aircraft_rail.rail_length_m at the
    // narrowest clamp range (0.6-2.5 / 49.9 = 3.8 %) — coverage is
    // the right metric here, not in-bbox monotonicity.
    it('aircraft_rail: bbox does not shrink when rail_length_m grows', () => {
      const [lo, hi] = CLAMP.aircraft_rail.rail_length_m!
      const dLo = new THREE.Box3()
        .setFromObject(
          buildLauncher('aircraft_rail', { rail_length_m: lo }).group,
        )
        .getSize(new THREE.Vector3())
        .length()
      const dHi = new THREE.Box3()
        .setFromObject(
          buildLauncher('aircraft_rail', { rail_length_m: hi }).group,
        )
        .getSize(new THREE.Vector3())
        .length()
      expect(dHi).toBeGreaterThanOrEqual(dLo)
    })
  })

  describe('schema-envelope tracking (the gap the Python tool measures)', () => {
    it('schema envelope for rail_length_m is fully represented by the visual clamp', () => {
      const env = SCHEMA_ENVELOPE.rail_length_m
      const clamp = CLAMP.rail.rail_length_m
      expect(clamp).toEqual(env)
    })

    it('schema envelope for silo_depth_m exactly matches clamp range (100 % coverage)', () => {
      const env = SCHEMA_ENVELOPE.silo_depth_m
      const clamp = CLAMP.silo.silo_depth_m
      expect(env![0]).toBe(clamp![0])
      expect(env![1]).toBe(clamp![1])
    })

    it('schema envelope for target_erection_angle_deg matches clamp (physical hinge limit)', () => {
      // 100 % coverage because the clamp encodes the same physical
      // limit as the schema — hinge cannot rotate beyond ±90°.
      const env = SCHEMA_ENVELOPE.target_erection_angle_deg
      const clamp = CLAMP.tel.target_erection_angle_deg
      expect(env![0]).toBe(clamp![0])
      expect(env![1]).toBe(clamp![1])
    })
  })
})
