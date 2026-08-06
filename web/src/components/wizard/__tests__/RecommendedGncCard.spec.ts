// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// RecommendedGncCard mount tests — J-GNC.G1 closure (Rule #31 cat 9
// handler-execution proof + Rule #13 fail-loud + Rule #36 no fabrication).
//
// The card closes the operational orphan flagged by the user (G1): every
// rocket in the catalog that finished `tools/gnc_design_campaign.py` carries
// a `recommended_gnc:` block + `useGncStore.applyRecommended(rec)` is
// implemented + `gncSpecToDraft` is the shared converter — but no Vue page
// invoked the action. The card is the missing button. These specs PROVE
// the wiring is live + every state mounts cleanly + the click handler
// actually invokes `gnc.applyRecommended` with the fetched payload.
//
// What we lock here (Rule #31 cat 9 — the source-text + vue-tsc green
// readings cannot see a runtime handler crash like a `structuredClone` on
// a reactive Proxy or a `.value` deref on a null ref):
//
//   (1) scratch path (cloneSource === null) renders the muted "no verified
//       combo to import" message + NEVER calls the API
//   (2) loading path renders the spinner row while the fetch is in flight
//   (3) 404 path collapses to `recommended === null` + shows the muted
//       "rocket has no verified combo yet" message (Rule #36 honest)
//   (4) real fetch error surfaces a LOUD red panel + the Retry button
//       (Rule #13); the verified-combo preview is HIDDEN while the error
//       is set (no fabrication)
//   (5) successful fetch renders the preview (nav/ctrl/alloc/per-phase
//       guidance + acceptance margins + status badge) + the primary CTA
//   (6) clicking the CTA INVOKES `gnc.applyRecommended` with the EXACT
//       `RecommendedGnc` payload the API returned + lands the four stack
//       sections on the draft (the integration proof — not a mock assert)
//   (7) the 2-second "Imported" affordance appears after a click + the
//       button re-enables (re-applying after manual tuning is legitimate
//       under Rule #34 sandbox semantics)
//   (8) cloneSource change reactively refetches (a new rocket clone
//       loads the new combo without a remount)
//
// @req SR-UX-050 Rule #13 Rule #16 Rule #23 Rule #29 essential test #10
//      Rule #31 cat 9 Rule #36
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import RecommendedGncCard from '@/components/wizard/RecommendedGncCard.vue'
import { useGncStore } from '@/stores/useGncStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import type { RecommendedGnc } from '@/types/gnc'

// Stub the API client — every test controls the fetch outcome via this
// spy. Returning a Promise lets us assert the loading-state row by
// withholding `resolve` until after the first `nextTick`. We use
// `importOriginal` so the un-mocked exports (e.g. `fetchRocketProperties`,
// `fetchAeroStatus`) stay live. `fetchRocketSpec` is ALSO stubbed (with
// a benign rejection) because the vehicle-store baseline composable
// (`useBaseline`) reacts to `cloneSource` changes — unrelated to this
// card, but it shares the trigger — and its Rule #13 fail-loud warning
// would otherwise flood stderr and mask real failures. The throw it
// catches is honest: jsdom has no static-asset server, so the real fetch
// would fail too. We just give it a clean error message.
const fetchRecommendedGncMock = vi.fn<(id: string) => Promise<RecommendedGnc | null>>()
vi.mock('@/api/rockets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/rockets')>()
  return {
    ...actual,
    fetchRecommendedGnc: (id: string) => fetchRecommendedGncMock(id),
    // jsdom has no static asset server; stub so the vehicle baseline's
    // unrelated fetch resolves to a benign null instead of an axios
    // network-error stack trace.
    fetchRocketSpec: vi
      .fn()
      .mockRejectedValue(new Error('test stub: vehicle baseline disabled in this spec')),
  }
})

