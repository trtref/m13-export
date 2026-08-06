// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.5 Target details — J-MIS.4.3 (Stage-2 diff wiring) + J-MIS.3.2
// (envelope reach indicator).
//
// Rule #31 cat 9 (mount-test / handler-execution proof): the 8-layer reach
// trace can read "green" while a handler crashes at runtime (e.g. the
// `structuredClone`-on-a-Proxy footgun). Source-text + vue-tsc never see that.
// This spec MOUNTS Page 2.5 with a Pinia + the same injection contract the
// MissionWizardLayout provides (`draftDiff` = mission draft vs the per-rocket
// recommended_mission baseline, `applyRevert` = mission.update, `wizardSigned`)
// and proves:
//   (a) the page mounts without a runtime error,
//   (b) PageDiffPanel is wired into the page (scoped to `target.*`),
//   (c) a target-field ModifiedBadge actually CONSUMES the injected handle
//       (its amber dot renders when diffOf() reports a change),
//   (d) the panel's "Reset page" handler routes the revert patch through the
//       injected applyRevert (not the vehicle-store fallback), and
//   (e) the J-MIS.3.2 envelope reach indicator renders when the selected rocket
//       exposes a verified recommended_mission reach (fetchRecommendedMission).
//
// @req SR-GUI-WIRE-001 SR-MIS-001 Rule #16 Rule #18 Rule #31 Rule #34 Rule #36
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'
import type { RecommendedMission, StationaryTargetSpec } from '@/types/simulationScenario'

// ── Deterministic catalog reach — no real network on mount. We keep the rest
//    of `@/api/rockets` real (useRocketStore imports fetchRockets /
//    fetchRocketProperties from it) and override only the recommended-mission
//    fetch the envelope indicator consumes. ───────────────────────────────────
vi.mock('@/api/rockets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/rockets')>()
  return {
    ...actual,
    fetchRecommendedMission: vi.fn(),
    fetchRockets: vi.fn(),
    fetchRocketProperties: vi.fn(),
  }
})

import {
  fetchRecommendedMission,
  fetchRocketProperties,
  fetchRockets,
} from '@/api/rockets'
import Page25TargetDetails from '@/views/stage2/Page25TargetDetails.vue'
import PageDiffPanel from '@/components/wizard/PageDiffPanel.vue'
import ModifiedBadge from '@/components/wizard/ModifiedBadge.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useScenarioStore } from '@/stores/useScenarioStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { freshVehicleDraft } from '@/types/vehicle'

// Qabthah1's verified campaign POINT is 3.5 km. Its independently measured
// mission envelope reaches 4.5135 km (mocked below). Keeping those values
// distinct is the founding regression for the contradictory Page-2.5 verdict.
const MISSION: RecommendedMission = {
  derived: true,
  status: 'pass',
  archetype: 'short_range_strike',
  regime: 'ballistic',
  target: { range_m: 3500, cross_m: 0, altitude_m: 0 },
  launch: { mode: 'ground', elevation_deg: 10, azimuth_deg: 90 },
  acceptance: {
    metric: 'miss_distance',
    miss_m: 3.5,
    success_radius_m: 50,
    within_envelope: true,
  },
}

const STATIONARY: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 10,
  lon_deg: 20,
  alt_m: 0,
  facility: 'bridge',
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
}

