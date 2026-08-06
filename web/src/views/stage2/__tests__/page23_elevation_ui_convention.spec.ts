// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS-LAUNCH-ELEVATION-UI (2026-06-05) — vitest mount suite that pins
// the operator-facing "elevation / ° from horizontal" display contract
// on the Page 2.3 Launch setup form.
//
// Founding instance: user request 2026-06-05 — "زاوية الاطلاق تحسب من
// المستوى العمودي ... اريدها ان تحسب من المستوى الافقي" ("the launch
// angle is computed from the vertical plane ... I want it computed from
// the horizontal plane"). The change is operator-facing only — the
// persisted `attitude_deg` field stays canonical "° from vertical" so:
//   * 38 catalog YAMLs (`recommended_mission.launch.attitude_deg`)
//   * Python `LaunchSetupSpec.attitude_deg` + the scenario compiler
//   * The `launch_pitch_deg = 90 − attitude_deg` wire mapping
//   * Every existing test fixture
// stay bit-identical (Rule #14 schema parity preserved, Rule #15
// minimum-blast-radius surgical fix).
//
// Six contracts pinned (Rule #59 ≥ 5 essential cases):
//   1. The input field renders `90 − attitude_deg` (elevation), NOT the
//      raw stored attitude. With attitude_deg=55 (TEL near-vertical),
//      the input shows "35".
//   2. The label reads "° from horizontal" (the standard artillery /
//      missile convention; matches PX4 Euler pitch where 0 = horizontal).
//   3. Typing into the input WRITES BACK `attitude_deg = 90 − input`
//      (round-trip preserves the wire field). Operator types "35" →
//      mission.draft.launchSetup.attitude_deg = 55.
//   4. The clamps flip with the convention: input bounded [1, 90]
//      (elevation), not [0, 89] (attitude). Operator typing "0"
//      clamps to elevation=1 → attitude_deg=89 (nearly horizontal).
//      Operator typing "95" clamps to elevation=90 → attitude_deg=0
//      (straight up).
//   5. The `<ModifiedBadge>` formatter renders the diff tooltip in the
//      same convention ("X° from horizontal") so the operator sees a
//      consistent reference frame across the input + the badge
//      (Rule #88 disclosure proximity).
// @req SR-LAUNCH-UI-001 Rule #14 Rule #15 Rule #23 Rule #29 Rule #59 Rule #88
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'

import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'

vi.mock('@/components/wizard/launchers/LaunchPlatformPreviewRail.vue', () => ({
  default: {
    name: 'LaunchPlatformPreviewRail',
    template: '<div data-testid="rail-stub" />',
    props: ['compact'],
  },
}))

vi.mock('@/api/launchers', () => ({
  fetchLauncherList: vi.fn(() => Promise.resolve({ archetypes: [] })),
}))

import Page23LaunchSetup from '@/views/stage2/Page23LaunchSetup.vue'
import { useI18n } from '@/i18n/useI18n'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type { LaunchSetupSpec } from '@/types/simulationScenario'

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null

// Minimal diff stub — the page mounts a `<PageDiffPanel>` + a
// `<ModifiedBadge>` per input. The badge needs an injected `draftDiff`
// handle to render the dot. We seed it to report attitude_deg as
// "modified" so the badge (and its tooltip formatter) is visible.
function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>(['launchSetup.elevation_deg'])
  const diffEntry: DiffEntry = {
    before: 90, // baseline = 90° from horizontal (straight up)
    after: 35, // current = 35° from horizontal
  }
  const matches = (prefix: string) =>
    prefix === 'launchSetup' || prefix === ''
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => true),
    count: computed(() => modified.size),
    diffOf: (p: FieldPath) =>
      p === 'launchSetup.elevation_deg' ? diffEntry : null,
    pathsUnder: (prefix: string) =>
      matches(prefix) ? modified : new Set<FieldPath>(),
    pathsUnderAny: (prefixes: readonly string[]) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (p: FieldPath) =>
      p === 'launchSetup.elevation_deg'
        ? { launchSetup: { elevation_deg: 90 } }
        : null,
    buildRevertPatchForPrefix: (prefix: string) =>
      matches(prefix) ? { launchSetup: { elevation_deg: 90 } } : null,
    buildRevertPatchForPrefixes: (prefixes: readonly string[]) =>
      prefixes.some(matches) ? { launchSetup: { elevation_deg: 90 } } : null,
    ignorePrefixes: [],
  }
}

