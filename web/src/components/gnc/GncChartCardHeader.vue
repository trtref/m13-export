<script setup lang="ts">
import { Maximize2 } from "lucide-vue-next";

import type { GncChartId } from "@/lib/gncChartContracts";
import GncChartContractDisclosure from "./GncChartContractDisclosure.vue";

defineProps<{
  chartId: GncChartId;
  title: string;
  focusLabel: string;
}>();

const emit = defineEmits<{
  (event: "focus"): void;
}>();
</script>

<template>
  <header
    class="flex min-h-7 shrink-0 items-start justify-between gap-2"
  >
    <!--
      J-GNC-NAVHEALTH-AXES — `sm:truncate` clipped every title wider than its
      card, and in the cockpit grid that is most of them ("Navigation health —
      covariance + innovation", "Controller internals — integrators +
      residuals"). That mattered more than it looks: `miniLayout` disables the
      Plotly legend, so the title is the ONLY place the plotted series are
      named — truncating it removed the sole key to reading the chart, leaving
      a hover tooltip as the single recovery path. The title now wraps to two
      lines at every width instead of being cut at one.

      J-GNC-TYPE-SCALE — and it is `.type-title`, not another line of micro
      caps. A chart card's subject is the one element that must win its card;
      it was previously rendered in the same 11px uppercase letter-spaced
      treatment as every chip label and axis caption on the page, so nothing
      declared itself as the heading. Sentence case at 13px medium now earns
      the rank by CONTRAST with the caps labels around it.
    -->
    <span
      class="type-title min-w-0 break-words leading-tight line-clamp-2"
      :title="title"
      data-testid="gnc-chart-card-title"
    >
      {{ title }}
      <!-- Meta is qualifying detail ("(4 fins)"), not part of the subject, so
           it drops back to the metadata role instead of inheriting the title. -->
      <span class="type-meta"><slot name="meta" /></span>
    </span>
    <div class="flex shrink-0 items-center gap-1">
      <slot name="actions" />
      <GncChartContractDisclosure :chart-id="chartId" />
      <button
        type="button"
        class="inline-flex h-6 w-6 items-center justify-center rounded border border-line/60 bg-graphite-deeper/80 text-text-secondary transition-colors hover:border-accent/60 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
        :aria-label="`${focusLabel}: ${title}`"
        :title="`${focusLabel}: ${title}`"
        :data-testid="`gnc-chart-focus-${chartId}`"
        @click="emit('focus')"
      >
        <Maximize2
          :size="13"
          :stroke-width="1.8"
          aria-hidden="true"
        />
      </button>
    </div>
  </header>
</template>