// ── DraftDiffHandle stub ────────────────────────────────────────────────
//
// Reports `target.lat_deg` as the one modified path. We implement exactly the
// methods Page 2.5's badge + panel call — `diffOf`, `pathsUnder`,
// `pathsUnderAny`, `buildRevertPatchForPrefixes` — and fill the rest of the
// interface so the stub type-checks as a complete handle (mirror page32_diff).
const TARGET_PATH = 'target.lat_deg'
const TARGET_DIFF: DiffEntry = { before: 0, after: 10 }
const REVERT_PATCH = { target: { lat_deg: 0 } }

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>([TARGET_PATH])
  const matches = (prefix: string) => prefix === 'target' || prefix === ''
  const diffOf = (path: FieldPath): DiffEntry | null =>
    path === TARGET_PATH ? TARGET_DIFF : null
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => true),
    count: computed(() => modified.size),
    diffOf,
    pathsUnder: (prefix) => (matches(prefix) ? modified : new Set<FieldPath>()),
    pathsUnderAny: (prefixes) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (path) =>
      path === TARGET_PATH ? { ...REVERT_PATCH } : null,
    buildRevertPatchForPrefix: (prefix) =>
      matches(prefix) ? { ...REVERT_PATCH } : null,
    buildRevertPatchForPrefixes: (prefixes) =>
      prefixes.some(matches) ? { ...REVERT_PATCH } : null,
    ignorePrefixes: [],
  }
}

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null

function mountPage(): {
  wrapper: VueWrapper
  applyRevert: ReturnType<typeof vi.fn>
} {
  const applyRevert = vi.fn()
  const w = mount(Page25TargetDetails, {
    global: {
      provide: {
        draftDiff: makeDiffStub(),
        applyRevert,
        wizardSigned: ref(false),
      },
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
          props: ['pages', 'canContinue'],
        },
      },
    },
  })
  return { wrapper: w, applyRevert }
}

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks()
  vi.mocked(fetchRecommendedMission).mockResolvedValue(MISSION)
  vi.mocked(fetchRockets).mockResolvedValue([
    {
      id: 'Qabthah1',
      kind: 'single_stage',
      display_name: 'Qabthah1',
      stages: ['main'],
      mass_dry_kg: 11.11,
      length_m: 1.2,
    },
  ])
  vi.mocked(fetchRocketProperties).mockResolvedValue({
    id: 'Qabthah1',
    kind: 'single_stage',
    meta: { id: 'Qabthah1' },
    mission_envelope: {
      status: 'derived',
      allowed_regimes: ['strike', 'intercept'],
      launch_modes: ['ground'],
      air_launch_regime: null,
      air_launch_guidance: null,
      max_range_m: 4513.5,
      range_limit_kind: 'validated_upper_bound',
      range_basis: 'test-validated-bound',
      max_altitude_m: 2677.7,
      release_altitude_m: null,
      release_speed_mps: null,
      thrust_to_weight: 8.046,
    },
  } as unknown as Awaited<ReturnType<typeof fetchRocketProperties>>)
  // Seed a stationary target so the form (+ its lat ModifiedBadge) renders.
  useSimulationScenarioStore().update({
    targetType: 'stationary',
    target: { ...STATIONARY },
  })
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// ── Tests ───────────────────────────────────────────────────────────────
describe('Page 2.5 Target details — J-MIS.4.3 diff wiring (Rule #31 cat 9)', () => {
  it('mounts without a runtime error and wires PageDiffPanel + ModifiedBadge', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()

    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('h2').text()).toContain('Target details')
    // PageDiffPanel self-hides when no vehicle baseline is present, so assert
    // the component instance is wired in rather than its rendered <aside>.
    expect(wrapper.findComponent(PageDiffPanel).exists()).toBe(true)
    // The target inputs are wrapped by at least one ModifiedBadge.
    expect(wrapper.findComponent(ModifiedBadge).exists()).toBe(true)
  })

  it('a target-field ModifiedBadge consumes the injected draftDiff handle', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()

    // diffOf('target.lat_deg') → a DiffEntry, so the badge's amber dot renders.
    // This proves the injected handle is consumed AND the badge's modified
    // render branch (aria computeds + tooltip slot) executes clean.
    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="target.lat_deg"]',
    )
    expect(dot.exists()).toBe(true)
  })

  it('Reset page routes the revert patch through the injected applyRevert', async () => {
    // The panel's <aside> is gated on the vehicle-store baseline; install a
    // non-null baseline via the test seam so the list + Reset button render
    // and the revert handler is reachable. The injected stub (not this
    // baseline) supplies the actual diff/patch.
    const vehicle = useVehicleStore()
    vehicle.setBaselineForTesting(freshVehicleDraft())

    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()

    const panel = wrapper.find('[data-testid="page-diff-panel"]')
    expect(panel.exists()).toBe(true)

    // count=1 ⇒ the panel auto-expands and renders the "Reset page" action.
    const reset = wrapper.find('[data-testid="page-diff-reset-page"]')
    expect(reset.exists()).toBe(true)
    await reset.trigger('click')

    // resetPage() → buildRevertPatchForPrefixes(['target']) → dispatch via the
    // injected applier (not the vehicle-store fallback).
    expect(m.applyRevert).toHaveBeenCalledTimes(1)
    expect(m.applyRevert).toHaveBeenCalledWith(REVERT_PATCH)
  })
})

