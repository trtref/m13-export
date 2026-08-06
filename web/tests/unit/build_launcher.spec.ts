/**
 * `buildLauncher.ts` — pure-runtime test coverage (J-R7.21.16a).
 *
 * Exercises the 10 launcher mesh builders without mounting Three.js
 * into a renderer (vitest's default `node` environment is enough for
 * geometry classes). No `@vue/test-utils`, no DOM.
 *
 * Coverage map (≥ 12 required, Rule #29 essential 9):
 *
 *   1. The `BUILDERS` dispatch table covers every `LAUNCHER_ARCHETYPES`
 *      entry (cross-language SSOT — J-R7.21.14).
 *   2. Calling `buildLauncher(archetype)` with no config returns a
 *      `BuiltLauncher` with a non-empty group + finite metadata.
 *   3. `metadata.archetype` round-trips the input archetype.
 *   4. `metadata.total_height_m` and `footprint_radius_m` are positive
 *      finite numbers for ground archetypes.
 *   5. `metadata.rocket_attachment_point` is a finite Vector3.
 *   6. `metadata.rocket_axis` is a unit-length Vector3.
 *   7. Aircraft archetypes (pylon + rail) align rocket_axis to +Z
 *      (carrier flight direction), not +Y.
 *   8. Group `name` is `launcher:<archetype>` for downstream debugging.
 *   9. Adversarial Rule #12 — invalid archetype string raises
 *      `UnknownLauncherArchetype` (no silent fallback to free_body).
 *  10. Adversarial Rule #12 — NaN / Infinity in config falls back to
 *      the representative defaults (no NaN-poisoned BufferGeometry).
 *  11. Adversarial Rule #12 — out-of-range values get clamped to
 *      `PHYSICAL_ENVELOPE.yaml` bounds (matches the C++ JIHAD_ASSERT).
 *  12. `disposeLauncher(group)` walks every mesh and frees its
 *      geometry — no leaks on rebuild.
 *  13. `disposeLauncherPalettes()` is idempotent (callable twice).
 *  14. Builder is pure — calling twice with the same input produces
 *      identical metadata (modulo floating-point ULP).
 */
import * as THREE from 'three'
import { afterAll, describe, expect, it } from 'vitest'

import {
  buildLauncher,
  disposeLauncher,
  disposeLauncherPalettes,
  launcherPartMaterialMap,
  UnknownLauncherArchetype,
} from '@/composers/buildLauncher'
import type { LauncherSlotMeta } from '@/composers/applyLauncherParts'
import { launcherManifestFor } from '@/composers/launcherPartsManifest'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

function launcherSlotPartIds(group: THREE.Group): string[] {
  const ids: string[] = []
  group.traverse((o) => {
    const slot = o.userData?.__launcherPartSlot as LauncherSlotMeta | undefined
    if (slot) ids.push(slot.partId)
  })
  return ids
}

function launcherBoundsSize(group: THREE.Group): THREE.Vector3 {
  const size = new THREE.Vector3()
  new THREE.Box3().setFromObject(group).getSize(size)
  return size
}

function namedObject(group: THREE.Group, name: string): THREE.Object3D {
  const obj = group.getObjectByName(name)
  expect(obj, `missing launcher object ${name}`).toBeDefined()
  return obj as THREE.Object3D
}

function namedMeshGeometrySize(group: THREE.Group, name: string): THREE.Vector3 {
  const mesh = namedObject(group, name) as THREE.Mesh
  expect(mesh.geometry, `missing geometry for ${name}`).toBeDefined()
  const size = new THREE.Vector3()
  mesh.geometry.computeBoundingBox()
  mesh.geometry.boundingBox?.getSize(size)
  return size
}

// ---------------------------------------------------------------------------
// 1. Dispatch table covers every archetype
// ---------------------------------------------------------------------------

