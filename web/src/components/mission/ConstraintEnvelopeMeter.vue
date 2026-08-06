<script setup lang="ts">
import { computed } from "vue";

import { t } from "@/i18n/useI18n";
import {
  buildConstraintMeter,
  type ConstraintMeterState,
} from "@/lib/missionConstraintPreview";

const props = defineProps<{
  label: string;
  unit: string;
  observed: number | null;
  limit: number;
  sourceLabel: string;
}>();

const meter = computed(() => buildConstraintMeter(props.observed, props.limit));

const stateLabelKey: Record<ConstraintMeterState, string> = {
  disabled: "constraintsBody.meterDisabled",
  "no-estimate": "constraintsBody.meterNoEstimate",
  "within-limit": "constraintsBody.meterWithin",
  "near-limit": "constraintsBody.meterNear",
  exceeded: "constraintsBody.meterExceeded",
};

const stateClass = computed(() => {
  switch (meter.value.state) {
    case "exceeded":
      return "text-danger border-danger/35 bg-danger/[0.06]";
    case "near-limit":
      return "text-warning border-warning/35 bg-warning/[0.06]";
    case "within-limit":
      return "text-success border-success/30 bg-success/[0.05]";
    default:
      return "text-text-muted border-line bg-graphite-deeper/60";
  }
});

const barClass = computed(() => {
  switch (meter.value.state) {
    case "exceeded":
      return "bg-danger";
    case "near-limit":
      return "bg-warning";
    case "within-limit":
      return "bg-success";
    default:
      return "bg-text-muted/25";
  }
});

function formatValue(value: number | null): string {
  if (value === null) return "—";
  const absolute = Math.abs(value);
  if (absolute >= 100) return value.toFixed(0);
  if (absolute >= 10) return value.toFixed(1);
  return value.toFixed(2);
}
</script>

<template>
  <article
    class="min-w-0 rounded-md border border-line/80 bg-graphite-panel/35 px-3 py-3"
    :data-state="meter.state"
    :data-testid="`constraint-meter-${label.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`"
  >
    <header class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <div class="text-2xs font-medium text-text-secondary">{{ label }}</div>
        <div class="mt-1 flex items-baseline gap-1.5 font-mono tabular-nums">
          <strong class="text-base font-normal text-text-primary">
            {{ formatValue(meter.observed) }}
          </strong>
          <span class="text-[10px] text-text-muted">/</span>
          <span class="text-xs text-text-secondary">
            {{ formatValue(meter.limit) }} {{ unit }}
          </span>
        </div>
      </div>
      <span
        class="shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-medium"
        :class="stateClass"
      >
        {{ t(stateLabelKey[meter.state]) }}
      </span>
    </header>

    <div
      class="mt-2.5 h-1 overflow-hidden rounded-sm bg-black/45"
      role="meter"
      :aria-label="label"
      :aria-valuemin="0"
      :aria-valuemax="meter.limit ?? undefined"
      :aria-valuenow="meter.observed ?? undefined"
    >
      <div
        class="h-full transition-[width] duration-150 motion-reduce:transition-none"
        :class="barClass"
        :style="{ width: `${meter.barPercent}%` }"
      />
    </div>

    <footer
      class="mt-2 flex min-w-0 items-center justify-between gap-2 text-[9px]"
    >
      <span class="truncate text-text-muted">{{ sourceLabel }}</span>
      <span
        v-if="meter.exceededBy !== null && meter.exceededPercent !== null"
        class="shrink-0 font-mono tabular-nums text-danger"
      >
        +{{ formatValue(meter.exceededBy) }} {{ unit }} ·
        {{ meter.exceededPercent.toFixed(1) }}%
      </span>
      <span
        v-else-if="meter.ratio !== null"
        class="shrink-0 font-mono tabular-nums text-text-muted"
      >
        {{ (meter.ratio * 100).toFixed(0) }}%
      </span>
    </footer>
  </article>
</template>
