// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// EnumPickerCard mount tests — J-MIS-PAGE21-PAGE24-DEDUP closure (Rule #23
// reusability + Rule #29 essential test #10 + Rule #31 cat 9 mount proof).
//
// The component captures the radiogroup-card pattern that was duplicated
// across Page 2.1 (MissionType) + Page 2.4 (TargetType). Each card carries
// its own selected / disabled state + an optional ModifiedBadge wrap that
// shows the amber "modified vs baseline" dot ONLY on the currently-selected
// value (a 5-card MissionType row would otherwise show 5 dots simultaneously
// because `<ModifiedBadge>` is field-path-keyed, not value-keyed).
//
// What we lock here:
//   (a) component mounts cleanly (Rule #31 cat 9 handler-execution proof)
//   (b) selected card renders the ModifiedBadge wrap + dot when `fieldPath`
//       is provided AND the injected draftDiff reports the path as modified
//   (c) non-selected cards skip the badge wrap entirely (dot never renders
//       on non-selected cards even though they share the same `fieldPath`)
//   (d) `disabled` flag swallows clicks + applies the muted styling
//   (e) `disabled` + `disabledReason` renders the inside-card warning text
//       (the Page 2.4 "Not available for a <regime> mission" pattern)
//   (f) clicking a non-disabled card emits the `select` event
//   (g) no `fieldPath` ⇒ no badge wrap even when selected (Page 2.5
//       Vehicle/Shape/TestKind pickers that have no baseline use this path)
//
// @req SR-MIS-001 Rule #23 Rule #29 essential test #10 Rule #31 cat 9
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, h } from 'vue'
import type {
  DiffEntry,
  DraftDiffHandle,
  FieldPath,
} from '@/composables/useDraftDiff'

import EnumPickerCard from '@/components/wizard/EnumPickerCard.vue'

// `<ModifiedBadge>` calls `useVehicleStore()` unconditionally as the
// fallback when no `draftDiff` is injected; even when we DO inject one,
// the call still happens (JavaScript has no short-circuit for that line),
// so Pinia must be active for the mount to succeed.

// Tiny inline icon stub so the test does not depend on lucide-vue-next
// shape; the component renders the icon via `<component :is="icon" />`,
// so any valid Vue functional component satisfies the prop contract.
const IconStub = () => h('svg', { 'data-testid': 'icon-stub' })

// ── DraftDiffHandle stub ────────────────────────────────────────────────
// Returns a DiffEntry for the path the test marks as "modified"; null for
// every other path. Closes the badge contract: the dot appears ONLY when
// `diffOf()` returns a DiffEntry.
function makeDiffStub(modifiedPath: FieldPath | null): DraftDiffHandle {
  const modified = new Set<FieldPath>(modifiedPath ? [modifiedPath] : [])
  const entry: DiffEntry = { before: 'ballistic', after: 'glide' }
  const matches = (prefix: string) =>
    prefix === '' || (modifiedPath !== null && modifiedPath.startsWith(prefix))
  return {
    modifiedPaths: computed(() => modified),
    hasModifications: computed(() => modified.size > 0),
    count: computed(() => modified.size),
    diffOf: (path) => (modified.has(path) ? entry : null),
    pathsUnder: (prefix) => (matches(prefix) ? modified : new Set<FieldPath>()),
    pathsUnderAny: (prefixes) =>
      prefixes.some(matches) ? modified : new Set<FieldPath>(),
    buildRevertPatch: (path) =>
      modified.has(path) ? { [path]: entry.before } : null,
    buildRevertPatchForPrefix: (prefix) =>
      matches(prefix) ? { [modifiedPath!]: entry.before } : null,
    buildRevertPatchForPrefixes: (prefixes) =>
      prefixes.some(matches) ? { [modifiedPath!]: entry.before } : null,
    ignorePrefixes: [],
  }
}

// ── Lifecycle ───────────────────────────────────────────────────────────
let wrapper: VueWrapper | null = null

interface MountOpts {
  selected?: boolean
  disabled?: boolean
  disabledReason?: string
  disabledTooltip?: string
  fieldPath?: FieldPath
  modifiedPath?: FieldPath | null
  applyRevert?: ReturnType<typeof vi.fn>
  visualEmphasis?: boolean
  readOnlyDisabled?: boolean
}