describe('Page 2.5 envelope reach indicator — J-MIS.3.2 (Rule #18 / #34 / #38)', () => {
  it('renders the verified campaign point and measured envelope as separate facts', async () => {
    // Resolve the catalog id the same way Page 3.4 / the run does: cloneSource
    // wins. The mock then supplies the rocket's verified campaign reach.
    useVehicleStore().draft.cloneSource = 'Qabthah1'
    useVehicleStore().draft.physicsLineage = { kind: 'library-clone', representativeId: 'Qabthah1', recordedAt: '2026-06-22T00:00:00Z' }

    const m = mountPage()
    wrapper = m.wrapper
    await flushPromises()
    await wrapper.vm.$nextTick()

    const indicator = wrapper.find('[data-testid="envelope-reach-indicator"]')
    expect(indicator.exists()).toBe(true)
    // The historical campaign point and measured envelope limit are shown as
    // two facts with different labels. Neither is allowed to borrow the
    // other's verdict.
    expect(
      wrapper.find('[data-testid="verified-campaign-point"]').text(),
    ).toContain('3.5 km')
    expect(
      wrapper.find('[data-testid="measured-envelope-limit"]').text(),
    ).toContain('4.5 km')
    expect(
      wrapper.find('[data-testid="measured-envelope-basis"]').text(),
    ).toContain('validated upper bound')
    expect(indicator.text()).toContain('Qabthah1')
  })

  it('uses measured max range for the sole current-target verdict (3.5 km campaign point is not a boundary)', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({
      launchSite: {
        country: null,
        siteName: 'origin',
        lat_deg: 0,
        lon_deg: 0,
        alt_m: 0,
      },
      targetType: 'stationary',
      // ≈4.0 km north: beyond the 3.5 km campaign point but inside the
      // measured 4.5135 km mission envelope.
      target: { ...STATIONARY, lat_deg: 0.03597, lon_deg: 0 },
    })
    useVehicleStore().draft.cloneSource = 'Qabthah1'
    useVehicleStore().draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }

    const m = mountPage()
    wrapper = m.wrapper
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await flushPromises()
    await wrapper.vm.$nextTick()

    const campaign = wrapper.find('[data-testid="verified-campaign-point"]')
    expect(campaign.text()).toContain('3.5 km')
    // Historical campaign acceptance no longer renders an in/out verdict.
    expect(campaign.text()).not.toContain('in-envelope')
    expect(campaign.text()).not.toContain('out-of-envelope')

    const verdict = wrapper.find('[data-testid="target-envelope-verdict"]')
    expect(verdict.exists()).toBe(true)
    expect(verdict.text()).toBe('in-envelope')
    expect(
      wrapper.find('[data-testid="envelope-range-warning"]').exists(),
    ).toBe(false)
  })

  it('does not warn for a catalog-derived geodetic seed at the campaign point', async () => {
    vi.mocked(fetchRecommendedMission).mockResolvedValueOnce({
      ...MISSION,
      target: { range_m: 3000.0, cross_m: 0, altitude_m: 0 },
      launch: { mode: 'ground', elevation_deg: 33, azimuth_deg: 0 },
    })

    const mission = useSimulationScenarioStore()
    mission.update({
      launchSite: {
        country: 'YE',
        siteName: 'Sanaa',
        lat_deg: 15.3694,
        lon_deg: 44.191,
        alt_m: 2250,
      },
      targetType: 'stationary',
      target: {
        ...STATIONARY,
        lat_deg: 15.39650229519594,
        lon_deg: 44.19100000000001,
        alt_m: 2250.709536730312,
        facility: '',
      },
    })
    mission.draft.targetPose = {
      position_ned: [3000, 0, 0],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    }
    useScenarioStore().currentScenarioMode = 'catalog-reference'
    useVehicleStore().draft.cloneSource = 'Qabthah1'
    useVehicleStore().draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }

    const m = mountPage()
    wrapper = m.wrapper
    await flushPromises()
    await wrapper.vm.$nextTick()

    const indicator = wrapper.find('[data-testid="envelope-reach-indicator"]')
    expect(indicator.exists()).toBe(true)
    expect(indicator.text()).toContain('3.0 km')
    expect(
      wrapper.find('[data-testid="target-details-derived"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="envelope-range-warning"]').exists(),
    ).toBe(false)
  })

  it('uses the displayed ground range in catalog-reference mode even when relative and campaign ranges differ', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({
      launchSite: {
        country: null,
        siteName: 'origin',
        lat_deg: 0,
        lon_deg: 0,
        alt_m: 0,
      },
      targetType: 'stationary',
      // ≈6.0 km north: outside the 4.5135 km measured envelope.
      target: { ...STATIONARY, lat_deg: 0.054, lon_deg: 0 },
    })
    // Catalog scenario payloads can retain a 3.0 km relative execution
    // target, while the recommended campaign point is 3.5 km. Neither may
    // vote on the verdict printed beside the independently displayed 6.0 km
    // geographic ground range.
    Object.assign(mission.draft as unknown as Record<string, unknown>, {
      targetRelative: { range_m: 3000, cross_m: 0, altitude_m: 0 },
    })
    useScenarioStore().currentScenarioMode = 'catalog-reference'
    useVehicleStore().draft.cloneSource = 'Qabthah1'
    useVehicleStore().draft.physicsLineage = {
      kind: 'library-clone',
      representativeId: 'Qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    }

    const m = mountPage()
    wrapper = m.wrapper
    await flushPromises()
    await wrapper.vm.$nextTick()

    expect(
      wrapper.find('[data-testid="verified-campaign-point"]').text(),
    ).toContain('3.5 km')
    expect(
      wrapper.find('[data-testid="envelope-reach-indicator"]').text(),
    ).toContain('6.0 km')
    expect(wrapper.find('[data-testid="target-envelope-verdict"]').text()).toBe(
      'out-of-envelope',
    )
    expect(
      wrapper.find('[data-testid="envelope-range-warning"]').exists(),
    ).toBe(true)
  })

  it('flags an out-of-envelope target NON-BLOCKING (amber role=alert, never disabled)', async () => {
    // Launch site + a target whose great-circle ground range far exceeds the
    // ~4.5 km measured max range ⇒ the advisory fires. (~1° lat ≈ 111 km.)
    const mission = useSimulationScenarioStore()
    mission.update({
      launchSite: { country: null, siteName: 'A', lat_deg: 0, lon_deg: 0, alt_m: 0 },
      targetType: 'stationary',
      target: { ...STATIONARY, lat_deg: 1, lon_deg: 0 },
    })
    useVehicleStore().draft.cloneSource = 'Qabthah1'
    useVehicleStore().draft.physicsLineage = { kind: 'library-clone', representativeId: 'Qabthah1', recordedAt: '2026-06-22T00:00:00Z' }

    const m = mountPage()
    wrapper = m.wrapper
    await flushPromises()
    await wrapper.vm.$nextTick()

    const warn = wrapper.find('[data-testid="envelope-range-warning"]')
    expect(warn.exists()).toBe(true)
    expect(warn.attributes('role')).toBe('alert')
    // Sandbox (Rule #34): the warning never disables the target inputs.
    const latInput = wrapper.find('#target-lat').element as HTMLInputElement
    expect(latInput.disabled).toBe(false)
  })
})
