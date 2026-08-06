<script setup lang="ts">
/**
 * Generic GNC section card — `J-GNC-LIVE-LAB.2.B.0`.
 *
 * The shared shell every Stage 3 section card uses (Sensors,
 * Navigation, Guidance, Control, Allocation, Tuning, Review). Captures
 * the corrected v6 behaviour from `GNC_LIVE_COMPARISON_PLAN.md` §5.4
 * (mistake-then-correction story):
 *
 *   * When NO option is chosen → render the `picker` slot (full list
 *     of alternatives). Essentials + advanced stay hidden.
 *   * When an option IS chosen → HIDE the alternatives (only the
 *     selected name + a "Change" pill remain), and render the
 *     `essentials` slot + a collapsed `advanced` toggle.
 *   * The parameter slots NEVER collapse to a one-line summary — the
 *     operator must always see + edit them together with sibling
 *     cards (the user's explicit 2026-06-06 correction).
 *   * "Advanced" is collapsed by default to manage cognitive load
 *     (Rule #94 shroud + Miller 7±2 — most operators only need the
 *     essentials).
 *
 * Visual style: borderless / airy per the v6 mockup. A subtle cyan
 * left-edge bar marks the active card. No surrounding rectangle, no
 * "bricks" feel. Tokens come from `tailwind.config.ts` (Rule #23 single
 * design source).
 *
 * @req Rule #23 Rule #38 Rule #94
 */
import { ref, computed, useSlots } from 'vue'
import { ChevronDown, ChevronRight, Edit2, Lock } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'

const props = withDefaults(
  defineProps<{
    /** Section title shown in the header (e.g. "Control"). */
    title: string
    /**
     * Display name of the currently-selected option (e.g. "LQR").
     * `null` ⇒ no option yet — render the picker slot full-width.
     */
    selectedLabel?: string | null
    /**
     * Marks the card as the currently-focused editing surface — paints
     * a thin cyan vertical accent on the left edge. Cosmetic only.
     */
    active?: boolean
    /** Test seam: force-open the picker even when an option is set. */
    pickerOpen?: boolean
    /**
     * Keep the selected option visible but block re-opening the picker.
     * Used by catalog/reference read-only mode: inspection remains live,
     * changing the authored backend is locked.
     */
    changeDisabled?: boolean
    changeDisabledTitle?: string
    /** Hide source-specific Advanced tuning when another gain source owns it. */
    advancedVisible?: boolean
    policyVisible?: boolean
  }>(),
  {
    selectedLabel: null,
    active: false,
    pickerOpen: false,
    changeDisabled: false,
    changeDisabledTitle: '',
    advancedVisible: true,
    policyVisible: true,
  },
)

const emit = defineEmits<{
  /**
   * Fired when the operator clicks "Change" — the layout should react
   * by switching the card to picker mode (set `pickerOpen=true` or
   * clear `selectedLabel`).
   */
  (e: 'change'): void
}>()

// Picker visibility: chosen ⇒ hidden by default; the parent can
// force-open via `pickerOpen` (test seam + "Change" wire).
const pickerVisible = computed<boolean>(
  () => props.pickerOpen || props.selectedLabel === null,
)

// Advanced is collapsed by default (Rule #94 — Miller 7±2). The
// operator opens it on demand; clicking "Hide" collapses it again.
const advancedOpen = ref<boolean>(false)
const policyOpen = ref<boolean>(false)

// Don't render the "Advanced" affordance for cards that don't supply
// the slot (Sensors / Review). `useSlots()` is reactive enough for
// this — slots can't appear mid-mount.
const slots = useSlots()
const hasAdvancedSlot = computed<boolean>(() => Boolean(slots.advanced))
const hasPolicySlot = computed<boolean>(() => Boolean(slots.policy))

const changeTitle = computed<string>(() => {
  if (!props.changeDisabled) return t('gncStepCard.change')
  return props.changeDisabledTitle || t('gncStepCard.changeReadOnly')
})
</script>

