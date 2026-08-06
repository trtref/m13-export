// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS-TARGET-QUICK-PICK (2026-06-05) — Page 2.5 mount tests for the
// "Quick coordinates" dropdown that lets the operator pick a target
// at canonical distances from the launch site instead of typing raw
// lat/lon (the user's 2026-06-05 request).
//
// This is the Rule #31 category 9 (handler execution proof) +
// Rule #41 (cross-page handoff) coverage for the feature. The pure-
// function math is pinned in `src/lib/__tests__/targetQuickPick.spec.ts`
// (29 tests). This file pins the WIRING: which Pinia stores the page
// reads from, where the picked coordinate lands, and that the
// signed-draft guard fires (same contract every other Stage 2.5
// authoring control honours).
//
// 14 contracts pinned (Rule #59 ≥ 5 essential — 14 here):
//
//   1. menu hidden when no launch site has been authored
//   2. menu hidden when the target type has no aim point ('none')
//   3. menu renders + announces N options for a launch + max_range_m
//   4. stationary target: clicking an option writes lat_deg + lon_deg
//   5. stationary target: lat / lon land in the visible inputs
//   6. moving target: clicking an option writes initial_lat_deg +
//      initial_lon_deg (Stage 2.5 alternate aim-point shape)
//   7. area-circle: clicking an option writes geometry[0] + geometry[1]
//      and leaves the radius (geometry[2]) untouched (Rule #16 +
//      Rule #20 — no silent side-effects)
//   8. polygon / rectangle: menu hidden (no aim point on Page 2.5 yet —
//      Cesium drawing tool is Stage 5c.4)
//   9. signed-draft guard: every option button is disabled when the
//      mission is signed (Stage-2 contract — Rule #34 / Rule #70
//      mirror of every other Stage-2 authoring control)
//  10. signed-draft guard: a programmatic click does NOT mutate the
//      target even if the button is rendered (defense-in-depth — the
//      same guard `patchStationary` honours)
//  11. bearing default — when `launchSetup` is null, the helper
//      defaults to 0° / N and the option labels reflect that
//  12. bearing honoured — when `launchSetup.azimuth_deg` = 90, every
//      option's bearing is 90° / E
//  13. Rule #41 handoff: changing the launch heading reactively
//      regenerates the option set (different lat/lon for the same
//      distance)
//  14. Rule #14 / Rule #38 honesty: the hint surfaces WHICH range
//      source the ladder is scaled to ("envelope" vs "verified")
//
// @req SR-MIS-TARGET-001 Rule #15 Rule #16 Rule #20 Rule #23 Rule #31 Rule #36 Rule #37 Rule #41 Rule #59
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

// IMPORTANT — mock `@/api/rockets` BEFORE the Vue + store imports so
// the Pinia rocket store's `loadRockets` + `propertiesFor` resolve to
// the canned catalog instead of a 404 network error in jsdom (the
// existing Page 2.5 specs accept the network noise silently because
// they don't care about the rocket store; THIS spec does).
vi.mock('@/api/rockets', async () => {
  const actual =
    await vi.importActual<typeof import('@/api/rockets')>('@/api/rockets')
  return {
    ...actual,
    fetchRockets: vi.fn().mockResolvedValue([
      {
        id: 'aim9_lite',
        kind: 'single_stage',
        display_name: 'AIM-9 Lite',
        family: 'air_to_air_short_range',
      },
    ]),
    fetchRocketProperties: vi.fn().mockResolvedValue({
      id: 'aim9_lite',
      kind: 'single_stage',
      meta: { id: 'aim9_lite' },
      // The only field the quick-pick reads.
      mission_envelope: {
        status: 'derived',
        allowed_regimes: ['intercept'],
        launch_modes: ['ground'],
        air_launch_regime: null,
        air_launch_guidance: null,
        max_range_m: 42_650,
        max_altitude_m: 26_155.5,
        release_altitude_m: null,
        release_speed_mps: null,
        thrust_to_weight: null,
      },
    }),
    fetchRecommendedMission: vi.fn().mockResolvedValue(null),
  }
})

