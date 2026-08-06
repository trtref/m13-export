/**
 * J-GAP18 — Stage-2 mission vehicle physics binding SSOT.
 */
import { describe, expect, it } from 'vitest'
import { resolveMissionVehiclePhysics } from '@/composers/missionVehiclePhysics'
import { freshVehicleDraft } from '@/types/vehicle'
import type {
  VehicleExecutionAuthority,
  VehicleRecord,
} from '@/api/vehicles'

function draftWith(
  partial: Partial<ReturnType<typeof freshVehicleDraft>> & {
    name?: string
    cloneSource?: string | null
  },
) {
  const d = freshVehicleDraft()
  Object.assign(d, partial)
  if (partial.cloneSource) {
    d.physicsLineage = {
      kind: 'library-clone',
      representativeId: partial.cloneSource,
      recordedAt: '2026-07-10T00:00:00Z',
    }
    d.cloneSource = partial.cloneSource
  }
  return d
}

function signedRecord(
  id: string,
  draft: ReturnType<typeof freshVehicleDraft>,
  version = 1,
  signedHash = 'abc',
): VehicleRecord {
  return {
    id,
    ownerActor: 'test',
    draft,
    version,
    parentVehicleId: null,
    variantOfRocketId: null,
    signedAt: '2026-07-10T00:00:00Z',
    signedBy: 'test',
    signedHash,
    signedHashAlgorithmVersion: 1,
    signedManifest: {} as never,
  }
}

function authority(record: VehicleRecord): VehicleExecutionAuthority {
  return { verified: true, record }
}

describe('resolveMissionVehiclePhysics (J-GAP18)', () => {
  it('uses pinned signed record draft when pin ≠ live store', () => {
    const pinned = draftWith({
      name: 'Fork-Heavy',
      cloneSource: 'aim9_lite',
    })
    const live = draftWith({
      name: 'Live-Qabthah',
      cloneSource: 'Qabthah1',
    })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: 'veh-aim9',
      executionAuthority: authority(signedRecord('veh-aim9', pinned)),
      liveServerId: 'veh-qab',
      liveSignedAt: '2026-07-10T00:00:00Z',
      liveDraft: live,
      rocketSelectedId: null,
      rocketDefaultId: 'Qabthah1',
    })
    expect(b.source).toBe('signed-pin')
    expect(b.vehicleId).toBe('veh-aim9')
    expect(b.rocketModelId).toBe('aim9_lite')
    expect(b.displayId).toBe('Fork-Heavy')
    expect(b.catalogAncestorDiffers).toBe(true)
    expect(b.vehicleDraft?.name).toBe('Fork-Heavy')
  })

  it('uses live signed draft when pin matches live serverId', () => {
    const live = draftWith({
      name: 'القبضة',
      cloneSource: 'Qabthah1',
    })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: 'veh-1',
      executionAuthority: authority(
        signedRecord('veh-1', live, 4, 'signed-hash'),
      ),
      liveServerId: 'veh-1',
      liveSignedAt: '2026-07-10T00:00:00Z',
      liveDraft: live,
      rocketSelectedId: null,
      rocketDefaultId: null,
    })
    expect(b.source).toBe('signed-pin')
    expect(b.vehicleVersion).toBe(4)
    expect(b.signedHash).toBe('signed-hash')
    expect(b.rocketModelId).toBe('Qabthah1')
    expect(b.displayId).toBe('القبضة')
    expect(b.catalogAncestorDiffers).toBe(true)
  })

  it('auto-binds live-signed when pin is still null (early-pin precursor)', () => {
    const live = draftWith({
      name: 'Signed-V',
      cloneSource: 'Qabthah1',
    })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: null,
      executionAuthority: authority(
        signedRecord('veh-1', live, 5, 'signed-hash'),
      ),
      liveServerId: 'veh-1',
      liveSignedAt: '2026-07-10T00:00:00Z',
      liveDraft: live,
      rocketSelectedId: null,
      rocketDefaultId: null,
    })
    expect(b.source).toBe('live-signed')
    expect(b.vehicleId).toBe('veh-1')
    expect(b.displayId).toBe('Signed-V')
    expect(b.vehicleVersion).toBe(5)
  })

  it('falls back to catalog id as displayId when vehicle name is empty', () => {
    const live = draftWith({
      name: '',
      cloneSource: 'Qabthah1',
    })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: null,
      executionAuthority: null,
      liveServerId: null,
      liveSignedAt: null,
      liveDraft: live,
      rocketSelectedId: null,
      rocketDefaultId: null,
    })
    expect(b.source).toBe('live-draft')
    expect(b.displayId).toBe('Qabthah1')
    expect(b.catalogAncestorDiffers).toBe(false)
  })

  it('keeps an unresolved or unsigned explicit pin unbound', () => {
    const live = draftWith({ name: 'Live draft', cloneSource: 'Qabthah1' })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: 'veh-pending',
      executionAuthority: null,
      liveServerId: null,
      liveSignedAt: null,
      liveDraft: live,
      rocketSelectedId: null,
      rocketDefaultId: 'Qabthah1',
    })
    expect(b.source).toBe('unbound')
    expect(b.vehicleId).toBe('veh-pending')
    expect(b.vehicleVersion).toBeNull()
    expect(b.vehicleDraft).toBeNull()
  })

  it('never borrows live vehicle A while explicit pin B is loading', () => {
    const live = draftWith({
      name: 'Live vehicle A',
      cloneSource: 'Qabthah1',
    })
    const b = resolveMissionVehiclePhysics({
      pinnedVehicleId: 'veh-B',
      executionAuthority: null,
      liveServerId: 'veh-A',
      liveSignedAt: '2026-07-10T00:00:00Z',
      liveDraft: live,
      rocketSelectedId: 'Qabthah1',
      rocketDefaultId: 'Qabthah1',
    })
    expect(b.source).toBe('unbound')
    expect(b.vehicleId).toBe('veh-B')
    expect(b.vehicleDraft).toBeNull()
    expect(b.vehicleVersion).toBeNull()
    expect(b.signedHash).toBeNull()
    expect(b.rocketModelId).toBeNull()
  })
})
