/**
 * Vitest unit tests for ``useVehicleStore`` — Phase 10.5 J-10.5.3.
 *
 * Covers the backend-sync layer the wizard now depends on:
 *
 *   * ``ensureCreated`` POSTs to ``/api/vehicles`` once + writes the
 *     server id into localStorage so subsequent sessions resume.
 *   * Network failure path keeps the wizard usable: state flips to
 *     ``offline``/``error`` and localStorage stays canonical.
 *   * Mutations are debounced + PATCHed against ``/draft``, but the
 *     PATCH is suppressed once the record is signed.
 *   * ``signDraftServer`` calls ``POST /sign`` and stores the canonical
 *     ``signedHash`` for the ApprovalGate to commit.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import * as vehiclesApi from '../../api/vehicles'
import { useVehicleStore } from '../useVehicleStore'
import { useToastStore } from '../useToastStore'
import { SOLID_DEFAULTS } from '../../api/propulsionPreview'
import type { StagePreviewInput } from '../../api/propulsionPreview'
import {
  buildDefaultAerodynamics,
  buildDefaultThermal,
  freshVehicleDraft,
  makeFreshStage,
} from '../../types/vehicle'
import type { StageSpec } from '../../types/vehicle'

// `useBaseline` (wired into useVehicleStore for the Sandbox diff badges in
// J-R7.34.x) watches `draft.cloneSource` with `immediate: true` and fetches
// the catalog spec via the global `fetch`. These store-sync tests never
// exercise the baseline, and the watcher's fetch pollutes the
// `rehydrateCatalogPropulsion` fetch-spy (which asserts NO fetch fires on the
// operator-authored happy path). Mock the composable to a static no-op handle
// so the store under test is isolated from the baseline network path.
// Closes MOCK_DEBT::usevehiclestore-rehydrate-baseline-watcher-flake via the
// entry's own option (a) (next useVehicleStore-touching session). The store
// imports both `useBaseline` + `deepFreeze` from this module, so both are
// stubbed; the spec uses neither `store.baseline*` nor `setBaselineForTesting`.
vi.mock('@/composables/useBaseline', () => ({
  useBaseline: () => ({
    baseline: { value: null },
    loading: { value: false },
    error: { value: null },
    refresh: async () => {},
  }),
  deepFreeze: <T>(o: T): T => o,
  _resetBaselineCache: () => {},
}))

function installLocalStorageShim(): void {
  const store = new Map<string, string>()
  const shim: Storage = {
    get length(): number {
      return store.size
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k)
    },
    setItem: (k: string, v: string) => {
      store.set(k, String(v))
    },
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  ;(globalThis as any).localStorage = shim
}

beforeEach(() => {
  vi.restoreAllMocks()
  vi.useFakeTimers()
  setActivePinia(createPinia())
  installLocalStorageShim()
  // J-R7.7.5.6 Rule #14 — storage keys bumped to v2 after the
  // FrameSpec / StageSpec / (historical) ThermalLimit half-camelCase
  // rename. ThermalLimit itself was later deleted in J-R7.31.36.
  localStorage.removeItem('jihad.vehicle.draft.v2')
  localStorage.removeItem('jihad.vehicle.serverId.v2')
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useVehicleStore — ensureCreated', () => {
  it('POSTs once + persists the server id', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-001',
        ownerActor: 'alice',
        draft: { name: '', family: null, source: 'new' },
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith('/vehicles', expect.any(Object))
    expect(store.serverId).toBe('veh-001')
    expect(store.serverState).toBe('synced')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe('veh-001')

    // Second call must be a no-op (already created).
    await store.ensureCreated()
    expect(post).toHaveBeenCalledTimes(1)
  })

  it('does not let a late create response replace a fork loaded in flight', async () => {
    let resolveCreate!: (value: unknown) => void
    vi.spyOn(api, 'post').mockImplementation(
      () => new Promise((resolve) => (resolveCreate = resolve)) as never,
    )

    const store = useVehicleStore()
    const pendingCreate = store.ensureCreated()
    await Promise.resolve()

    store.loadFromServer({
      id: 'veh-fork',
      ownerActor: 'operator',
      draft: {
        ...freshVehicleDraft(),
        name: 'Qabthah1 NAV sensitivity audit',
      },
      version: 1,
      parentVehicleId: null,
      variantOfRocketId: 'Qabthah1',
      signedAt: null,
      signedBy: null,
      signedHash: null,
    } as never)

    resolveCreate({
      data: {
        id: 'veh-late-create',
        ownerActor: 'operator',
        draft: { ...freshVehicleDraft(), name: 'Qabthah1' },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    })
    await pendingCreate

    expect(store.serverId).toBe('veh-fork')
    expect(store.draft.name).toBe('Qabthah1 NAV sensitivity audit')
    expect(store.variantOfRocketId).toBe('Qabthah1')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe('veh-fork')
  })

  it('flips to offline on a network error and keeps the wizard usable', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Network Error',
    })

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(store.serverId).toBeNull()
    expect(store.serverState).toBe('offline')
    expect(store.lastError).toContain('Network Error')
    // The wizard's createdAt is set even when the server is down.
    expect(store.draft.createdAt).not.toBeNull()
  })

  it('flips to error on a 4xx (validation rejected by server)', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: { status: 422, data: { detail: 'frame.lengthM must be > 0' } },
    })

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(store.serverState).toBe('error')
    // Post-2026-06-04 fix: the store surfaces the FastAPI `detail` field
    // (string envelope) so the operator sees WHAT was rejected, not just
    // "Request failed with status code 422". Mirrors the helper already
    // present in useSimulationScenarioStore + useScenarioStore (Rule
    // #23 follow-up to extract into shared `apiError.ts`).
    expect(store.lastError).toBe('frame.lengthM must be > 0')
  })

  // 2026-06-04 incident closure: a user PATCH on Qabthah1 returned 422
  // because Rule #74 (Cross-Field Invariant Discipline) caught a
  // cg-outside-frame violation. The wizard banner showed the useless
  // generic "Request failed with status code 422" — leaving the operator
  // with zero hint about which field/rule. This test pins the new
  // behaviour: the array-form Pydantic envelope surfaces the actual msg.
  it('surfaces Pydantic 422 array detail (Rule #74 violation) instead of generic axios message', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: [
            {
              loc: [],
              msg:
                'Value error, Rule #74 cg_within_frame: wet cg_x_m=0.5972 m ' +
                'is outside the body envelope [0, 0.5] m (frame.length_m). ' +
                'CG outside the body is geometrically impossible; check ' +
                'units (mm vs m).',
              type: 'value_error',
            },
          ],
        },
      },
    })

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(store.serverState).toBe('error')
    expect(store.lastError).toContain('Rule #74 cg_within_frame')
    expect(store.lastError).toContain('0.5972')
    expect(store.lastError).not.toBe('Request failed with status code 422')
  })

  // Companion test: multi-violation 422 (typical Rule #74 case where
  // BOTH wet cg AND dry cg fail at once) — the banner should show ALL
  // violations joined, not just the first.
  it('joins multiple Pydantic 422 errors so multi-violation patches show every reason', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: [
            {
              loc: [],
              msg: 'Rule #74 cg_within_frame: wet cg outside body',
              type: 'value_error',
            },
            {
              loc: [],
              msg: 'Rule #74 cg_within_frame: dry cg outside body',
              type: 'value_error',
            },
          ],
        },
      },
    })

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(store.lastError).toContain('wet cg outside body')
    expect(store.lastError).toContain('dry cg outside body')
  })

  // 2026-06-04: the same fix must also extract the Rule #70 / #71 / #67 /
  // #68 envelope shape (`{message, reason, rule}` object — used by
  // workflow-atomicity, mutation-concurrency, artifact-provenance, and
  // catalog-integrity failures). Pin the contract so a future refactor
  // doesn't silently drop the operator-actionable fields again.
  it('surfaces Rule #70/#71/#67/#68 envelope object detail', async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: {
            message: 'cannot sign: catalog tampered (manifest drift)',
            reason: "rocket 'Qabthah1' drifted",
            rule: 'Rule #68 — Source-of-Truth Integrity',
          },
        },
      },
    })

    const store = useVehicleStore()
    await store.ensureCreated()

    expect(store.lastError).toContain('catalog tampered')
    expect(store.lastError).toContain("Qabthah1' drifted")
    expect(store.lastError).toContain('Rule #68')
  })
})

describe('useVehicleStore — flush', () => {
  it('debounced PATCHes after a draft mutation', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-002',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'veh-002',
        ownerActor: 'a',
        draft: {},
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    // ensureCreated schedules a catch-up flush; advance past it.
    await vi.advanceTimersByTimeAsync(500)
    patch.mockClear()

    store.draft.name = 'Aurora'
    expect(patch).not.toHaveBeenCalled() // not yet — debounce in flight
    await vi.advanceTimersByTimeAsync(500)

    expect(patch).toHaveBeenCalledTimes(1)
    // Post-J-R7.RULE71.1 the call is `patch(url, body, config)` —
    // accept either 2-arg (legacy, no If-Match) or 3-arg (with the
    // OCC config) so this assertion is robust against the wire-arg
    // signature change.
    expect(patch).toHaveBeenCalledWith(
      '/vehicles/veh-002/draft',
      expect.objectContaining({ name: 'Aurora' }),
      expect.anything(),
    )
    expect(store.serverVersion).toBe(2)
    expect(store.serverState).toBe('synced')
  })

  it('does not PATCH after the record is signed', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      // /sign
      return {
        data: {
          id: 'v',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: '2026-05-08T00:00:00Z',
          signedBy: 'a',
          signedHash: 'deadbeef',
        },
      } as never
    })
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 99,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    await store.signDraftServer('initial')
    expect(store.serverState).toBe('signed')
    expect(store.signedHash).toBe('deadbeef')
    patch.mockClear()

    // Subsequent edits must NOT PATCH (record is locked).
    store.draft.name = 'after-sign'
    await vi.advanceTimersByTimeAsync(1000)
    expect(patch).not.toHaveBeenCalled()
  })

  // Rule #15 + Rule #29 (essential #6 fault-injection) — a PATCH that
  // 404s means the backend lost the record (in-memory `_STORE` reset on
  // restart) while localStorage kept the id. The store must drop the dead
  // id and re-create from the live draft so subsequent edits + the sign
  // land on a record that exists — instead of silently sticking to a dead
  // id and dead-ending the Page 1.9 sign gate with "vehicle '…' not found".
  it('recovers from a stale serverId on a PATCH 404 by re-creating the record', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'stale-id')
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'stale-id',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'fresh-id',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    vi.spyOn(api, 'patch').mockRejectedValue({
      message: 'Request failed with status code 404',
      response: {
        status: 404,
        data: { detail: "vehicle 'stale-id' not found" },
      },
    })

    const store = useVehicleStore()
    expect(store.serverId).toBe('stale-id')

    // A browser-restored id is read-only until GET proves which exact
    // record/version it represents. Only then may this test exercise the
    // independent "record disappeared between GET and PATCH" race.
    expect(await store.rehydrateServerRecord()).toBe(true)

    store.draft.name = 'Recover' // schedules a debounced flush
    await vi.advanceTimersByTimeAsync(500) // flush → 404 → re-create

    expect(post).toHaveBeenCalledWith('/vehicles', expect.any(Object))
    expect(store.serverId).toBe('fresh-id')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe('fresh-id')
  })

  // ─────────────────────────────────────────────────────────────────
  // J-R7.RULE71.1 — Rule #71 Mutation Concurrency (SG-7 closure)
  //
  // Pre-J-R7.RULE71.1 a PATCH /draft was sent WITHOUT any
  // optimistic-concurrency header, so Tab A's edits could be
  // overwritten by Tab B's stale PATCH (lost-update anomaly).
  // Post-fix the store sends `If-Match: <serverVersion>`; on 409
  // the store refetches the canonical server draft, surfaces a
  // workflow-level warning, and returns false so the sign workflow
  // (Rule #70) refuses to seal until the operator re-applies.
  //
  // Three tests pin the contract:
  //   1. flush() forwards `If-Match` (verifies the wire wiring).
  //   2. Stale-409 → refetch + state update + warning toast +
  //      return false.
  //   3. Stale-409 + refetch also fails → error surfaces, doesn't
  //      silently swallow the concurrent-edit signal.
  // ─────────────────────────────────────────────────────────────────

  it('Rule #71: flush() forwards If-Match with current serverVersion', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 5,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 6,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    // Drain the catch-up flush so its If-Match (with version=5) is
    // observable; then trigger a fresh edit.
    await vi.advanceTimersByTimeAsync(500)
    expect(store.serverVersion).toBe(6)
    patch.mockClear()

    store.draft.name = 'WithIfMatch'
    await vi.advanceTimersByTimeAsync(500)

    expect(patch).toHaveBeenCalledTimes(1)
    // axios.patch(url, body, config) — config is the 3rd arg.
    const call = patch.mock.calls[0]
    expect(call[0]).toBe('/vehicles/v/draft')
    const config = call[2] as { headers?: Record<string, string> } | undefined
    expect(config?.headers?.['If-Match']).toBe('6')
  })

  it('Rule #71: on stale 409, refetches the server draft + warns + leaves state synced', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: { name: 'original' },
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    // First PATCH (catch-up from ensureCreated) succeeds → version 2.
    // Second PATCH (user edit) returns 409 stale.
    let patchCallCount = 0
    vi.spyOn(api, 'patch').mockImplementation(async () => {
      patchCallCount += 1
      if (patchCallCount === 1) {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: { name: 'original' },
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      // 2nd call: another tab raced ahead to version 7.
      throw {
        message: 'Request failed with status code 409',
        response: {
          status: 409,
          data: {
            detail: {
              message:
                'patch blocked: draft version mismatch (concurrent edit detected)',
              reason:
                'client expected version 2, server has 7 — refetch the draft to see the latest changes, then re-apply your edits.',
              rule: 'Rule #71 — Mutation Concurrency Discipline',
              stored_version: 7,
              expected_version: 2,
            },
          },
        },
      }
    })
    // The refetch (GET /vehicles/v) returns the canonical state.
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: { name: 'from-other-tab' },
        version: 7,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500) // catch-up flush settles
    expect(store.serverVersion).toBe(2)

    // Now the user edits — the PATCH will 409.
    store.draft.name = 'my-edit'
    await vi.advanceTimersByTimeAsync(500)

    // The store should have refetched (server's "from-other-tab" wins).
    expect(store.draft.name).toBe('from-other-tab')
    expect(store.serverVersion).toBe(7)
    // serverState SHOULD be 'synced' — we recovered, we're not in an
    // error state, but lastError carries the workflow warning.
    expect(store.serverState).toBe('synced')
    expect(store.lastError).toContain('Another tab modified')
    expect(store.lastError).toContain('re-apply')
  })

  it('Rule #71: on stale 409 with failed refetch, surfaces the dual failure', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    let patchCallCount = 0
    vi.spyOn(api, 'patch').mockImplementation(async () => {
      patchCallCount += 1
      if (patchCallCount === 1) {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      throw {
        message: 'Request failed with status code 409',
        response: {
          status: 409,
          data: {
            detail: {
              message:
                'patch blocked: draft version mismatch (concurrent edit detected)',
              reason: 'stale',
              rule: 'Rule #71 — Mutation Concurrency Discipline',
              stored_version: 3,
              expected_version: 2,
            },
          },
        },
      }
    })
    // Refetch fails — network drop during recovery.
    vi.spyOn(api, 'get').mockRejectedValue({ message: 'Network Error' })

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500)

    store.draft.name = 'my-edit'
    await vi.advanceTimersByTimeAsync(500)

    // The store could NOT recover — surface the dual failure clearly.
    expect(
      store.serverState === 'offline' || store.serverState === 'error',
    ).toBe(true)
    expect(store.lastError).toContain('Concurrent edit detected')
    expect(store.lastError).toContain('refresh failed')
  })

  it('409 from already-signed draft refetches the frozen record and stops save retries', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    let patchCallCount = 0
    vi.spyOn(api, 'patch').mockImplementation(async () => {
      patchCallCount += 1
      if (patchCallCount === 1) {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      // 2nd: the legacy "vehicle is signed" 409 (string detail, no Rule #71 envelope).
      throw {
        message: 'Request failed with status code 409',
        response: {
          status: 409,
          data: {
            detail: 'vehicle is signed and frozen; create a new draft instead',
          },
        },
      }
    })
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 99,
        signedAt: '2026-06-04T10:00:00Z',
        signedBy: 'a',
        signedHash: 'cafe',
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500)

    store.draft.name = 'attempted-after-sign'
    await vi.advanceTimersByTimeAsync(500)

    // A signed/frozen 409 means the backend is now authoritative and
    // immutable. Refetch it, mark the store signed, and do not leave a
    // retryable save error looping in the UI.
    expect(getSpy).toHaveBeenCalledWith('/vehicles/v')
    expect(store.serverState).toBe('signed')
    expect(store.signedAt).toBe('2026-06-04T10:00:00Z')
    expect(store.signedHash).toBe('cafe')
    expect(store.lastError).toBeNull()
  })
})

describe('useVehicleStore — signDraftServer', () => {
  // Shared catch-up PATCH mock for the sign tests.
  //
  // Rule #70 (J-R7.RULE70.1) added a `flush()` return-value gate to
  // `signDraftServer`: if the catch-up flush from `ensureCreated`
  // fails (no mock → axios rejects), the sign is now refused before
  // even calling `/sign`. Pre-Rule-70 the tests "worked" only because
  // the silent-flush-failure bug they're meant to exercise let the
  // sign proceed regardless. We now mock PATCH to succeed so the
  // tests honestly exercise the SIGN path, not an accidentally-
  // surfaced PATCH-failure path.
  function mockSuccessfulPatch(): void {
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
  }

  it('returns the canonical hash on success', async () => {
    mockSuccessfulPatch()
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      return {
        data: {
          id: 'v',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: '2026-05-08T00:00:00Z',
          signedBy: 'a',
          signedHash: 'cafef00d',
        },
      } as never
    })
    const store = useVehicleStore()
    await store.ensureCreated()
    const r = await store.signDraftServer('test')
    expect(r?.signedHash).toBe('cafef00d')
    expect(store.signedHash).toBe('cafef00d')
    expect(store.serverState).toBe('signed')
  })

  it('returns null when the backend rejects (e.g. completeness gap)', async () => {
    mockSuccessfulPatch()
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      throw {
        message: 'Request failed with status code 400',
        response: {
          status: 400,
          data: {
            detail: {
              message: 'incomplete',
              gaps: [{ field: 'name', detail: 'required' }],
            },
          },
        },
      }
    })
    const store = useVehicleStore()
    await store.ensureCreated()
    const r = await store.signDraftServer()
    expect(r).toBeNull()
    expect(store.serverState).toBe('error')
    expect(store.signedHash).toBeNull()
    // Root-cause fix (Rule #13 + #15): the backend's precise reason now
    // lands in `lastError` (which `signVehicleOnServer` forwards to the
    // ApprovalGate), NOT axios's opaque "status code 400". Pre-fix the
    // operator saw a blanket "check connectivity" for an incomplete draft.
    expect(store.lastError).toContain('incomplete')
    expect(store.lastError).toContain('name')
    expect(store.lastError).not.toContain('status code 400')
  })

  it('surfaces the completeness gap fields in a toast (F6 — Rule #13)', async () => {
    mockSuccessfulPatch()
    const toast = useToastStore()
    const errSpy = vi.spyOn(toast, 'error').mockImplementation(() => 0)
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      throw {
        message: 'Request failed with status code 400',
        response: {
          status: 400,
          data: {
            detail: {
              message: 'vehicle draft is incomplete',
              gaps: [
                { field: 'frame', detail: 'frame geometry must be filled' },
                { field: 'stages', detail: 'at least one stage is required' },
              ],
            },
          },
        },
      }
    })
    const store = useVehicleStore()
    await store.ensureCreated()
    const r = await store.signDraftServer()
    expect(r).toBeNull()
    // Pre-F6 `extractDetail` ignored the `{message, gaps}` object shape, so
    // the toast body was empty — the operator saw "rejected (400)" with no
    // clue WHICH fields were missing. Now it names them.
    expect(errSpy).toHaveBeenCalled()
    const body = String(errSpy.mock.calls.at(-1)?.[1] ?? '')
    expect(body).toContain('frame')
    expect(body).toContain('stages')
  })

  // Rule #15 + Rule #29 (essential #6 fault-injection) — the live bug at
  // the Page 1.9 sign gate: a backend restart cleared the in-memory store
  // while localStorage kept the id, so `POST /sign` 404s with
  // "vehicle '…' not found" and the operator dead-ends. The store now
  // drops the dead id, re-creates from the current draft, and retries the
  // sign on the fresh id — self-healing without operator intervention.
  it('recovers from a stale serverId (backend lost the record) and retries the sign', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'stale-id')
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'stale-id',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url: string) => {
        if (url === '/vehicles') {
          // Re-create POST → fresh id carrying the current draft.
          return {
            data: {
              id: 'fresh-id',
              ownerActor: 'a',
              draft: {},
              version: 1,
              signedAt: null,
              signedBy: null,
              signedHash: null,
            },
          } as never
        }
        if (url === '/vehicles/stale-id/sign') {
          throw {
            message: 'Request failed with status code 404',
            response: {
              status: 404,
              data: { detail: "vehicle 'stale-id' not found" },
            },
          }
        }
        if (url === '/vehicles/fresh-id/sign') {
          return {
            data: {
              id: 'fresh-id',
              ownerActor: 'a',
              draft: {},
              version: 2,
              signedAt: '2026-05-30T00:00:00Z',
              signedBy: 'a',
              signedHash: 'beefcafe',
            },
          } as never
        }
        throw new Error(`unexpected POST ${url}`)
      })

    const store = useVehicleStore()
    expect(store.serverId).toBe('stale-id')

    const r = await store.signDraftServer('seal')
    expect(r?.signedHash).toBe('beefcafe')
    expect(store.serverId).toBe('fresh-id')
    expect(store.signedHash).toBe('beefcafe')
    expect(store.serverState).toBe('signed')
    expect(store.lastError).toBeNull()
    expect(post).toHaveBeenCalledWith('/vehicles', expect.any(Object))
    expect(post).toHaveBeenCalledWith(
      '/vehicles/fresh-id/sign',
      expect.any(Object),
    )
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe('fresh-id')
  })

  it('surfaces the re-create failure (network down) instead of the stale 404', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'stale-id')
    vi.spyOn(api, 'get').mockResolvedValue({
      data: {
        id: 'stale-id',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        throw { message: 'Network Error' } // re-create itself fails — offline
      }
      if (url === '/vehicles/stale-id/sign') {
        throw {
          message: 'Request failed with status code 404',
          response: {
            status: 404,
            data: { detail: "vehicle 'stale-id' not found" },
          },
        }
      }
      throw new Error(`unexpected POST ${url}`)
    })

    const store = useVehicleStore()
    const r = await store.signDraftServer()
    expect(r).toBeNull()
    expect(store.serverId).toBeNull()
    expect(store.serverState).toBe('offline')
    // `ensureCreated` parked the real (network) cause; the operator does
    // NOT see the stale "not found" 404 as the surfaced reason.
    expect(store.lastError).toContain('Network Error')
    expect(store.lastError).not.toContain('not found')
  })

  // ─────────────────────────────────────────────────────────────────
  // J-R7.RULE70.1 — Rule #70 Workflow Atomicity (SG-6 closure)
  //
  // Pre-J-R7.RULE70.1 the store's `signDraftServer` did `await flush()`
  // unconditionally and proceeded to `signOnce()` regardless of the
  // PATCH outcome. A validation-422 / network drop on the in-flight
  // PATCH was reported via a toast but the SIGN proceeded anyway, so
  // the resulting Ed25519 signature pinned the SERVER state (older
  // than the local draft) — the operator approved bytes they had
  // never seen.
  //
  // These three tests pin the closure contract:
  //   1. The 422 path on the inflight PATCH MUST refuse the sign +
  //      surface the workflow-level error (not just the underlying
  //      save error).
  //   2. The successful sign path MUST forward `expectedVersion` to
  //      the backend (the optimistic-concurrency wire), so the
  //      defense-in-depth check on the server side is actually
  //      exercised.
  //   3. A 409 from the backend (stale version detected server-side)
  //      MUST land in `lastError` as a comprehensible message + leave
  //      the record unsigned — the operator can recover by reloading.
  // ─────────────────────────────────────────────────────────────────

  it('Rule #70: refuses to sign when the inflight PATCH 422s (SG-6 closure)', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    // PATCH always 422 — simulates a validation error on the inflight
    // save (e.g. an operator typed a value the server rejects).
    vi.spyOn(api, 'patch').mockRejectedValue({
      message: 'Request failed with status code 422',
      response: {
        status: 422,
        data: {
          detail: [
            { msg: 'invalid frame.lengthM', loc: ['body', 'frame', 'lengthM'] },
          ],
        },
      },
    })

    const store = useVehicleStore()
    await store.ensureCreated()
    // Trigger an edit so a PATCH is debounced + pending.
    store.update({ name: 'about-to-fail' })
    // Don't wait for the debounce — the test simulates "operator
    // clicked Sign while the PATCH was still inflight". Force the
    // sign to run with `pendingFlush=true`, which exercises the
    // `await flush()` branch in signDraftServer.
    const r = await store.signDraftServer('attempted-during-422')

    // Pre-J-R7.RULE70.1 this returned the sign result (valid Ed25519
    // signature on the stale server state). Post-fix it MUST be null.
    expect(r).toBeNull()
    // The operator-facing error must name the workflow-level blockage
    // (sign blocked because save failed), not just repeat the raw 422.
    expect(store.lastError).toContain('Sign blocked')
    expect(store.lastError).toContain('pending changes failed to save')
    // The record must still be unsigned.
    expect(store.signedHash).toBeNull()
    expect(store.signedAt).toBeNull()
    expect(store.serverState).toBe('error')
  })

  it('Rule #70: forwards expectedVersion to the backend sign request', async () => {
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url: string) => {
        if (url === '/vehicles') {
          return {
            data: {
              id: 'v',
              ownerActor: 'a',
              draft: {},
              version: 1,
              signedAt: null,
              signedBy: null,
              signedHash: null,
            },
          } as never
        }
        // sign endpoint
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 2,
            signedAt: '2026-06-04T10:00:00Z',
            signedBy: 'a',
            signedHash: 'deadbeef',
          },
        } as never
      })
    // PATCH bumps version to 2 → `serverVersion` becomes 2 → the next
    // sign call MUST forward `expectedVersion=2` as the OCC guard.
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: { name: 'after-patch' },
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    store.update({ name: 'after-patch' })
    await vi.advanceTimersByTimeAsync(500) // let the debounce + PATCH land
    expect(store.serverVersion).toBe(2)

    await store.signDraftServer('with-version')

    // Find the sign call (second POST after the initial create) and
    // inspect its body. `expectedVersion` MUST equal serverVersion.
    const signCalls = post.mock.calls.filter(
      ([url]) => typeof url === 'string' && url.endsWith('/sign'),
    )
    expect(signCalls).toHaveLength(1)
    const [, body] = signCalls[0] as [
      string,
      { summary: string; expectedVersion?: number },
    ]
    expect(body.expectedVersion).toBe(2)
    expect(body.summary).toBe('with-version')
  })

  it('Rule #70: surfaces backend 409 stale-version as an actionable error', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      // The sign endpoint rejects with the Rule #70 envelope — the
      // server's defense-in-depth fired (another tab raced ahead).
      throw {
        message: 'Request failed with status code 409',
        response: {
          status: 409,
          data: {
            detail: {
              code: 'version_conflict',
              message:
                'sign blocked: draft version mismatch (concurrent edit detected)',
              reason:
                'client expected version 1, server has 3 — reload the page to pick up the latest, review the new state, then sign again.',
              rule: 'Rule #70 — Workflow Atomicity Discipline',
              stored_version: 3,
              expected_version: 1,
            },
          },
        },
      }
    })
    // The PATCH from `ensureCreated`'s catch-up flush would otherwise
    // 404 (no mock), tripping the Rule #70 frontend gate before we
    // ever reach the backend 409. Mock PATCH to succeed so the test
    // exercises the actual 409 surface, not the frontend pre-check.
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    const toast = useToastStore()
    const toastError = vi.spyOn(toast, 'error')
    await store.ensureCreated()
    // Let any debounced catch-up PATCH settle before the sign so we
    // enter `signDraftServer` with `pendingFlush=false` + no inflight.
    await vi.advanceTimersByTimeAsync(500)
    const r = await store.signDraftServer('attempted-stale')
    expect(r).toBeNull()
    expect(store.signedHash).toBeNull()
    expect(store.serverState).toBe('error')
    // The operator-facing message must carry the version-mismatch
    // semantic — `formatSignError` extracts the backend's `message`
    // field from the `{message, reason, rule, ...}` Rule #70 envelope.
    const msg = store.lastError ?? ''
    expect(msg.includes('version mismatch') || msg.includes('concurrent')).toBe(
      true,
    )
    expect(toastError).toHaveBeenCalledWith(
      expect.stringContaining('concurrent update'),
      expect.stringContaining('version mismatch'),
    )
  })
})

describe('useVehicleStore — reset', () => {
  it('clears draft + server id + persisted localStorage keys', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'old',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    expect(store.serverId).toBe('old')

    store.reset()
    expect(store.serverId).toBeNull()
    expect(store.serverState).toBe('idle')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBeNull()
  })
})

describe('useVehicleStore — loadFromServer rehydration', () => {
  function aliasRecord() {
    return {
      id: 'veh-from-server',
      ownerActor: 'alice',
      version: 7,
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
      draft: {
        name: 'Qabthah1',
        family: 'anti_tank_atgm',
        source: 'clone',
        cloneSource: 'Qabthah1',
        missionClass: 'single_stage_tactical',
        frame: {
          lengthM: 1.094,
          diameterM: 0.13,
          finenessRatio: 8.415,
          wallThicknessMm: 2,
        },
        stages: [
          {
            index: 1,
            name: 'Booster',
            finConfig: 'X',
            finCount: 4,
            finLocation: 'tail',
            lengthM: 1.094,
            massProperties: {
              wet: { massKg: 12.74, cgXM: 0.5721, inertiaKgm2: [3, 3, 3] },
              dry: { massKg: 11.11, cgXM: 0.5684, inertiaKgm2: [3, 3, 3] },
            },
          },
        ],
        massProperties: {
          wet: { massKg: 12.74, cgXM: 0.5721, inertiaKgm2: [3, 3, 3] },
          dry: { massKg: 11.11, cgXM: 0.5684, inertiaKgm2: [3, 3, 3] },
        },
        visitedPages: ['frame', 'stages', 'mass', 'aerodynamics', 'thermal'],
      },
    }
  }

  it('converts backend alias keys before assigning the Pinia draft', () => {
    const store = useVehicleStore()
    store.loadFromServer(aliasRecord() as never)

    expect(store.serverId).toBe('veh-from-server')
    expect(store.serverVersion).toBe(7)
    expect(store.serverState).toBe('synced')
    expect(store.draft.frame?.diameter_m).toBe(0.13)
    expect(
      (store.draft.frame as unknown as Record<string, unknown>).diameterM,
    ).toBeUndefined()
    expect(store.draft.massProperties?.wet.mass_kg).toBe(12.74)
    expect(
      (store.draft.massProperties?.wet as unknown as Record<string, unknown>)
        .massKg,
    ).toBeUndefined()
    expect(store.draft.stages[0]?.length_m).toBe(1.094)
    expect(
      (store.draft.stages[0] as unknown as Record<string, unknown>).lengthM,
    ).toBeUndefined()
    expect(store.draft.visitedPages).toEqual([
      'aerodynamics',
      'frame',
      'mass',
      'stages',
      'thermal',
    ])

    // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — STORAGE_KEY bumped
    // from `jihad.vehicle.draft.v3` to `jihad.vehicle.draft.v4`. The
    // cached shape is otherwise unchanged.
    const cached = JSON.parse(localStorage.getItem('jihad.vehicle.draft.v4')!)
    expect(cached.frame.diameter_m).toBe(0.13)
    expect(cached.frame.diameterM).toBeUndefined()
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe(
      'veh-from-server',
    )
  })

  it('does not invent entry or mission-class visits from authored values', () => {
    const store = useVehicleStore()
    store.loadFromServer(aliasRecord() as never)

    expect(store.completionRatio.ratio).toBeCloseTo(5 / 7, 5)
    expect(store.draft.visitedPages).toEqual([
      'aerodynamics', 'frame', 'mass', 'stages', 'thermal',
    ])
  })

  it('never treats browser-restored visitedPages as server evidence', () => {
    const forged = freshVehicleDraft()
    forged.visitedPages = [
      'entry', 'mission-class', 'frame', 'stages', 'mass',
      'aerodynamics', 'thermal',
    ]
    localStorage.setItem('jihad.vehicle.draft.v4', JSON.stringify(forged))

    setActivePinia(createPinia())
    const store = useVehicleStore()

    expect(store.draft.visitedPages).toEqual([])
    expect(store.completionRatio.visitedPages).toEqual([])
    expect(store.completionRatio.ratio).toBe(0)
  })

  it('requires a matching server receipt even if local code tampers with visitedPages', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        vehicleId: 'veh-visit',
        pageSlug: 'entry',
        visitedAt: '2026-07-31T00:00:00Z',
        visitedPages: ['entry'],
      },
    } as never)
    const store = useVehicleStore()
    store.serverId = 'veh-visit'
    store.draft.visitedPages = ['entry']

    expect(store.completionRatio.ratio).toBe(0)
    expect(await store.recordVisit('entry')).toBe(true)
    expect(post).toHaveBeenCalledWith('/vehicles/veh-visit/visits/entry')
    expect(store.completionRatio.visitedPages).toEqual(['entry'])
    expect(store.completionRatio.ratio).toBeCloseTo(1 / 7, 5)
  })

  it('merges concurrent visit receipts monotonically when responses arrive out of order', async () => {
    let resolveEntry!: (value: never) => void
    let resolveFrame!: (value: never) => void
    vi.spyOn(api, 'post').mockImplementation((url: string) => {
      return new Promise<never>((resolve) => {
        if (url.endsWith('/entry')) resolveEntry = resolve
        else resolveFrame = resolve
      }) as never
    })
    const store = useVehicleStore()
    store.serverId = 'veh-visit'

    const entryRequest = store.recordVisit('entry')
    const frameRequest = store.recordVisit('frame')
    resolveFrame({
      data: {
        vehicleId: 'veh-visit', pageSlug: 'frame',
        visitedAt: '2026-07-31T00:00:01Z',
        visitedPages: ['entry', 'frame'],
      },
    } as never)
    expect(await frameRequest).toBe(true)
    resolveEntry({
      data: {
        vehicleId: 'veh-visit', pageSlug: 'entry',
        visitedAt: '2026-07-31T00:00:00Z',
        visitedPages: ['entry'],
      },
    } as never)
    expect(await entryRequest).toBe(true)

    expect(store.completionRatio.visitedPages).toEqual(['entry', 'frame'])
  })
})

// ───────────────────────────────────────────────────────────────────────
// J-R7.RULE94.BLANK — startBlankDraft() helper
// ───────────────────────────────────────────────────────────────────────
//
// Founding context: pre-fix "Start blank" CTAs navigated to the wizard
// WITHOUT resetting the store; operators landing on the wizard saw
// a clone of a library rocket from a previous session. The helper
// is the canonical entry point — these tests pin its contract:
//
//   1. wipes the draft entirely (every field back to factory blank,
//      no cloneSource leak)
//   2. clears server id + signedAt + signedHash (a blank draft is a
//      new server record, not a continuation)
//   3. publishes Rule #77 cross-tab events (so sibling tabs see the
//      cloneSource clear)
//   4. idempotent on an already-blank store (no spurious events,
//      no spurious PATCH)
//   5. survives the "operator was deep into a clone" worst case
//      (cloneSource truthy + signed + serverId set)
describe('useVehicleStore — Rule #94 startBlankDraft helper', () => {
  it('wipes a populated clone draft back to factory blank', () => {
    const store = useVehicleStore()
    // Simulate the "operator cloned Qabthah1 in a prior session"
    // state that the founding incident describes.
    store.update({
      name: 'My Qabthah1 variant',
      cloneSource: 'Qabthah1',
      source: 'clone',
      frame: {
        length_m: 1.094,
        diameter_m: 0.13,
        finenessRatio: 8.4,
        wallThicknessMm: 2,
      },
    })
    expect(store.draft.cloneSource).toBe('Qabthah1')
    expect(store.draft.frame).not.toBeNull()
    expect(store.draft.name).toBe('My Qabthah1 variant')

    store.startBlankDraft()

    // Factory blank — every field back to `freshVehicleDraft()` defaults.
    expect(store.draft.name).toBe('')
    expect(store.draft.cloneSource).toBeNull()
    expect(store.draft.source).toBe('new')
    expect(store.draft.frame).toBeNull()
    expect(store.draft.stages).toEqual([])
    expect(store.draft.missionClass).toBeNull()
    expect(store.draft.massProperties).toBeNull()
    expect(store.draft.aerodynamics).toBeNull()
    expect(store.draft.thermal).toBeNull()
  })

  it('clears server id + signed state (a blank draft is a new record, not a continuation)', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'old-id',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: '2026-06-07T00:00:00Z',
        signedBy: 'tester',
        signedHash: 'sha256:fake-signed-hash',
      },
    } as never)
    const store = useVehicleStore()
    await store.ensureCreated()
    // Simulate the signed-state portion of the worst case.
    store.update({ cloneSource: 'Qabthah1', source: 'clone' })
    expect(store.serverId).toBe('old-id')

    store.startBlankDraft()

    expect(store.serverId).toBeNull()
    expect(store.signedAt).toBeNull()
    expect(store.signedHash).toBeNull()
    expect(store.serverState).toBe('idle')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBeNull()
  })

  it('is idempotent on an already-blank store (no exception, no leak)', () => {
    const store = useVehicleStore()
    expect(store.draft.cloneSource).toBeNull()
    expect(store.draft.frame).toBeNull()

    // Should be safe to call repeatedly — the rule explicitly forbids
    // confirm dialogs, so the helper is expected to be cheap + idempotent.
    expect(() => {
      store.startBlankDraft()
      store.startBlankDraft()
      store.startBlankDraft()
    }).not.toThrow()

    // Still blank — no surprise mutations.
    expect(store.draft.cloneSource).toBeNull()
    expect(store.draft.frame).toBeNull()
    expect(store.draft.source).toBe('new')
  })

  it('survives the founding D-incident: cloneSource + populated frame + populated stages all wiped atomically', () => {
    const store = useVehicleStore()
    // Maximally polluted state — the exact shape the founding
    // operator complaint reported («شَكل صاروخ + توليفَة»).
    store.update({
      name: 'Operator typed this',
      cloneSource: 'AIM-9 Lite',
      source: 'clone',
      missionClass: 'single-stage',
      frame: {
        length_m: 3.0,
        diameter_m: 0.127,
        finenessRatio: 23.6,
        wallThicknessMm: 1.5,
      },
      stages: [makeFreshStage(1), makeFreshStage(2)],
      massProperties: {
        wet: { mass_kg: 86, cg_x_m: 1.5, inertia_kgm2: [0.5, 12, 12] },
        dry: { mass_kg: 40, cg_x_m: 1.2, inertia_kgm2: [0.4, 8, 8] },
      },
    })
    expect(store.draft.cloneSource).toBe('AIM-9 Lite')
    expect(store.draft.stages.length).toBe(2)
    expect(store.draft.massProperties).not.toBeNull()

    store.startBlankDraft()

    // Every populated field MUST be blank — no partial wipe.
    expect(store.draft.name).toBe('')
    expect(store.draft.cloneSource).toBeNull()
    expect(store.draft.source).toBe('new')
    expect(store.draft.missionClass).toBeNull()
    expect(store.draft.frame).toBeNull()
    expect(store.draft.stages).toEqual([])
    expect(store.draft.massProperties).toBeNull()
  })

  it('delegates to reset() so cross-tab events fire (Rule #77 parity)', () => {
    // We do not spy on `reset()` directly (helper is a thin wrapper);
    // instead we verify the observable post-condition that BOTH calls
    // share: `localStorage` is wiped + `serverState` is 'idle'.
    const store = useVehicleStore()
    store.update({ cloneSource: 'X', source: 'clone' })

    store.startBlankDraft()

    // Same observable contract as reset() (verified by the `reset`
    // suite above) — proves the helper is not silently divergent.
    expect(store.serverState).toBe('idle')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBeNull()
    expect(store.draft.cloneSource).toBeNull()
  })

  it('matches the cross-validator contract: source==="new" AND cloneSource===null after the call', () => {
    // The vehicles.py:467-468 cross-validator rejects
    // `source='new' + cloneSource='X'` with HTTP 422; this test pins
    // that the helper produces a server-acceptable draft shape. The
    // pre-fix bug wrote only `source='new'` and left cloneSource
    // hanging.
    const store = useVehicleStore()
    store.update({ cloneSource: 'BrahMos', source: 'clone' })

    store.startBlankDraft()

    expect(store.draft.source).toBe('new')
    expect(store.draft.cloneSource).toBeNull()
    // The compound invariant the validator checks:
    //   NOT (source !== 'clone' AND cloneSource !== null)
    expect(
      !(store.draft.source !== 'clone' && store.draft.cloneSource !== null),
    ).toBe(true)
  })
})

// ───────────────────────────────────────────────────────────────────────
// J-R7.7.5.13 — Sentinel-aware catalog rehydration
// ───────────────────────────────────────────────────────────────────────
//
// Locks the three behaviours `VehicleWizardLayout.onMounted` depends on
// to recover the right T/W + Burn-time badges after:
//   * a stale-localStorage draft predating J-R7.7.5.9 ships
//     `stages[i].propulsion = SOLID_DEFAULTS` literally,
//   * a direct-URL bookmark skips the Library handlers, or
//   * a transient CSV fetch failure leaves the previous defaults in
//     place.
// The action MUST be a fast no-op on the happy path and MUST overwrite
// the placeholder with the catalog curve when needed.

function qabthahCatalogDraftSeed() {
  const draft = freshVehicleDraft()
  draft.name = 'Qabthah1'
  draft.family = 'anti_tank_atgm'
  draft.source = 'clone'
  draft.cloneSource = 'Qabthah1'
  draft.physicsLineage = {
    kind: 'library-clone',
    representativeId: 'Qabthah1',
    recordedAt: '2026-07-31T00:00:00Z',
  }
  draft.aerodynamics = buildDefaultAerodynamics()
  draft.thermal = buildDefaultThermal()
  draft.stages = [
    {
      ...makeFreshStage(1),
      role: 'boost',
      separationMode: 'cold',
      length_m: null,
      massProperties: null,
      aerodynamics: null,
      thermal: null,
      propulsion: {
        name: 'Booster',
        kind: 'solid',
        dry_mass_kg: 11.11,
        propellant_mass_kg: 1.63,
        solid: {
          ...SOLID_DEFAULTS,
          nominal_thrust_N: 850,
          burn_time_s: 4.77,
        },
        propulsion_mode: 'curve',
        thrust_curve_ref: 'Qabthah1/thrust_curve.csv',
      },
    },
  ]
  return draft
}

function installCatalogSeedStub() {
  return vi
    .spyOn(vehiclesApi, 'getCatalogVehicleDraftSeed')
    .mockResolvedValue(qabthahCatalogDraftSeed())
}

describe('useVehicleStore — rehydrateCatalogPropulsion', () => {
  it('is a no-op when the draft has no cloneSource (new vehicle)', async () => {
    const seedMock = installCatalogSeedStub()
    const store = useVehicleStore()
    // Default draft from `freshVehicleDraft()` → cloneSource is null.
    expect(store.draft.cloneSource).toBeNull()
    await store.rehydrateCatalogPropulsion()
    // No fetch fired — no rocket to rehydrate from.
    expect(seedMock).not.toHaveBeenCalled()
  })

  it('is a no-op when every stage already carries operator-authored propulsion', async () => {
    const seedMock = installCatalogSeedStub()
    const store = useVehicleStore()
    store.draft.cloneSource = 'Qabthah1'
    store.draft.aerodynamics = buildDefaultAerodynamics()
    store.draft.thermal = buildDefaultThermal()
    const operatorChoice: StagePreviewInput = {
      name: 'OperatorPick',
      kind: 'liquid',
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      liquid: {
        nominal_thrust_vac_N: 60_000,
        isp_vac_s: 320,
        isp_sl_s: 290,
        mixture_ratio: 2.5,
        throttle: 1.0,
        throttle_policy: { mode: 'constant' },
      },
      propulsion_mode: 'manual',
      thrust_curve_ref: 'Qabthah1/thrust_curve.csv',
    }
    store.draft.stages = [
      {
        index: 1,
        name: 'Booster',
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        // Explicit null means this operator-authored single-stage draft has
        // no cross-configuration continuity identity. `undefined` is reserved
        // as the legacy-catalog migration sentinel.
        finSetId: null,
        canardGeom: null,
        role: null,
        separationMode: null,
        length_m: null,
        massProperties: null,
        aerodynamics: null,
        thermal: null,
        propulsion: operatorChoice,
      } as StageSpec,
    ]
    await store.rehydrateCatalogPropulsion()
    // Skipped the network round-trip on the happy path.
    expect(seedMock).not.toHaveBeenCalled()
    // Operator's choice preserved unchanged. (Pinia wraps the draft
    // in a deep Proxy so `toBe` reference equality fails; `toEqual`
    // is the right semantic — "no mutation" → bit-identical contents.)
    expect(store.draft.stages[0]!.propulsion).toEqual(operatorChoice)
  })

  it('replaces stale SOLID_DEFAULTS with the catalog curve', async () => {
    const seedMock = installCatalogSeedStub()
    const store = useVehicleStore()
    store.draft.cloneSource = 'Qabthah1'
    store.draft.stages = [
      {
        index: 1,
        name: 'Booster',
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        canardGeom: null,
        propulsion: {
          name: 'Booster',
          kind: 'solid',
          dry_mass_kg: 11.11,
          propellant_mass_kg: 1.63,
          solid: { ...SOLID_DEFAULTS },
        },
      } as StageSpec,
    ]
    await store.rehydrateCatalogPropulsion()
    expect(seedMock).toHaveBeenCalledTimes(1)
    expect(seedMock).toHaveBeenCalledWith('Qabthah1')
    const updated = store.draft.stages[0]!.propulsion!
    expect(updated.kind).toBe('solid')
    // Real Qabthah1 burn ≈ 4.77 s — NOT the 30 s default.
    expect(updated.solid!.burn_time_s).toBeCloseTo(4.77, 2)
    // Real catalog nominal thrust lives between 500 and 2000 N.
    expect(updated.solid!.nominal_thrust_N).toBeGreaterThan(500)
    expect(updated.solid!.nominal_thrust_N).toBeLessThan(2000)
  })

  it('restores catalog defaults missing from stale clone snapshots', async () => {
    const seedMock = installCatalogSeedStub()
    const store = useVehicleStore()
    store.draft.name = 'Qabthah1'
    store.draft.family = 'anti_tank_atgm'
    store.draft.source = 'clone'
    store.draft.cloneSource = 'Qabthah1'
    store.draft.aerodynamics = null
    store.draft.thermal = null
    store.draft.stages = [
      {
        index: 1,
        name: 'Booster',
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        canardGeom: null,
        propulsion: null,
        role: null,
        separationMode: null,
        length_m: null,
        massProperties: null,
        aerodynamics: null,
        thermal: null,
      } as StageSpec,
    ]

    await store.rehydrateCatalogPropulsion()

    expect(seedMock).toHaveBeenCalledTimes(1)
    expect(store.draft.aerodynamics).toEqual(
      expect.objectContaining({ preset: 'tactical-tail' }),
    )
    expect(store.draft.thermal).toEqual(
      expect.objectContaining({ ablationMaterial: 'carbon-carbon' }),
    )
    expect(store.draft.stages[0]!.role).toBe('boost')
    expect(store.draft.stages[0]!.separationMode).toBe('cold')
    expect(store.draft.stages[0]!.propulsion?.thrust_curve_ref).toBe(
      'Qabthah1/thrust_curve.csv',
    )
    expect(store.draft.stages[0]!.massProperties).toBeNull()
    expect(store.draft.stages[0]!.aerodynamics).toBeNull()
    expect(store.draft.stages[0]!.thermal).toBeNull()
    expect(store.draft.stages[0]!.length_m).toBeNull()
  })

  it('repairs legacy library-clone lineage before hydrating catalog propulsion', async () => {
    const seedMock = installCatalogSeedStub()
    const store = useVehicleStore()
    store.draft.name = 'Qabthah1'
    store.draft.source = 'new'
    store.draft.cloneSource = null
    store.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'Qabthah1',
      recordedAt: '2026-07-04T00:00:00Z',
    }
    store.draft.stages = [
      {
        index: 1,
        name: 'Booster',
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        canardGeom: null,
        propulsion: null,
        role: null,
        separationMode: null,
        length_m: null,
        massProperties: null,
        aerodynamics: null,
        thermal: null,
      } as StageSpec,
    ]

    await store.rehydrateCatalogPropulsion()

    expect(seedMock).toHaveBeenCalledTimes(1)
    expect(store.draft.source).toBe('clone')
    expect(store.draft.cloneSource).toBe('Qabthah1')
    expect(store.draft.stages[0]!.propulsion?.thrust_curve_ref).toBe(
      'Qabthah1/thrust_curve.csv',
    )
    expect(store.draft.stages[0]!.propulsion?.solid?.burn_time_s).toBeCloseTo(
      4.77,
      2,
    )
  })

  // J-R7.7.5.14 — Mission-class ↔ stages reconciliation
  // ───────────────────────────────────────────────────────────────────
  // Locks the structural invariant declared in `vehicle_taxonomy.yaml`:
  //   single-stage → exactly 1 stage
  //   two-stage    → exactly 2 stages
  //   multi-stage  → at least 3 stages
  // The bug surfaced on Qabthah1 — operator picked "Two-stage" on
  // Page 1.1 and the rest of the wizard kept rendering 1 stage
  // because `pick()` only wrote `missionClass` and never reconciled
  // `draft.stages`.

  it('writes missionClass without touching stages when target is met (single-stage idempotent)', () => {
    const store = useVehicleStore()
    // freshVehicleDraft() starts with `stages: []`, so seed one
    // stage manually to mimic a wizard that already added a booster.
    store.draft.stages = [makeFreshStage(1)]
    store.setMissionClass('single-stage')
    expect(store.draft.missionClass).toBe('single-stage')
    expect(store.draft.stages).toHaveLength(1)
  })

  it('grows stages when picking two-stage from a single-stage draft (Qabthah1 user flow)', () => {
    const store = useVehicleStore()
    // Operator opened Qabthah1 (single-stage catalog) and is now
    // picking "Two-stage" on Page 1.1. The wizard MUST add a
    // sustainer; the page-2 promise ("staging count") is the contract.
    store.draft.stages = [makeFreshStage(1)]
    store.setMissionClass('two-stage')
    expect(store.draft.missionClass).toBe('two-stage')
    expect(store.draft.stages).toHaveLength(2)
    expect(store.draft.stages[0]!.name).toBe('Booster')
    expect(store.draft.stages[1]!.name).toBe('Sustainer')
    expect(store.draft.stages[1]).not.toHaveProperty('separationTimeS')
  })

  it('grows stages from empty (no-stages) draft on two-stage pick', () => {
    const store = useVehicleStore()
    // Defensive — fresh draft starts with `stages: []`. Picking
    // two-stage at this point must produce both Booster + Sustainer.
    expect(store.draft.stages).toHaveLength(0)
    store.setMissionClass('two-stage')
    expect(store.draft.stages).toHaveLength(2)
    expect(store.draft.stages.map((s) => s.name)).toEqual([
      'Booster',
      'Sustainer',
    ])
  })

  it('shrinks stages when picking single-stage from a two-stage draft', () => {
    const store = useVehicleStore()
    store.draft.stages = [makeFreshStage(1), makeFreshStage(2)]
    store.setMissionClass('single-stage')
    expect(store.draft.missionClass).toBe('single-stage')
    expect(store.draft.stages).toHaveLength(1)
    expect(store.draft.stages[0]!.name).toBe('Booster')
  })

  it('grows stages to 3 when picking multi-stage from single-stage', () => {
    const store = useVehicleStore()
    store.draft.stages = [makeFreshStage(1)]
    store.setMissionClass('multi-stage')
    expect(store.draft.missionClass).toBe('multi-stage')
    expect(store.draft.stages).toHaveLength(3)
    expect(store.draft.stages.map((s) => s.name)).toEqual([
      'Booster',
      'Sustainer',
      'Stage 3',
    ])
  })

  it('grows stages to 3 when picking multi-stage from two-stage', () => {
    const store = useVehicleStore()
    store.draft.stages = [makeFreshStage(1), makeFreshStage(2)]
    store.setMissionClass('multi-stage')
    expect(store.draft.stages).toHaveLength(3)
  })

  it('keeps 5 stages on multi-stage idempotent (>= 3 minimum)', () => {
    const store = useVehicleStore()
    // multi-stage means "3 or more"; an operator who has already
    // built a 5-stage Falcon-class rocket must not lose stages 4 + 5
    // when re-confirming multi-stage on Page 1.1.
    store.draft.stages = [
      makeFreshStage(1),
      makeFreshStage(2),
      makeFreshStage(3),
      makeFreshStage(4),
      makeFreshStage(5),
    ]
    store.setMissionClass('multi-stage')
    expect(store.draft.stages).toHaveLength(5)
  })

  it('shrinks 5 stages to 2 when the operator downgrades to two-stage', () => {
    const store = useVehicleStore()
    store.draft.stages = [
      makeFreshStage(1),
      makeFreshStage(2),
      makeFreshStage(3),
      makeFreshStage(4),
      makeFreshStage(5),
    ]
    store.setMissionClass('two-stage')
    expect(store.draft.stages).toHaveLength(2)
    expect(store.draft.stages[0]!.name).toBe('Booster')
    expect(store.draft.stages[1]!.name).toBe('Sustainer')
  })

  it('preserves existing stage authoring on growth (operator-edited Booster survives)', () => {
    const store = useVehicleStore()
    // Operator authored a custom booster on Page 1.3 (renamed it,
    // set fin count, separation timing). The reconciliation must
    // append a fresh sustainer without overwriting the booster.
    const authoredBooster: StageSpec = {
      ...makeFreshStage(1),
      name: 'Custom Booster',
      finCount: 6,
      finConfig: '+',
    }
    store.draft.stages = [authoredBooster]
    store.setMissionClass('two-stage')
    expect(store.draft.stages).toHaveLength(2)
    // Booster preserved (Pinia deep-Proxy, so toEqual not toBe).
    expect(store.draft.stages[0]).toEqual(authoredBooster)
    // Sustainer is the canonical fresh stage.
    expect(store.draft.stages[1]).toEqual(makeFreshStage(2))
  })

  it('reports the correct staging count to the live preview footer', () => {
    // Regression for the user's screenshot — the footer reads
    // `vehicle.draft.stages.length` directly. After picking
    // two-stage, the footer string MUST flip from "1 stage" to
    // "2 stages". This test fixes the contract at the data layer;
    // the .vue template is unchanged.
    const store = useVehicleStore()
    store.draft.stages = [makeFreshStage(1)]
    expect(store.draft.stages.length).toBe(1)
    store.setMissionClass('two-stage')
    expect(store.draft.stages.length).toBe(2)
  })

  it('surfaces a catalogRehydrateError when the canonical seed read fails', async () => {
    vi.spyOn(vehiclesApi, 'getCatalogVehicleDraftSeed').mockRejectedValue(
      new Error('seed endpoint failed'),
    )

    const store = useVehicleStore()
    expect(store.catalogRehydrateError).toBeNull()
    store.draft.cloneSource = 'Qabthah1'
    const stale: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 11.11,
      propellant_mass_kg: 1.63,
      solid: { ...SOLID_DEFAULTS },
    }
    store.draft.stages = [
      {
        index: 1,
        name: 'Booster',
        finConfig: 'X',
        finCount: 4,
        finLocation: 'tail',
        canardGeom: null,
        propulsion: stale,
      } as StageSpec,
    ]
    // Must not throw — resolves void even on failure.
    await expect(store.rehydrateCatalogPropulsion()).resolves.toBeUndefined()
    // J-R7.7.5.13-HONESTY — the failure is now SURFACED (not swallowed): the
    // wizard renders a warning that the design figures are stored/stale values,
    // not catalog truth.
    expect(store.catalogRehydrateError).not.toBeNull()
    // Stale entry remains (the badges keep showing the stored values until a
    // subsequent successful rehydration repairs them) — the wizard does not
    // crash. `toEqual` matches through Pinia's deep Proxy wrapping.
    expect(store.draft.stages[0]!.propulsion).toEqual(stale)
  })
})

// ─────────────────────────────────────────────────────────────────────
// J-R7.10.5-FOLLOWUP-2 — Implausible nominal_thrust_N migration.
//
// Stale localStorage drafts authored before the catalog parser shipped
// (J-R7.7.5.9) can hold a poisoned `nominal_thrust_N` (e.g. 5089 N for a
// Qabthah1 ATGM whose true catalog peak is 1005 N). `loadDraft()` must
// scrub those values on clone drafts so the next mount re-hydrates from
// the live thrust_curve.csv parser.
// ─────────────────────────────────────────────────────────────────────

describe('useVehicleStore — implausible nominal_thrust_N migration', () => {
  it('drops Qabthah1 5089/248/39 stale thrust on a clone draft (impulse > 5× budget)', () => {
    // The actual poisoned state surfaced on Qabthah1 cloned drafts:
    // T=5089 N, Isp=248 s, burn=39 s, m_prop=1.63 kg.
    //
    //   impulse_claimed = 5089 × 39 = 198,471 N·s
    //   budget          = 1.63 × 248 × 9.80665 ≈ 3,964 N·s
    //   ratio = 50× (far exceeds the 5× floor)
    //
    // T/W is also indicative: 5089/(12.74·9.81) ≈ 40.7. The migration
    // catches this via the impulse-over-budget rule even though T/W is
    // below the 50× per-kg cap.
    const poisoned = {
      name: 'Qabthah1',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: {
            name: 'Booster',
            kind: 'solid',
            dry_mass_kg: 11.11,
            propellant_mass_kg: 1.63,
            solid: { nominal_thrust_N: 5089, isp_s: 248, burn_time_s: 39 },
          },
        },
      ],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(poisoned))
    const store = useVehicleStore()
    // After migration, propulsion is null on the clone-draft stage so
    // the next catalog hydration repopulates it.
    expect(store.draft.stages[0]!.propulsion).toBeNull()
  })

  it('drops absurd per-kg thrust on a clone draft (T/W >> 50)', () => {
    const overpowered = {
      name: 'Test',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: {
            name: 'Booster',
            kind: 'solid',
            dry_mass_kg: 11.11,
            propellant_mass_kg: 1.63,
            // 200 kN / 12.74 kg → T/W ≈ 1600 (impossible).
            solid: { nominal_thrust_N: 200_000, isp_s: 250, burn_time_s: 1 },
          },
        },
      ],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(overpowered))
    const store = useVehicleStore()
    expect(store.draft.stages[0]!.propulsion).toBeNull()
  })

  it('preserves plausible thrust values within the upper bound', () => {
    const cleanQabthah1 = {
      name: 'Qabthah1',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: {
            name: 'Booster',
            kind: 'solid',
            dry_mass_kg: 11.11,
            propellant_mass_kg: 1.63,
            // Catalog-parsed mean (820 N for Qabthah1) is well below
            // the 63_700 N upper bound for a 12.74 kg stage.
            solid: { nominal_thrust_N: 820, isp_s: 248, burn_time_s: 4.77 },
          },
        },
      ],
    }
    localStorage.setItem(
      'jihad.vehicle.draft.v3',
      JSON.stringify(cleanQabthah1),
    )
    const store = useVehicleStore()
    expect(store.draft.stages[0]!.propulsion).not.toBeNull()
    expect(store.draft.stages[0]!.propulsion!.solid!.nominal_thrust_N).toBe(820)
  })

  it('leaves non-clone drafts alone (operator authoring is sacred)', () => {
    // Operator authored a custom rocket from scratch — even an
    // implausible thrust should not be silently dropped because the
    // operator is the source of truth.
    const handAuthored = {
      name: 'Custom',
      family: 'anti_tank_atgm',
      source: 'new',
      cloneSource: null,
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: {
            name: 'Booster',
            kind: 'solid',
            dry_mass_kg: 5.0,
            propellant_mass_kg: 2.0,
            solid: { nominal_thrust_N: 200_000, isp_s: 250, burn_time_s: 1 },
          },
        },
      ],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(handAuthored))
    const store = useVehicleStore()
    expect(store.draft.stages[0]!.propulsion).not.toBeNull()
    expect(store.draft.stages[0]!.propulsion!.solid!.nominal_thrust_N).toBe(
      200_000,
    )
  })

  it('idempotent: clean drafts pass through unchanged', () => {
    // NOTE: useVehicleStore.update() tests follow at end of file (signed-guard suite).
    // Run the load twice — the second pass must not destroy data the
    // first pass already cleaned.
    const clean = {
      name: 'Qabthah1',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: null,
        },
      ],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(clean))
    const a = useVehicleStore()
    expect(a.draft.stages[0]!.propulsion).toBeNull()
    setActivePinia(createPinia())
    const b = useVehicleStore()
    expect(b.draft.stages[0]!.propulsion).toBeNull()
  })
})

// ---------------------------------------------------------------------------
// J-CAT-SIGN-PERSIST (2026-07-05) — the signed lock must survive a reload.
//
// Founding bug (operator report): forked a LOCKED catalog reference (→ editable
// catalog-customized), signed the fork, went to the Mission stage, then
// returned to the vehicle — but the frozen fork had reverted to an EDITABLE
// "CATALOG CUSTOMIZED" surface. Root cause: the scenario lock persisted
// (`useScenarioStore` J-CAT-LOCK-PERSIST) and the backing record id persisted
// (SERVER_ID_KEY), but the sibling `signedAt` lived only in memory. So
// `isWizardLocked = isSigned || isCatalogReferenceLocked` had one durable half
// and one volatile half; a reload dropped the signed half and un-froze the
// record (Rule #89 identity continuity + Rule #103 mode-invariance drift).
// These tests pin the now-durable signed lock (SIGNED_STATE_KEY).
// ---------------------------------------------------------------------------
describe('useVehicleStore — J-CAT-SIGN-PERSIST signed lock survives reload', () => {
  const SIGNED_KEY = 'jihad.vehicle.signed.v2'

  // Fork + sign a vehicle through the store: POST /vehicles mints the fork id,
  // PATCH drains the catch-up flush, POST /vehicles/{id}/sign freezes it.
  async function signAForkedVehicle() {
    vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'veh-fork',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'veh-fork',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      // /vehicles/veh-fork/sign — the frozen record the operator sees.
      return {
        data: {
          id: 'veh-fork',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: '2026-07-05T00:00:00Z',
          signedBy: 'a',
          signedHash: 'deadbeef',
        },
      } as never
    })
    const store = useVehicleStore()
    await store.ensureCreated()
    await store.signDraftServer('seal fork')
    return store
  }

  it('uses cache only as a provisional lock, then installs the server-verified tuple', async () => {
    const store = await signAForkedVehicle()
    expect(store.signedAt).toBe('2026-07-05T00:00:00Z')
    expect(store.serverState).toBe('signed')
    expect(localStorage.getItem(SIGNED_KEY)).not.toBeNull()

    vi.spyOn(api, 'get').mockResolvedValueOnce({
      data: {
        id: 'veh-fork', ownerActor: 'a', draft: {}, version: 2,
        signedAt: '2026-07-05T00:00:00Z', signedBy: 'a', signedHash: 'deadbeef',
      },
    } as never)
    setActivePinia(createPinia())
    const reloaded = useVehicleStore()
    expect(reloaded.serverId).toBe('veh-fork')
    expect(reloaded.signedAt).toBeNull()
    expect(reloaded.signedHash).toBeNull()
    expect(reloaded.signatureVerificationPending).toBe(true)
    expect(reloaded.hasVerifiedSignature).toBe(false)
    expect(await reloaded.rehydrateServerRecord()).toBe(true)
    expect(reloaded.signedAt).toBe('2026-07-05T00:00:00Z')
    expect(reloaded.signedHash).toBe('deadbeef')
    expect(reloaded.hasVerifiedSignature).toBe(true)
    expect(reloaded.serverState).toBe('signed')
  })

  it('discards a mismatched cached signature but keeps the workspace provisionally locked', () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'veh-current')
    localStorage.setItem(SIGNED_KEY, JSON.stringify({
      recordId: 'veh-other', recordVersion: 9,
      signedAt: '2026-07-05T00:00:00Z', signedHash: 'forged-mix',
    }))
    const store = useVehicleStore()
    expect(store.signedAt).toBeNull()
    expect(store.signedHash).toBeNull()
    // The forged/mixed cache is discarded, but the independently persisted
    // server id is still unresolved. It must remain read-only until GET says
    // that this exact record is unsigned.
    expect(store.signatureVerificationPending).toBe(true)
    expect(localStorage.getItem(SIGNED_KEY)).toBeNull()
  })

  it('locks a persisted server identity even when no signature cache exists', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'veh-current')
    let resolveRecord!: (value: never) => void
    vi.spyOn(api, 'get').mockReturnValue(
      new Promise<never>((resolve) => {
        resolveRecord = resolve
      }) as never,
    )

    const store = useVehicleStore()
    const originalName = store.draft.name
    expect(store.signatureVerificationPending).toBe(true)
    expect(store.hasVerifiedSignature).toBe(false)

    const verification = store.rehydrateServerRecord()
    store.update({ name: 'must-not-land-before-authority-check' })
    expect(store.draft.name).toBe(originalName)

    resolveRecord({
      data: {
        id: 'veh-current', ownerActor: 'a', draft: { name: 'SERVER' },
        version: 3, signedAt: null, signedBy: null, signedHash: null,
      },
    } as never)
    expect(await verification).toBe(true)
    expect(store.signatureVerificationPending).toBe(false)

    store.update({ name: 'allowed-after-server-proved-unsigned' })
    expect(store.draft.name).toBe('allowed-after-server-proved-unsigned')
  })

  it('clears the persisted signed lock on reset() so a reload reads unsigned', async () => {
    const store = await signAForkedVehicle()
    expect(localStorage.getItem(SIGNED_KEY)).not.toBeNull()

    store.reset()
    expect(localStorage.getItem(SIGNED_KEY)).toBeNull()

    setActivePinia(createPinia())
    const reloaded = useVehicleStore()
    expect(reloaded.signedAt).toBeNull()
    expect(reloaded.serverState).toBe('idle')
  })
})

// ---------------------------------------------------------------------------
// J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05) — Rule #15 root-cause closure
//
// `loadDraft()` repairs `stages[i]` entries whose Pydantic-required
// scalars were silently stripped by the pre-fix `PageDiffPanel.dispatchPatch`
// hazard. Pre-fix any operator who reverted a `stages.0.<field>` from
// the diff panel ended up with `draft.stages = [{ <single field>: <value> }]`
// — index/name/finCount stripped — and was trapped in a 422 loop forever
// because the wizard keeps re-sending the corrupt shape and the server
// keeps rejecting it.
//
// The 4 tests below pin the migration contract:
//   * stripped stages auto-fill from `makeFreshStage(idx)` defaults
//   * operator-authored fields ALWAYS win over defaults (never clobbered)
//   * idempotent — re-loading a repaired draft is a no-op
//   * defensive against `stages: [null]` and `stages: [{}]`
// ---------------------------------------------------------------------------
describe('useVehicleStore — _repairMalformedStages migration (F-WIZ-PATCH-CORRUPTION)', () => {
  it('fills missing index + name + finCount on a stripped stage (pre-fix corruption)', () => {
    // This is the exact shape the pre-fix `PageDiffPanel::dispatchPatch`
    // would have stamped on the local draft after the operator reverted
    // `stages.0.finCount` from 4 → baseline (4). The `Object.assign`
    // replaced the whole stages[0] with a one-key stub; every other
    // required field went `undefined`.
    const corrupt = {
      name: 'Qabthah1',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [{ finCount: 4 }],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(corrupt))
    const store = useVehicleStore()
    const s0 = store.draft.stages[0]!
    // Required scalars filled from makeFreshStage(1) defaults.
    expect(s0.index).toBe(1)
    expect(s0.name).toBe('Booster')
    // Operator-authored finCount preserved (NOT clobbered).
    expect(s0.finCount).toBe(4)
    // Pydantic shape now valid — the next flush() will sail through.
    expect(typeof s0.finConfig).toBe('string')
    expect(typeof s0.finLocation).toBe('string')
  })

  it('rebuilds a null/undefined stage entirely (defensive)', () => {
    // Defensive — a future regression that somehow left a hole in the
    // array (e.g. sparse JSON via `[, {...}]`) would round-trip to null
    // through JSON.parse. The migration MUST replace it so downstream
    // `.length` + numeric access logic stays valid.
    const corrupt = {
      name: 'TestRocket',
      family: 'anti_tank_atgm',
      source: 'new',
      // Sparse + null entries forced through JSON.parse.
      stages: [null, { index: 2, name: 'Sustainer', finCount: 4 }],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(corrupt))
    const store = useVehicleStore()
    expect(store.draft.stages.length).toBe(2)
    const s0 = store.draft.stages[0]!
    expect(s0.index).toBe(1)
    expect(s0.name).toBe('Booster') // makeFreshStage(1) default
    expect(typeof s0.finCount).toBe('number')
    // The healthy stage[1] survives untouched.
    expect(store.draft.stages[1]!.index).toBe(2)
    expect(store.draft.stages[1]!.name).toBe('Sustainer')
  })

  it('NEVER clobbers operator-authored values when filling defaults', () => {
    // Operator authored an unusual stage name + finCount. The migration
    // ONLY fills MISSING required fields — it must never overwrite a
    // value the operator typed, even if that value looks unusual.
    const operatorAuthored = {
      name: 'Special',
      family: 'anti_tank_atgm',
      source: 'new',
      stages: [
        {
          index: 1,
          name: 'Custom-First-Stage',
          finCount: 6,
          // missing: finConfig, finLocation (will be filled from defaults)
        },
      ],
    }
    localStorage.setItem(
      'jihad.vehicle.draft.v3',
      JSON.stringify(operatorAuthored),
    )
    const store = useVehicleStore()
    const s0 = store.draft.stages[0]!
    // Operator values UNCHANGED.
    expect(s0.name).toBe('Custom-First-Stage')
    expect(s0.finCount).toBe(6)
    // Missing fields filled from defaults.
    expect(typeof s0.finConfig).toBe('string')
    expect(typeof s0.finLocation).toBe('string')
  })

  it('idempotent — re-loading a healthy draft is a no-op (Rule #20)', () => {
    // A draft that already passes the migration must round-trip
    // unchanged through it (every field byte-identical). Otherwise we
    // would silently mutate operator data on every page load.
    const healthy = {
      name: 'Qabthah1',
      family: 'anti_tank_atgm',
      source: 'clone',
      cloneSource: 'Qabthah1',
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: '+',
          finCount: 3,
          finLocation: 'tail',
          canardGeom: null,
          propulsion: null,
          role: null,
          separationMode: null,
          massProperties: null,
          aerodynamics: null,
          thermal: null,
          lengthM: null,
        },
      ],
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(healthy))
    const a = useVehicleStore()
    const before = JSON.stringify(a.draft.stages[0])
    setActivePinia(createPinia())
    const b = useVehicleStore()
    const after = JSON.stringify(b.draft.stages[0])
    expect(after).toBe(before)
  })
})

// ---------------------------------------------------------------------------
// Rule #31 Gap #2 closure — signed-draft guard on useVehicleStore.update()
//
// Pre-fix, update() was `Object.assign(draft.value, patch)` with no
// signed check. Any caller that forgot the component-level `isSigned`
// guard could mutate the frozen draft — the founding instance was
// Page12Frame.vue::setLengthMultiAware which called commit() (guarded)
// then update({stages}) (unguarded).
//
// The store-level guard is defense-in-depth: even if a future page
// forgets the local check, the store itself rejects the mutation.
// ---------------------------------------------------------------------------
describe('useVehicleStore.update — signed-draft guard (Rule #31 Gap #2)', () => {
  it('accepts patches when draft is unsigned', () => {
    const store = useVehicleStore()
    store.update({ name: 'Alpha' })
    expect(store.draft.name).toBe('Alpha')
  })

  it('rejects patches when draft is signed', () => {
    const store = useVehicleStore()
    store.update({ name: 'Alpha' })
    // Simulate signing by setting signedAt directly (mimics signDraftServer)
    store.signedAt = new Date().toISOString()

    store.update({ name: 'Beta' })
    expect(store.draft.name).toBe('Alpha')
  })

  it('accepts patches again after reset (signedAt cleared)', () => {
    const store = useVehicleStore()
    store.update({ name: 'Alpha' })
    store.signedAt = new Date().toISOString()

    store.update({ name: 'Beta' })
    expect(store.draft.name).toBe('Alpha')

    store.reset()
    expect(store.signedAt).toBeNull()
    store.update({ name: 'Gamma' })
    expect(store.draft.name).toBe('Gamma')
  })

  it('rejects stage mutations when signed (the Gap #2 founding scenario)', () => {
    const store = useVehicleStore()
    store.update({ stages: [makeFreshStage(1)] })
    expect(store.draft.stages).toHaveLength(1)

    store.signedAt = new Date().toISOString()
    store.update({ stages: [makeFreshStage(1), makeFreshStage(2)] })

    expect(store.draft.stages).toHaveLength(1)
  })
})

// ---------------------------------------------------------------------------
// J-R7.PAGE10.GAP2 (2026-06-03) — retry() + PATCH/POST failure toast coverage
//
// The Rule #31 deep inspection of vehicle/entry (2026-06-03) flagged
// two Rule #13 fail-loud gaps in the silent save path: (a) network
// failures had no visible UI signal, (b) the existing `reportError`
// infrastructure for 422/409/500 had no regression test on the PATCH
// path (the `signDraftServer` 400 toast was tested via "surfaces the
// completeness gap fields in a toast", but PATCH 422 + POST 422 had no
// equivalent — leaving the infrastructure vulnerable to a silent refactor
// regression). This block closes both gaps:
//
//   1. `retry()` is operator-callable, clears `lastError`, resets the
//      dedup memo, and re-arms the flush.
//   2. PATCH 422 surfaces the schema-mismatch toast (cross-check of the
//      existing `reportError` infrastructure on the flush path).
//   3. PATCH 500+ surfaces the server-error toast.
//   4. Network errors stay SILENT (by design — transient + the
//      `SaveStatusBanner` is the persistent visibility surface for those).
//   5. The dedup memo prevents toast spam on repeated identical failures.
//
// @req SR-DSN-VEHICLE-FAIL-LOUD-002 Rule #13 + Rule #15 + Rule #29 essential #6
// ---------------------------------------------------------------------------
describe('useVehicleStore — J-R7.PAGE10.GAP2 fail-loud regression', () => {
  it('retry() is a no-op when no serverId exists (defensive — banner gates the button)', () => {
    const store = useVehicleStore()
    expect(store.serverId).toBeNull()
    // No throw, no state change — the banner never renders the
    // button in this state, but defence in depth.
    store.retry()
    expect(store.serverState).toBe('idle')
    expect(store.lastError).toBeNull()
  })

  it('retry() clears lastError + re-schedules a flush after an offline period', async () => {
    // Walk the store through: ensureCreated → offline (network drop) →
    // retry → flush succeeds.
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-retry',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const store = useVehicleStore()
    await store.ensureCreated()
    expect(store.serverId).toBe('veh-retry')
    // Advance past the catch-up flush scheduled by ensureCreated.
    await vi.advanceTimersByTimeAsync(500)
    post.mockClear()

    // Network failure during flush.
    const patch = vi.spyOn(api, 'patch').mockRejectedValueOnce({
      message: 'Network Error',
    })
    store.draft.name = 'Edited'
    await vi.advanceTimersByTimeAsync(500)
    expect(store.serverState).toBe('offline')
    expect(store.lastError).toContain('Network Error')

    // Operator clicks retry — the banner is rendered, lastError clears,
    // flush re-runs. Mock the PATCH to succeed this time.
    patch.mockResolvedValueOnce({
      data: {
        id: 'veh-retry',
        ownerActor: 'a',
        draft: {},
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    store.retry()
    expect(store.lastError).toBeNull()
    await vi.advanceTimersByTimeAsync(500)
    expect(store.serverState).toBe('synced')
    expect(store.serverVersion).toBe(2)
  })

  it('retry() is a no-op when the draft is signed (banner does not render either)', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-signed',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    const store = useVehicleStore()
    await store.ensureCreated()
    store.signedAt = new Date().toISOString()
    const stateBefore = store.serverState

    store.retry()
    // serverState unchanged — the guard short-circuits before
    // mutating anything.
    expect(store.serverState).toBe(stateBefore)
  })

  it('flush PATCH 422 surfaces the schema-mismatch toast (Rule #14 visibility)', async () => {
    const toast = useToastStore()
    const errSpy = vi.spyOn(toast, 'error').mockImplementation(() => 0)
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-422',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    // Catch-up flush (auto-fired by ensureCreated) MUST succeed so it
    // does not populate the reportError dedup memo. Otherwise the
    // subsequent test-action 422 would hit the memo (identical
    // status+detail) and short-circuit the toast — masking the
    // contract under test.
    const patch = vi
      .spyOn(api, 'patch')
      .mockResolvedValueOnce({
        data: {
          id: 'veh-422',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never)
      .mockRejectedValue({
        message: 'Request failed with status code 422',
        response: {
          status: 422,
          data: { detail: 'wallThicknessMm exceeds frame envelope' },
        },
      })

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500) // catch-up flush → success
    expect(patch).toHaveBeenCalledTimes(1)
    errSpy.mockClear()

    store.draft.name = 'TriggersValidationError'
    await vi.advanceTimersByTimeAsync(500) // user-edit flush → 422

    expect(store.serverState).toBe('error')
    expect(errSpy).toHaveBeenCalled()
    const [title, body] = errSpy.mock.calls.at(-1)!
    expect(String(title)).toContain('schema mismatch')
    expect(String(body)).toContain('wallThicknessMm')
  })

  it('flush PATCH 500 surfaces the server-error toast with the status code', async () => {
    const toast = useToastStore()
    const errSpy = vi.spyOn(toast, 'error').mockImplementation(() => 0)
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-500',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    // Same catch-up isolation as the 422 test above — see the
    // commentary there for the dedup-memo race rationale.
    vi.spyOn(api, 'patch')
      .mockResolvedValueOnce({
        data: {
          id: 'veh-500',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never)
      .mockRejectedValue({
        message: 'Request failed with status code 500',
        response: { status: 500, data: { detail: 'database connection lost' } },
      })

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500)
    errSpy.mockClear()

    store.draft.name = 'TriggersServerCrash'
    await vi.advanceTimersByTimeAsync(500)

    expect(store.serverState).toBe('error')
    expect(errSpy).toHaveBeenCalled()
    const [title] = errSpy.mock.calls.at(-1)!
    expect(String(title)).toContain('server error')
    expect(String(title)).toContain('500')
  })

  it('PATCH network failure is SILENT (no toast) — banner is the visibility surface', async () => {
    // Per `reportError(line 124)`: network errors short-circuit before
    // toast.error so a 5-second wifi drop never spams the user. The
    // SaveStatusBanner is the persistent surface for the offline
    // state instead.
    const toast = useToastStore()
    const errSpy = vi.spyOn(toast, 'error').mockImplementation(() => 0)
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-net',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    vi.spyOn(api, 'patch').mockRejectedValue({ message: 'Network Error' })

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500)
    errSpy.mockClear()

    store.draft.name = 'TriggersNetworkError'
    await vi.advanceTimersByTimeAsync(500)

    expect(store.serverState).toBe('offline')
    expect(store.lastError).toContain('Network Error')
    // Critical contract: no toast spam on network failures. The
    // SaveStatusBanner (mounted at the layout level) carries the
    // visibility.
    expect(errSpy).not.toHaveBeenCalled()
  })

  it('dedups identical repeated PATCH 422 toasts (prevents spam on every keystroke)', async () => {
    const toast = useToastStore()
    const errSpy = vi.spyOn(toast, 'error').mockImplementation(() => 0)
    vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-dedup',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)
    // Catch-up flush succeeds, then the 3 user-edit flushes all
    // return the SAME 422 — exercising the dedup memo contract.
    vi.spyOn(api, 'patch')
      .mockResolvedValueOnce({
        data: {
          id: 'veh-dedup',
          ownerActor: 'a',
          draft: {},
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never)
      .mockRejectedValue({
        message: 'Request failed with status code 422',
        response: { status: 422, data: { detail: 'same error every time' } },
      })

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.advanceTimersByTimeAsync(500) // catch-up = success
    errSpy.mockClear()

    // Three sequential edits → three PATCH attempts → three identical
    // 422s. The dedup memo `lastToastedError` should suppress the
    // 2nd + 3rd toasts.
    for (let i = 0; i < 3; i++) {
      store.draft.name = `Edit-${i}`
      await vi.advanceTimersByTimeAsync(500)
    }

    // Exactly one toast — the dedup memo holds across the 3 attempts.
    expect(errSpy).toHaveBeenCalledTimes(1)
  })
})

// ---------------------------------------------------------------------------
// J-R7.RULE81.VEHICLES — Rule #81 (Debounced-Flush Drainage) race tests
//
// D-MIS-3 mirror on the vehicles surface. Same four race scenarios as
// `useSimulationScenarioStore.spec.ts::Rule #81 …`, ported to the vehicle-side
// endpoints. The Promise-tracking + recursive drain fix in
// `useVehicleStore.flush()` is verbatim from the mission fix
// (Rule #23 reuse) so the contract pinned here mirrors that one.
// ---------------------------------------------------------------------------
describe('useVehicleStore — Rule #81 debounced-flush drainage (D-MIS-3 mirror)', () => {
  function deferredPatch(): {
    promise: Promise<unknown>
    resolve: (v: unknown) => void
  } {
    let resolver!: (v: unknown) => void
    const promise = new Promise<unknown>((res) => {
      resolver = res
    })
    return { promise, resolve: resolver }
  }

  it('Rule #81 race A: Sign during in-flight + pending drains both before sealing', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      if (url === '/vehicles/v/sign') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: { name: 'Edited' },
            version: 4,
            signedAt: '2026-06-04T16:00:00Z',
            signedBy: 'a',
            signedHash: 'aa'.repeat(32),
          },
        } as never
      }
      throw new Error(`unexpected POST ${url}`)
    })

    let patchCall = 0
    const patchA = deferredPatch()
    vi.spyOn(api, 'patch').mockImplementation(async () => {
      patchCall += 1
      if (patchCall === 1) {
        await patchA.promise
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: { name: 'A' },
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      return {
        data: {
          id: 'v',
          ownerActor: 'a',
          draft: { name: 'B' },
          version: 3,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never
    })

    const store = useVehicleStore()
    await store.ensureCreated()
    // DON'T flush the catch-up debounce yet: the next draft mutation
    // cancels its timer (scheduleFlush clears the old one before
    // setting the new one), so the first observable PATCH is the
    // one we typed below — same shape as the mission spec test.
    store.draft.name = 'A'
    await vi.advanceTimersByTimeAsync(450)
    expect(patchCall).toBe(1)

    store.draft.name = 'B'
    await vi.advanceTimersByTimeAsync(0)

    const signPromise = store.signDraftServer('seal')
    patchA.resolve(null)
    await vi.runAllTimersAsync()
    const result = await signPromise

    expect(patchCall).toBe(2)
    expect(result?.signedHash).toBe('aa'.repeat(32))
  })

  it('Rule #81 race B: Sign during in-flight (no pending) awaits the in-flight', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      if (url === '/vehicles/v/sign') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: { name: 'A' },
            version: 3,
            signedAt: '2026-06-04T16:00:00Z',
            signedBy: 'a',
            signedHash: 'bb'.repeat(32),
          },
        } as never
      }
      throw new Error(`unexpected POST ${url}`)
    })

    let patchCall = 0
    const patchA = deferredPatch()
    vi.spyOn(api, 'patch').mockImplementation(async () => {
      patchCall += 1
      await patchA.promise
      return {
        data: {
          id: 'v',
          ownerActor: 'a',
          draft: { name: 'A' },
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never
    })

    const store = useVehicleStore()
    await store.ensureCreated()
    store.draft.name = 'A'
    await vi.advanceTimersByTimeAsync(450)
    expect(patchCall).toBe(1)

    const signPromise = store.signDraftServer('seal')
    patchA.resolve(null)
    await vi.runAllTimersAsync()
    const result = await signPromise

    expect(patchCall).toBe(1)
    expect(result?.signedHash).toBe('bb'.repeat(32))
  })

  it('Rule #81: idle flush() is a true no-op (no spurious PATCH at sign time)', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url: string) => {
      if (url === '/vehicles') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never
      }
      if (url === '/vehicles/v/sign') {
        return {
          data: {
            id: 'v',
            ownerActor: 'a',
            draft: {},
            version: 2,
            signedAt: '2026-06-04T16:00:00Z',
            signedBy: 'a',
            signedHash: 'dd'.repeat(32),
          },
        } as never
      }
      throw new Error(`unexpected POST ${url}`)
    })
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({
      data: {
        id: 'v',
        ownerActor: 'a',
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    await store.ensureCreated()
    await vi.runAllTimersAsync()
    const patchesBeforeSign = patch.mock.calls.length

    const result = await store.signDraftServer('seal-empty')

    expect(result?.signedHash).toBe('dd'.repeat(32))
    expect(patch.mock.calls.length).toBe(patchesBeforeSign)
  })

  it('Rule #81 race D: drain cap MAX_FLUSH_DRAIN_DEPTH=8 caps recursion (code contract)', async () => {
    // Same code-shape contract assertion as the mission spec.
    // The runtime race is intentionally not driven through the
    // watcher here — vitest's `runAllTimersAsync` infinite-loop
    // guard would fire on the exact scenario we want to PREVENT.
    // The deterministic counterpart is
    // `tools/check_debounced_flush_drainage.py`.
    const sourceText = (await import('node:fs')).readFileSync(
      'src/stores/useVehicleStore.ts',
      'utf-8',
    )
    expect(sourceText).toMatch(/MAX_FLUSH_DRAIN_DEPTH\s*=\s*8\b/)
    expect(sourceText).toMatch(/_depth\s*>=\s*MAX_FLUSH_DRAIN_DEPTH/)
    expect(sourceText).toMatch(/Too many in-flight edits/)
  })
})

// ---------------------------------------------------------------------------
// J-VEH-LOAD-WHITELIST (2026-06-08) — defensive whitelist of VehicleDraft
// top-level keys at load time.
//
// Pre-fix the merge was a permissive spread (`{ ...freshVehicleDraft(),
// ...stagesRepaired }`) so unknown keys (e.g. fields removed from
// `VehicleDraft` in a past schema shrink, OR fields the operator's old
// wizard build wrote on a parallel author path) survived the load and
// reached the server's `VehicleDraft` validator (`_AliasModel = CamelAliasModel`
// with `extra="forbid"` at `vehicles.py:387`), tripping HTTP 422 with
// "Extra inputs are not permitted" on every Stage 1 PATCH / save.
//
// This was the LAST catastrophic carrier of the load-time spread anti-
// pattern after `useGncStore` (J-GNC-LOAD-WHITELIST) + `useSimulationScenarioStore`
// (J-MIS-LOAD-WHITELIST) closed the same hazard on the GNC + Mission
// wizards earlier the same day. Rule #61 (Universal Scope Discipline)
// drove the wider sweep.
//
// Rule #14 cross-language schema parity — F10 drift class. Rule #15 root-
// cause: whitelist scales by construction, per-key deny-list does not.
// Rule #23 reuse: mirrors `useSimulationScenarioStore.loadDraft()` byte-for-byte
// (same comment shape, same whitelist construction, same Pinia reset
// pattern). Rule #61: universal scope — all three drafts now share the
// identical defensive-load contract.
// ---------------------------------------------------------------------------

describe('useVehicleStore.loadDraft() — stale-key whitelist (J-VEH-LOAD-WHITELIST)', () => {
  it('normalizes alias-poisoned nested keys from localStorage', () => {
    const poisoned = {
      ...freshVehicleDraft(),
      frame: { lengthM: 1.094, diameterM: 0.13, finenessRatio: 8.415 },
      stages: [
        {
          index: 1,
          name: 'Booster',
          finConfig: 'X',
          finCount: 4,
          finLocation: 'tail',
          lengthM: 1.094,
        },
      ],
      massProperties: {
        wet: { massKg: 12.74, cgXM: 0.5721, inertiaKgm2: [3, 3, 3] },
        dry: { massKg: 11.11, cgXM: 0.5684, inertiaKgm2: [3, 3, 3] },
      },
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(poisoned))

    setActivePinia(createPinia())
    const store = useVehicleStore()

    expect(store.draft.frame?.diameter_m).toBe(0.13)
    expect(
      (store.draft.frame as unknown as Record<string, unknown>).diameterM,
    ).toBeUndefined()
    expect(store.draft.stages[0]?.length_m).toBe(1.094)
    expect(
      (store.draft.stages[0] as unknown as Record<string, unknown>).lengthM,
    ).toBeUndefined()
    expect(store.draft.massProperties?.wet.mass_kg).toBe(12.74)
    expect(
      (store.draft.massProperties?.wet as unknown as Record<string, unknown>)
        .massKg,
    ).toBeUndefined()
  })

  it('drops unknown top-level keys silently (the catastrophic case)', () => {
    // Simulate a payload an older wizard build wrote to localStorage:
    // `pageRoute` + `recentlyEdited` + `wizardStep` are common stale
    // UI-state keys that don't exist on `VehicleDraft`; `regime`
    // belongs to the MISSION wizard, not the VEHICLE one;
    // `anotherUnknownKey` stands in for any future stale top-level key.
    // All four are confirmed NOT to appear in `freshVehicleDraft()`'s
    // key set (`grep` on `web/src/types/vehicle.ts` returns zero hits
    // as top-level field declarations).
    const fresh = freshVehicleDraft() as unknown as Record<string, unknown>
    const stale: Record<string, unknown> = {
      ...fresh,
      pageRoute: '/stage/vehicle/frame',
      recentlyEdited: ['frame'],
      wizardStep: 3,
      regime: 'ballistic',
      anotherUnknownKey: { foo: 'bar' },
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(stale))

    // A fresh Pinia instance re-runs `loadDraft()` on the next
    // `useVehicleStore()` call.
    setActivePinia(createPinia())
    const store = useVehicleStore()
    const draft = store.draft as unknown as Record<string, unknown>

    expect(draft.pageRoute).toBeUndefined()
    expect(draft.recentlyEdited).toBeUndefined()
    expect(draft.wizardStep).toBeUndefined()
    expect(draft.regime).toBeUndefined()
    expect(draft.anotherUnknownKey).toBeUndefined()
  })

  it('preserves every known top-level key (no accidental shrink)', () => {
    const fresh = freshVehicleDraft() as unknown as Record<string, unknown>
    // Author canonical sentinel fields so the test catches a regression
    // where the whitelist accidentally rejects a legitimate one.
    // Both `cloneSource` AND `missionClass` are canonical top-level
    // keys on the current `VehicleDraft` schema, so the whitelist
    // MUST keep them.
    const persisted: Record<string, unknown> = {
      ...fresh,
      cloneSource: 'qabthah-1',
      missionClass: 'single_stage_tactical',
    }
    localStorage.setItem('jihad.vehicle.draft.v3', JSON.stringify(persisted))

    setActivePinia(createPinia())
    const store = useVehicleStore()
    const draft = store.draft as unknown as Record<string, unknown>

    // Every key the fresh template publishes MUST survive the load.
    for (const key of Object.keys(fresh)) {
      expect(draft).toHaveProperty(key)
    }
    // Persisted values win over fresh defaults (canonical merge
    // contract preserved; only UNKNOWN keys are dropped).
    expect(draft.cloneSource).toBe('qabthah-1')
    expect(draft.missionClass).toBe('single_stage_tactical')
  })

  it('returns a fresh draft when localStorage is empty (no crash, no junk)', () => {
    localStorage.removeItem('jihad.vehicle.draft.v3')
    localStorage.removeItem('jihad.vehicle.draft.v2')
    setActivePinia(createPinia())
    const store = useVehicleStore()
    const fresh = freshVehicleDraft() as unknown as Record<string, unknown>
    const draft = store.draft as unknown as Record<string, unknown>
    // Every key matches the fresh template (no extras, no missing).
    expect(new Set(Object.keys(draft))).toStrictEqual(
      new Set(Object.keys(fresh)),
    )
  })
})

// ---------------------------------------------------------------------------
// Rule #15 — orphaned `serverId` recovery on rehydrate.
//
// A persisted `serverId` whose backend record was wiped (in-memory store reset
// / redeploy) made `rehydrateServerRecord()` 404 and park `serverState='error'`
// permanently. The fix reuses the SAME orphan recovery the PATCH/sign 404
// paths use: drop the dead id and POST a fresh record from the current draft.
// A network drop / other status must STILL error.
// ---------------------------------------------------------------------------
describe('useVehicleStore — orphaned serverId recovery (Rule #15)', () => {
  it('rehydrate 404 drops the dead id and mints a fresh record', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'dead-veh-id')
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValue({ response: { status: 404 } })
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        id: 'veh-reborn',
        ownerActor: 'alice',
        draft: { name: '', family: null, source: 'new' },
        version: 1,
        parentVehicleId: null,
        variantOfRocketId: null,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never)

    const store = useVehicleStore()
    expect(store.serverId).toBe('dead-veh-id')

    const ok = await store.rehydrateServerRecord()

    expect(get).toHaveBeenCalled()
    expect(post).toHaveBeenCalledWith('/vehicles', expect.any(Object))
    expect(ok).toBe(true)
    expect(store.serverId).toBe('veh-reborn')
    expect(store.serverState).toBe('synced')
    expect(localStorage.getItem('jihad.vehicle.serverId.v2')).toBe('veh-reborn')
  })

  it('does not let an older identity request suppress or overwrite a newer one', async () => {
    let resolveOld!: (value: never) => void
    let resolveCurrent!: (value: never) => void
    const oldResponse = new Promise<never>((resolve) => {
      resolveOld = resolve
    })
    const currentResponse = new Promise<never>((resolve) => {
      resolveCurrent = resolve
    })
    vi.spyOn(api, 'get').mockImplementation((url: string) =>
      (url.endsWith('/veh-old') ? oldResponse : currentResponse) as never,
    )

    const store = useVehicleStore()
    store.serverId = 'veh-old'
    const oldRequest = store.rehydrateServerRecord()
    store.serverId = 'veh-current'
    const currentRequest = store.rehydrateServerRecord()

    resolveOld({
      data: {
        id: 'veh-old', version: 2, draft: { name: 'OLD' },
        signedAt: '2026-07-31T00:00:00Z', signedHash: 'old-hash',
      },
    } as never)
    resolveCurrent({
      data: {
        id: 'veh-current', version: 3, draft: { name: 'CURRENT' },
        signedAt: null, signedHash: null,
      },
    } as never)

    expect(await oldRequest).toBe(false)
    expect(await currentRequest).toBe(true)
    expect(store.serverId).toBe('veh-current')
    expect(store.serverVersion).toBe(3)
    expect(store.draft.name).toBe('CURRENT')
    expect(store.signedAt).toBeNull()
    expect(store.signatureVerificationPending).toBe(false)
  })

  it('rehydrate non-404 failure still reports error (no silent recreate)', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'real-id')
    vi.spyOn(api, 'get').mockRejectedValue({ response: { status: 500 } })
    const post = vi.spyOn(api, 'post')

    const store = useVehicleStore()
    const ok = await store.rehydrateServerRecord()

    expect(ok).toBe(false)
    expect(store.serverState).toBe('error')
    expect(store.serverId).toBe('real-id')
    expect(post).not.toHaveBeenCalled()
  })
})
