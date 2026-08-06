// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Page 2.7 Constraints & safety — J-MIS.4.3 Stage-2 ModifiedBadge wiring
// (batch A).
//
// Rule #31 cat 9 (mount-test / handler-execution proof): the 8-layer reach
// trace can read "green" while a handler crashes at runtime. This spec MOUNTS
// Page 2.7 with a Pinia + the MissionWizardLayout injection contract
// (`draftDiff` = mission draft vs the per-rocket recommended_mission baseline,
// `applyRevert` = mission.update, `wizardSigned`) and proves:
//   (a) the page mounts without a runtime error,
//   (b) PageDiffPanel is wired into the page (self-hides without a baseline),
//   (c) the constraints ModifiedBadge CONSUMES the injected handle (amber dot
//       renders when diffOf() reports a change).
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

import Page28Constraints from '@/views/stage2/Page28Constraints.vue'
import PageDiffPanel from '@/components/wizard/PageDiffPanel.vue'
import ModifiedBadge from '@/components/wizard/ModifiedBadge.vue'

// ── DraftDiffHandle stub ────────────────────────────────────────────────
const FIELD_PATH = 'constraints.maxG'
const FIELD_DIFF: DiffEntry = { before: 0, after: 25 }
const REVERT_PATCH = { constraints: { maxG: 0 } }

function makeDiffStub(): DraftDiffHandle {
  const modified = new Set<FieldPath>([FIELD_PATH])
  const matches = (prefix: string) => prefix === 'constraints' || prefix === ''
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
  const w = mount(Page28Constraints, {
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
describe('Page 2.7 Constraints — J-MIS.4.3 diff wiring (Rule #31 cat 9)', () => {
  it('mounts without a runtime error and wires PageDiffPanel + ModifiedBadge', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    expect(wrapper.exists()).toBe(true)
    // The page seeds `constraints` on mount (unsigned), so the v-if body renders.
    expect(wrapper.find('h2').text()).toContain('Constraints')
    expect(wrapper.findComponent(PageDiffPanel).exists()).toBe(true)
    expect(wrapper.findComponent(ModifiedBadge).exists()).toBe(true)
  })

  it('constraints ModifiedBadge consumes the injected draftDiff handle', async () => {
    const m = mountPage()
    wrapper = m.wrapper
    await wrapper.vm.$nextTick()
    await wrapper.vm.$nextTick()

    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="constraints.maxG"]',
    )
    expect(dot.exists()).toBe(true)
  })
})
