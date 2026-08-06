// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/stores/__tests__/sim_run_vehicle_mismatched.spec.ts
//
// Rule #89 store-level contract test — `useSimStore.runVehicleMismatched`
// computed. Closes F-EXPERT-D4 at the source: the gap was that the
// existing `runResultIsStale` getter (Rule #73) only checked version-bump
// on the SAME vehicle, not identity-switch to a different vehicle.
//
// Founded J-EXPERT-D4.RULE89 (2026-06-05).
//
// Truth table locked here:
//
//   snapshot      | snap.vehicleId | live serverId    | mismatched?
//   ──────────────┼────────────────┼──────────────────┼──────────────
//   null          | —              | —                | false
//   non-null      | null           | anything         | false (sandbox)
//   non-null      | "abc12345"     | null             | false (no live)
//   non-null      | "abc12345"     | "abc12345"       | false (match)
//   non-null      | "abc12345"     | "xyz98765"       | TRUE
//
// The last row is exactly the F-EXPERT-D4 scenario.

import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useMissionVehicleBindingStore } from '@/stores/useMissionVehicleBindingStore'
import { freshVehicleDraft } from '@/types/vehicle'

beforeEach(() => {
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  setActivePinia(createPinia())
})

const RUN_VEHICLE_UUID = 'abc12345-aaaa-bbbb-cccc-111111111111'
const OTHER_VEHICLE_UUID = 'xyz98765-zzzz-yyyy-xxxx-222222222222'

function seedSnapshot(vehicleIdAtRun: string | null): void {
  useSimStore().lastRunSnapshot = {
    requestHash: 'sha256-test',
    vehicleVersionAtRun: 1,
    missionVersionAtRun: null,
    capturedAt: '2026-06-05T07:00:00Z',
    vehicleIdAtRun,
  }
}

function seedVerifiedVehicleAuthority(id: string, version: number): void {
  useSimulationScenarioStore().draft.vehicleId = id
  useMissionVehicleBindingStore().executionAuthority = {
    verified: true,
    record: {
      id,
      ownerActor: 'operator',
      draft: freshVehicleDraft(),
      version,
      parentVehicleId: null,
      variantOfRocketId: 'rocket_canard_warhead_raj',
      signedAt: '2026-07-27T00:00:00.000Z',
      signedBy: 'operator',
      signedHash: 'a'.repeat(64),
      signedHashAlgorithmVersion: 2,
      signedManifest: {} as never,
    },
  }
}

describe('useSimStore.runVehicleMismatched — Rule #89 truth table', () => {
  it('returns false when there is no snapshot (fresh wizard, no run yet)', () => {
    const sim = useSimStore()
    // sim.lastRunSnapshot stays null by default.
    expect(sim.runVehicleMismatched).toBe(false)
  })

  it('returns false when snapshot has no vehicleIdAtRun (legacy sandbox path)', () => {
    seedSnapshot(null)
    useVehicleStore().$patch({ serverId: OTHER_VEHICLE_UUID })
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(false)
  })

  it('returns false when live vehicle has no serverId (fresh wizard after run reset)', () => {
    seedSnapshot(RUN_VEHICLE_UUID)
    // No $patch — useVehicleStore().serverId stays null.
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(false)
  })

  it('returns false when UUIDs match (happy path)', () => {
    seedSnapshot(RUN_VEHICLE_UUID)
    useVehicleStore().$patch({ serverId: RUN_VEHICLE_UUID })
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(false)
  })

  it('returns TRUE when snapshot UUID != current vehicle serverId (F-EXPERT-D4)', () => {
    seedSnapshot(RUN_VEHICLE_UUID)
    useVehicleStore().$patch({ serverId: OTHER_VEHICLE_UUID })
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(true)
  })

  it('is REACTIVE — flips true when the user switches vehicles mid-session', () => {
    seedSnapshot(RUN_VEHICLE_UUID)
    const vehicle = useVehicleStore()
    const sim = useSimStore()
    // Start on the matching vehicle — happy path.
    vehicle.$patch({ serverId: RUN_VEHICLE_UUID })
    expect(sim.runVehicleMismatched).toBe(false)
    // Operator switches to a different vehicle — mismatch fires.
    vehicle.$patch({ serverId: OTHER_VEHICLE_UUID })
    expect(sim.runVehicleMismatched).toBe(true)
    // Operator switches back — mismatch clears.
    vehicle.$patch({ serverId: RUN_VEHICLE_UUID })
    expect(sim.runVehicleMismatched).toBe(false)
  })

  it('does not compare versions across different vehicle identities', () => {
    // Run for Vehicle A, version 3. Switch to Vehicle B, version 5
    // (which is > Vehicle A version 3 BUT a DIFFERENT vehicle).
    // Rule #73's `live > snap.version` must not compare Vehicle B's
    // revision with Vehicle A's snapshot revision. Rule #89 alone owns
    // the identity-switch warning.
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: '2026-06-05T07:00:00Z',
      vehicleIdAtRun: RUN_VEHICLE_UUID,
    }
    useVehicleStore().$patch({
      serverId: OTHER_VEHICLE_UUID,
      // Pinia setup-store $patch can target multiple refs at once.
      serverVersion: 5,
    })
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(true)
    expect(sim.runResultIsStale).toBe(false)
  })

  it('does NOT fire when staleness fires alone (version bump on same vehicle)', () => {
    // The classic Rule #73 scenario: same vehicle, version bump.
    // Rule #89 must NOT fire here — the vehicle identity matches.
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: '2026-06-05T07:00:00Z',
      vehicleIdAtRun: RUN_VEHICLE_UUID,
    }
    useVehicleStore().$patch({ serverId: RUN_VEHICLE_UUID })
    seedVerifiedVehicleAuthority(RUN_VEHICLE_UUID, 5)
    const sim = useSimStore()
    expect(sim.runVehicleMismatched).toBe(false) // Rule #89 quiet
    expect(sim.runResultIsStale).toBe(true) // Rule #73 fires
  })
})

