// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.4 Target type — J-MIS.RESIDUAL.STAGE2-ENUM Stage-2 enum-page
// ModifiedBadge wiring closure. Sibling of page21_diff.spec.ts (Page 2.1
// MissionType) — same Rule #31 cat-9 mount/handler-execution proof for the
// other enum picker on Stage 2.
//
// @req SR-MIS-001 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, ref } from 'vue'
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'

import Page24TargetType from '@/views/stage2/Page24TargetType.vue'
import PageDiffPanel from '@/components/wizard/PageDiffPanel.vue'
import ModifiedBadge from '@/components/wizard/ModifiedBadge.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'

// ── DraftDiffHandle stub ────────────────────────────────────────────────
const FIELD_PATH = 'targetType'
const FIELD_DIFF: DiffEntry = { before: 'moving', after: 'stationary' }
const REVERT_PATCH = { targetType: 'moving' }

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>([FIELD_PATH])
  const matches = (prefix: string) => prefix === 'targetType' || prefix === ''
  const diffOf = (path: FieldPath): DiffEntry | null =>
    path === FIELD_PATH ? FIELD_DIFF : null
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => true),
    count: computed(() => modified.size),
    diffOf,
    pathsUnder: (prefix) => (matches(prefix) ? modified : new Set<FieldPath>()),
    pathsUnderAny: (prefixes) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (path) => (path === FIELD_PATH ? { ...REVERT_PATCH } : null),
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
  // Seed the mission type so the target-type reconcile doesn't fight; then
  // set the target type to `stationary` (the FIELD_DIFF.after value) so the
  // badge renders on the SELECTED card.
  const mission = useSimulationScenarioStore()
  mission.update({ missionType: 'ballistic', targetType: 'stationary' })
  const w = mount(Page24TargetType, {
    global: {
      provide: { draftDiff: makeDiffStub(), applyRevert, wizardSigned: ref(false) },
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
describe('Page 2.4 Target type — J-MIS.RESIDUAL.STAGE2-ENUM diff wiring (Rule #31 cat 9)', () => {
  it('mounts without a runtime error and wires PageDiffPanel + ModifiedBadge', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('h2').text()).toContain('Target type')
    expect(wrapper.findComponent(PageDiffPanel).exists()).toBe(true)
    expect(wrapper.findComponent(ModifiedBadge).exists()).toBe(true)
  })

  it('targetType ModifiedBadge consumes the injected draftDiff handle', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="targetType"]',
    )
    expect(dot.exists()).toBe(true)
  })
})