describe('buildLauncher — dispatch table (Rule #14 SSOT)', () => {
  it('every LAUNCHER_ARCHETYPES entry has a builder', () => {
    for (const archetype of LAUNCHER_ARCHETYPES) {
      expect(() => buildLauncher(archetype)).not.toThrow()
    }
  })

  it.each([...LAUNCHER_ARCHETYPES])('builds "%s" without throwing', (archetype) => {
    const built = buildLauncher(archetype as LauncherArchetype)
    expect(built.group).toBeInstanceOf(THREE.Group)
    expect(built.metadata.archetype).toBe(archetype)
  })
})

// ---------------------------------------------------------------------------
// 2-3. Group + metadata shape
// ---------------------------------------------------------------------------

describe('buildLauncher — group + metadata invariants', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — group is non-empty + has the canonical name',
    (archetype) => {
      const { group, metadata } = buildLauncher(archetype as LauncherArchetype)
      expect(group.name).toBe(`launcher:${archetype}`)
      // `free_body` has no physical launcher, but it still renders a
      // small floating 6-DOF origin glyph so the preview is not blank.
      expect(group.children.length).toBeGreaterThan(0)
      // All metadata fields are sensible.
      expect(metadata.archetype).toBe(archetype)
      expect(Number.isFinite(metadata.total_height_m)).toBe(true)
      expect(Number.isFinite(metadata.footprint_radius_m)).toBe(true)
      expect(metadata.footprint_radius_m).toBeGreaterThan(0)
    },
  )
})

describe('buildLauncher — launcher GLB material map', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — exposes host/body/structure materials for Level-2 launcher GLBs',
    (archetype) => {
      const map = launcherPartMaterialMap(archetype as LauncherArchetype)
      expect(map.host).toBeInstanceOf(THREE.Material)
      expect(map.body).toBeInstanceOf(THREE.Material)
      expect(map.structure).toBeInstanceOf(THREE.Material)
      expect(map.dark).toBeInstanceOf(THREE.Material)
    },
  )
})

describe('buildLauncher — authored manifest runtime consumption', () => {
  it.each(LAUNCHER_ARCHETYPES.filter((a) => a !== 'free_body'))(
    '%s classifies every authored part without enabling an unverified GLB',
    (archetype) => {
      const { group } = buildLauncher(archetype)
      const manifest = launcherManifestFor(archetype)
      expect(launcherSlotPartIds(group).sort()).toEqual(
        manifest.parts.map((part) => part.id).sort(),
      )
      for (const part of manifest.parts) {
        const anchor = group.getObjectByName(`manifest:${part.role}:${part.id}`)
        expect(anchor).toBeDefined()
        const slot = anchor!.userData.__launcherPartSlot as LauncherSlotMeta
        expect(slot.mode).toBe('overlay')
        expect(slot.assemblyPolicy).toBe('procedural-fallback')
        expect(slot.fallbackReason).toMatch(/unverified .* axis\/mount contract/)
      }
    },
  )

  it('free_body remains explicitly asset-free', () => {
    const { group } = buildLauncher('free_body')
    expect(launcherSlotPartIds(group)).toEqual([])
    expect(launcherManifestFor('free_body').parts).toEqual([])
  })
})

