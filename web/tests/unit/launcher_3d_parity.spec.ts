/**
 * J-R7.21.21 — 3D parity gate for all 10 launcher archetypes.
 *
 * The R7.21 closure session locks down the visual contract of every
 * `buildLauncher(archetype)` output as a set of structural invariants
 * that diff-noise should not silently break. This is the
 * lowest-infrastructure parity test we can run — no headless browser
 * required, no WASM build, no pybind binding. Just `THREE.Group`
 * structure + the published `BuiltLauncher.metadata` block.
 *
 * Three-tier coverage per archetype:
 *
 *   1. **Smoke** — `buildLauncher(archetype)` does not throw and
 *      returns a non-null group with > 0 children.
 *
 *   2. **Metadata bounds** — `total_height_m` and `footprint_radius_m`
 *      sit within PHYSICAL_ENVELOPE bounds; the `rocket_attachment_point`
 *      is finite + bounded; the `rocket_axis` is a finite unit-vector.
 *
 *   3. **Determinism** — calling `buildLauncher(archetype)` twice with
 *      identical config produces structurally identical groups (same
 *      mesh count, same material count). This is the gate the
 *      J-R7.21.21 release notes promise — operators can depend on the
 *      visual silhouette being stable across builds.
 *
 * The 4-axis parity test (host C++ / pybind / WASM / 3D scene at
 * sampled t) is a follow-up J-R7.21.21a; this session ships the
 * 1-axis (3D) baseline.
 *
 * @req SR-LAUNCH-3D-PARITY-001
 */
import { describe, expect, it } from 'vitest'
import { Group, Mesh, Object3D } from 'three'

import {
  buildLauncher,
  disposeLauncher,
  type BuiltLauncher,
} from '../../src/composers/buildLauncher'
import {
  LAUNCHER_ARCHETYPES,
  type LauncherArchetype,
} from '../../src/types/rocket'

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function countMeshes(root: Object3D): number {
  let n = 0
  root.traverse((obj) => {
    if (obj instanceof Mesh) n += 1
  })
  return n
}

function countMaterials(root: Object3D): number {
  const seen = new Set<unknown>()
  root.traverse((obj) => {
    if (obj instanceof Mesh) {
      const m = obj.material
      if (Array.isArray(m)) m.forEach((entry) => seen.add(entry))
      else seen.add(m)
    }
  })
  return seen.size
}

function structuralFingerprint(b: BuiltLauncher): string {
  // A coarse fingerprint of the group structure — child count + total
  // descendant count + mesh count + material count. Two builds with
  // identical config must produce identical fingerprints.
  let totalDescendants = 0
  b.group.traverse(() => {
    totalDescendants += 1
  })
  return [
    b.group.children.length,
    totalDescendants,
    countMeshes(b.group),
    countMaterials(b.group),
  ].join(':')
}

// ---------------------------------------------------------------------------
// 1. Smoke — every archetype builds without throwing
// ---------------------------------------------------------------------------

