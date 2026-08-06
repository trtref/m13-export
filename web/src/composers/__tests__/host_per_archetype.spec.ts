// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-LPL Phase 4 — host_per_archetype contract.
//
// Phase 4 acceptance bar (PLANS/LAUNCHER_AND_SYSTEM_GAPS/01_LAUNCHER_PARTS_LIBRARY.md):
//
//   > every hosted archetype renders with its host; host is at
//   > scene Z=0 (ground plane); rocket sits above host at the
//   > launcher's mount point.
//
// We verify the BUILDER contract — `buildLauncher` plants a tagged
// host SLOT (an empty Object3D the enhancer swaps a GLB into) inside
// the launcher group. The rendered GLB swap is exercised by the
// applyLauncherParts tests and the Playwright Stage-4 cinema spec
// (Phase 7); this test owns the structural side: did we add the slot,
// is it tagged correctly, did intentionally hostless archetypes remain
// hostless, and does the host id match the manifest's
// HOST_BY_ARCHETYPE reconciliation
// (J-LPL Phase 4 2026-06-21).
//
// Rule #20 byte-identity: the placeholder Object3D carries no
// procedural geometry, so a missing GLB (CI today) leaves the
// rendered scene byte-identical to the pre-J-LPL baseline. The
// adjacent buildLauncher_pose.spec.ts verifies that 37 attitude
// invariants still hold after Phase 4 insertion — see commit log.

import * as THREE from 'three'
import { describe, expect, it } from 'vitest'

import { buildLauncher } from '@/composers/buildLauncher'
import { hostIdFor } from '@/composers/launcherPartsManifest'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

const HOSTED_ARCHETYPES: readonly LauncherArchetype[] = LAUNCHER_ARCHETYPES.filter(
  (a) => hostIdFor(a) !== null,
)

const HOSTLESS_ARCHETYPES: readonly LauncherArchetype[] = LAUNCHER_ARCHETYPES.filter(
  (a) => hostIdFor(a) === null,
)

type LauncherSlotMetaShape = {
  slot: 'host'
  mode?: 'swap' | 'overlay'
  category: 'hosts'
  partId: string
  axialBase: number
  axialLength: number
  radius: number
}

function findHostSlot(group: THREE.Group): THREE.Object3D | null {
  let found: THREE.Object3D | null = null
  group.traverse((o) => {
    const meta = o.userData?.__launcherPartSlot as
      | LauncherSlotMetaShape
      | undefined
    if (meta && meta.slot === 'host') found = o
  })
  return found
}

