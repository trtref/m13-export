<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/RunSchedulerRatesChip.vue
/**
 * J-PIPELINE.E2E.13.3 - scheduler-rate provenance chip.
 *
 * Displays the effective nav/guidance/control/telemetry/health cadence
 * echoed by `RunResponse.run_snapshot.scheduler_rates`. The chip lives
 * inside the KPI visual region (Rule #88) so a reviewer reading the
 * numbers also sees which scheduler cadence produced them (Rule #36).
 */
import { computed } from 'vue'
import { Gauge } from 'lucide-vue-next'

import type { SchedulerRatesRequest } from '@/api/sim'

interface Props {
  rates?: SchedulerRatesRequest | null
  compact?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  rates: null,
  compact: false,
})

function fmtHz(value: number): string {
  if (!Number.isFinite(value)) return 'invalid'
  if (Number.isInteger(value)) return String(value)
  return value.toFixed(2).replace(/\.?0+$/, '')
}

const entries = computed(() => {
  const rates = props.rates
  if (!rates) return []
  return [
    { key: 'nav', value: rates.nav_rate_hz, testId: 'run-scheduler-nav-rate' },
    { key: 'guidance', value: rates.guidance_rate_hz, testId: 'run-scheduler-guidance-rate' },
    { key: 'control', value: rates.control_rate_hz, testId: 'run-scheduler-control-rate' },
    { key: 'telemetry', value: rates.telemetry_rate_hz, testId: 'run-scheduler-telemetry-rate' },
    { key: 'health', value: rates.health_rate_hz, testId: 'run-scheduler-health-rate' },
  ] as const
})

const ariaLabel = computed(() => (
  props.rates
    ? `Run scheduler rates: ${entries.value.map((entry) => `${entry.key} ${fmtHz(entry.value)} Hz`).join(', ')}`
    : 'Run scheduler rates unavailable'
))
</script>

<template>
  <div
    v-if="rates"
    class="pointer-events-auto inline-flex min-w-0 items-center gap-2 rounded-md border border-accent/35 bg-accent/[0.08] px-2.5 py-1.5 text-2xs text-accent"
    :class="compact ? 'max-w-[22rem] flex-wrap' : 'w-full flex-wrap'"
    role="status"
    :aria-label="ariaLabel"
    data-testid="run-scheduler-rates-chip"
  >
    <Gauge :size="12" :stroke-width="1.7" class="shrink-0" aria-hidden="true" />
    <span class="shrink-0 font-mono text-[10px] uppercase tracking-wide opacity-80">
      run scheduler
    </span>
    <span class="hidden opacity-45 sm:inline" aria-hidden="true">|</span>
    <span
      v-for="entry in entries"
      :key="entry.key"
      class="inline-flex items-baseline gap-1 font-mono text-[10px] leading-tight"
      :data-testid="entry.testId"
    >
      <span class="uppercase tracking-wide opacity-75">{{ entry.key }}</span>
      <strong class="text-[11px] text-text-primary tabular-nums">{{ fmtHz(entry.value) }}</strong>
      <span class="opacity-70">Hz</span>
    </span>
  </div>
</template>
