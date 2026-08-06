// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-FIX-WIZARD-PATCH-CORRUPTION-X-WIZARDS (2026-06-05) — regression suite
// for the cross-wizard generalisation of the F-WIZ-PATCH fix.
//
// Founding incident (the smoking gun this suite reproduces):
//   * Operator on Stage 2.3 (Launch setup) sees `<PageDiffPanel
//     page-prefix="launchSetup">` listing TWO modified fields. The "current"
//     column for both reads `<unset>` even though the operator only ever
//     touched one input.
//   * Root cause: the original J-FIX-WIZARD-PATCH-CORRUPTION (2026-06-05
//     vehicle-only) closure routed every dispatch through `mergeRevertPatch`
//     — but the 3 shared revert consumers (`ModifiedBadge`,
//     `PageDiffPanel`, `WizardDiffModal`) hardcoded `useVehicleStore()` as
//     the source of the `draft` ref the merge reads against. The Mission
//     and GNC wizards mount the same components, but `vehicle.draft` has
//     NO `launchSetup` block (or `navigation` / `control` / etc. for GNC),
//     so the merge dropped every sibling field. The next `mission.update()`
//     /`gnc.update()` shallow-assign replaced the whole branch with a
//     one-key stub, and the diff panel rendered the stripped siblings as
//     `<unset>` (F-WIZ-PATCH on the mission / gnc stores).
//   * Fix: wizard layouts now `provide('liveDraft', draft)` alongside
//     `provide('applyRevert', ...)`. The 3 components inject and use it
//     for `mergeRevertPatch`. Vehicle path stays bit-identical (vehicle
//     layout provides the SAME ref the fallback would resolve to, AND the
//     fallback still resolves to the vehicle store for unprovided contexts
//     — legacy unit tests / standalone mounts).
//
// What this suite pins (Rule #59 ≥ 5 essential cases for any new gate /
// behaviour change):
//   1. (negative reproduction) Mission revert on `launchSetup.elevation_deg`
//      via PageDiffPanel WITHOUT a `liveDraft` provider strips the sibling
//      `azimuth_deg` / `window_start` / `window_end` fields. This pins the
//      pre-fix catastrophe so a future regression cannot remove the
//      injection silently.
//   2. (positive — the smoking gun fix) Mission revert WITH `liveDraft`
//      injected preserves every sibling field — the user's Stage 2.3
//      screenshot becomes impossible to reproduce.
//   3. (GNC sibling case) GNC revert on `navigation.q[0]` with `liveDraft`
//      injected preserves the rest of `navigation.q` + the other top-level
//      GNC blocks.
//   4. (Vehicle no-regression) Vehicle revert on `frame.length_m` with
//      the vehicle layout's explicit `liveDraft` provide preserves all
//      sibling frame fields (the post-J-FIX-WIZARD-PATCH-CORRUPTION
//      contract stays green).
//   5. (Vehicle fallback no-regression) Vehicle revert WITHOUT any
//      `liveDraft` provide falls back to `useVehicleStore().draft` and
//      preserves siblings — same behaviour as #4. Pins the
//      legacy-test / standalone-mount path so existing specs that don't
//      provide `liveDraft` cannot break.
//   6. (live-repo smoke) ModifiedBadge revert with `liveDraft` injected
//      also preserves siblings — the sibling-component path is wired the
//      same way.
//
// @req SR-DSN-SANDBOX-PAGEDIFF-003 Rule #15 Rule #23 Rule #29 Rule #59
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, defineComponent, h, ref, type Ref } from 'vue'

import ModifiedBadge from '@/components/wizard/ModifiedBadge.vue'
import PageDiffPanel from '@/components/wizard/PageDiffPanel.vue'
import {
  type DiffEntry,
  type DraftDiffHandle,
  type FieldPath,
} from '@/composables/useDraftDiff'
import { useVehicleStore } from '@/stores/useVehicleStore'

// ─────────────────────────────────────────────────────────────────────
// Stub `useBaseline` API so vehicle-store construction doesn't fetch.
// Every test injects its own draftDiff so the real composable path is
// never exercised. Same harness as `modifiedBadge_applyRevert.spec.ts`.
// ─────────────────────────────────────────────────────────────────────
vi.mock('@/api/rockets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/rockets')>()
  return {
    ...actual,
    fetchRocketSpec: vi.fn(async () => {
      throw new Error('test stub — fetchRocketSpec should not be called')
    }),
  }
})

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom no-op */
  }
  vi.clearAllMocks()
})

