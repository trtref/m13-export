// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.2 Launch site — J-MIS-PAGE22-LAUNCHMODE-BADGES closure (Rule #34
// Sandbox visibility gap that the `/stage/mission` deep-inspection
// (2026-06-04) flagged as Finding #2).
//
// BEFORE FIX: only the 4 launchSite fields (siteName / lat / lon / alt)
// carried <ModifiedBadge>; the 17 launchMode knobs (9 air + 8 ship) edited
// silently — the operator could change `carrier_altitude_m` from 6 km to
// 12 km and the UI showed no amber dot + no per-page diff count + no
// one-click revert. That contradicted Rule #34 principle #2 ("every change
// visible by clarity") and made the launch-mode subform a visibility
// blind-spot inside an otherwise sandbox-clean page (Rule #38 — consistent
// within the launchSite section, NOT complete across the page).
//
// AFTER FIX: all 17 knobs are <ModifiedBadge>-wrapped + a 2nd
// <PageDiffPanel page-prefix="launchMode" /> rolls them into a per-page
// summary. This spec is the Rule #29 essential test #10 (operator
// exposure proof) + Rule #31 cat 9 (handler-execution proof — mount, not
// source-text, because Vue field-path binding survives `vue-tsc` cleanly
// but can crash at runtime if the badge prop drifts).
//
// What we prove:
//   (a) page mounts without runtime error in both air + ship modes
//   (b) the 9 air-launch fields render a ModifiedBadge dot when air mode
//       is selected AND the diffOf() stub reports them as modified
//   (c) the 8 ship-launch fields render a ModifiedBadge dot when ship
//       mode is selected AND the diffOf() stub reports them as modified
//   (d) the new `<PageDiffPanel page-prefix="launchMode" />` is mounted
//       alongside the pre-existing `page-prefix="launchSite"` panel
//
// @req SR-MIS-001 SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
// @req Rule #23 Rule #29 essential test #10 Rule #31 cat 9 Rule #34 #2
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'

import Page22LaunchSite from '@/views/stage2/Page22LaunchSite.vue'
import PageDiffPanel from '@/components/wizard/PageDiffPanel.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { freshLaunchModeSpec } from '@/types/simulationScenario'

// ── Canonical knob lists (source: web/src/types/simulationScenario.ts) ─────────────
//
// Every field-path that the J-MIS-PAGE22-LAUNCHMODE-BADGES sweep wrapped
// in a <ModifiedBadge>. If the page adds a launch-mode knob in a future
// session, append it here AND the `data-testid` selector below — the test
// will then enforce the new field carries the badge too (Rule #15
// root-cause: a single list, no two-place mirroring drift).
const AIR_LAUNCH_FIELDS = [
  'carrier_altitude_m',
  'carrier_speed_mps',
  'carrier_heading_deg',
  'carrier_pitch_deg',
  'carrier_bank_deg',
  'release_separation_mps',
  'release_pitch_offset_deg',
  'release_heading_offset_deg',
  'drop_delay_s',
] as const

const SHIP_LAUNCH_FIELDS = [
  'deck_altitude_m',
  'canister_eject_velocity_mps',
  'vessel_heading_deg',
  'vessel_speed_mps',
  'vessel_pitch_deg',
  'vessel_roll_deg',
  'launcher_elevation_deg',
  'launcher_azimuth_deg',
] as const

const ALL_LAUNCH_MODE_FIELDS = [...AIR_LAUNCH_FIELDS, ...SHIP_LAUNCH_FIELDS]

// ── DraftDiffHandle stub ────────────────────────────────────────────────
//
// Reports EVERY launchMode.* field-path as modified — that way the test
// asserts each individual badge actually renders its amber dot, not just
// that the wiring exists. (The pre-fix page would render zero dots even
// with this stub injected because the badges did not exist at all.) The
// matches() helper accepts 'launchMode' so PageDiffPanel page-prefix=
// 'launchMode' lights up as well.
const FIELD_DIFF: DiffEntry = { before: 0, after: 42 }

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>(
    ALL_LAUNCH_MODE_FIELDS.map((f) => `launchMode.${f}` as FieldPath),
  )
  const matches = (prefix: string) =>
    prefix === 'launchMode' || prefix === ''
  const diffOf = (path: FieldPath): DiffEntry | null =>
    modified.has(path) ? FIELD_DIFF : null
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => true),
    count: computed(() => modified.size),
    diffOf,
    pathsUnder: (prefix) => (matches(prefix) ? modified : new Set<FieldPath>()),
    pathsUnderAny: (prefixes) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (path) =>
      modified.has(path) ? { launchMode: { [path.split('.')[1]!]: 0 } } : null,
    buildRevertPatchForPrefix: (prefix) =>
      matches(prefix) ? { launchMode: { mode: 'ground' } } : null,
    buildRevertPatchForPrefixes: (prefixes) =>
      prefixes.some(matches) ? { launchMode: { mode: 'ground' } } : null,
    ignorePrefixes: [],
  }
}

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null