function mountPage(initialLaunchSetup?: Partial<LaunchSetupSpec>) {
  // Seed the mission so the v-if body renders + the input has a value
  // to display. Pre-mount seeding mirrors the production flow where
  // `MissionWizardLayout.onMounted → mission.ensureCreated()` runs
  // first and then the watchEffect materialises the default
  // launchSetup if needed.
  const mission = useSimulationScenarioStore()
  if (initialLaunchSetup) {
    mission.update({
      launchSetup: {
        elevation_deg: 35,
        azimuth_mode: 'manual',
        azimuth_deg: 90,
        window_start: null,
        window_end: null,
        ...initialLaunchSetup,
      },
    })
  }

  const w = mount(Page23LaunchSetup, {
    global: {
      provide: {
        draftDiff: makeDiffStub(),
        applyRevert: vi.fn(),
        liveDraft: computed(() => mission.draft) as unknown,
        wizardSigned: ref(false),
      },
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
          props: ['pages', 'canContinue'],
        },
        BaseLauncherForm: {
          name: 'BaseLauncherForm',
          template: '<div data-testid="base-form-stub" />',
          props: ['archetype'],
        },
        LauncherTypePicker: {
          name: 'LauncherTypePicker',
          template: '<div data-testid="picker-stub" />',
          props: ['selected', 'disabled', 'disabledTooltip'],
          emits: ['select'],
        },
      },
    },
  })
  return w
}

