// SPDX-License-Identifier: Apache-2.0
//
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — types/vehicle.ts contract
// tests for the new `PhysicsLineage` field.
//
// The plan introduces a semantic split between
//   * `cloneSource` — operator explicitly cloned a library rocket
//   * `physicsLineage` — physics-origin record (scratch / family-default /
//     library-clone)
//
// closing a §54 silent-data-leak that surfaced when 12 downstream
// consumers misread `cloneSource: <representativeId>` (written by the
// pre-plan family-defaults reset solely to drive one banner) as "operator
// chose to clone X". These tests lock the foundation invariants:
//
//   1. `freshVehicleDraft()` produces a scratch lineage (kind='scratch',
//      representativeId=null, recordedAt non-empty).
//   2. The lineage object is fully shaped on every fresh draft (no
//      undefined / no missing keys — tests below assert the wire shape
//      so downstream consumers can read it without optional-chain
//      verbosity).
//   3. The `PHYSICS_LINEAGE_KINDS` constant exposes the three valid
//      kinds for downstream type-guard helpers and parity gates.
//   4. The factory `freshPhysicsLineage()` is bit-equal to the lineage
//      embedded in `freshVehicleDraft()` (modulo the timestamp), so
//      callers that need to manually reset lineage cannot drift.
import { describe, expect, it } from 'vitest'
import {
  PHYSICS_LINEAGE_KINDS,
  freshPhysicsLineage,
  freshVehicleDraft,
  type PhysicsLineage,
  type PhysicsLineageKind,
} from '@/types/vehicle'

describe('PhysicsLineage — fresh draft contract', () => {
  it('freshVehicleDraft() returns the scratch lineage shape', () => {
    const draft = freshVehicleDraft()
    expect(draft.physicsLineage).toBeTruthy()
    expect(draft.physicsLineage.kind).toBe('scratch')
    expect(draft.physicsLineage.representativeId).toBeNull()
    expect(typeof draft.physicsLineage.recordedAt).toBe('string')
    expect(draft.physicsLineage.recordedAt.length).toBeGreaterThan(0)
  })

  it('freshVehicleDraft() pairs scratch lineage with cloneSource=null + source="new" (3-arm invariant scratch arm)', () => {
    // The backend cross-validator (Workstream B) enforces:
    //   kind='scratch' MUST have cloneSource=null AND representativeId=null.
    // freshVehicleDraft() must satisfy this on day one so the very first
    // PATCH from a blank wizard does not 422.
    const draft = freshVehicleDraft()
    expect(draft.source).toBe('new')
    expect(draft.cloneSource).toBeNull()
    expect(draft.physicsLineage.kind).toBe('scratch')
    expect(draft.physicsLineage.representativeId).toBeNull()
  })

  it('freshPhysicsLineage() factory matches the lineage embedded in freshVehicleDraft (modulo timestamp)', () => {
    // Two callers that need to reset lineage independently must
    // produce identical shapes. Drift here would mean
    // `useVehicleStore.reset()` and a hand-call to
    // `freshPhysicsLineage()` could produce different scratch states.
    const a = freshPhysicsLineage()
    const b = freshVehicleDraft().physicsLineage
    expect(a.kind).toBe(b.kind)
    expect(a.representativeId).toBe(b.representativeId)
    // recordedAt timestamps differ by sub-millisecond — assert format,
    // not exact value.
    expect(typeof a.recordedAt).toBe('string')
    expect(typeof b.recordedAt).toBe('string')
  })

  it('PHYSICS_LINEAGE_KINDS lists exactly the three valid kinds', () => {
    // Parity gate (Workstream B's `tools/check_physics_lineage_parity.py`)
    // cross-references this list against the Pydantic Literal. Adding /
    // removing a kind here MUST be mirrored on both sides.
    expect([...PHYSICS_LINEAGE_KINDS].sort()).toEqual(
      ['family-default', 'library-clone', 'scratch'].sort(),
    )
    // Type-level: each member must be assignable to PhysicsLineageKind.
    const assignable: PhysicsLineageKind[] = [...PHYSICS_LINEAGE_KINDS]
    expect(assignable).toHaveLength(3)
    // Ensure the lineage type is structurally usable downstream.
    const lineage: PhysicsLineage = freshPhysicsLineage()
    expect(lineage.kind).toBe('scratch')
  })
})