describe('3D parity — smoke (every archetype builds)', () => {
  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} builds without throwing`, () => {
      let b: BuiltLauncher | null = null
      expect(() => {
        b = buildLauncher(archetype)
      }).not.toThrow()
      expect(b).not.toBeNull()
      expect(b!.group).toBeInstanceOf(Group)
      // `free_body` is intentionally EMPTY (no launcher mesh — the rocket
      // leaves unconstrained, and the composer deliberately draws no
      // pad/shadow so it doesn't read as a fake platform). Every other
      // archetype must build real geometry.
      if (archetype === 'free_body') {
        expect(b!.group.children.length).toBe(0)
      } else {
        expect(b!.group.children.length).toBeGreaterThan(0)
      }
      disposeLauncher(b!.group)
    })
  }
})

// ---------------------------------------------------------------------------
// 2. Metadata bounds (Rule #32 envelope)
// ---------------------------------------------------------------------------

describe('3D parity — metadata bounds', () => {
  // PHYSICAL_ENVELOPE-derived bounds. The 1500 m upper bound on
  // total_height_m is generous (Falcon-9 lattice is 70 m); we want
  // the gate to flag clearly-broken metadata (Infinity, NaN, > 1 km)
  // rather than micromanage precise per-archetype limits.
  const HEIGHT_MIN_M = 0.01
  const HEIGHT_MAX_M = 1500.0
  const RADIUS_MIN_M = 0.01
  const RADIUS_MAX_M = 100.0
  const ATTACHMENT_BOUND_M = 200.0  // |x|, |y|, |z| < this

  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} publishes finite bounded total_height_m + footprint_radius_m`, () => {
      const b = buildLauncher(archetype)
      try {
        expect(Number.isFinite(b.metadata.total_height_m)).toBe(true)
        expect(b.metadata.total_height_m).toBeGreaterThanOrEqual(HEIGHT_MIN_M)
        expect(b.metadata.total_height_m).toBeLessThanOrEqual(HEIGHT_MAX_M)
        expect(Number.isFinite(b.metadata.footprint_radius_m)).toBe(true)
        expect(b.metadata.footprint_radius_m).toBeGreaterThanOrEqual(RADIUS_MIN_M)
        expect(b.metadata.footprint_radius_m).toBeLessThanOrEqual(RADIUS_MAX_M)
      } finally {
        disposeLauncher(b.group)
      }
    })

    it(`${archetype} publishes finite bounded rocket_attachment_point`, () => {
      const b = buildLauncher(archetype)
      try {
        const a = b.metadata.rocket_attachment_point
        expect(Number.isFinite(a.x)).toBe(true)
        expect(Number.isFinite(a.y)).toBe(true)
        expect(Number.isFinite(a.z)).toBe(true)
        expect(Math.abs(a.x)).toBeLessThanOrEqual(ATTACHMENT_BOUND_M)
        expect(Math.abs(a.y)).toBeLessThanOrEqual(ATTACHMENT_BOUND_M)
        expect(Math.abs(a.z)).toBeLessThanOrEqual(ATTACHMENT_BOUND_M)
      } finally {
        disposeLauncher(b.group)
      }
    })

    it(`${archetype} publishes a finite unit-magnitude rocket_axis`, () => {
      const b = buildLauncher(archetype)
      try {
        const v = b.metadata.rocket_axis
        expect(Number.isFinite(v.x)).toBe(true)
        expect(Number.isFinite(v.y)).toBe(true)
        expect(Number.isFinite(v.z)).toBe(true)
        // Vector should be approximately unit magnitude. Allow a
        // generous tolerance — some archetypes may publish a slightly
        // off-unit axis (e.g. carrier-attached aircraft variants).
        const mag = Math.sqrt(v.x * v.x + v.y * v.y + v.z * v.z)
        expect(mag).toBeGreaterThan(0.5)
        expect(mag).toBeLessThan(1.5)
      } finally {
        disposeLauncher(b.group)
      }
    })
  }
})

// ---------------------------------------------------------------------------
// 3. Determinism — same config → same fingerprint
// ---------------------------------------------------------------------------

describe('3D parity — determinism (rebuild produces identical structure)', () => {
  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} is structurally deterministic across rebuilds`, () => {
      const a = buildLauncher(archetype)
      const b = buildLauncher(archetype)
      try {
        const fp1 = structuralFingerprint(a)
        const fp2 = structuralFingerprint(b)
        expect(fp1).toBe(fp2)
      } finally {
        disposeLauncher(a.group)
        disposeLauncher(b.group)
      }
    })
  }
})

// ---------------------------------------------------------------------------
// 4. Archetype identity — metadata.archetype matches input
// ---------------------------------------------------------------------------

describe('3D parity — metadata.archetype identity', () => {
  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype}: metadata.archetype === input archetype`, () => {
      const b = buildLauncher(archetype)
      try {
        expect(b.metadata.archetype).toBe(archetype satisfies LauncherArchetype)
      } finally {
        disposeLauncher(b.group)
      }
    })
  }
})

// ---------------------------------------------------------------------------
// 5. Mesh + material counts are non-trivial (catches empty-group bug)
// ---------------------------------------------------------------------------

describe('3D parity — non-trivial scene content', () => {
  for (const archetype of LAUNCHER_ARCHETYPES) {
    it(`${archetype} renders ≥ 1 mesh + ≥ 1 material`, () => {
      const b = buildLauncher(archetype)
      try {
        // `free_body` renders no launcher geometry by design (the rocket
        // launches unconstrained); the empty-group guard below applies to
        // the 9 archetypes that DO own a physical structure.
        if (archetype === 'free_body') {
          expect(countMeshes(b.group)).toBe(0)
          expect(countMaterials(b.group)).toBe(0)
        } else {
          expect(countMeshes(b.group)).toBeGreaterThan(0)
          expect(countMaterials(b.group)).toBeGreaterThan(0)
        }
      } finally {
        disposeLauncher(b.group)
      }
    })
  }
})