function mountCard(opts: MountOpts = {}): {
  wrapper: VueWrapper
  applyRevert: ReturnType<typeof vi.fn>
} {
  const applyRevert = opts.applyRevert ?? vi.fn()
  const w = mount(EnumPickerCard, {
    props: {
      selected: opts.selected ?? false,
      disabled: opts.disabled ?? false,
      disabledReason: opts.disabledReason,
      disabledTooltip: opts.disabledTooltip,
      title: 'Ballistic',
      summary: 'Boost → coast → terminal.',
      icon: IconStub,
      fieldPath: opts.fieldPath,
      badgeLabel: 'Mission type',
      testid: 'mission-type-ballistic',
      visualEmphasis: opts.visualEmphasis ?? false,
      readOnlyDisabled: opts.readOnlyDisabled ?? false,
    },
    global: {
      provide: {
        draftDiff: makeDiffStub(opts.modifiedPath ?? null),
        applyRevert,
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
describe('EnumPickerCard — J-MIS-PAGE21-PAGE24-DEDUP', () => {
  it('mounts cleanly with the minimum required props', () => {
    const m = mountCard()
    wrapper = m.wrapper
    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('button[role="radio"]').exists()).toBe(true)
    expect(wrapper.find('button').text()).toContain('Ballistic')
    expect(wrapper.find('button').text()).toContain('Boost → coast → terminal.')
  })

  it('renders the ModifiedBadge dot when selected + fieldPath supplied + path is modified', () => {
    const m = mountCard({
      selected: true,
      fieldPath: 'missionType' as FieldPath,
      modifiedPath: 'missionType' as FieldPath,
    })
    wrapper = m.wrapper
    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="missionType"]',
    )
    expect(dot.exists()).toBe(true)
  })

  it('skips the ModifiedBadge wrap when NOT selected even with same fieldPath', () => {
    // The critical regression-lock: pre-dedup, Page 2.1 used v-if/v-else to
    // wrap ONLY the selected card; if EnumPickerCard regresses to wrapping
    // every card, 5 cards in the radiogroup would each show the dot for
    // the same field-path simultaneously (visual bug + a11y churn).
    const m = mountCard({
      selected: false,
      fieldPath: 'missionType' as FieldPath,
      modifiedPath: 'missionType' as FieldPath,
    })
    wrapper = m.wrapper
    const dot = wrapper.find(
      '[data-testid="modified-badge-dot"][data-field-path="missionType"]',
    )
    expect(dot.exists()).toBe(false)
  })

  it('skips the ModifiedBadge wrap when no fieldPath is supplied (selected or not)', () => {
    // Page 2.5 Vehicle / Shape / TestKind / EvasiveProfile pickers do not
    // have baseline tracking (no per-rocket recommended target shape), so
    // their callers omit fieldPath; the component must render the plain
    // button without any badge wiring.
    const selected = mountCard({ selected: true /* no fieldPath */ })
    wrapper = selected.wrapper
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    )
    wrapper.unmount()

    const unselected = mountCard({ selected: false })
    wrapper = unselected.wrapper
    expect(wrapper.find('[data-testid="modified-badge-dot"]').exists()).toBe(
      false,
    )
  })

  it('disabled card swallows clicks (native :disabled + handler guard)', async () => {
    const onSelect = vi.fn()
    const m = mountCard({ disabled: true })
    wrapper = m.wrapper
    wrapper.vm.$emit = onSelect as unknown as typeof wrapper.vm.$emit
    await wrapper.find('button').trigger('click')
    // Native <button :disabled> blocks the click event in jsdom; the
    // guard is the belt-and-suspenders that a future refactor cannot
    // bypass.
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('disabled + disabledReason renders the inside-card warning text', () => {
    const m = mountCard({
      disabled: true,
      disabledReason: 'Not available for a glide mission',
    })
    wrapper = m.wrapper
    expect(wrapper.text()).toContain('Not available for a glide mission')
  })

  it('disabled WITHOUT disabledReason does NOT render the inside-card warning', () => {
    const m = mountCard({ disabled: true })
    wrapper = m.wrapper
    // The summary text is rendered but no warning div with text-warning class.
    expect(wrapper.find('.text-warning\\/80').exists()).toBe(false)
  })

  it('disabledTooltip surfaces as the native button title attribute', () => {
    const m = mountCard({
      disabled: true,
      disabledTooltip: 'PID does not handle instability',
    })
    wrapper = m.wrapper
    expect(wrapper.find('button').attributes('title')).toBe(
      'PID does not handle instability',
    )
  })

  it('non-disabled card emits select on click', async () => {
    const m = mountCard({ disabled: false })
    wrapper = m.wrapper
    await wrapper.find('button').trigger('click')
    expect(wrapper.emitted('select')).toHaveLength(1)
  })

  it('selected card carries aria-checked=true; non-selected carries false', () => {
    const selected = mountCard({ selected: true })
    wrapper = selected.wrapper
    expect(wrapper.find('button').attributes('aria-checked')).toBe('true')
    wrapper.unmount()

    const unselected = mountCard({ selected: false })
    wrapper = unselected.wrapper
    expect(wrapper.find('button').attributes('aria-checked')).toBe('false')
  })

  it('selected card uses the accent border + ring classes (visual contract)', () => {
    const m = mountCard({ selected: true })
    wrapper = m.wrapper
    // The selected styling is `border-accent bg-accent/[0.06] ring-1
    // ring-accent/40` — exact classes are checked so a future refactor
    // that changes the visual contract has to update this test too.
    const cls = wrapper.find('button').attributes('class') ?? ''
    expect(cls).toContain('border-accent')
    expect(cls).toContain('ring-accent/40')
  })

  it('non-selected card uses the muted line border (visual contract)', () => {
    const m = mountCard({ selected: false })
    wrapper = m.wrapper
    const cls = wrapper.find('button').attributes('class') ?? ''
    expect(cls).toContain('border-line')
    expect(cls).not.toContain('border-accent')
  })

  it('visual-emphasis disabled card suppresses accent glow and reads as unavailable', () => {
    const m = mountCard({ disabled: true, visualEmphasis: true })
    wrapper = m.wrapper
    const cls = wrapper.find('button').attributes('class') ?? ''
    expect(cls).toContain('cursor-not-allowed')
    expect(cls).toContain('grayscale')
    expect(cls).toContain('shadow-none')
    expect(cls).not.toContain('ring-accent')
    expect(cls).not.toContain('0_0_28px')
  })

  it('read-only disabled card remains readable and does not look unavailable', () => {
    const m = mountCard({
      disabled: true,
      readOnlyDisabled: true,
      visualEmphasis: true,
    })
    wrapper = m.wrapper
    const button = wrapper.find('button')
    const cls = button.attributes('class') ?? ''
    expect(button.attributes('disabled')).toBeDefined()
    expect(cls).toContain('cursor-not-allowed')
    expect(cls).not.toContain('opacity-45')
    expect(cls).not.toContain('grayscale')
    expect(cls).not.toContain('shadow-none')
    expect(wrapper.text()).toContain('Ballistic')
    expect(wrapper.find('.text-text-primary').exists()).toBe(true)
  })
})