// Stub the GNC validate POST — the store's debounced auto-validate fires
// after each `update()` call (600 ms) and would hit the network in jsdom.
vi.mock('@/api/gnc', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/gnc')>()
  return {
    ...actual,
    validateGncConfig: vi.fn().mockResolvedValue({
      valid: true,
      errors: [],
      readiness: { isReady: true, gaps: [] },
    }),
  }
})

// Canonical fixture — mirrors the shape `tools/gnc_design_campaign.py` writes
// into `rocket_properties.yaml::recommended_gnc` (verified against the
// existing `gnc_apply_recommended.spec.ts` SAMPLE_REC).
const SAMPLE_REC: RecommendedGnc = {
  derived: true,
  derived_at: '2026-06-01T00:00:00Z',
  derived_by: 'gnc_design_campaign',
  status: 'pass',
  navigation: 'ekf15',
  control: 'three-loop',
  allocation: 'fins',
  guidance: { boost: 'pitch-program', coast: 'lambert', terminal: 'apn' },
  engagement: { launch_pitch_deg: 80, target_ned: [12000, 3000, 0], success_radius_m: 5 },
  acceptance: {
    intercept: 'pass',
    // F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05) — canonical
    // post-J-F7 field name. The wizard card renders this as
    // "miss 500 m" (was pre-F-7 "min range 500 m" which mis-implied a
    // vehicle minimum-range envelope capability).
    miss_m: 500,
    gain_margin_db: 8.2,
    phase_margin_deg: 42,
  },
}

const FUSED_REC: RecommendedGnc = {
  derived: true,
  derived_by: 'emit_m397_frg_gains.py',
  status: 'pending',
  gnc_mode: 'fused_reserve',
  navigation: 'ekf15',
  control: null,
  allocation: null,
  guidance: null,
  engagement: null,
}

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null

interface MountOpts {
  cloneSource: string | null
}

function mountCard(opts: MountOpts): VueWrapper {
  // Set the vehicle draft's cloneSource BEFORE mounting so the
  // `immediate: true` watcher reads the right id on its first fire.
  // J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — also seed
  // `physicsLineage` so the production `resolveLineagePresetId`
  // helper inside the card surfaces the test's cloneSource as the
  // resolved id. Direct draft assignment bypasses the store's
  // `update()` backfill, so the test mirrors the atomic co-write
  // that `specToDraft.ts` does in the library-clone path.
  const vehicle = useVehicleStore()
  vehicle.draft.cloneSource = opts.cloneSource
  if (opts.cloneSource) {
    vehicle.draft.source = 'clone'
    vehicle.draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: opts.cloneSource,
      recordedAt: new Date().toISOString(),
    }
  } else {
    vehicle.draft.physicsLineage = {
      kind: 'scratch',
      representativeId: null,
      recordedAt: '',
    }
  }
  return mount(RecommendedGncCard)
}

