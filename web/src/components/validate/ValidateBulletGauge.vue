<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  CheckCircle2,
  ChevronDown,
  CircleHelp,
  XCircle,
} from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'
import type { ValidateMeasurement } from '@/types/validate'

const props = defineProps<{
  measurement: ValidateMeasurement
}>()

const expanded = ref(false)

const isMarginFraction = computed(
  () =>
    props.measurement.unit === 'frac' &&
    (props.measurement.name === 'margin' || props.measurement.name === 'link_margin'),
)

function formatScalar(value: number): string {
  if (!Number.isFinite(value)) return '—'
  if (Math.abs(value) >= 1e4 || (value !== 0 && Math.abs(value) < 1e-3)) {
    return value.toExponential(3)
  }
  const precision = Math.abs(value) < 0.1 ? 4 : 2
  return value.toFixed(precision).replace(/\.?0+$/u, '')
}

function displayValue(value: number): string {
  return isMarginFraction.value ? formatScalar(value * 100) : formatScalar(value)
}

const displayUnit = computed(() => (isMarginFraction.value ? '%' : props.measurement.unit))
const label = computed(() => props.measurement.name.replaceAll('_', ' '))

const comparable = computed(
  () =>
    Number.isFinite(props.measurement.value) &&
    props.measurement.threshold !== null &&
    Number.isFinite(props.measurement.threshold) &&
    (props.measurement.comparator === 'lt' || props.measurement.comparator === 'gt'),
)

const comparisonPass = computed<boolean | null>(() => {
  if (!comparable.value || props.measurement.threshold === null) return null
  return props.measurement.comparator === 'lt'
    ? props.measurement.value < props.measurement.threshold
    : props.measurement.value > props.measurement.threshold
})

const contractConsistent = computed(
  () => comparisonPass.value === null || comparisonPass.value === props.measurement.passed,
)

const status = computed<'pass' | 'fail' | 'neutral'>(() => {
  if (!comparable.value || !contractConsistent.value) return 'neutral'
  return comparisonPass.value ? 'pass' : 'fail'
})

const statusText = computed(() => {
  if (!Number.isFinite(props.measurement.value)) return t('probeGauge.valueUnavailable')
  if (!contractConsistent.value) return t('probeGauge.contractMismatch')
  if (!comparable.value) return t('probeGauge.informational')
  return status.value === 'pass' ? t('probeGauge.withinLimit') : t('probeGauge.outsideLimit')
})

const ruleText = computed(() => {
  if (!contractConsistent.value) return t('probeGauge.acceptanceUnavailableMismatch')
  const threshold = props.measurement.threshold
  if (
    threshold === null ||
    !Number.isFinite(threshold) ||
    (props.measurement.comparator !== 'lt' && props.measurement.comparator !== 'gt')
  ) {
    return t('probeGauge.directionUnavailable')
  }
  const operator = props.measurement.comparator === 'lt' ? '<' : '>'
  return `${operator} ${displayValue(threshold)} ${displayUnit.value}`
})

const headroom = computed<number | null>(() => {
  if (!comparable.value || props.measurement.threshold === null) return null
  return props.measurement.comparator === 'lt'
    ? props.measurement.threshold - props.measurement.value
    : props.measurement.value - props.measurement.threshold
})

const headroomText = computed(() => {
  if (!contractConsistent.value) return ''
  if (headroom.value === null) return t('probeGauge.noHeadroom')
  const magnitude = displayValue(Math.abs(headroom.value))
  return headroom.value > 0
    ? t('probeGauge.headroom', { value: magnitude, unit: displayUnit.value })
    : headroom.value < 0
      ? t('probeGauge.exceededBy', { value: magnitude, unit: displayUnit.value })
      : t('probeGauge.atBoundary')
})

const domain = computed(() => {
  const value = Number.isFinite(props.measurement.value) ? props.measurement.value : 0
  const threshold =
    props.measurement.threshold !== null && Number.isFinite(props.measurement.threshold)
      ? props.measurement.threshold
      : value
  let min = Math.min(0, value, threshold)
  let max = Math.max(0, value, threshold)
  let span = max - min
  if (span === 0) span = Math.max(Math.abs(value), 1)
  const padding = span * 0.18
  min -= padding
  max += padding
  return { min, max }
})

function position(value: number): number {
  if (!Number.isFinite(value)) return 50
  const { min, max } = domain.value
  return Math.min(100, Math.max(0, ((value - min) / (max - min)) * 100))
}

const markerPosition = computed(() => position(props.measurement.value))
const thresholdPosition = computed(() =>
  props.measurement.threshold === null ? null : position(props.measurement.threshold),
)

const acceptableStyle = computed(() => {
  const threshold = thresholdPosition.value
  if (!comparable.value || !contractConsistent.value || threshold === null) {
    return { left: '0%', width: '0%' }
  }
  if (props.measurement.comparator === 'lt') {
    return { left: '0%', width: `${threshold}%` }
  }
  return { left: `${threshold}%`, width: `${100 - threshold}%` }
})