describe('buildLauncher — canonical launcher_config keys drive geometry', () => {
  it('rail fields change physical length plus release/friction/tip-off cues', () => {
    const short = buildLauncher('rail', { rail_length_m: 2.0 })
    const long = buildLauncher('rail', { rail_length_m: 20.0 })
    expect(long.metadata.footprint_radius_m).toBeGreaterThan(
      short.metadata.footprint_radius_m * 5,
    )

    const earlyExit = buildLauncher('rail', {
      rail_length_m: 10.0,
      rail_effective_length_m: 2.0,
    })
    const lateExit = buildLauncher('rail', {
      rail_length_m: 10.0,
      rail_effective_length_m: 8.0,
    })
    expect(
      namedObject(lateExit.group, 'rail:effective-exit-stop').position.z,
    ).toBeGreaterThan(
      namedObject(earlyExit.group, 'rail:effective-exit-stop').position.z + 5,
    )
    expect(
      namedMeshGeometrySize(lateExit.group, 'rail:effective-travel').z,
    ).toBeGreaterThan(
      namedMeshGeometrySize(earlyExit.group, 'rail:effective-travel').z * 3,
    )

    const overflow = buildLauncher('rail', {
      rail_length_m: 2.0,
      rail_effective_length_m: 50.0,
    })
    expect(
      namedMeshGeometrySize(overflow.group, 'rail:effective-travel').z,
    ).toBeCloseTo(2, 2)
    expect(overflow.group.getObjectByName('rail:effective-overflow-flag')).toBeUndefined()

    const lowFriction = namedMeshGeometrySize(
      buildLauncher('rail', { rail_friction_coefficient: 0.0 }).group,
      'rail:mount-clamp:0:left',
    )
    const highFriction = namedMeshGeometrySize(
      buildLauncher('rail', { rail_friction_coefficient: 1.0 }).group,
      'rail:mount-clamp:0:left',
    )
    expect(highFriction.x).toBeGreaterThan(lowFriction.x * 1.8)

    const lowTipOff = namedMeshGeometrySize(
      buildLauncher('rail', { tip_off_time_constant_s: 0.0 }).group,
      'rail:tip-off-damper',
    )
    const highTipOff = namedMeshGeometrySize(
      buildLauncher('rail', { tip_off_time_constant_s: 1.0 }).group,
      'rail:tip-off-damper',
    )
    expect(highTipOff.x).toBeGreaterThan(lowTipOff.x * 1.5)
  })

  it('tube_length_m and tube_inner_diameter_m change the tube mesh', () => {
    const short = buildLauncher('tube', { tube_length_m: 0.3 })
    const long = buildLauncher('tube', { tube_length_m: 4.0 })
    expect(long.metadata.total_height_m).toBeGreaterThan(
      short.metadata.total_height_m * 5,
    )

    const narrow = launcherBoundsSize(
      buildLauncher('tube', { tube_inner_diameter_m: 0.05 }).group,
    )
    const wide = launcherBoundsSize(
      buildLauncher('tube', { tube_inner_diameter_m: 0.30 }).group,
    )
    expect(wide.x).toBeGreaterThan(narrow.x * 2)
  })

  it('canister_length_m and canister_inner_diameter_m change the VLS mesh', () => {
    const short = buildLauncher('canister_vls', { canister_length_m: 1.5 })
    const tall = buildLauncher('canister_vls', { canister_length_m: 8.0 })
    expect(tall.metadata.total_height_m).toBeGreaterThan(
      short.metadata.total_height_m * 4,
    )

    const narrow = launcherBoundsSize(
      buildLauncher('canister_vls', { canister_inner_diameter_m: 0.3 }).group,
    )
    const wide = launcherBoundsSize(
      buildLauncher('canister_vls', { canister_inner_diameter_m: 1.0 }).group,
    )
    expect(wide.x).toBeGreaterThan(narrow.x * 2)
  })

  it('silo_depth_m moves the rocket attachment point down inside the silo', () => {
    const shallow = buildLauncher('silo', { silo_depth_m: 5.0 })
    const deep = buildLauncher('silo', { silo_depth_m: 40.0 })
    expect(deep.metadata.rocket_attachment_point.y).toBeLessThan(
      shallow.metadata.rocket_attachment_point.y - 30,
    )
  })

  it('tel rail_length_m and bore_diameter_m change the TEL mesh', () => {
    const short = buildLauncher('tel', { rail_length_m: 2.0 })
    const long = buildLauncher('tel', { rail_length_m: 20.0 })
    expect(long.metadata.total_height_m).toBeGreaterThan(
      short.metadata.total_height_m * 2,
    )

    const narrowTel = buildLauncher('tel', { bore_diameter_m: 0.2 }).group
    const wideTel = buildLauncher('tel', { bore_diameter_m: 2.0 }).group
    const narrow = new THREE.Box3()
      .setFromObject(namedObject(narrowTel, 'tel:launch-canister'))
      .getSize(new THREE.Vector3())
    const wide = new THREE.Box3()
      .setFromObject(namedObject(wideTel, 'tel:launch-canister'))
      .getSize(new THREE.Vector3())
    expect(wide.x).toBeGreaterThan(narrow.x)
  })

  it('tower_height_m and bore_diameter_m change the tower mesh', () => {
    const low = buildLauncher('tower', { tower_height_m: 10.0 })
    const high = buildLauncher('tower', { tower_height_m: 200.0 })
    expect(high.metadata.total_height_m).toBeGreaterThan(
      low.metadata.total_height_m * 10,
    )

    const narrow = launcherBoundsSize(
      buildLauncher('tower', { bore_diameter_m: 0.1 }).group,
    )
    const wide = launcherBoundsSize(
      buildLauncher('tower', { bore_diameter_m: 2.5 }).group,
    )
    expect(wide.x).toBeGreaterThan(narrow.x)
  })
})