let wrapper: VueWrapper | null = null
afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// ─────────────────────────────────────────────────────────────────────
// Diff-handle stub factory.
//
// CRITICAL: `buildRevertPatch` returns a NESTED patch — the same shape
// the real `useDraftDiff.buildRevertPatch` produces for dot-paths like
// `launchSetup.elevation_deg`. The flat-key shortcut used in
// `modifiedBadge_applyRevert.spec.ts` is a passthrough through the
// merge (because `draft['launchSetup.elevation_deg']` is undefined) and
// therefore CANNOT reproduce the F-WIZ-PATCH cascade — that gap is
// exactly why the cross-wizard bug went undetected for 24 hours.
// ─────────────────────────────────────────────────────────────────────
interface FieldSpec {
  path: FieldPath
  before: unknown
  after: unknown
}

function makeNestedDiffStub(fields: readonly FieldSpec[]): DraftDiffHandle {
  const modified = new Set<FieldPath>(fields.map((f) => f.path))
  const byPath: Record<FieldPath, FieldSpec> = Object.fromEntries(
    fields.map((f) => [f.path, f]),
  )

  // Recursively build a nested object `{ a: { b: { c: value } } }` from a
  // dot-path + leaf — same shape the real `useDraftDiff` produces.
  function nest(path: FieldPath, leaf: unknown): Record<string, unknown> {
    const parts = path.split('.')
    const out: Record<string, unknown> = {}
    let cursor: Record<string, unknown> = out
    for (let i = 0; i < parts.length - 1; i++) {
      const key = parts[i]!
      const next: Record<string, unknown> = {}
      cursor[key] = next
      cursor = next
    }
    cursor[parts[parts.length - 1]!] = leaf
    return out
  }

  // Prefix-aware filter — covers `pathsUnder('launchSetup')` and the
  // multi-prefix form `pathsUnderAny(['launchSetup'])`.
  const matches = (prefix: string, path: FieldPath): boolean =>
    prefix === '' || path === prefix || path.startsWith(`${prefix}.`)

  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => modified.size > 0),
    count: computed(() => modified.size),
    diffOf(path): DiffEntry | null {
      const spec = byPath[path]
      return spec === undefined
        ? null
        : { before: spec.before, after: spec.after }
    },
    pathsUnder(prefix) {
      return new Set([...modified].filter((p) => matches(prefix, p)))
    },
    pathsUnderAny(prefixes) {
      return new Set(
        [...modified].filter((p) => prefixes.some((pre) => matches(pre, p))),
      )
    },
    buildRevertPatch(path) {
      const spec = byPath[path]
      return spec === undefined ? null : nest(path, spec.before)
    },
    buildRevertPatchForPrefix(prefix) {
      // Merge every nested patch under `prefix` into a single tree.
      const out: Record<string, unknown> = {}
      for (const p of modified) {
        if (!matches(prefix, p)) continue
        const piece = nest(p, byPath[p]!.before)
        deepAssign(out, piece)
      }
      return Object.keys(out).length === 0 ? null : out
    },
    buildRevertPatchForPrefixes(prefixes) {
      const out: Record<string, unknown> = {}
      for (const p of modified) {
        if (!prefixes.some((pre) => matches(pre, p))) continue
        deepAssign(out, nest(p, byPath[p]!.before))
      }
      return Object.keys(out).length === 0 ? null : out
    },
    // J-MIS.RULE36.TRAJECTORY-DIFF — `ignorePrefixes` is part of the
    // DraftDiffHandle contract (F30 closure). This stub doesn't ignore
    // any subtree, so the empty array is the bit-identical default.
    ignorePrefixes: [],
  }
}

function deepAssign(
  target: Record<string, unknown>,
  src: Record<string, unknown>,
): void {
  for (const k of Object.keys(src)) {
    const v = src[k]
    const cur = target[k]
    if (
      v !== null &&
      typeof v === 'object' &&
      !Array.isArray(v) &&
      cur !== null &&
      typeof cur === 'object' &&
      !Array.isArray(cur)
    ) {
      deepAssign(cur as Record<string, unknown>, v as Record<string, unknown>)
    } else {
      target[k] = v
    }
  }
}