beforeEach(() => {
  setActivePinia(createPinia())
  useI18n().setLocale('en')
  try {
    localStorage.clear()
  } catch {
    /* jsdom no-op */
  }
  vi.clearAllMocks()
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// ── Tests ───────────────────────────────────────────────────────────────
describe('Page 2.3 — operator elevation UI (J-MIS-LAUNCH-ELEVATION-UI)', () => {
  it('1. input field renders elevation_deg directly (° from horizontal)', async () => {
    wrapper = mountPage({ elevation_deg: 35 })
    await wrapper.vm.$nextTick()

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launch-setup-elevation-input"]',
    )
    expect(input.exists()).toBe(true)
    expect(input.element.value).toBe('35')

    // The persisted field IS elevation (° from horizontal) — no conversion.
    const mission = useSimulationScenarioStore()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(35)
  })

  it('2. label reads "° from horizontal" (artillery quadrant convention)', async () => {
    wrapper = mountPage({ elevation_deg: 35 })
    await wrapper.vm.$nextTick()

    // The input is wrapped + the label suffix is rendered after it.
    // Match on the full attitude section so the test survives DOM-tree
    // tweaks (no fragile descendant selector).
    const text = wrapper.text()
    expect(text).toContain('Elevation')
    expect(text).toContain('° from horizontal')
    // The previous convention is GONE from the input label.
    expect(text).not.toMatch(/Attitude\s+\d.+from vertical/)
  })

  it('2b. renders elevation and azimuth inside visual control cards', async () => {
    wrapper = mountPage({ elevation_deg: 35 })
    await wrapper.vm.$nextTick()

    const pose = wrapper.find('[data-testid="launch-pose-card"]')
    expect(pose.exists()).toBe(true)
    expect(pose.classes()).toContain('rounded-lg')
    expect(
      wrapper.find('[data-testid="launch-pose-elevation-card"]').classes(),
    ).toContain('bg-gradient-to-b')
    expect(
      wrapper.find('[data-testid="launch-pose-azimuth-card"]').exists(),
    ).toBe(true)
    expect(
      wrapper.find('[data-testid="launch-setup-elevation-input"]').classes(),
    ).toContain('[appearance:textfield]')
  })

  it('2c. renders a read-only compass beside the azimuth input', async () => {
    wrapper = mountPage({ elevation_deg: 35, azimuth_deg: 0 })
    await wrapper.vm.$nextTick()

    const azimuthCard = wrapper.find('[data-testid="launch-pose-azimuth-card"]')
    const controlRow = azimuthCard.find(
      '[data-testid="launch-azimuth-control-row"]',
    )
    const dial = controlRow.find('[data-testid="compass-heading-dial"]')
    const needle = dial.find('[data-testid="compass-heading-needle"]')

    expect(controlRow.exists()).toBe(true)
    expect(controlRow.find('#setup-azimuth').exists()).toBe(true)
    expect(dial.exists()).toBe(true)
    expect(dial.attributes('role')).toBe('img')
    expect(dial.attributes('aria-label')).toContain('compass: 0°, N')
    expect(needle.attributes('style')).toContain('rotate(0deg)')
  })

  it('3. typing into the input writes elevation_deg directly (no conversion)', async () => {
    wrapper = mountPage({ elevation_deg: 35 })
    await wrapper.vm.$nextTick()

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launch-setup-elevation-input"]',
    )
    expect(input.element.value).toBe('35')

    // Operator types 60 → elevation_deg = 60 on the wire (pass-through).
    input.element.value = '60'
    await input.trigger('input')
    await wrapper.vm.$nextTick()

    const mission = useSimulationScenarioStore()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(60)
    expect(input.element.value).toBe('60')
  })

  it('3b. azimuth input wraps through the shared compass helper', async () => {
    wrapper = mountPage({ elevation_deg: 45, azimuth_deg: 10 })
    await wrapper.vm.$nextTick()

    const input = wrapper.find<HTMLInputElement>('#setup-azimuth')
    expect(input.exists()).toBe(true)
    expect(input.attributes('min')).toBeUndefined()
    expect(input.attributes('max')).toBeUndefined()

    input.element.value = '450'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    const mission = useSimulationScenarioStore()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(90)
    expect(input.element.value).toBe('90')

    input.element.value = '-450'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(270)
    expect(input.element.value).toBe('270')

    input.element.value = '720'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(0)
    expect(input.element.value).toBe('0')
  })

  it('3bb. rotates the compass clockwise with canonical and wrapped azimuth input', async () => {
    wrapper = mountPage({ elevation_deg: 45, azimuth_deg: 0 })
    await wrapper.vm.$nextTick()

    const mission = useSimulationScenarioStore()
    const input = wrapper.find<HTMLInputElement>('#setup-azimuth')
    const dial = wrapper.find('[data-testid="compass-heading-dial"]')
    const needle = () => wrapper!.find('[data-testid="compass-heading-needle"]')

    input.element.value = '90'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(90)
    expect(needle().attributes('style')).toContain('rotate(90deg)')
    expect(dial.attributes('aria-label')).toContain('90°, E')

    input.element.value = '450'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(90)
    expect(needle().attributes('style')).toContain('rotate(90deg)')

    input.element.value = '-90'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(270)
    expect(needle().attributes('style')).toContain('rotate(270deg)')
    expect(dial.attributes('aria-label')).toContain('270°, W')
  })

  it('3bc. crosses North through the nearest equivalent display angle', async () => {
    wrapper = mountPage({ elevation_deg: 45, azimuth_deg: 359 })
    await wrapper.vm.$nextTick()

    const mission = useSimulationScenarioStore()
    const input = wrapper.find<HTMLInputElement>('#setup-azimuth')
    const needle = () =>
      wrapper!.find('[data-testid="compass-heading-needle"]')
    const dial = wrapper.find('[data-testid="compass-heading-dial"]')

    expect(needle().attributes('style')).toContain('rotate(359deg)')

    input.element.value = '360'
    await input.trigger('input')
    await wrapper.vm.$nextTick()

    expect(mission.draft.launchSetup?.azimuth_deg).toBe(0)
    expect(dial.attributes('data-heading-deg')).toBe('0')
    expect(needle().attributes('style')).toContain('rotate(360deg)')

    input.element.value = '-1'
    await input.trigger('input')
    await wrapper.vm.$nextTick()

    expect(mission.draft.launchSetup?.azimuth_deg).toBe(359)
    expect(needle().attributes('style')).toContain('rotate(359deg)')
  })

  it('3c. clearing azimuth mid-edit does not silently reset the draft', async () => {
    wrapper = mountPage({ elevation_deg: 45, azimuth_deg: 270 })
    await wrapper.vm.$nextTick()

    const input = wrapper.find<HTMLInputElement>('#setup-azimuth')
    input.element.value = ''
    await input.trigger('input')
    await wrapper.vm.$nextTick()

    const mission = useSimulationScenarioStore()
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(270)
  })

  it('4. clamps flip with convention: elevation bounded [1, 90]', async () => {
    wrapper = mountPage({ elevation_deg: 45 })
    await wrapper.vm.$nextTick()
    const mission = useSimulationScenarioStore()
    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launch-setup-elevation-input"]',
    )

    // Operator types 0 → clamp to elevation=1 (near-horizontal launch).
    input.element.value = '0'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(1)

    // Operator types 95 → clamp to elevation=90 (perfectly vertical).
    input.element.value = '95'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(90)

    // Boundary inside the envelope: 45 → unchanged on round-trip.
    input.element.value = '45'
    await input.trigger('input')
    await wrapper.vm.$nextTick()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(45)
  })

  it('5. <ModifiedBadge> formatter shows tooltip in "° from horizontal"', async () => {
    wrapper = mountPage({ elevation_deg: 35 })
    await wrapper.vm.$nextTick()

    // Hover the dot to reveal the tooltip.
    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="launchSetup.elevation_deg"] button',
    )
    expect(dot.exists()).toBe(true)
    await dot.trigger('mouseenter')
    await wrapper.vm.$nextTick()

    const tooltip = wrapper.find('[data-testid="modified-badge-tooltip"]')
    expect(tooltip.exists()).toBe(true)
    // The diff stub seeds before=90, after=35 (° from horizontal),
    // rendered directly by formatElevationDeg (no conversion).
    const before = wrapper.find('[data-testid="modified-badge-before"]').text()
    const after = wrapper.find('[data-testid="modified-badge-after"]').text()
    expect(before).toContain('90')
    expect(before).toContain('from horizontal')
    expect(after).toContain('35')
    expect(after).toContain('from horizontal')
  })

  it('6. on a fresh draft the default elevation matches the family default', async () => {
    // No `initialLaunchSetup` → the page's watchEffect materialises the
    // family default. With vehicle.draft.family = null the helper
    // returns 90 (vertical) → elevation_deg = 90 directly.
    wrapper = mountPage()
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const input = wrapper.find<HTMLInputElement>(
      '[data-testid="launch-setup-elevation-input"]',
    )
    expect(input.exists()).toBe(true)
    expect(input.element.value).toBe('90')

    const mission = useSimulationScenarioStore()
    expect(mission.draft.launchSetup?.elevation_deg).toBe(90)
  })
})