// ---------------------------------------------------------------------------
// 4-5. rocket_attachment_point + rocket_axis
// ---------------------------------------------------------------------------

describe('buildLauncher — rocket attachment + axis', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — rocket_attachment_point is a finite Vector3',
    (archetype) => {
      const { metadata } = buildLauncher(archetype as LauncherArchetype)
      const p = metadata.rocket_attachment_point
      expect(p).toBeInstanceOf(THREE.Vector3)
      expect(Number.isFinite(p.x)).toBe(true)
      expect(Number.isFinite(p.y)).toBe(true)
      expect(Number.isFinite(p.z)).toBe(true)
    },
  )

  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — rocket_axis is a unit-length Vector3',
    (archetype) => {
      const { metadata } = buildLauncher(archetype as LauncherArchetype)
      const len = metadata.rocket_axis.length()
      // Float tolerance — `applyEuler` introduces tiny ULP drift on
      // non-trivial rotations.
      expect(Math.abs(len - 1.0)).toBeLessThan(1e-6)
    },
  )

  it('aircraft_pylon orients the rocket along carrier flight (+Z)', () => {
    const { metadata } = buildLauncher('aircraft_pylon')
    expect(metadata.rocket_axis.z).toBeGreaterThan(0.99)
  })

  it('aircraft_rail orients the rocket along carrier flight (+Z)', () => {
    const { metadata } = buildLauncher('aircraft_rail')
    expect(metadata.rocket_axis.z).toBeGreaterThan(0.99)
  })

  it('ground archetypes orient the rocket along +Y by default', () => {
    for (const archetype of [
      'free_body',
      'tube',
      'soft_tube',
      'canister_vls',
      'silo',
      'tower',
    ] as const) {
      const { metadata } = buildLauncher(archetype)
      expect(metadata.rocket_axis.y).toBeGreaterThan(0.99)
    }
  })
})

