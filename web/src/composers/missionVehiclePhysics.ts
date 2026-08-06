/**
 * Stage-2 mission ↔ vehicle physics binding (J-GAP18 full closure).
 *
 * Pre-fix Stage 2 had TWO identity paths that never met for physics:
 *   (A) `mission.draft.vehicleId` — Rule #75 hash pin at sign time only
 *   (B) `resolveLineagePresetId(vehicle.draft)` — catalog ancestor
 *       (e.g. Qabthah1) for envelope / solver / feasibility
 *
 * Result: the operator pinned signed vehicle V, but reach said
 * "Qabthah1 verified reach 3.5 km", the engagement solver keyed off
 * Qabthah1, and feasibility gated a Qabthah1-shaped solve. Cosmetic
 * Rule #75.
 *
 * This module is the SSOT for "which vehicle physics does Stage 2 use?"
 * Every envelope / solver / fingerprint / run-pin consumer funnels
 * through {@link resolveMissionVehiclePhysics} (Rule #15 / #23 / #75).
 *
 * @req J-GAP18 Rule #15 Rule #23 Rule #75 Rule #80 Rule #36
 */
import { resolveMissionRocketId } from '@/api/mission'
import type { VehicleExecutionAuthority } from '@/api/vehicles'
import { resolveLineagePresetId } from '@/composers/lineage'
import { vehicleRecordToDraft } from '@/composers/vehicleRecordToDraft'
import type { VehicleDraft } from '@/types/vehicle'

export type MissionPhysicsBindingSource =
  /** `mission.draft.vehicleId` resolved to a loaded signed record. */
  | 'signed-pin'
  /** Live Stage-1 store is signed; pin matches or will auto-pin. */
  | 'live-signed'
  /** Unsigned sandbox — live draft only. */
  | 'live-draft'
  /** Nothing usable yet. */
  | 'unbound'

export interface MissionVehiclePhysicsBinding {
  /** Rule #75 pin id (mission.draft.vehicleId or live signed serverId). */
  vehicleId: string | null
  /** Server-owned revision of the bound signed record. */
  vehicleVersion: number | null
  /** Verified/signed manifest hash as reported by the record. */
  signedHash: string | null
  /** Draft whose mass/propulsion/geometry drive the solver. */
  vehicleDraft: VehicleDraft | null
  /** Catalog rocket id for aero / recommended_mission / envelope CSVs. */
  rocketModelId: string | null
  /**
   * Operator-facing identity for reach / warning labels.
   * Prefer the signed vehicle's name; fall back to catalog id.
   */
  displayId: string
  source: MissionPhysicsBindingSource
  /**
   * True when `displayId` is the vehicle name and `rocketModelId` is a
   * different catalog ancestor — UI must disclose the campaign reach
   * was measured on the catalog rocket (Rule #36 / #88).
   */
  catalogAncestorDiffers: boolean
}

export interface ResolveMissionVehiclePhysicsArgs {
  pinnedVehicleId: string | null | undefined
  /** Produced only by the backend's exact run-time authority verifier. */
  executionAuthority: VehicleExecutionAuthority | null
  liveServerId: string | null | undefined
  liveSignedAt: string | null | undefined
  liveDraft: VehicleDraft
  rocketSelectedId: string | null | undefined
  rocketDefaultId: string | null | undefined
}

function draftDisplayName(draft: VehicleDraft, rocketModelId: string | null): string {
  const name = typeof draft.name === 'string' ? draft.name.trim() : ''
  if (name.length > 0) return name
  return rocketModelId ?? 'vehicle'
}

function rocketIdForDraft(
  draft: VehicleDraft,
  rocketSelectedId: string | null | undefined,
  rocketDefaultId: string | null | undefined,
): string | null {
  return resolveMissionRocketId(
    resolveLineagePresetId(draft),
    rocketSelectedId,
    rocketDefaultId,
  )
}

function bindingFromDraft(
  draft: VehicleDraft,
  vehicleId: string | null,
  source: MissionPhysicsBindingSource,
  vehicleVersion: number | null,
  signedHash: string | null,
  rocketSelectedId: string | null | undefined,
  rocketDefaultId: string | null | undefined,
): MissionVehiclePhysicsBinding {
  const rocketModelId = rocketIdForDraft(draft, rocketSelectedId, rocketDefaultId)
  const displayId = draftDisplayName(draft, rocketModelId)
  return {
    vehicleId,
    vehicleVersion,
    signedHash,
    vehicleDraft: draft,
    rocketModelId,
    displayId,
    source,
    catalogAncestorDiffers:
      rocketModelId !== null && displayId !== rocketModelId,
  }
}

/**
 * Resolve Stage-2 / run physics identity from the Rule #75 pin + live
 * vehicle store. Pure — no I/O; the caller loads `executionAuthority`.
 */
export function resolveMissionVehiclePhysics(
  args: ResolveMissionVehiclePhysicsArgs,
): MissionVehiclePhysicsBinding {
  const pin = args.pinnedVehicleId ?? null
  const liveId = args.liveServerId ?? null
  const verifiedRecord = args.executionAuthority?.verified === true
    ? args.executionAuthority.record
    : null

  // 1. Explicit pin → only the backend-verified authority may bind it.
  if (pin != null) {
    if (verifiedRecord?.id === pin) {
      const draft = vehicleRecordToDraft(verifiedRecord)
      return bindingFromDraft(
        draft,
        pin,
        'signed-pin',
        verifiedRecord.version,
        verifiedRecord.signedHash,
        args.rocketSelectedId,
        args.rocketDefaultId,
      )
    }
    // An explicit unresolved pin is a hard authority boundary. Never fill its
    // physics, version, hash, or visual identity from a different live vehicle.
    return {
      vehicleId: pin,
      vehicleVersion: null,
      signedHash: null,
      vehicleDraft: null,
      rocketModelId: null,
      displayId: pin,
      source: 'unbound',
      catalogAncestorDiffers: false,
    }
  }

  // 2. Linear flow: a backend-verified live vehicle, pin not yet written.
  if (verifiedRecord != null && verifiedRecord.id === liveId) {
    const draft = vehicleRecordToDraft(verifiedRecord)
    return bindingFromDraft(
      draft,
      liveId,
      'live-signed',
      verifiedRecord.version,
      verifiedRecord.signedHash,
      args.rocketSelectedId,
      args.rocketDefaultId,
    )
  }

  // A locally sealed-looking record has no authority until the server verifies
  // it. Do not silently reinterpret it as an unsigned sandbox either.
  if (args.liveSignedAt != null && liveId != null) {
    return {
      vehicleId: liveId,
      vehicleVersion: null,
      signedHash: null,
      vehicleDraft: null,
      rocketModelId: null,
      displayId: liveId,
      source: 'unbound',
      catalogAncestorDiffers: false,
    }
  }

  // 3. Sandbox — genuinely unsigned live draft only.
  const rocketModelId = rocketIdForDraft(
    args.liveDraft,
    args.rocketSelectedId,
    args.rocketDefaultId,
  )
  if (rocketModelId == null && !args.liveDraft.name) {
    return {
      vehicleId: null,
      vehicleVersion: null,
      signedHash: null,
      vehicleDraft: args.liveDraft,
      rocketModelId: null,
      displayId: 'vehicle',
      source: 'unbound',
      catalogAncestorDiffers: false,
    }
  }
  return bindingFromDraft(
    args.liveDraft,
    null,
    'live-draft',
    null,
    null,
    args.rocketSelectedId,
    args.rocketDefaultId,
  )
}