<template>
  <!--
    Borderless container — separation by spacing + hairline only (no
    surrounding rectangle, per the v6 "no bricks" decision). A
    subtle cyan left-edge accent marks the active card.
  -->
  <section
    class="relative py-4"
    :class="active ? 'pl-3' : 'pl-0'"
    data-rule94-surface="gnc-step-card"
    :data-section="title"
  >
    <span
      v-if="active"
      class="absolute left-0 top-4 bottom-4 w-px bg-accent"
      aria-hidden="true"
      data-active-edge="true"
    />

    <!-- ── Header ─────────────────────────────────────────────── -->
    <header class="flex items-baseline justify-between gap-x-4">
      <h3
        class="font-display text-sm font-medium text-text-primary"
        data-card-title
      >
        {{ title }}
      </h3>
      <!--
        "Selected · X · change" appears ONLY when an option is chosen
        AND the picker isn't currently open. Clicking "Change" re-opens
        the picker by emitting (the parent controls `pickerOpen`).
      -->
      <button
        v-if="selectedLabel !== null && !pickerVisible"
        type="button"
        class="flex items-center gap-1.5 text-3xs text-text-tertiary transition-colors"
        :class="
          changeDisabled
            ? 'cursor-not-allowed text-warning-foreground/90'
            : 'hover:text-accent'
        "
        :title="changeTitle"
        :disabled="changeDisabled"
        data-action="change-selection"
        :data-change-disabled="changeDisabled ? 'true' : undefined"
        @click="emit('change')"
      >
        <span :class="changeDisabled ? 'text-warning-foreground/90' : 'text-text-muted'">
          {{ t('gncStepCard.selected') }}
        </span>
        <span :class="changeDisabled ? 'text-text-primary' : 'text-text-secondary'">
          {{ selectedLabel }}
        </span>
        <component
          :is="changeDisabled ? Lock : Edit2"
          :size="11"
          :stroke-width="1.6"
          aria-hidden="true"
        />
      </button>
    </header>

    <!-- ── Picker (alternatives) — hidden when an option is chosen ── -->
    <div
      v-if="pickerVisible"
      class="mt-3"
      data-state="picker-open"
    >
      <slot name="picker">
        <p class="text-2xs text-text-tertiary">
          {{ t('gncStepCard.choose') }}
        </p>
      </slot>
    </div>

    <!-- ── Essentials (basic params — always visible after choice) ── -->
    <div
      v-if="selectedLabel !== null && !pickerVisible"
      class="mt-3 space-y-3"
      data-state="essentials-open"
    >
      <slot name="essentials" />
    </div>

    <!-- Parent decides whether the selected source owns controller policy.
         Static exposes it; Schedule/Auto suppress the competing surface. -->
    <div
      v-if="selectedLabel !== null && !pickerVisible && hasPolicySlot && policyVisible"
      class="mt-3 border-t border-line/50 pt-3"
      data-section="controller-policy-disclosure"
    >
      <button
        type="button"
        class="flex items-center gap-1 text-3xs font-medium uppercase tracking-wide text-text-secondary transition-colors hover:text-accent"
        :aria-expanded="policyOpen"
        data-action="toggle-controller-policy"
        @click="policyOpen = !policyOpen"
      >
        <component
          :is="policyOpen ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
          aria-hidden="true"
        />
        <span>{{ t('gncControlCard.controllerPolicy') }}</span>
      </button>
      <div
        v-if="policyOpen"
        class="mt-3 space-y-3"
        data-state="controller-policy-open"
      >
        <slot name="policy" />
      </div>
    </div>

    <!-- ── Advanced (collapsed by default — Rule #94 cognitive load) -->
    <!--
      Only rendered when an option is chosen (advanced is meaningless
      without context) and not while the picker is open. The toggle
      button stays small + low-contrast so it doesn't compete with
      the essentials for attention.
    -->
    <div
      v-if="selectedLabel !== null && !pickerVisible && hasAdvancedSlot && advancedVisible"
      class="mt-3"
    >
      <button
        type="button"
        class="flex items-center gap-1 text-3xs text-text-tertiary transition-colors hover:text-text-secondary"
        :aria-expanded="advancedOpen"
        data-action="toggle-advanced"
        @click="advancedOpen = !advancedOpen"
      >
        <component
          :is="advancedOpen ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
          aria-hidden="true"
        />
        <span>
          {{ advancedOpen ? t('gncStepCard.advancedHide') : t('gncStepCard.advanced') }}
        </span>
      </button>
      <div
        v-if="advancedOpen"
        class="mt-3 space-y-3"
        data-state="advanced-open"
      >
        <slot name="advanced" />
      </div>
    </div>
  </section>
</template>
