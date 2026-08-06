<script setup lang="ts">
/**
 * R3.4.8 — Closing velocity gauge + time-to-intercept countdown.
 *
 * Horizontal bar that reports range, closing speed and the resulting
 * time-to-go.  Pure presentational component — the parent supplies the
 * three scalars; the math is `t_go = range / V_c`.
 *
 * @req SR-UX-GUI-DASHBOARD-001
 */
import { computed } from 'vue'
import { t } from '@/i18n/useI18n'

const props = withDefaults(
  defineProps<{
    rangeM: number
    closingVelocityMps: number
    maxRangeM?: number
  }>(),
  { maxRangeM: 20000 },
)

const tGoS = computed(() =>
  props.closingVelocityMps > 0
    ? props.rangeM / props.closingVelocityMps
    : Number.POSITIVE_INFINITY,
)

const barPct = computed(() => {
  const pct = (props.rangeM / props.maxRangeM) * 100
  return Math.max(2, Math.min(100, pct))
})

const status = computed(() => {
  if (tGoS.value < 2) return { text: 'imminent', cls: 'bg-rose-600/30 text-rose-200' }
  if (tGoS.value < 10) return { text: 'terminal', cls: 'bg-amber-600/30 text-amber-200' }
  return { text: 'cruise', cls: 'bg-emerald-600/30 text-emerald-200' }
})

// Display label (logic above keeps the English key for class bindings).
const statusLabel = computed(() => t(`closingVel.${status.value.text}`))
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="closing-velocity-gauge"
  >
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('closingVel.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="status.cls"
        data-testid="closing-velocity-status"
      >
        {{ statusLabel }}
      </span>
    </header>

    <div class="space-y-3">
      <div>
        <div class="mb-1 flex justify-between text-xs text-slate-400">
          <span>{{ t('closingVel.range') }}</span>
          <code class="font-mono" data-testid="closing-velocity-range-text">
            {{ rangeM.toFixed(0) }} / {{ maxRangeM.toFixed(0) }} m
          </code>
        </div>
        <div class="h-3 w-full overflow-hidden rounded bg-slate-800">
          <div
            class="h-full rounded transition-all duration-300"
            :style="{ width: `${barPct}%` }"
            :class="
              status.text === 'imminent'
                ? 'bg-rose-500'
                : status.text === 'terminal'
                  ? 'bg-amber-500'
                  : 'bg-emerald-500'
            "
            data-testid="closing-velocity-bar"
          />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-3 text-xs">
        <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
          <div class="text-slate-500">{{ t('closingVel.closingSpeed') }}</div>
          <div
            class="font-mono text-slate-200"
            data-testid="closing-velocity-speed"
          >
            {{ closingVelocityMps.toFixed(1) }} m/s
          </div>
        </div>
        <div class="rounded border border-slate-700 bg-slate-800/40 p-2">
          <div class="text-slate-500">{{ t('closingVel.timeToGo') }}</div>
          <div
            class="font-mono text-slate-200"
            data-testid="closing-velocity-tgo"
          >
            <template v-if="Number.isFinite(tGoS)">{{ tGoS.toFixed(2) }} s</template>
            <template v-else>—</template>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
