// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GNC.3.3 — vitest MOUNT suite proving <ModifiedBadge> lands a revert
// through the INJECTED `applyRevert` applier (decoupled from
// useVehicleStore) with a vehicle-store fallback. Companion to
// ModifiedBadge.spec.ts (J-R7.34.3), which still pins the vehicle path
// via the same fallback this suite exercises in test 3.
//
// Injection contract under test:
//   provide('applyRevert', fn) where fn: (patch) => void lands `patch`
//   on the host wizard's store. ModifiedBadge.revert() merges the diff
//   patch onto the live draft, then prefers the injected applier and
//   falls back to vehicle.update when none is provided.
//
// Contracts pinned:
//   1. applyRevert provided → revert() calls the injected callback with
//      the merged patch; vehicle.update is NOT called (decoupled).
//   2. the always-rendered dot button routes through the same path.
//   3. applyRevert absent → revert() falls back to vehicle.update
//      (bit-identical to the pre-J-GNC.3.3 Vehicle behaviour).
//   4. revert closes the tooltip on the injected path too.
//
// Rule #31 cat 9 (handler-execution proof): these are real mounts + real
// click triggers, so a runtime throw in revert() surfaces here, not in
// production.
//
// @req SR-DSN-SANDBOX-DIFF-002 Rule #23 Rule #24 Rule #29 Rule #31
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { computed, defineComponent, h } from 'vue'

import ModifiedBadge from '../ModifiedBadge.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { _resetBaselineCache } from '@/composables/useBaseline'
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'

// `useBaseline` is wired into `useVehicleStore`; stub the API so no real
// fetch fires. Every test here injects a stub diff handle, so the
// composable's baseline path is never exercised — the stub just keeps
// store construction inert (mirrors ModifiedBadge.spec.ts).
vi.mock('@/api/rockets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/rockets')>()
  return {
    ...actual,
    fetchRocketSpec: vi.fn(async () => {
      throw new Error('test stub — fetchRocketSpec should not be called')
    }),
  }
})

interface StubState {
  modifiedPaths: Set<FieldPath>
  diffs: Record<FieldPath, DiffEntry>
}

/**
 * Minimal `DraftDiffHandle` stub. `buildRevertPatch` returns a FLAT-key
 * patch (`{ <path>: before }`) so the badge's `mergeRevertPatch` step is
 * a passthrough and the dispatched patch is trivially assertable — same
 * convention as ModifiedBadge.spec.ts.
 */
function makeStubHandle(state: StubState): DraftDiffHandle {
  return {
    modifiedPaths: computed(() => state.modifiedPaths),
    hasModifications: computed(() => state.modifiedPaths.size > 0),
    count: computed(() => state.modifiedPaths.size),
    diffOf(path) {
      return state.modifiedPaths.has(path) ? (state.diffs[path] ?? null) : null
    },
    pathsUnder() {
      return new Set()
    },
    pathsUnderAny() {
      return new Set()
    },
    buildRevertPatch(path) {
      if (!state.modifiedPaths.has(path)) return null
      const entry = state.diffs[path]
      if (entry === undefined) return null
      return { [path]: entry.before }
    },
    buildRevertPatchForPrefix() {
      return null
    },
    buildRevertPatchForPrefixes() {
      return null
    },
    ignorePrefixes: [],
  }
}

/**
 * Mount the badge with an injected diff handle and an optional
 * `applyRevert` applier. Passing `null` for the applier exercises the
 * vehicle-store fallback path.
 */
function mountBadge(
  diff: DraftDiffHandle,
  applyRevert: ((patch: Record<string, unknown>) => void) | null,
): VueWrapper {
  const provides: Record<string, unknown> = { draftDiff: diff }
  if (applyRevert !== null) provides.applyRevert = applyRevert
  const Host = defineComponent({
    name: 'ApplyRevertHost',
    setup() {
      return () =>
        h(
          ModifiedBadge as never,
          { fieldPath: 'frame.length_m', label: 'Length' },
          {
            default: () =>
              h('input', { 'data-testid': 'wrapped-input', value: '' }),
          },
        )
    },
  })
  return mount(Host, { global: { provide: provides } })
}

function modifiedHandle(): DraftDiffHandle {
  return makeStubHandle({
    modifiedPaths: new Set(['frame.length_m']),
    diffs: { 'frame.length_m': { before: 1.09, after: 3.0 } },
  })
}

beforeEach(() => {
  setActivePinia(createPinia())
  _resetBaselineCache()
  try {
    localStorage.clear()
  } catch {
    /* jsdom no-op */
  }
})

describe('ModifiedBadge — decoupled applyRevert (J-GNC.3.3)', () => {
  it('1. applyRevert provided → revert calls the injected callback, not the store', async () => {
    const applyRevert = vi.fn()
    const wrapper = mountBadge(modifiedHandle(), applyRevert)
    const vehicle = useVehicleStore()
    const updateSpy = vi.spyOn(vehicle, 'update')

    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger('mouseenter')
    await wrapper.find('[data-testid="modified-badge-revert"]').trigger('click')

    // Injected applier received the merged patch (flat-key passthrough).
    expect(applyRevert).toHaveBeenCalledTimes(1)
    expect(applyRevert).toHaveBeenCalledWith({ 'frame.length_m': 1.09 })
    // The vehicle store was NOT touched — the revert action is decoupled.
    expect(updateSpy).not.toHaveBeenCalled()
  })

  it('2. the dot button routes through the same injected applier', async () => {
    const applyRevert = vi.fn()
    const wrapper = mountBadge(modifiedHandle(), applyRevert)
    const vehicle = useVehicleStore()
    const updateSpy = vi.spyOn(vehicle, 'update')

    // Click the always-rendered dot button directly (no hover first).
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    expect(applyRevert).toHaveBeenCalledWith({ 'frame.length_m': 1.09 })
    expect(updateSpy).not.toHaveBeenCalled()
  })

  it('3. applyRevert absent → falls back to vehicle.update (Vehicle stays green)', async () => {
    const wrapper = mountBadge(modifiedHandle(), null)
    const vehicle = useVehicleStore()
    const updateSpy = vi.spyOn(vehicle, 'update')

    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger('mouseenter')
    await wrapper.find('[data-testid="modified-badge-revert"]').trigger('click')

    // Fallback path — bit-identical to the pre-J-GNC.3.3 behaviour.
    expect(updateSpy).toHaveBeenCalledTimes(1)
    expect(updateSpy).toHaveBeenCalledWith({ 'frame.length_m': 1.09 })
  })

  it('4. revert closes the tooltip on the injected path too', async () => {
    const applyRevert = vi.fn()
    const wrapper = mountBadge(modifiedHandle(), applyRevert)
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger('mouseenter')
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(true)
    await wrapper.find('[data-testid="modified-badge-revert"]').trigger('click')
    expect(
      wrapper.find('[data-testid="modified-badge-tooltip"]').exists(),
    ).toBe(false)
  })
})