// J-R7.RULE73.3 (2026-06-17) — runResultIsStale must ALSO fire on a MISSION
// edit (target / launch-setup / trajectory-shape), not only a vehicle edit.
// Pre-fix the getter compared vehicleVersionAtRun only, so editing the mission
// after a run left Cinema replaying a stale path with no staleness banner.
describe('useSimStore.runResultIsStale — Rule #73 mission-version parity', () => {
  it('fires when the live MISSION serverVersion moves past the run snapshot', () => {
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 2,
      missionVersionAtRun: 3,
      capturedAt: '2026-06-17T07:00:00Z',
      vehicleIdAtRun: null,
    }
    // Vehicle UNCHANGED (same version) — only the mission moved.
    useVehicleStore().$patch({ serverVersion: 2 })
    useSimulationScenarioStore().$patch({ serverVersion: 5 })
    expect(useSimStore().runResultIsStale).toBe(true)
  })

  it('does NOT fire when the mission version is unchanged (and vehicle too)', () => {
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 2,
      missionVersionAtRun: 3,
      capturedAt: '2026-06-17T07:00:00Z',
      vehicleIdAtRun: null,
    }
    useVehicleStore().$patch({ serverVersion: 2 })
    useSimulationScenarioStore().$patch({ serverVersion: 3 })
    expect(useSimStore().runResultIsStale).toBe(false)
  })

  it('ignores a null missionVersionAtRun (legacy run / fixture) — Rule #20', () => {
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 2,
      missionVersionAtRun: null,
      capturedAt: '2026-06-17T07:00:00Z',
      vehicleIdAtRun: null,
    }
    useVehicleStore().$patch({ serverVersion: 2 })
    useSimulationScenarioStore().$patch({ serverVersion: 99 }) // moved, but snapshot has no baseline
    expect(useSimStore().runResultIsStale).toBe(false)
  })

  it('is REACTIVE — flips true when the operator edits the mission mid-session', () => {
    useSimStore().lastRunSnapshot = {
      requestHash: 'sha256-test',
      vehicleVersionAtRun: 1,
      missionVersionAtRun: 4,
      capturedAt: '2026-06-17T07:00:00Z',
      vehicleIdAtRun: null,
    }
    useVehicleStore().$patch({ serverVersion: 1 })
    useSimulationScenarioStore().$patch({ serverVersion: 4 })
    const sim = useSimStore()
    expect(sim.runResultIsStale).toBe(false)
    useSimulationScenarioStore().$patch({ serverVersion: 6 }) // operator re-targets
    expect(sim.runResultIsStale).toBe(true)
  })
})
