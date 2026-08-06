<script setup lang="ts">
/**
 * EnumPickerCard — shared radiogroup-card for enum selection in the wizard.
 *
 * J-MIS-PAGE21-PAGE24-DEDUP (Finding #6 closure, 2026-06-04 night):
 * Page 2.1 (MissionType) + Page 2.4 (TargetType) each duplicated a ~45-line
 * `<button>` template TWICE (one path wrapped in `<ModifiedBadge>` for the
 * selected card, another path without the wrap for the rest) because the
 * `<ModifiedBadge>` is field-path-keyed: 5 buttons sharing `field-path=
 * "missionType"` would EACH show the amber dot when ANY value differs from
 * the baseline (the badge component reads the SAME diff entry for every
 * mount). The original author's `v-if="selected"` / `v-else` split was the
 * narrowest way to surface the dot ONLY on the currently-selected card
 * without changing the badge component.
 *
 * This component captures that pattern ONCE: the `selected && fieldPath`
 * combination drives the conditional wrap via Vue's dynamic `<component
 * :is>` (no template duplication; the badge is added on selected cards,
 * skipped on the rest). 2 callers today (Page 2.1 + Page 2.4); the same
 * shape applies to any future radiogroup-card-style picker (Page 2.5
 * Vehicle/Shape/TestKind/EvasiveProfile pickers all match — those land in
 * a future J-MIS-MODIFIEDBADGE-COVERAGE session).
 *
 * @req SR-MIS-001 (Rule #23 reusability + Rule #34 sandbox visibility +
 *                  Rule #14 cross-language schema parity + Rule #29
 *                  essential test #10 operator exposure proof)
 */
import { computed, type Component } from 'vue'
import ModifiedBadge from '@/components/wizard/ModifiedBadge.vue'
import type { FieldPath } from '@/composables/useDraftDiff'

type Placement = 'top-right' | 'top-left' | 'bottom-right' | 'bottom-left'

interface Props {
  /** Whether this card represents the currently-selected enum value. */
  selected: boolean
  /** Whether the card is interactive (false = disabled + visually muted +
   * Sandbox-frozen — Rule #34 cat 6). */
  disabled?: boolean
  /** Tooltip shown on hover when `disabled` (e.g. "PID does not handle
   * instability"). Surfaced via `title` on the underlying `<button>`. */
  disabledTooltip?: string
  /** Warning text rendered INSIDE the card body when `disabled` and
   * non-empty (Page 2.4 "Not available for a glide mission" pattern). */
  disabledReason?: string
  /** Card title (display name of the enum value). */
  title: string
  /** Short blurb explaining what the value means. */
  summary: string
  /** Lucide-vue-next icon component reference. */
  icon: Component
  /** Optional ModifiedBadge field-path. When set AND `selected` is true,
   * the badge wraps the card and shows the amber "modified" dot on the
   * currently-selected value (Rule #34 #2 — every change visible by
   * clarity). When NOT set, the card renders without any badge wrap. */
  fieldPath?: FieldPath
  /** ModifiedBadge tooltip header label (default = `title`). */
  badgeLabel?: string
  /** ModifiedBadge corner placement (default = 'top-right' — the
   * radiogroup-card convention used by Page 2.1 / 2.4). */
  badgePlacement?: Placement
  /** ARIA label override; defaults to `undefined` so the underlying
   * radiogroup label propagates from the parent `<ul role="radiogroup"
   * aria-label="...">`. */
  ariaLabel?: string
  /** data-testid for the underlying button (e.g. `mission-type-ballistic`). */
  testid?: string
  /** Opt-in visual emphasis for pages that need the Identity-style card glow. */
  visualEmphasis?: boolean
  /** Disabled because the parent surface is read-only, not because this value is unavailable. */
  readOnlyDisabled?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  disabled: false,
  disabledTooltip: undefined,
  disabledReason: undefined,
  fieldPath: undefined,
  badgeLabel: undefined,
  badgePlacement: 'top-right',
  ariaLabel: undefined,
  testid: undefined,
  visualEmphasis: false,
  readOnlyDisabled: false,
})

const emit = defineEmits<{
  /** Fired when the operator clicks the card. The card itself does not
   * apply the new value to any store — the caller wires the chosen value
   * back via `@select="pick(t.value)"` so the page keeps full control
   * over reconciliation logic (e.g. Page 2.4's `targetTypeChangePatch`). */
  select: []
}>()

// Vue's dynamic `<component :is>` switches between the ModifiedBadge wrap
// (when the card is selected AND a field-path is supplied) and a plain
// inline-block `<span>` fallback that preserves the slot layout. The
// `<span>` (not `<div>`) mirrors ModifiedBadge's own root element so the
// CSS grid cell sees an inline-block container in both modes — keeps the
// `style="display: block"` style identical to the existing Page 2.2 /
// Page 2.3 / Page 2.5 conventions (Rule #23 — same pattern, single place).
const wrapInBadge = computed(() => props.selected && !!props.fieldPath)