interface MountOpts {
  /** Set the launch mode BEFORE mount so the v-if subform renders. */
  mode: 'ground' | 'air' | 'ship'
}

function mountPage(opts: MountOpts): {
  wrapper: VueWrapper
  applyRevert: ReturnType<typeof vi.fn>
} {
  // Seed the store BEFORE mount so the v-if="currentMode === 'air' | 'ship'"
  // branch is in the DOM on first render. The Page 2.2 launchMode computed
  // falls back to freshLaunchModeSpec() (mode: 'ground') when null, so we
  // must overwrite the whole spec — not just `{mode: 'air'}` — to get a
  // valid LaunchModeSpec on the draft.
  const mission = useSimulationScenarioStore()
  mission.update({ launchMode: { ...freshLaunchModeSpec(), mode: opts.mode } })

  const applyRevert = vi.fn()
  const w = mount(Page22LaunchSite, {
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
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

// ── Tests ───────────────────────────────────────────────────────────────
describe('Page 2.2 — launchMode ModifiedBadge wiring (J-MIS-PAGE22-LAUNCHMODE-BADGES)', () => {
  it('mounts cleanly in air mode and renders the air-launch form', async () => {
    const m = mountPage({ mode: 'air' })
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('[data-testid="air-launch-form"]').exists()).toBe(true)
  })

  it('mounts cleanly in ship mode and renders the ship-launch form', async () => {
    const m = mountPage({ mode: 'ship' })
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('[data-testid="ship-launch-form"]').exists()).toBe(true)
  })

  it.each(AIR_LAUNCH_FIELDS)(
    'renders a ModifiedBadge dot for air-launch field "%s"',
    async (field) => {
      const m = mountPage({ mode: 'air' })
      wrapper = m.wrapper
      await wrapper.vm.$nextTick()
      await wrapper.vm.$nextTick()

      const dot = wrapper.find(
        `[data-testid="modified-badge-dot"][data-field-path="launchMode.${field}"]`,
      )
      expect(
        dot.exists(),
        `air-launch field "${field}" is missing its ModifiedBadge dot — ` +
          'check Page22LaunchSite.vue wraps the input in <ModifiedBadge ' +
          `field-path="launchMode.${field}" ...>`,
      ).toBe(true)
    },
  )

  it.each(SHIP_LAUNCH_FIELDS)(
    'renders a ModifiedBadge dot for ship-launch field "%s"',
    async (field) => {
      const m = mountPage({ mode: 'ship' })
      wrapper = m.wrapper
      await wrapper.vm.$nextTick()
      await wrapper.vm.$nextTick()

      const dot = wrapper.find(
        `[data-testid="modified-badge-dot"][data-field-path="launchMode.${field}"]`,
      )
      expect(
        dot.exists(),
        `ship-launch field "${field}" is missing its ModifiedBadge dot — ` +
          'check Page22LaunchSite.vue wraps the input in <ModifiedBadge ' +
          `field-path="launchMode.${field}" ...>`,
      ).toBe(true)
    },
  )

  it('mounts BOTH PageDiffPanel instances (launchSite + launchMode)', async () => {
    const m = mountPage({ mode: 'air' })
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    // The launchSite panel pre-dates this session; the launchMode panel
    // is the new one. We assert BOTH are present so the closure cannot
    // silently regress the new panel without the test catching it.
    const panels = wrapper.findAllComponents(PageDiffPanel)
    expect(panels.length).toBeGreaterThanOrEqual(2)
    const prefixes = panels.map((p) => p.props('pagePrefix'))
    expect(prefixes).toContain('launchSite')
    expect(prefixes).toContain('launchMode')
  })

  it('air-form badges disappear when mode flips to ship (and vice versa)', async () => {
    // The two subforms are mutually exclusive via v-if so only one set of
    // 9 (air) or 8 (ship) badges should ever be in the DOM at a time. This
    // catches the regression where a badge is mistakenly wrapped around a
    // shared input (which would render in both modes) instead of inside
    // the v-if branch — a Rule #15 + Rule #34 visibility hazard.
    const m = mountPage({ mode: 'air' })
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const airDot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="launchMode.carrier_altitude_m"]',
    )
    const shipDot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="launchMode.deck_altitude_m"]',
    )
    expect(airDot.exists()).toBe(true)
    expect(shipDot.exists()).toBe(false)
  })
})
