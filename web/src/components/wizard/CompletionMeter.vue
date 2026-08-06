<script setup lang="ts">
/**
 * J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
 *
 * Generic completion-ratio meter used by Stage 1 (Vehicle), Stage 2
 * (Mission), and Stage 3 (GNC) review/sign pages. Surfaces "how much
 * of the wizard did the operator actually open?" before the sign gate
 * fires.
 *
 * Responsibilities (mirrors the original MissionCompletionMeter):
 *   1. Render the visited/total/skipped breakdown.
 *   2. When ratio < 1.0, expose an «I acknowledge defaults» checkbox.
 *   3. List the EXACT authoring-surface slugs that would fall back to defaults.
 *
 * The parent supplies a `labelFor` function so each wizard stage can
 * resolve slugs to its own page-meta table (Rule #23 — single source
 * of truth for labels).
 *
 * @req SR-DSN-COMPLETION-RATIO-TRANSPARENCY-001 Rule #82 Rule #36
 */
import { computed } from 'vue'
import { AlertTriangle, CheckCircle2 } from 'lucide-vue-next'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

interface Props {
  ratio: {
    visitedPages: readonly string[]
    totalPages: number
    skippedPages: readonly string[]
    ratio: number
  }
  acknowledged: boolean
  disabled?: boolean
  /**
   * Resolves an authoring-surface slug to a human-readable label
   * (e.g. "1.2 Frame" or "Flight Params card"). Parents pass the stage lookup.
   */
  labelFor: (slug: string) => string
  /** Test-id prefix — e.g. "mission", "vehicle", "gnc". */
  testIdPrefix: string
}

const props = defineProps<Props>()
const emit = defineEmits<{
  'update:acknowledged': [boolean]
}>()

const isComplete = computed(() => props.ratio.ratio >= 1)
const percent = computed(() => Math.round(props.ratio.ratio * 100))
</script>

<template>
  <section
    class="space-y-3"
    :data-testid="`${testIdPrefix}-completion-meter`"
    :data-ratio="ratio.ratio.toFixed(2)"
    :data-visited="ratio.visitedPages.length"
    :data-total="ratio.totalPages"
  >
    <div class="flex items-center justify-between gap-3">
      <div class="text-2xs text-text-muted">
        {{ t('completionMeter.coverage') }}
      </div>
      <div
        class="flex items-center gap-2 font-mono text-2xs tabular-nums"
        :class="isComplete ? 'text-success' : 'text-warning'"
        data-testid="completion-summary"
      >
        <CheckCircle2
          v-if="isComplete"
          :size="13"
          :stroke-width="2"
        />
        <AlertTriangle
          v-else
          :size="13"
          :stroke-width="1.8"
        />
        <span>
          {{ ratio.visitedPages.length }} / {{ ratio.totalPages }}
          ({{ percent }}%)
        </span>
      </div>
    </div>

    <div
      class="h-1.5 overflow-hidden rounded-full bg-graphite-surface/60"
      role="progressbar"
      :aria-valuenow="ratio.visitedPages.length"
      :aria-valuemax="ratio.totalPages"
      :aria-valuemin="0"
      :aria-label="t('completionMeter.visitedAria', { n: ratio.visitedPages.length, m: ratio.totalPages })"
    >
      <div
        class="h-full transition-all duration-300"
        :class="isComplete ? 'bg-success' : 'bg-warning'"
        :style="{ width: `${percent}%` }"
      />
    </div>

    <p
      v-if="isComplete"
      class="text-2xs text-text-muted"
      data-testid="completion-complete-note"
    >
      {{ t('completionMeter.completeNote') }}
    </p>

    <div
      v-else
      class="space-y-3 rounded-md border border-warning/40 bg-warning/[0.06] p-3"
      data-testid="completion-partial-block"
    >
      <p class="text-2xs leading-relaxed text-warning">
        <strong class="font-medium">
          {{ t('completionMeter.notOpened', { n: ratio.skippedPages.length }) }}
        </strong>
        {{ t('completionMeter.partialBody') }}
      </p>

      <ul
        class="grid grid-cols-1 gap-1 font-mono text-3xs text-warning/80 sm:grid-cols-2"
        data-testid="completion-skipped-list"
      >
        <li
          v-for="slug in ratio.skippedPages"
          :key="slug"
          class="rounded bg-warning/[0.08] px-2 py-1"
        >
          · {{ labelFor(slug) }}
        </li>
      </ul>

      <label
        class="flex items-start gap-2.5 cursor-pointer pt-1 select-none"
        :class="disabled ? 'opacity-50 pointer-events-none' : ''"
      >
        <input
          type="checkbox"
          class="mt-0.5 h-4 w-4 cursor-pointer rounded border-warning/60 bg-transparent text-warning focus:ring-warning"
          :checked="acknowledged"
          :disabled="disabled"
          data-testid="completion-acknowledge-checkbox"
          @change="emit('update:acknowledged', ($event.target as HTMLInputElement).checked)"
        />
        <span class="text-2xs leading-snug text-text-secondary">
          <strong class="text-text-primary">{{ t('completionMeter.ackBold') }}</strong>
          {{ t('completionMeter.ackBodyPre', { n: ratio.skippedPages.length }) }}
          <code class="font-mono text-3xs">signedManifest.completionRatio</code>
          {{ t('completionMeter.ackBodyPost') }}
        </span>
      </label>
    </div>
  </section>
</template>