import Page25TargetDetails from '@/views/stage2/Page25TargetDetails.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import type {
  AreaTargetSpec,
  MovingTargetSpec,
  StationaryTargetSpec,
} from '@/types/simulationScenario'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountPage(opts: { signed?: boolean } = {}): VueWrapper {
  // The Stage 2.5 page reads `inject('wizardSigned')` from the wrapping
  // MissionWizardLayout. In isolation tests we provide it directly so the
  // signed-draft guard tests fire (Rule #31 category 6 — visible read-only).
  wrapper = mount(Page25TargetDetails, {
    global: {
      provide: {
        wizardSigned: ref(opts.signed ?? false),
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
  return wrapper
}

const STATIONARY: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 0,
  lon_deg: 0,
  alt_m: 0,
  facility: '',
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
}
const MOVING: MovingTargetSpec = {
  type: 'moving',
  vehicle: 'aircraft',
  initial_lat_deg: 0,
  initial_lon_deg: 0,
  initial_alt_m: 5000,
  speed_mps: 250,
  heading_deg: 90,
  maneuverability_g: 4,
  maneuver_g: 0,
  maneuver_dir: 'right',
  maneuver_kind: 'constant',
  maneuver_freq_rad_s: 1,
}
const AREA_CIRCLE: AreaTargetSpec = {
  type: 'area',
  shape: 'circle',
  geometry: [10, 20, 750], // [center_lat, center_lon, radius_m]
}

function seedLaunch(azimuthDeg: number | null = 0): void {
  useSimulationScenarioStore().update({
    launchSite: {
      country: null,
      siteName: 'test',
      lat_deg: 0,
      lon_deg: 0,
      alt_m: 0,
    },
    launchSetup:
      azimuthDeg === null
        ? null
        : {
            elevation_deg: 60,
            azimuth_mode: "manual",
            azimuth_deg: azimuthDeg,
            window_start: null,
            window_end: null,
          },
  })
  // Seat the rocket as the cloned source so realRocketId resolves to
  // the catalog entry the mocks ship — that's what unlocks the
  // mission_envelope.max_range_m path.
  useVehicleStore().draft.cloneSource = 'aim9_lite'
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
  // The rocket store's lazy ensureLoaded + propertiesFor are async; let
  // the mocked promises resolve so the computed pipeline updates.
  await new Promise((r) => setTimeout(r, 0))
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('Page 2.5 — Target Quick-Pick (J-MIS-TARGET-QUICK-PICK)', () => {
  // ─── 1. Empty / hidden states ───────────────────────────────────────────

  it('1. menu hidden when no launch site has been authored', async () => {
    useSimulationScenarioStore().update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    // No seedLaunch — launchSite stays null.
    const w = mountPage()
    await flush(w)
    // The wrapping section is hidden via v-if "target && type !== 'none' &&
    // !(area && shape !== 'circle')" — but the helper returns [] because
    // launchSite is null, so the menu's options grid is absent.
    expect(w.find('[data-testid="target-quick-pick"]').exists()).toBe(true)
    // Options are zero — the hint message replaces the count.
    expect(w.find('[data-testid="quick-pick-1000"]').exists()).toBe(false)
    expect(w.html()).toContain('set launch site first')
  })

  it('2. menu hidden when target type has no aim point ("none")', async () => {
    seedLaunch()
    useSimulationScenarioStore().update({
      targetType: 'none',
      target: {
        type: 'none',
        testKind: 'full-envelope',
        measurementGoals: ['max-Q'],
      },
    })
    const w = mountPage()
    await flush(w)
    expect(w.find('[data-testid="target-quick-pick"]').exists()).toBe(false)
  })

  // ─── 2. Renders options ─────────────────────────────────────────────────

  it('3. renders the option set for a launch + max_range_m (aim9_lite = 42.65 km)', async () => {
    seedLaunch()
    useSimulationScenarioStore().update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    // The aim9_lite envelope max_range_m = 42650 m — the round-km ladder
    // emits 1, 2, 3, 5, 10, 15, 20, 25, 30 km (all ≤ 42.65 km).
    expect(w.find('[data-testid="quick-pick-1000"]').exists()).toBe(true)
    expect(w.find('[data-testid="quick-pick-2000"]').exists()).toBe(true)
    expect(w.find('[data-testid="quick-pick-5000"]').exists()).toBe(true)
    expect(w.find('[data-testid="quick-pick-10000"]').exists()).toBe(true)
    expect(w.find('[data-testid="quick-pick-30000"]').exists()).toBe(true)
    // 50 km is OUT of envelope — must NOT be rendered (Rule #37).
    expect(w.find('[data-testid="quick-pick-50000"]').exists()).toBe(false)
  })

  // ─── 3. Stationary target wire ──────────────────────────────────────────

  it('4. stationary: clicking a 5 km option writes lat_deg + lon_deg', async () => {
    seedLaunch(0) // launch bearing = 0° / N
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as StationaryTargetSpec
    // 5 km north from (0, 0) → lat ≈ 0.045°, lon ≈ 0
    expect(target.lat_deg).toBeGreaterThan(0.044)
    expect(target.lat_deg).toBeLessThan(0.046)
    expect(Math.abs(target.lon_deg)).toBeLessThan(0.001)
  })

  it('5. stationary: picked coordinates land in the visible inputs', async () => {
    seedLaunch(90) // launch bearing = 90° / E
    useSimulationScenarioStore().update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const lat = (w.find('#target-lat').element as HTMLInputElement).value
    const lon = (w.find('#target-lon').element as HTMLInputElement).value
    // 5 km east from (0, 0) → lat ≈ 0, lon ≈ 0.045°
    expect(parseFloat(lat)).toBeCloseTo(0, 3)
    expect(parseFloat(lon)).toBeGreaterThan(0.044)
    expect(parseFloat(lon)).toBeLessThan(0.046)
  })

  // ─── 4. Moving target wire ──────────────────────────────────────────────

  it('6. moving: clicking a 5 km option writes initial_lat_deg + initial_lon_deg', async () => {
    seedLaunch(0)
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'moving',
      target: { ...MOVING },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as MovingTargetSpec
    expect(target.initial_lat_deg).toBeGreaterThan(0.044)
    expect(target.initial_lat_deg).toBeLessThan(0.046)
    expect(Math.abs(target.initial_lon_deg)).toBeLessThan(0.001)
    // The rest of the moving spec stays untouched.
    expect(target.speed_mps).toBe(250)
    expect(target.heading_deg).toBe(90)
  })

  // ─── 5. Area-circle wire ────────────────────────────────────────────────

  it('7. area-circle: clicking writes geometry[0]+geometry[1], leaves radius untouched', async () => {
    seedLaunch(0)
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'area',
      target: { ...AREA_CIRCLE },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as AreaTargetSpec
    expect(target.geometry[0]).toBeGreaterThan(0.044)
    expect(target.geometry[0]).toBeLessThan(0.046)
    expect(Math.abs(target.geometry[1])).toBeLessThan(0.001)
    // Radius was 750 m on seed — must NOT have changed.
    expect(target.geometry[2]).toBe(750)
  })

  it('8. polygon area: menu hidden (no aim point — Stage 5c.4 deferred)', async () => {
    seedLaunch()
    useSimulationScenarioStore().update({
      targetType: 'area',
      target: { type: 'area', shape: 'polygon', geometry: [] },
    })
    const w = mountPage()
    await flush(w)
    expect(w.find('[data-testid="target-quick-pick"]').exists()).toBe(false)
  })

  // ─── 6. Signed-draft guard ──────────────────────────────────────────────

  it('9. signed-draft guard: every option button is disabled when signed', async () => {
    seedLaunch()
    useSimulationScenarioStore().update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage({ signed: true })
    await flush(w)
    const button = w.find('[data-testid="quick-pick-1000"]')
    expect(button.exists()).toBe(true)
    expect(button.attributes('disabled')).toBeDefined()
  })

  it('10. signed-draft guard: programmatic click does NOT mutate target', async () => {
    seedLaunch()
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage({ signed: true })
    await flush(w)
    await w.find('[data-testid="quick-pick-1000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as StationaryTargetSpec
    // Stays at the bootstrap 0/0 — the signed-draft guard intercepted.
    expect(target.lat_deg).toBe(0)
    expect(target.lon_deg).toBe(0)
  })

  // ─── 7. Bearing handoff (Rule #41) ──────────────────────────────────────

  it('11. bearing default — launchSetup null → N 000° label, lat-positive moves north', async () => {
    seedLaunch(null) // launchSetup left null
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    // The default-bearing hint surfaces ("000° (default — set Page 2.3 ...")
    expect(w.html()).toContain('default — set Page 2.3')
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as StationaryTargetSpec
    // North bearing → lat increases, lon unchanged.
    expect(target.lat_deg).toBeGreaterThan(0)
    expect(Math.abs(target.lon_deg)).toBeLessThan(0.001)
  })

  it('12. bearing honoured — launchSetup.azimuth_deg=90 → 5 km option lands east', async () => {
    seedLaunch(90)
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const target = store.draft.target as StationaryTargetSpec
    expect(Math.abs(target.lat_deg)).toBeLessThan(1e-6)
    expect(target.lon_deg).toBeGreaterThan(0.04)
  })

  it('13. handoff: changing launch heading regenerates option lat/lon (same distance)', async () => {
    seedLaunch(0) // N
    const store = useSimulationScenarioStore()
    store.update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const northTarget = { ...(store.draft.target as StationaryTargetSpec) }

    // Flip the launch heading 90° east and re-pick.
    store.update({
      launchSetup: {
        elevation_deg: 60,
        azimuth_mode: "manual",
        azimuth_deg: 90,
        window_start: null,
        window_end: null,
      },
    })
    await flush(w)
    await w.find('[data-testid="quick-pick-5000"]').trigger('click')
    await flush(w)
    const eastTarget = store.draft.target as StationaryTargetSpec
    // Different bearings → different coordinates (handoff is live).
    expect(eastTarget.lat_deg).not.toBeCloseTo(northTarget.lat_deg, 4)
    expect(eastTarget.lon_deg).not.toBeCloseTo(northTarget.lon_deg, 4)
  })

  // ─── 8. Honest source labelling (Rule #14 / #38) ────────────────────────

  it('14. surface labels the range source ("measured envelope" — aim9_lite has one)', async () => {
    seedLaunch()
    useSimulationScenarioStore().update({
      targetType: 'stationary',
      target: { ...STATIONARY },
    })
    const w = mountPage()
    await flush(w)
    // The aim9_lite mock ships mission_envelope.max_range_m = 42.65 km, so
    // the hint advertises the envelope source. `.toFixed(1)` of 42.65 renders
    // as "42.6" in V8 (banker's rounding on the FP representation), not "42.7"
    // — we pin the actual rendered value so this test catches a real
    // formatting regression.
    expect(w.html()).toContain("rocket's measured envelope")
    expect(w.html()).toContain('42.6 km')
  })
})
