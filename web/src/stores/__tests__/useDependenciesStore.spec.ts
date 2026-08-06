// @vitest-environment jsdom
/**
 * Regression coverage for the artifact dependency DAG (DESIGN_VISION
 * §15.4). The cascade-invalidation walk is the part most likely to
 * break under refactor, so we exercise three scenarios:
 *
 *   1. Editing an upstream artifact invalidates every approved
 *      downstream that pinned the old hash.
 *   2. A no-op edit (same content hash) does NOT cascade.
 *   3. Approving a stage requires every direct upstream to already be
 *      approved.
 */
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useDependenciesStore } from '../useDependenciesStore'

beforeEach(() => {
  // Pinia + a clean localStorage for each test — the store persists,
  // so leaks across tests would mask regressions.
  setActivePinia(createPinia())
  if (typeof localStorage !== 'undefined') localStorage.clear()
})

describe('useDependenciesStore — cascade invalidation', () => {
  it('cascades invalidation downstream when vehicle hash changes', () => {
    const deps = useDependenciesStore()

    // Seed every stage with a content hash + sign each in dependency
    // order so all upstream pins are recorded.
    const stages = [
      'vehicle',
      'mission',
      'gnc',
      'simulate',
      'verify',
      'hardware',
      'validate',
    ] as const
    for (const id of stages) deps.commitArtifact(id, `${id}-v1`)
    for (const id of stages) deps.signArtifact(id, 'eng:alice', `sig-${id}`)
    expect(deps.invalidatedCount).toBe(0)

    // Mutate vehicle's content. The new hash mismatches every
    // downstream's pin, so every approved downstream should fall to
    // `invalidated`.
    deps.commitArtifact('vehicle', 'vehicle-v2')

    // Vehicle itself becomes `pending` (its own approval is revoked
    // because the content changed); every other stage was approved
    // and pinned the v1 hash → now invalidated.
    expect(deps.get('vehicle').status).toBe('pending')
    const downstreamOfVehicle = [
      'mission',
      'gnc',
      'simulate',
      'verify',
      'hardware',
      'validate',
    ] as const
    for (const id of downstreamOfVehicle) {
      expect(deps.get(id).status).toBe('invalidated')
      expect(deps.get(id).invalidationReason).toContain('vehicle')
    }
  })

  it('does not cascade when the content hash is unchanged', () => {
    const deps = useDependenciesStore()
    deps.commitArtifact('vehicle', 'vehicle-v1')
    deps.commitArtifact('mission', 'mission-v1')
    deps.signArtifact('vehicle', 'eng', 'sig-v')
    deps.signArtifact('mission', 'eng', 'sig-m')

    // Re-commit with the same hash — pinned upstream still matches,
    // so the downstream stays approved.
    deps.commitArtifact('vehicle', 'vehicle-v1')
    expect(deps.get('mission').status).toBe('approved')
  })

  it('revokes a stale local approval when the backend seal is missing', () => {
    const deps = useDependenciesStore()
    deps.commitArtifact('vehicle', 'vehicle-v1')
    deps.commitArtifact('mission', 'mission-v1')
    deps.signArtifact('vehicle', 'eng', 'sig-v')
    deps.signArtifact('mission', 'eng', 'sig-m')

    deps.invalidateArtifact(
      'vehicle',
      'vehicle approval revoked: backend record is not signed',
    )

    expect(deps.get('vehicle').status).toBe('invalidated')
    expect(deps.get('vehicle').signature).toBeNull()
    expect(deps.get('vehicle').signedPayloadHash).toBeNull()
    expect(deps.get('mission').status).toBe('invalidated')
    expect(deps.get('mission').invalidationReason).toContain('backend record')
  })

  it('refuses to sign a stage whose upstreams are not all approved', () => {
    const deps = useDependenciesStore()
    deps.commitArtifact('vehicle', 'v1')
    deps.commitArtifact('mission', 'm1')

    // Mission depends on vehicle — without vehicle's signature, this throws.
    expect(() => deps.signArtifact('mission', 'eng', 'sig')).toThrow(
      /upstream artifacts not all approved/,
    )

    deps.signArtifact('vehicle', 'eng', 'sig-v')
    expect(() => deps.signArtifact('mission', 'eng', 'sig-m')).not.toThrow()
    expect(deps.get('mission').status).toBe('approved')
  })

  it('refuses to create local authority for contained execution and burn stages', () => {
    const deps = useDependenciesStore()
    const beforeStorage = localStorage.getItem('jihad.deps.v2')

    expect(() => deps.commitArtifact('execution', 'retired-v2')).toThrow(
      /flight_execution_v2_contained/,
    )
    expect(() => deps.commitArtifact('burn', 'retired-burn')).toThrow(
      /flight_execution_v2_contained/,
    )
    expect(deps.get('execution').contentHash).toBeNull()
    expect(deps.get('burn').contentHash).toBeNull()
    expect(localStorage.getItem('jihad.deps.v2')).toBe(beforeStorage)
  })

  it('does not migrate stale v1 approvals into the v2 dependency graph', () => {
    localStorage.setItem(
      'jihad.deps.v1',
      JSON.stringify({
        execution: {
          status: 'approved',
          contentHash: 'retired-v2',
          signature: 'stale-signature',
        },
        simulate: {
          status: 'approved',
          contentHash: 'stale-sim',
          signature: 'stale-signature',
        },
      }),
    )
    setActivePinia(createPinia())

    const deps = useDependenciesStore()
    expect(deps.get('execution').status).not.toBe('approved')
    expect(deps.get('simulate').status).not.toBe('approved')
  })

  it('exposes a transitive downstream walk for UI tooltips', () => {
    const deps = useDependenciesStore()
    // Walking from `vehicle` should hit every stage that ultimately
    // depends on it — this powers the "vehicle.yaml has changed:
    // re-validate stages X, Y, Z" tooltip in TopNav.
    const downstream = deps.transitiveDownstream('vehicle').sort()
    expect(downstream).toEqual([
      'burn',
      'calibration',
      'execution',
      'gnc',
      'hardware',
      'mission',
      'simulate',
      'validate',
      'verify',
    ])
  })
})
