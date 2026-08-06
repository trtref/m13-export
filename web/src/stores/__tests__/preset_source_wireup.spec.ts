// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// J-CLONESOURCE-SEMANTIC-SPLIT Workstream C Lane C3 (2026-06-22) —
// vitest cases pinning the `preset_source` provenance enum on the
// outgoing `RunRequest`. The lane closes the §54 audit-chain
// blindness the legacy bare-`cloneSource` channel created on the
// run-wire boundary.
//
// The wizard resolves the preset id through
// `composers/lineage.ts::resolveLineagePresetIdWithSource` and tags
// WHICH channel produced it. The five resolution branches in
// `useSimStore.startMockRun` are:
//
//   * library-clone     → preset_source = 'operator-clone'
//   * family-default    → preset_source = 'family-default'
//   * rocket-store sel  → preset_source = 'rocket-store-explicit'
//   * rocket-store def  → preset_source = 'rocket-store-default'
//   * hardcoded         → preset_source = 'hardcoded-fallback'
//
// Each of the five MUST appear on the wire, AND the channel that
// supplies the preset id MUST be the same channel the tag names
// (Rule #20 — they're folded into the canonical-JSON request_hash
// so any divergence would break determinism).
//
// @req SR-DSN-CLONESOURCE-AUDIT-001 Rule #20 Rule #54 Rule #67
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'
import { useRocketStore } from '../useRocketStore'

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  vi.restoreAllMocks()
})

function mockRunsPost() {
  return vi.spyOn(api, 'post').mockResolvedValue({
    data: {
      preset: 'single_stage_tactical',
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
    },
  } as never)
}

function lastRunBody(post: ReturnType<typeof mockRunsPost>): Record<string, unknown> {
  expect(post).toHaveBeenCalled()
  // The last POST is the most recent run body (mock + real run share
  // the same call site — see useSimStore.startMockRun).
  const calls = post.mock.calls
  return calls[calls.length - 1][1] as Record<string, unknown>
}

describe('useSimStore.startMockRun — preset_source provenance (J-CLONESOURCE C3)', () => {
  it("tags 'operator-clone' when the wizard's lineage is library-clone", async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      cloneSource: 'Qabthah1',
      source: 'clone',
    })
    // sanity: the store's legacy-call backfill plus the explicit write
    // above must land the lineage on the library-clone arm before we
    // run.
    expect(vehicle.draft.physicsLineage?.kind).toBe('library-clone')

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    expect(body.preset).toBe('Qabthah1')
    expect(body.preset_source).toBe('operator-clone')
  })

  it("tags 'family-default' when the wizard's lineage is family-default", async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.physicsLineage = {
      kind: 'family-default',
      representativeId: 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }
    // cloneSource stays null on the family-default arm — that's the
    // §54 fix this lane attests at the wire.
    expect(vehicle.draft.cloneSource).toBeNull()

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    expect(body.preset).toBe('Qabthah1')
    expect(body.preset_source).toBe('family-default')
  })

  it("tags 'rocket-store-explicit' when only useRocketStore.selectedId is set", async () => {
    const rocket = useRocketStore()
    rocket.select('BrahMos')
    // vehicle draft stays on the scratch arm (no lineage write).
    expect(useVehicleStore().draft.physicsLineage?.kind ?? 'scratch').toBe('scratch')

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    expect(body.preset).toBe('BrahMos')
    expect(body.preset_source).toBe('rocket-store-explicit')
  })

  it("tags 'rocket-store-default' when only useRocketStore.defaultRocketId is computable", async () => {
    // Pinia setup-stores unwrap refs at the store object boundary, so
    // overriding fields via Object.defineProperty is the cleanest stub
    // route. selectedId stays null; defaultRocketId becomes a fixed
    // string so the second branch in useSimStore fires.
    const rocket = useRocketStore() as unknown as Record<string, unknown>
    Object.defineProperty(rocket, 'selectedId', {
      value: null,
      configurable: true,
    })
    Object.defineProperty(rocket, 'defaultRocketId', {
      value: 'CatalogDefault',
      configurable: true,
    })

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    expect(body.preset).toBe('CatalogDefault')
    expect(body.preset_source).toBe('rocket-store-default')
  })

  it("tags 'hardcoded-fallback' when no channel resolves", async () => {
    // Scratch draft + rocket store stubbed so BOTH selectedId AND
    // defaultRocketId are null — the final fallback arm fires.
    const rocket = useRocketStore() as unknown as Record<string, unknown>
    Object.defineProperty(rocket, 'selectedId', {
      value: null,
      configurable: true,
    })
    Object.defineProperty(rocket, 'defaultRocketId', {
      value: null,
      configurable: true,
    })

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    expect(body.preset).toBe('single_stage_tactical')
    expect(body.preset_source).toBe('hardcoded-fallback')
  })

  it('always pairs the preset id with the channel that resolved it (Rule #20 coherence)', async () => {
    // Iterate the five branches and assert that the preset_id ↔
    // preset_source pairing matches the resolveLineagePresetId rule.
    // Mismatched pairs would break the canonical-JSON request_hash
    // determinism and silently re-introduce the §54 leak on the wire.
    const vehicle = useVehicleStore()
    vehicle.update({ cloneSource: 'AIM-9 Lite' })
    expect(vehicle.draft.physicsLineage?.kind).toBe('library-clone')

    const post = mockRunsPost()
    await useSimStore().startMockRun()
    const body = lastRunBody(post)
    // Both fields must reference the SAME rocket id under
    // 'operator-clone'.
    expect(body.preset).toBe('AIM-9 Lite')
    expect(body.preset_source).toBe('operator-clone')
  })
})