const riskStyle = computed(() => {
  const threshold = thresholdPosition.value
  if (!comparable.value || !contractConsistent.value || threshold === null) {
    return { left: '0%', width: '0%' }
  }
  if (props.measurement.comparator === 'lt') {
    return { left: `${threshold}%`, width: `${100 - threshold}%` }
  }
  return { left: '0%', width: `${threshold}%` }
})

const ariaLabel = computed(
  () =>
    `${label.value}: ${displayValue(props.measurement.value)} ${displayUnit.value}; ` +
    `${ruleText.value}; ${statusText.value}; ${headroomText.value}`,
)

const neutralTrack = computed(() => !comparable.value || !contractConsistent.value)
</script>

<template>
  <article
    class="group rounded-md border border-line bg-graphite-surface/30 transition-colors focus-within:border-accent/40 hover:border-line-strong"
    :data-status="status"
    data-testid="validate-bullet-gauge"
  >
    <button
      type="button"
      class="block min-h-10 w-full px-3 py-3 text-start focus:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent"
      :aria-label="ariaLabel"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-2">
        <span class="min-w-0">
          <span class="block truncate text-2xs font-medium capitalize text-text-secondary">
            {{ label }}
          </span>
          <span class="mt-1 block font-mono text-sm tabular-nums text-text-primary">
            {{ displayValue(measurement.value) }}
            <span class="text-3xs text-text-muted">{{ displayUnit }}</span>
          </span>
        </span>
        <span
          class="flex min-w-0 shrink items-center gap-1.5 text-2xs"
          :class="status === 'pass' ? 'text-success' : status === 'fail' ? 'text-danger' : 'text-warning'"
        >
          <CheckCircle2
            v-if="status === 'pass'"
            :size="13"
            :stroke-width="1.8"
          />
          <XCircle
            v-else-if="status === 'fail'"
            :size="13"
            :stroke-width="1.8"
          />
          <CircleHelp
            v-else
            :size="13"
            :stroke-width="1.8"
          />
          <span class="min-w-0">{{ statusText }}</span>
          <ChevronDown
            :size="12"
            class="shrink-0 transition-transform motion-reduce:transition-none"
            :class="expanded ? 'rotate-180' : ''"
            aria-hidden="true"
          />
        </span>
      </span>

      <span
        class="mt-3 block"
        dir="ltr"
        aria-hidden="true"
      >
        <span
          class="relative block h-2 overflow-visible rounded-sm bg-graphite-deeper"
          :class="neutralTrack ? 'gauge-track--neutral' : ''"
        >
          <span
            class="absolute inset-y-0 bg-warning/10"
            :style="riskStyle"
          />
          <span
            class="absolute inset-y-0 bg-success/20"
            :style="acceptableStyle"
          />
          <span
            v-if="thresholdPosition !== null && comparable && contractConsistent"
            class="absolute -top-1 h-4 w-px bg-text-secondary"
            :style="{ left: `${thresholdPosition}%` }"
          />
          <span
            v-if="Number.isFinite(measurement.value)"
            class="absolute -top-1.5 h-5 w-0.5 bg-accent shadow-[0_0_8px_rgba(79,184,214,0.65)] transition-[left] duration-300 motion-reduce:transition-none"
            :style="{ left: `${markerPosition}%` }"
          >
            <span class="absolute -start-[3px] -top-px h-2 w-2 rotate-45 border border-accent bg-graphite-deeper" />
          </span>
        </span>
      </span>

      <span class="mt-3 grid min-w-0 grid-cols-1 gap-1.5 font-mono text-xs leading-relaxed sm:grid-cols-[minmax(0,1fr)_auto] sm:items-baseline sm:gap-x-4">
        <span class="grid min-w-0 grid-cols-[max-content_minmax(0,1fr)] items-baseline gap-1.5 text-text-muted">
          <bdi dir="auto">{{ t('probeGauge.rule') }}</bdi>
          <bdi
            dir="ltr"
            class="min-w-0 text-text-secondary"
          >{{ ruleText }}</bdi>
        </span>
        <bdi
          v-if="headroomText"
          dir="auto"
          class="min-w-0"
          :class="status === 'fail' ? 'text-danger' : status === 'neutral' ? 'text-warning' : 'text-text-muted'"
        >{{ headroomText }}</bdi>
      </span>

      <span
        class="grid transition-[grid-template-rows,opacity] duration-200 motion-reduce:transition-none"
        :class="expanded ? 'mt-3 grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0 group-hover:mt-3 group-hover:grid-rows-[1fr] group-hover:opacity-100 group-focus-within:mt-3 group-focus-within:grid-rows-[1fr] group-focus-within:opacity-100'"
      >
        <span class="overflow-hidden">
          <span class="flex items-start gap-3 border-t border-line pt-2 text-2xs leading-relaxed text-text-muted">
            <span>{{ t('probeGauge.explanation', { rule: ruleText }) }}</span>
          </span>
        </span>
      </span>
    </button>
  </article>
</template>

<style scoped>
.gauge-track--neutral {
  background-color: rgb(20 23 26 / 0.9);
  background-image: repeating-linear-gradient(
    135deg,
    rgb(255 255 255 / 0.035) 0,
    rgb(255 255 255 / 0.035) 3px,
    transparent 3px,
    transparent 7px
  );
}
</style>