beforeEach(() => {
  setActivePinia(createPinia())
  fetchRecommendedGncMock.mockReset()
  vi.useFakeTimers()
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  vi.useRealTimers()
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// ── Tests ───────────────────────────────────────────────────────────────
describe('RecommendedGncCard — J-GNC.G1 (Rule #31 cat 9)', () => {
  it('(1) scratch path: cloneSource=null renders muted "no verified combo" + NEVER hits the API', async () => {
    wrapper = mountCard({ cloneSource: null })
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="recommended-gnc-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="recommended-gnc-scratch"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="recommended-gnc-apply"]').exists()).toBe(false)

    // Crucial: the watcher fired for cloneSource=null and bailed out BEFORE
    // touching the API (Rule #36 — never fabricate a stack the API did not
    // supply; the early-return in `load()` keeps the network quiet too).
    expect(fetchRecommendedGncMock).not.toHaveBeenCalled()
    expect(wrapper.text().toLowerCase()).toContain('authored from scratch')
  })

  it('(2) loading path: spinner renders while the fetch is in flight', async () => {
    // Withhold resolve so we can observe the in-flight state.
    let resolveFetch!: (rec: RecommendedGnc | null) => void
    fetchRecommendedGncMock.mockImplementationOnce(
      () =>
        new Promise<RecommendedGnc | null>((resolve) => {
          resolveFetch = resolve
        }),
    )

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="recommended-gnc-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(false)
    expect(fetchRecommendedGncMock).toHaveBeenCalledWith('aim9_lite')

    // Resolve so the test cleanup doesn't leak the pending Promise.
    resolveFetch(SAMPLE_REC)
    await wrapper.vm.$nextTick()
  })

  it('(3) 404 path: API returns null → muted "rocket has no verified combo yet" (Rule #36)', async () => {
    // `fetchRecommendedGnc` collapses 404 → null at the boundary (see
    // `api/rockets.ts`), so the card never sees an exception here.
    fetchRecommendedGncMock.mockResolvedValueOnce(null)

    wrapper = mountCard({ cloneSource: 'rocket_without_verified_combo' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="recommended-gnc-none"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="recommended-gnc-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('rocket_without_verified_combo')
    expect(wrapper.text().toLowerCase()).toContain('no verified combo yet')
  })

  it('(4) error path: real failure surfaces LOUD red panel + hides the preview (Rule #13 + Rule #36)', async () => {
    fetchRecommendedGncMock.mockRejectedValueOnce(new Error('HTTP 500: catalog corrupt'))

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const err = wrapper.find('[data-testid="recommended-gnc-error"]')
    expect(err.exists()).toBe(true)
    expect(err.attributes('role')).toBe('alert')
    expect(err.text()).toContain('HTTP 500: catalog corrupt')
    // Rule #36: the preview is hidden — we never show a stale stack when
    // the truth is "the server broke".
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="recommended-gnc-apply"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="recommended-gnc-retry"]').exists()).toBe(true)
  })

  it('(4b) Retry button re-invokes the fetch and recovers on success', async () => {
    fetchRecommendedGncMock
      .mockRejectedValueOnce(new Error('transient'))
      .mockResolvedValueOnce(SAMPLE_REC)

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="recommended-gnc-error"]').exists()).toBe(true)

    await wrapper.find('[data-testid="recommended-gnc-retry"]').trigger('click')
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="recommended-gnc-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(true)
    expect(fetchRecommendedGncMock).toHaveBeenCalledTimes(2)
  })

  it('(5) success path: renders the verified-combo preview + status badge + acceptance margins', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce(SAMPLE_REC)

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const available = wrapper.find('[data-testid="recommended-gnc-available"]')
    expect(available.exists()).toBe(true)

    // Preview lists every selected backend so the operator sees the
    // imported stack BEFORE clicking apply.
    const preview = wrapper.find('[data-testid="recommended-gnc-preview"]')
    expect(preview.exists()).toBe(true)
    expect(preview.text()).toContain('ekf15')
    expect(preview.text()).toContain('three-loop')
    expect(preview.text()).toContain('fins')
    expect(preview.text()).toContain('boost: pitch-program')
    expect(preview.text()).toContain('coast: lambert')
    expect(preview.text()).toContain('terminal: apn')

    // Status badge surfaces the campaign grade (pass / partial / fail).
    const badge = wrapper.find('[data-testid="recommended-gnc-status-badge"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toContain('verified · pass')

    // Acceptance margins (GM / PM / min_range) render when present.
    const accept = wrapper.find('[data-testid="recommended-gnc-acceptance"]')
    expect(accept.exists()).toBe(true)
    expect(accept.text()).toContain('GM 8.2 dB')
    expect(accept.text()).toContain('PM 42.0°')
    // F-7: post-J-F7 copy reads "miss N m" (matches the renamed
    // `acceptance.miss_m` field — see RecommendedGncCard.vue).
    expect(accept.text()).toContain('miss 500 m')

    // Primary CTA is present + the rocket id reaches its aria-label so a
    // screen-reader operator hears WHICH rocket they're importing for.
    const apply = wrapper.find('[data-testid="recommended-gnc-apply"]')
    expect(apply.exists()).toBe(true)
    expect(apply.attributes('aria-label')).toContain('aim9_lite')
  })

  it('(5b) renders and applies a pending fused-reserve wire payload without separated defaults', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce(FUSED_REC)

    wrapper = mountCard({ cloneSource: 'rocket_canard_warhead_mex397' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const preview = wrapper.find('[data-testid="recommended-gnc-preview"]')
    expect(preview.text()).toContain('ekf15')
    expect(
      wrapper.find('[data-testid="recommended-gnc-mode"]').text(),
    ).toContain('fused-reserve')
    expect(
      wrapper.find('[data-testid="recommended-gnc-status-badge"]').text(),
    ).toContain('pending · not yet verified')
    expect(preview.text()).not.toContain('three-loop')
    expect(preview.text()).not.toContain('fins')

    await wrapper.find('[data-testid="recommended-gnc-apply"]').trigger('click')
    await wrapper.vm.$nextTick()

    const gnc = useGncStore()
    expect(gnc.draft.gncMode).toBe('fused-reserve')
    expect(gnc.draft.navigation?.backend).toBe('ekf15')
    expect(gnc.draft.control).toBeNull()
    expect(gnc.draft.allocation).toBeNull()
    expect(gnc.draft.guidance).toBeNull()
    expect(gnc.draft.frgParams).toBeNull()
  })

  it('(5c) treats nullable legacy fields as unavailable and the missing status as pending', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce({
      derived: false,
      status: null,
      navigation: null,
      control: null,
      allocation: null,
      guidance: null,
      engagement: null,
    })

    wrapper = mountCard({ cloneSource: 'nullable_legacy' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(
      wrapper.find('[data-testid="recommended-gnc-status-badge"]').text(),
    ).toContain('pending · not yet verified')
    expect(wrapper.find('[data-testid="recommended-gnc-preview"]').text()).toContain('—')
    expect(wrapper.find('[data-testid="recommended-gnc-mode"]').text()).toContain('separated')
  })

  it('(6) click handler: invokes gnc.applyRecommended(rec) AND lands the four sections on the draft', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce(SAMPLE_REC)
    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const gnc = useGncStore()
    expect(gnc.draft.navigation).toBeNull()
    expect(gnc.draft.control).toBeNull()
    expect(gnc.draft.allocation).toBeNull()
    expect(gnc.draft.guidance).toBeNull()

    const spy = vi.spyOn(gnc, 'applyRecommended')

    await wrapper.find('[data-testid="recommended-gnc-apply"]').trigger('click')
    await wrapper.vm.$nextTick()

    // (a) The store action ran with the EXACT payload the API returned.
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy).toHaveBeenCalledWith(SAMPLE_REC)

    // (b) The four stack sections actually landed on the draft (the
    //     integration proof — not just the spy). This is the contract
    //     `gnc_apply_recommended.spec.ts` locks for the action; we re-prove
    //     it here through the click path to catch a wiring regression
    //     that would skip the converter.
    expect(gnc.draft.navigation!.backend).toBe('ekf15')
    expect(gnc.draft.control!.backend).toBe('three-loop')
    expect(gnc.draft.allocation!.backend).toBe('fins')
    // J-GNC-FP — the recommendation lands as an explicit guidance program.
    expect(gnc.draft.guidance!.program).toEqual([
      { lawId: 'pitch-program', guard: 'burnout', guardValue: null },
      { lawId: 'lambert', guard: 'flight_phase_reached', guardValue: 11 },
      { lawId: 'apn', guard: 'manual', guardValue: null },
    ])
  })

  it('(7) "Imported" affordance appears for ~2 s after click then clears', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce(SAMPLE_REC)
    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.find('[data-testid="recommended-gnc-applied"]').exists()).toBe(false)

    await wrapper.find('[data-testid="recommended-gnc-apply"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="recommended-gnc-applied"]').exists()).toBe(true)

    // After the 2-second flash the affordance clears + the button is
    // ready for the next re-import (Rule #34 sandbox — no permanent lock).
    vi.advanceTimersByTime(2100)
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="recommended-gnc-applied"]').exists()).toBe(false)
    // The button itself stays mounted + enabled — no `disabled` attr ever
    // appears on the primary CTA.
    const apply = wrapper.find('[data-testid="recommended-gnc-apply"]')
    expect(apply.exists()).toBe(true)
    expect(apply.attributes('disabled')).toBeUndefined()
  })

  it('(8) cloneSource change reactively refetches the new rocket\u2019s combo', async () => {
    const OTHER_REC: RecommendedGnc = {
      ...SAMPLE_REC,
      navigation: 'ekf22',
      control: 'lqr',
      allocation: 'fins',
      guidance: { boost: 'pitch-program', coast: null, terminal: 'pn' },
      status: 'partial',
    }
    fetchRecommendedGncMock
      .mockResolvedValueOnce(SAMPLE_REC)
      .mockResolvedValueOnce(OTHER_REC)

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    expect(
      wrapper.find('[data-testid="recommended-gnc-status-badge"]').text(),
    ).toContain('pass')

    // Mutate cloneSource — the watcher should re-fire and load OTHER_REC.
    const vehicle = useVehicleStore()
    vehicle.draft.cloneSource = 'lrasm_lite'
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(fetchRecommendedGncMock).toHaveBeenCalledTimes(2)
    expect(fetchRecommendedGncMock).toHaveBeenNthCalledWith(2, 'lrasm_lite')
    expect(
      wrapper.find('[data-testid="recommended-gnc-status-badge"]').text(),
    ).toContain('partial')
    expect(wrapper.find('[data-testid="recommended-gnc-preview"]').text()).toContain('ekf22')
  })

  it('(8b) cloneSource change to null after a successful load clears the preview', async () => {
    fetchRecommendedGncMock.mockResolvedValueOnce(SAMPLE_REC)
    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(true)

    const vehicle = useVehicleStore()
    vehicle.draft.cloneSource = null
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    // Back to the scratch surface — no extra API call (the load() guard
    // returns early on null).
    expect(wrapper.find('[data-testid="recommended-gnc-scratch"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="recommended-gnc-available"]').exists()).toBe(false)
    expect(fetchRecommendedGncMock).toHaveBeenCalledTimes(1)
  })

  it('(9) program-shaped recommendation renders the ordered guidance segments (J-GNC session 6)', async () => {
    // A catalog regenerated to the new `guidance.program` shape (snake_case
    // segments mirroring the run-wire `guidance_program`). The card must
    // render the ordered program verbatim, NOT fall back to the legacy
    // boost/coast/terminal map (Rule #16 — the program must reach the
    // operator's eyes; Rule #36 — no fabricated boost/coast/terminal labels).
    const PROGRAM_REC: RecommendedGnc = {
      ...SAMPLE_REC,
      guidance: {
        program: [
          { law_id: 'pn', guard: 'burnout', guard_value: null },
          { law_id: 'apn', guard: 'manual', guard_value: null },
        ],
      },
    }
    fetchRecommendedGncMock.mockResolvedValueOnce(PROGRAM_REC)

    wrapper = mountCard({ cloneSource: 'aim9_lite' })
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const preview = wrapper.find('[data-testid="recommended-gnc-preview"]')
    expect(preview.exists()).toBe(true)
    // Ordered program segments render as `law → guard`.
    expect(preview.text()).toContain('pn \u2192 burnout')
    expect(preview.text()).toContain('apn \u2192 manual')
    // The legacy boost/coast/terminal prefixes must NOT appear.
    expect(preview.text()).not.toContain('boost:')
    expect(preview.text()).not.toContain('coast:')
    expect(preview.text()).not.toContain('terminal:')
  })
})