const buttonClass = computed(() => [
  'group flex w-full items-start gap-4 rounded-lg border px-4 py-4 text-left transition-all duration-200',
  props.selected
    ? props.disabled
      ? props.readOnlyDisabled
        ? props.visualEmphasis
          ? 'cursor-not-allowed border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
          : 'cursor-not-allowed border-accent bg-accent/[0.06] ring-1 ring-accent/40'
        : props.visualEmphasis
          ? 'cursor-not-allowed border-accent/70 bg-gradient-to-b from-accent/[0.12] to-accent/[0.03] ring-2 ring-accent/40 opacity-80 shadow-none'
          : 'cursor-not-allowed border-accent/60 bg-accent/[0.05] ring-1 ring-accent/35 opacity-70'
      : props.visualEmphasis
        ? 'border-accent bg-gradient-to-b from-accent/[0.18] to-accent/[0.04] ring-2 ring-accent/50 shadow-[inset_0_1px_0_rgba(255,255,255,0.10),0_2px_16px_rgba(0,0,0,0.45),0_0_28px_rgba(79,184,214,0.22)]'
        : 'border-accent bg-accent/[0.06] ring-1 ring-accent/40'
    : props.disabled
      ? props.readOnlyDisabled
        ? props.visualEmphasis
          ? 'cursor-not-allowed border-line/90 bg-gradient-to-b from-graphite-elevated/45 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.24)] hover:border-line/90'
          : 'cursor-not-allowed border-line/90 bg-graphite-surface/35 hover:border-line/90'
        : props.visualEmphasis
          ? 'cursor-not-allowed border-line bg-gradient-to-b from-graphite-surface/25 to-graphite-deeper/20 opacity-45 shadow-none grayscale hover:border-line hover:from-graphite-surface/25 hover:to-graphite-deeper/20'
          : 'cursor-not-allowed border-line bg-graphite-surface/30 opacity-40 hover:border-line hover:bg-graphite-surface/30'
      : props.visualEmphasis
        ? 'border-line bg-gradient-to-b from-graphite-elevated/60 to-graphite-surface/20 shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_2px_10px_rgba(0,0,0,0.30)] hover:border-text-muted/60 hover:from-graphite-elevated/80 hover:to-graphite-surface/40'
        : 'border-line bg-graphite-surface/30 hover:border-text-muted hover:bg-graphite-surface/60',
])

const iconClass = computed(() => [
  props.visualEmphasis
    ? 'grid h-10 w-10 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1'
    : 'grid h-9 w-9 shrink-0 place-items-center rounded-md bg-graphite-deeper ring-1 ring-line',
  props.selected
    ? props.visualEmphasis
      ? 'text-accent ring-accent/40 shadow-[0_0_18px_rgba(79,184,214,0.16)]'
      : 'text-accent'
    : props.disabled
      ? props.readOnlyDisabled
        ? props.visualEmphasis
          ? 'text-text-secondary ring-line shadow-none'
          : 'text-text-secondary'
        : props.visualEmphasis
        ? 'text-text-muted ring-line shadow-none'
        : 'text-text-muted'
      : props.visualEmphasis
        ? 'text-text-secondary ring-line'
        : 'text-text-secondary',
])

const titleClass = computed(() => [
  'font-display text-sm font-medium',
  props.selected
    ? 'text-accent'
    : props.disabled
      ? props.readOnlyDisabled
        ? 'text-text-primary'
        : 'text-text-muted'
      : 'text-text-primary',
])

const summaryClass = computed(() => [
  'mt-1 text-2xs leading-relaxed',
  props.disabled && !props.readOnlyDisabled
    ? 'text-text-muted'
    : props.visualEmphasis
      ? 'text-text-tertiary'
      : 'text-text-muted',
])

const iconSize = computed(() => (props.visualEmphasis ? 20 : 16))
const iconStrokeWidth = computed(() => (props.visualEmphasis ? 1.75 : 1.5))

function handleClick(): void {
  // The native :disabled attribute on a <button> already swallows clicks
  // in every supported browser; this guard is a belt-and-suspenders so a
  // future template refactor (e.g. switching to a div + role=button)
  // cannot leak the @select emit (Rule #15 — defence-in-depth).
  if (props.disabled) return
  emit('select')
}
</script>

<template>
  <ModifiedBadge
    v-if="wrapInBadge"
    :field-path="fieldPath!"
    :label="badgeLabel ?? title"
    :placement="badgePlacement"
    style="display: block"
  >
    <button
      :class="buttonClass"
      role="radio"
      :aria-checked="selected"
      :aria-disabled="disabled"
      :disabled="disabled"
      :title="disabledTooltip || undefined"
      :aria-label="ariaLabel || undefined"
      :data-testid="testid || undefined"
      @click="handleClick"
    >
      <span :class="iconClass">
        <component
          :is="icon"
          :size="iconSize"
          :stroke-width="iconStrokeWidth"
        />
      </span>
      <div>
        <div :class="titleClass">{{ title }}</div>
        <div :class="summaryClass">{{ summary }}</div>
        <div
          v-if="disabled && disabledReason"
          class="mt-1 text-2xs leading-relaxed text-warning/80"
        >
          {{ disabledReason }}
        </div>
      </div>
    </button>
  </ModifiedBadge>
  <button
    v-else
    :class="buttonClass"
    role="radio"
    :aria-checked="selected"
    :aria-disabled="disabled"
    :disabled="disabled"
    :title="disabledTooltip || undefined"
    :aria-label="ariaLabel || undefined"
    :data-testid="testid || undefined"
    @click="handleClick"
  >
    <span :class="iconClass">
      <component :is="icon" :size="iconSize" :stroke-width="iconStrokeWidth" />
    </span>
    <div>
      <div :class="titleClass">{{ title }}</div>
      <div :class="summaryClass">{{ summary }}</div>
      <div
        v-if="disabled && disabledReason"
        class="mt-1 text-2xs leading-relaxed text-warning/80"
      >
        {{ disabledReason }}
      </div>
    </div>
  </button>
</template>