describe('J-LPL Phase 4 — host_per_archetype', () => {
  describe('hosted archetypes plant a tagged host slot', () => {
    for (const archetype of HOSTED_ARCHETYPES) {
      it(`${archetype} contains a host:<id> slot at local origin`, () => {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        expect(slot, `${archetype} should plant a host slot`).not.toBeNull()
        // The placeholder sits at the launcher's local origin — the
        // enhancer plants the GLB at this point and the rocket's
        // attachment point sits above it (per archetype builder).
        expect(slot!.position.x).toBe(0)
        expect(slot!.position.y).toBe(0)
        expect(slot!.position.z).toBe(0)
      })

      it(`${archetype} host slot is tagged with hosts/<manifest id>`, () => {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        const meta = slot!.userData.__launcherPartSlot as LauncherSlotMetaShape
        const expectedId = hostIdFor(archetype)
        expect(expectedId, `${archetype} must have a host id in the manifest`)
          .not.toBeNull()
        expect(meta.category).toBe('hosts')
        expect(meta.partId).toBe(expectedId)
        // swap mode — host replaces the placeholder Object3D when GLB
        // ships, instead of overlaying detail (host is the base layer).
        expect(meta.mode ?? 'swap').toBe('swap')
        expect(meta.slot).toBe('host')
      })

      it(`${archetype} host slot is named host:<id> for diagnostics`, () => {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        const expectedId = hostIdFor(archetype)
        expect(slot!.name).toBe(`host:${expectedId}`)
      })

      it(`${archetype} host placeholder carries NO procedural geometry (Rule #20)`, () => {
        // The placeholder is an empty Object3D / Group — no Mesh
        // children, no geometry. With no GLB shipping in CI, this
        // guarantees byte-identical rendering vs pre-J-LPL Phase 4.
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        let meshCount = 0
        slot!.traverse((o) => {
          if ((o as THREE.Mesh).isMesh) meshCount += 1
        })
        expect(meshCount).toBe(0)
      })
    }
  })

  describe('host slot physical sizing', () => {
    const EXPECTED_TARGETS: Readonly<Record<LauncherArchetype, null | {
      axialLength: number
      radius: number
    }>> = {
      free_body: null,
      rail: { axialLength: 1.2, radius: 0.6 },
      tube: null,
      soft_tube: null,
      canister_vls: { axialLength: 0.20, radius: 2.01 },
      silo: { axialLength: 0.60, radius: 6.0 },
      tel: { axialLength: 8.5, radius: 1.25 },
      tower: { axialLength: 1.0, radius: 11.0 },
      aircraft_pylon: { axialLength: 0.30, radius: 1.25 },
      aircraft_rail: { axialLength: 1.0, radius: 0.225 },
    }

    for (const archetype of HOSTED_ARCHETYPES) {
      it(`${archetype} host slot uses archetype-specific dimensions`, () => {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        const meta = slot!.userData.__launcherPartSlot as LauncherSlotMetaShape
        const expected = EXPECTED_TARGETS[archetype]!
        expect(meta.axialLength).toBeCloseTo(expected.axialLength, 2)
        expect(meta.radius).toBeCloseTo(expected.radius, 2)
      })
    }

    it('handheld tube launchers do not mount a separate environmental host', () => {
      for (const archetype of ['tube', 'soft_tube'] as const) {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        expect(slot, `${archetype} must render its handheld support procedurally`).toBeNull()
      }
    })

    it('aircraft rail host stays sub-metre instead of inflating to a 1 m radius slab', () => {
      const built = buildLauncher('aircraft_rail')
      const slot = findHostSlot(built.group)
      const meta = slot!.userData.__launcherPartSlot as LauncherSlotMetaShape
      expect(meta.radius).toBeLessThan(0.30)
    })
  })

  describe('hostless archetypes — no environmental host', () => {
    for (const archetype of HOSTLESS_ARCHETYPES) {
      it(`${archetype} plants NO host slot`, () => {
        const built = buildLauncher(archetype)
        const slot = findHostSlot(built.group)
        expect(slot, `${archetype} must remain hostless`).toBeNull()
      })

      it(`hostIdFor(${archetype}) is null`, () => {
        expect(hostIdFor(archetype)).toBeNull()
      })
    }
  })

  describe('manifest reconciliation (Phase 4 2026-06-21)', () => {
    // The Phase 4 reconciliation chose the actual rendered host ids
    // over the rougher Phase-1 first-pass names. This test pins the
    // post-reconciliation map so a future drift fails loudly.
    const EXPECTED_HOSTS: Readonly<Record<LauncherArchetype, string | null>> = {
      free_body: null,
      rail: 'tripod_stand',
      tube: null,
      soft_tube: null,
      canister_vls: 'vls_deck_plate',
      silo: 'silo_apron',
      tel: 'tel_truck_chassis',
      tower: 'tower_pad_base',
      aircraft_pylon: 'aircraft_wing_stub',
      aircraft_rail: 'aircraft_wingtip_stub',
    }

    for (const archetype of LAUNCHER_ARCHETYPES) {
      it(`${archetype} → ${EXPECTED_HOSTS[archetype] ?? '<null>'}`, () => {
        expect(hostIdFor(archetype)).toBe(EXPECTED_HOSTS[archetype])
      })
    }
  })
})