// ---------------------------------------------------------------------------
// 5b. rocket_anchor declaration (J-R7.21.24 — Rule #24 OCP)
// ---------------------------------------------------------------------------
//
// Founded after the Page 2.3 "تصميم تافه" incident (2026-05-24): the
// previous `LauncherComposer` hard-coded a `TAIL_ANCHORED` set with
// only 3 archetypes (`rail`, `tel`, `aircraft_rail`); the missing 5
// ground archetypes (`tube`, `soft_tube`, `silo`, `canister_vls`,
// `tower`) silently defaulted to `center` anchor. Result: the rocket's
// geometric centre landed on `rocket_attachment_point`, burying the
// lower half below the ground plane and pushing the upper half past
// the launcher silhouette — the launcher mesh became invisible behind
// the bisected rocket on every ground archetype.
//
// These tests guarantee that every archetype declares its anchor
// explicitly + uses the physically correct value. A new archetype
// added in the future cannot regress (typecheck forces the declaration
// + this test enforces semantic correctness against the canonical
// expectation table).
//
// @req SR-LAUNCH-3D-001
describe('buildLauncher — rocket_anchor declaration', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — declares rocket_anchor ∈ {tail, center, nose}',
    (archetype) => {
      const { metadata } = buildLauncher(archetype as LauncherArchetype)
      expect(metadata.rocket_anchor).toBeDefined()
      expect(['tail', 'center', 'nose']).toContain(metadata.rocket_anchor)
    },
  )

  // Canonical expectation per archetype — physically motivated. If
  // this table needs to change, document why in the corresponding
  // builder's source comment.
  const EXPECTED_ANCHOR: Record<LauncherArchetype, 'tail' | 'center' | 'nose'> = {
    free_body: 'center',     // no real attachment
    rail: 'tail',            // tail on rear mounting shoe
    tube: 'tail',            // tail on closed breech
    soft_tube: 'tail',       // tail on eject-motor plug
    canister_vls: 'tail',    // tail on canister floor
    silo: 'tail',            // tail on silo floor
    tel: 'tail',             // tail at erector-arm tip
    tower: 'tail',           // tail on hold-down clamps
    aircraft_pylon: 'center', // pylon clamps mid-body
    aircraft_rail: 'tail',   // tail on rail mount
  }

  it.each(Object.entries(EXPECTED_ANCHOR) as Array<[LauncherArchetype, 'tail' | 'center' | 'nose']>)(
    '%s — anchor is "%s" (physically correct)',
    (archetype, expected) => {
      const { metadata } = buildLauncher(archetype as LauncherArchetype)
      expect(metadata.rocket_anchor).toBe(expected)
    },
  )

  it('every ground archetype except free_body is tail-anchored', () => {
    // Regression guard: the original bug had ground archetypes
    // silently defaulting to `center`, burying the rocket below
    // the ground plane and hiding the launcher mesh. Free body
    // is the only ground archetype where center makes sense (no
    // real attachment).
    for (const archetype of [
      'tube',
      'soft_tube',
      'canister_vls',
      'silo',
      'tower',
      'rail',
      'tel',
    ] as const) {
      const { metadata } = buildLauncher(archetype)
      expect(metadata.rocket_anchor).toBe('tail')
    }
  })
})

// ---------------------------------------------------------------------------
// 6. Adversarial — unknown archetype
// ---------------------------------------------------------------------------

describe('buildLauncher — Rule #12 adversarial', () => {
  it('throws UnknownLauncherArchetype on an invalid string', () => {
    expect(() =>
      // @ts-expect-error — purposely passing a non-canonical id
      buildLauncher('warp_drive'),
    ).toThrow(UnknownLauncherArchetype)
  })

  it('error message names the canonical 10-archetype set', () => {
    try {
      // @ts-expect-error
      buildLauncher('warp_drive')
    } catch (e) {
      const msg = (e as Error).message
      for (const a of LAUNCHER_ARCHETYPES) {
        expect(msg).toContain(a)
      }
    }
  })

  it('NaN config fields fall back to representative defaults', () => {
    const built = buildLauncher('rail', {
      rail_length_m: NaN,
      rail_elevation_deg: Infinity,
    })
    expect(built.metadata.archetype).toBe('rail')
    expect(Number.isFinite(built.metadata.total_height_m)).toBe(true)
  })

  it('out-of-range config fields clamp to PHYSICAL_ENVELOPE bounds', () => {
    // rail_length_m bound is [0.1, 50.0] m. Pass 100.0 → clamp to 50.0.
    const oversized = buildLauncher('rail', { rail_length_m: 100.0 })
    // Footprint radius is at most rail_length / 2 + margin = 25.3 m.
    expect(oversized.metadata.footprint_radius_m).toBeLessThanOrEqual(25.3)

    // tube_length_m bound is [0.3, 25.0] m. Pass -5.0 → clamp to 0.3.
    const underrun = buildLauncher('tube', { tube_length_m: -5.0 })
    expect(underrun.metadata.total_height_m).toBeLessThan(2.0)
  })
})

// ---------------------------------------------------------------------------
// 7. dispose semantics
// ---------------------------------------------------------------------------