// ─────────────────────────────────────────────────────────────────────
// Mount helpers — `<PageDiffPanel>` and `<ModifiedBadge>` inside a
// minimal host so we can drive `provide(...)` from the test.
// ─────────────────────────────────────────────────────────────────────
function mountPanel(opts: {
  pagePrefix: string
  diff: DraftDiffHandle
  applyRevert: (patch: Record<string, unknown>) => void
  liveDraft?: Ref<unknown>
}): VueWrapper {
  // J-R7.RULE94.BLANK Phase I (2026-06-08) — `<PageDiffPanel>` renders
  // its root <aside> under `v-if="baseline !== null && !scopeFullyIgnored"`.
  // Pre-Phase-I a fresh store had `cloneSource=null → baseline=freshVehicleDraft()`
  // so the panel always rendered; post-fix the scratch path yields
  // `baseline=null` and the panel auto-hides (the founding intent: the
  // operator authoring from scratch doesn't see the Sandbox diff UI).
  // Cross-wizard revert tests INJECT their own diff stub so the
  // baseline IS irrelevant to the assertions, but the panel still
  // needs a non-null baseline to render. Seed a stub baseline so the
  // panel mounts and the revert dispatch path runs.
  const vehicle = useVehicleStore()
  vehicle.setBaselineForTesting({} as never)
  const provides: Record<string, unknown> = {
    draftDiff: opts.diff,
    applyRevert: opts.applyRevert,
  }
  if (opts.liveDraft !== undefined) provides.liveDraft = opts.liveDraft
  const Host = defineComponent({
    name: 'CrossWizardPanelHost',
    setup() {
      return () => h(PageDiffPanel, { pagePrefix: opts.pagePrefix })
    },
  })
  return mount(Host, { global: { provide: provides } })
}

function mountBadge(opts: {
  fieldPath: FieldPath
  diff: DraftDiffHandle
  applyRevert: (patch: Record<string, unknown>) => void
  liveDraft?: Ref<unknown>
}): VueWrapper {
  const provides: Record<string, unknown> = {
    draftDiff: opts.diff,
    applyRevert: opts.applyRevert,
  }
  if (opts.liveDraft !== undefined) provides.liveDraft = opts.liveDraft
  const Host = defineComponent({
    name: 'CrossWizardBadgeHost',
    setup() {
      return () =>
        h(
          ModifiedBadge as never,
          { fieldPath: opts.fieldPath },
          {
            default: () =>
              h('input', { 'data-testid': 'wrapped-input' }),
          },
        )
    },
  })
  return mount(Host, { global: { provide: provides } })
}