describe('Page 2.3 — azimuth authority selector', () => {
  it('co-locates the active source and effective value at the launch-pose header', async () => {
    wrapper = mountPage({ azimuth_mode: 'manual', azimuth_deg: 231 })
    await wrapper.vm.$nextTick()

    const summary = wrapper.get('[data-testid="azimuth-source-summary"]')
    expect(summary.text()).toContain('Azimuth source')
    expect(summary.text()).toContain('MANUAL')
    expect(summary.text()).toContain('231.00°')
  })

  it('switches from authored manual input to a live target-derived readout', async () => {
    const mission = useSimulationScenarioStore()
    mission.update({
      launchSite: { country: null, siteName: 'Origin', lat_deg: 0, lon_deg: 0, alt_m: 0 },
      targetType: 'stationary',
      target: {
        type: 'stationary', lat_deg: 0, lon_deg: 1, alt_m: 0,
        facility: '', radius_m: 10, cep_m: 0, tot_s: null,
        altitudeMode: 'absolute',
      },
    })
    wrapper = mountPage({ azimuth_mode: 'manual', azimuth_deg: 231 })
    await wrapper.get('[data-testid="azimuth-mode-target"]').trigger('click')
    await wrapper.vm.$nextTick()

    expect(mission.draft.launchSetup?.azimuth_mode).toBe('target')
    expect(wrapper.find('input#setup-azimuth').exists()).toBe(false)
    expect(wrapper.get('[data-testid="target-derived-azimuth"]').text()).toContain('90.00')
    expect(wrapper.get('[data-testid="target-derived-azimuth"]').text()).toContain('LIVE')
    // Dormant manual authorship is preserved for a deliberate switch back.
    expect(mission.draft.launchSetup?.azimuth_deg).toBe(231)
  })

  it('shows a fail-loud unavailable state instead of the dormant scalar', async () => {
    wrapper = mountPage({ azimuth_mode: 'target', azimuth_deg: 231 })
    await wrapper.vm.$nextTick()
    const readout = wrapper.get('[data-testid="target-derived-azimuth"]')
    expect(readout.text()).toContain('Select a launch site')
    expect(readout.text()).not.toContain('231')
  })

  it('renders target authority, provenance and unavailable copy in Arabic', async () => {
    useI18n().setLocale('ar')
    wrapper = mountPage({ azimuth_mode: 'target', azimuth_deg: 231 })
    await wrapper.vm.$nextTick()

    expect(wrapper.get('[data-testid="azimuth-mode-target"]').text()).toContain('تِلقائيّ')
    expect(wrapper.get('[data-testid="azimuth-source-summary"]').text()).toContain('مَصدَر السَمت')
    const readout = wrapper.get('[data-testid="target-derived-azimuth"]')
    expect(readout.text()).toContain('اختَر موقِع إطلاق')
    expect(readout.text()).toContain('سَمت الهَدَف غَير مُتاح')
  })
})