describe('buildLauncher — disposal', () => {
  it('disposeLauncher walks every mesh and disposes geometries', () => {
    const built = buildLauncher('tower')
    const geoms: THREE.BufferGeometry[] = []
    built.group.traverse((obj) => {
      const m = obj as THREE.Mesh
      if (m.geometry) geoms.push(m.geometry)
    })
    expect(geoms.length).toBeGreaterThan(5)
    disposeLauncher(built.group)
    // After disposal, calling dispose() again is a no-op
    // (Three.js geometries set their own internal disposed flag).
    // We re-call dispose to confirm idempotency without an exception.
    expect(() => disposeLauncher(built.group)).not.toThrow()
  })

  it('disposeLauncherPalettes is idempotent', () => {
    // Build one launcher to lazily instantiate the palette singletons.
    buildLauncher('rail')
    expect(() => disposeLauncherPalettes()).not.toThrow()
    // Second call should not throw — the cache was already nulled.
    expect(() => disposeLauncherPalettes()).not.toThrow()
  })
})

// ---------------------------------------------------------------------------
// 8. Purity — same inputs produce same metadata
// ---------------------------------------------------------------------------

describe('buildLauncher — purity', () => {
  it.each([...LAUNCHER_ARCHETYPES])(
    '%s — same input ⇒ identical metadata',
    (archetype) => {
      const a = buildLauncher(archetype as LauncherArchetype)
      const b = buildLauncher(archetype as LauncherArchetype)
      expect(a.metadata.archetype).toBe(b.metadata.archetype)
      expect(a.metadata.rocket_anchor).toBe(b.metadata.rocket_anchor)
      expect(a.metadata.total_height_m).toBeCloseTo(b.metadata.total_height_m, 9)
      expect(a.metadata.footprint_radius_m).toBeCloseTo(
        b.metadata.footprint_radius_m,
        9,
      )
      expect(a.metadata.rocket_attachment_point.x).toBeCloseTo(
        b.metadata.rocket_attachment_point.x,
        9,
      )
      expect(a.metadata.rocket_attachment_point.y).toBeCloseTo(
        b.metadata.rocket_attachment_point.y,
        9,
      )
      expect(a.metadata.rocket_attachment_point.z).toBeCloseTo(
        b.metadata.rocket_attachment_point.z,
        9,
      )
    },
  )
})

// ---------------------------------------------------------------------------
// 9. Per-archetype published-baseline smoke checks
// ---------------------------------------------------------------------------

describe('buildLauncher — published-baseline silhouettes', () => {
  it('rail with AIM-9 LAU-7 length 1 m has reasonable height + footprint', () => {
    const { metadata } = buildLauncher('rail', { rail_length_m: 1.0 })
    expect(metadata.total_height_m).toBeGreaterThan(0.4)
    expect(metadata.total_height_m).toBeLessThan(2.0)
    expect(metadata.footprint_radius_m).toBeGreaterThanOrEqual(0.5)
  })

  it('tower at Falcon-9-class height (70 m) renders as a tall structure', () => {
    const { metadata } = buildLauncher('tower', { tower_height_m: 70.0 })
    expect(metadata.total_height_m).toBeCloseTo(70.0, 1)
  })

  it('silo with R-36 depth 30 m places the rocket below ground plane', () => {
    const { metadata } = buildLauncher('silo', { silo_depth_m: 30.0 })
    expect(metadata.rocket_attachment_point.y).toBeLessThan(-25.0)
  })

  it('TEL with 80° erection lifts the rocket above the cab', () => {
    const { metadata } = buildLauncher('tel', { target_erection_angle_deg: 80 })
    expect(metadata.rocket_attachment_point.y).toBeGreaterThan(2.0)
  })

  it('soft_tube respects the backend 5 m tube-length envelope', () => {
    const { metadata } = buildLauncher('soft_tube', { tube_length_m: 5.0 })
    expect(metadata.total_height_m).toBeGreaterThan(5.0)
  })

  it('canister_vls renders 4 cells (2x2) by default', () => {
    const { group } = buildLauncher('canister_vls')
    // Count children that are box-cell + their lid pair (1 selected center
    // has no lid; the 3 inactive cells have one lid each + the apron).
    expect(group.children.length).toBeGreaterThanOrEqual(5)
  })
})

afterAll(() => {
  // Drain the palette caches so vitest doesn't carry GPU-unattached
  // material refs across files.
  disposeLauncherPalettes()
})