// ─────────────────────────────────────────────────────────────────────
// 1. Negative reproduction — Mission revert WITHOUT `liveDraft`
//    provider strips siblings. Pins the pre-fix catastrophe so the
//    injection cannot be silently removed in a future refactor.
// ─────────────────────────────────────────────────────────────────────
describe('Cross-wizard revert — pre-fix reproduction (Rule #15 negative)', () => {
  it('1. Mission PageDiffPanel WITHOUT liveDraft provider strips sibling fields', async () => {
    // Live mission draft mirrors the Stage 2.3 reality: launchSetup
    // populated with the FOUR fields the user touched on the screenshot.
    const liveMission = {
      launchSetup: {
        elevation_deg: -35,
        azimuth_deg: 263,
        window_start: '2026-06-05T12:00:00Z',
        window_end: '2026-06-05T14:00:00Z',
      },
    }
    // ONE modified field — the operator clicks Revert on attitude only.
    const diff = makeNestedDiffStub([
      { path: 'launchSetup.elevation_deg', before: 1, after: 89 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'launchSetup',
      diff,
      applyRevert,
      // ← INTENTIONALLY OMITTED. The fallback resolves to
      //   useVehicleStore().draft which has NO launchSetup block.
    })
    await wrapper.vm.$nextTick()

    // Trigger revert via the row's button.
    await wrapper
      .find('[data-testid="page-diff-revert-launchSetup.elevation_deg"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    const dispatchedLaunch = dispatched.launchSetup as Record<string, unknown>

    // The catastrophe: ONLY the touched field survives. Siblings are
    // gone, and a `mission.update({ launchSetup: <one-key stub> })`
    // (`Object.assign` shallow) would atomically replace the whole
    // `launchSetup` with this stub, stripping `azimuth_deg`,
    // `window_start`, and `window_end` from the live draft — exactly
    // the user's Stage 2.3 screenshot.
    expect(dispatchedLaunch).toEqual({ elevation_deg: 1 })
    expect(dispatchedLaunch).not.toHaveProperty('azimuth_deg')
    expect(dispatchedLaunch).not.toHaveProperty('window_start')
    expect(dispatchedLaunch).not.toHaveProperty('window_end')

    // `liveMission` is untouched here (we only watch what the panel
    // dispatched, not what a real mission.update would do). The point
    // of test #2 below is to prove that with `liveDraft` injected, the
    // dispatched patch carries the FULL launchSetup tree.
    void liveMission
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. Smoking-gun fix — Mission revert WITH `liveDraft` preserves
//    every sibling field. The user's Stage 2.3 screenshot becomes
//    impossible to reproduce.
// ─────────────────────────────────────────────────────────────────────
describe('Cross-wizard revert — Mission preserves siblings (smoking gun)', () => {
  it('2. Mission PageDiffPanel WITH liveDraft injected keeps every launchSetup sibling', async () => {
    const liveMission = ref<Record<string, unknown>>({
      launchSetup: {
        elevation_deg: -35,
        azimuth_deg: 263,
        window_start: '2026-06-05T12:00:00Z',
        window_end: '2026-06-05T14:00:00Z',
      },
    })
    const diff = makeNestedDiffStub([
      { path: 'launchSetup.elevation_deg', before: 1, after: 89 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'launchSetup',
      diff,
      applyRevert,
      liveDraft: liveMission as Ref<unknown>,
    })
    await wrapper.vm.$nextTick()

    await wrapper
      .find('[data-testid="page-diff-revert-launchSetup.elevation_deg"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    const dispatchedLaunch = dispatched.launchSetup as Record<string, unknown>

    // The fix: every sibling is preserved. A subsequent
    // `mission.update({ launchSetup: <full tree> })` shallow-assign
    // therefore lands the COMPLETE branch, and the screenshot
    // (`<unset>` for `window_start` + `azimuth_deg`) cannot occur.
    expect(dispatchedLaunch).toEqual({
      elevation_deg: 1, // reverted to baseline
      azimuth_deg: 263, // preserved from live draft
      window_start: '2026-06-05T12:00:00Z', // preserved
      window_end: '2026-06-05T14:00:00Z', // preserved
    })
  })

  it('2b. Reset page on the Mission panel also preserves all siblings', async () => {
    const liveMission = ref<Record<string, unknown>>({
      launchSetup: {
        elevation_deg: -35,
        azimuth_deg: 263,
        window_start: '2026-06-05T12:00:00Z',
        window_end: '2026-06-05T14:00:00Z',
      },
    })
    // Two fields modified; Reset page must roll back both AND keep the
    // un-modified siblings (window_start / window_end) intact.
    const diff = makeNestedDiffStub([
      { path: 'launchSetup.elevation_deg', before: 1, after: 89 },
      { path: 'launchSetup.azimuth_deg', before: 250, after: 263 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'launchSetup',
      diff,
      applyRevert,
      liveDraft: liveMission as Ref<unknown>,
    })
    await wrapper.vm.$nextTick()

    await wrapper
      .find('[data-testid="page-diff-reset-page"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    expect(dispatched.launchSetup).toEqual({
      elevation_deg: 1, // reverted
      azimuth_deg: 250, // reverted
      window_start: '2026-06-05T12:00:00Z', // preserved
      window_end: '2026-06-05T14:00:00Z', // preserved
    })
  })
})

// ─────────────────────────────────────────────────────────────────────
// 3. GNC sibling case — same pattern, different store. Confirms the
//    injection is wizard-generic, not mission-specific.
// ─────────────────────────────────────────────────────────────────────
describe('Cross-wizard revert — GNC preserves siblings', () => {
  it('3. GNC PageDiffPanel WITH liveDraft injected keeps every navigation sibling', async () => {
    const liveGnc = ref<Record<string, unknown>>({
      navigation: {
        backend: 'ekf15',
        // GNC's q is an array of 15 covariance diagonals; the user
        // edits one entry, the rest must survive the revert.
        q: [1e-4, 2e-4, 3e-4, 4e-4, 5e-4, 6e-4, 7e-4, 8e-4],
      },
      control: { backend: 'lqr', q_diag: [1, 1, 1] },
    })
    const diff = makeNestedDiffStub([
      { path: 'navigation.backend', before: 'ekf22', after: 'ekf15' },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'navigation',
      diff,
      applyRevert,
      liveDraft: liveGnc as Ref<unknown>,
    })
    await wrapper.vm.$nextTick()

    await wrapper
      .find('[data-testid="page-diff-revert-navigation.backend"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    const dispatchedNav = dispatched.navigation as Record<string, unknown>

    // The covariance array + every other navigation key must survive.
    expect(dispatchedNav).toEqual({
      backend: 'ekf22', // reverted to baseline
      q: [1e-4, 2e-4, 3e-4, 4e-4, 5e-4, 6e-4, 7e-4, 8e-4], // preserved verbatim
    })

    // The dispatched patch only carries the touched top-level key
    // (`navigation`) — `control` is NOT in the dispatched object, so
    // the next `gnc.update()` shallow-assign leaves `control` alone.
    expect(dispatched).not.toHaveProperty('control')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 4. Vehicle revert WITH explicit `liveDraft` provide — Vehicle path
//    stays bit-identical (the new explicit `provide` is functionally
//    a no-op for Vehicle, but the test pins the contract).
// ─────────────────────────────────────────────────────────────────────
describe('Cross-wizard revert — Vehicle no-regression', () => {
  it('4. Vehicle PageDiffPanel WITH liveDraft injected preserves frame siblings', async () => {
    const liveVehicle = ref<Record<string, unknown>>({
      frame: {
        length_m: 3.0,
        diameter_m: 0.25,
        wallThicknessMm: 4.0,
        finenessRatio: 12,
      },
    })
    const diff = makeNestedDiffStub([
      { path: 'frame.length_m', before: 1.094, after: 3.0 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'frame',
      diff,
      applyRevert,
      liveDraft: liveVehicle as Ref<unknown>,
    })
    await wrapper.vm.$nextTick()

    await wrapper
      .find('[data-testid="page-diff-revert-frame.length_m"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    expect(dispatched.frame).toEqual({
      length_m: 1.094, // reverted
      diameter_m: 0.25, // preserved
      wallThicknessMm: 4.0, // preserved
      finenessRatio: 12, // preserved
    })
  })

  it('5. Vehicle PageDiffPanel WITHOUT liveDraft falls back to useVehicleStore', async () => {
    // Drive the fallback path explicitly. Seed the vehicle store with a
    // realistic frame, mount the panel without a `liveDraft` provide,
    // and confirm the dispatched patch carries the vehicle-store
    // siblings (NOT a stripped one-key stub).
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 3.0,
        diameter_m: 0.25,
        wallThicknessMm: 4.0,
        finenessRatio: 12,
      } as never,
    } as never)

    const diff = makeNestedDiffStub([
      { path: 'frame.length_m', before: 1.094, after: 3.0 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountPanel({
      pagePrefix: 'frame',
      diff,
      applyRevert,
      // No `liveDraft` provide — exercise the fallback to
      // useVehicleStore().draft, which is the legacy / standalone path.
    })
    await wrapper.vm.$nextTick()

    await wrapper
      .find('[data-testid="page-diff-revert-frame.length_m"]')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    const dispatchedFrame = dispatched.frame as Record<string, unknown>
    // The vehicle store's frame was seeded with siblings; they must
    // survive even though `liveDraft` was not injected.
    expect(dispatchedFrame.length_m).toBe(1.094)
    expect(dispatchedFrame.diameter_m).toBe(0.25)
    expect(dispatchedFrame.wallThicknessMm).toBe(4.0)
    expect(dispatchedFrame.finenessRatio).toBe(12)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 6. Sibling component path — `<ModifiedBadge>` must wire the same
//    way so per-input reverts (not just per-page Reset) preserve
//    siblings on Mission + GNC too.
// ─────────────────────────────────────────────────────────────────────
describe('Cross-wizard revert — ModifiedBadge wires liveDraft too', () => {
  it('6. ModifiedBadge revert on Mission field WITH liveDraft preserves siblings', async () => {
    const liveMission = ref<Record<string, unknown>>({
      launchSetup: {
        elevation_deg: -35,
        azimuth_deg: 263,
        window_start: '2026-06-05T12:00:00Z',
        window_end: '2026-06-05T14:00:00Z',
      },
    })
    const diff = makeNestedDiffStub([
      { path: 'launchSetup.elevation_deg', before: 1, after: 89 },
    ])

    const applyRevert = vi.fn()
    wrapper = mountBadge({
      fieldPath: 'launchSetup.elevation_deg',
      diff,
      applyRevert,
      liveDraft: liveMission as Ref<unknown>,
    })
    await wrapper.vm.$nextTick()

    // Click the always-rendered dot button (no hover-first dance).
    await wrapper
      .find('[data-testid="modified-badge-dot"] button')
      .trigger('click')

    expect(applyRevert).toHaveBeenCalledTimes(1)
    const dispatched = applyRevert.mock.calls[0]![0] as Record<string, unknown>
    expect(dispatched.launchSetup).toEqual({
      elevation_deg: 1,
      azimuth_deg: 263,
      window_start: '2026-06-05T12:00:00Z',
      window_end: '2026-06-05T14:00:00Z',
    })
  })
})
