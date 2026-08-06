<script setup lang="ts">
/**
 * `StageTabPicker` — reusable per-stage tab navigation (Rule #23).
 *
 * J-R7.11.4 Phase E. Single source of truth for the "Booster /
 * Sustainer / Stage N" tab nav that appears at the top of every
 * per-stage authoring page (1.6 Mass, 1.7 Aerodynamics, 1.8 Thermal,
 * future per-stage Components / Pyrotechnics pages).
 *
 * Wiring contract:
 *
 *   - `stages` (prop): the live `vehicle.draft.stages` array
 *   - `modelValue` (prop): the active stage index (0-based)
 *   - `update:modelValue` (emit): operator clicked a different tab
 *   - `authoredFlags` (prop, optional): boolean array same length
 *     as `stages` — when true, the tab shows a green checkmark; when
 *     false, the dot indicates "not yet authored". Each per-stage
 *     page computes this against its own field (`stage.massProperties
 *     != null` for 1.6, `stage.aerodynamics != null` for 1.7, etc.).
 *
 * Auto-hide invariant: when `stages.length < 2`, the picker renders
 * nothing — the rocket is single-stage so per-stage authoring is
 * meaningless. The parent page is responsible for showing its
 * legacy rocket-level UI in that case (the picker stays opt-in).
 *
 * @req SR-DSN-MULTISTAGE-MASS-001 SR-DSN-MULTISTAGE-AERO-001
 *      SR-DSN-MULTISTAGE-THERMAL-001
 */
import { computed } from 'vue'
import { Check, Circle } from 'lucide-vue-next'

import type { StageSpec } from '@/types/vehicle'

const props = defineProps<{
  stages: StageSpec[]
  modelValue: number
  /** Per-stage "is authored" flags (same length as `stages`). */
  authoredFlags?: boolean[]
  /**
   * Optional sub-label rendered under each tab name. Useful for showing
   * "Wet 12.5 kg" / "Tactical-tail" / "PICA TPS" on the same tab so the
   * operator does not need to click through every stage to compare.
   */
  subLabels?: Array<string | null>
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: number): void
}>()

const visible = computed(() => props.stages.length >= 2)

function pickStage(idx: number): void {
  if (idx === props.modelValue) return
  emit('update:modelValue', idx)
}

function isAuthored(idx: number): boolean {
  return props.authoredFlags?.[idx] ?? false
}

function subLabelFor(idx: number): string | null {
  return props.subLabels?.[idx] ?? null
}
</script>

<template>
  <nav
    v-if="visible"
    class="flex flex-wrap gap-2 rounded-lg border border-line bg-graphite-surface/30 p-2"
    data-testid="stage-tab-picker"
    role="tablist"
  >
    <button
      v-for="(stage, idx) in stages"
      :key="stage.index"
      :data-testid="`stage-tab-${idx}`"
      :data-stage-index="idx"
      :data-authored="isAuthored(idx)"
      type="button"
      role="tab"
      :aria-selected="idx === modelValue"
      class="flex flex-col items-start gap-0.5 rounded-md border px-3 py-2 text-left text-2xs transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
      :class="
        idx === modelValue
          ? 'border-accent bg-accent/10 text-text-primary'
          : 'border-line bg-transparent text-text-secondary hover:border-accent/30 hover:text-text-primary'
      "
      @click="pickStage(idx)"
    >
      <span class="flex items-center gap-1.5 font-medium">
        <Check v-if="isAuthored(idx)" class="h-3 w-3 text-success" />
        <Circle v-else class="h-3 w-3 text-text-muted" />
        <span>{{ stage.name }}</span>
      </span>
      <span v-if="subLabelFor(idx)" class="text-3xs text-text-muted">
        {{ subLabelFor(idx) }}
      </span>
    </button>
  </nav>
</template>
