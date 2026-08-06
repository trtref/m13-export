<script setup lang="ts">
import { computed } from "vue";
import { Info } from "lucide-vue-next";

import {
  getGncChartContract,
  type GncChartId,
} from "@/lib/gncChartContracts";

const props = defineProps<{
  chartId: GncChartId;
}>();

const contract = computed(() => getGncChartContract(props.chartId));
const normalizationText = computed(() =>
  contract.value.normalization.kind === "authoritative-limit"
    ? contract.value.normalization.source
    : contract.value.normalization.reason,
);
</script>

<template>
  <details
    class="group relative"
    :data-chart-contract="chartId"
  >
    <summary
      class="grid h-6 w-6 cursor-pointer list-none place-items-center rounded border border-line/60 bg-graphite-deeper/80 text-text-secondary transition-colors hover:border-accent/60 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent [&::-webkit-details-marker]:hidden"
      :aria-label="`Engineering contract: ${contract.description}`"
      :title="`Engineering contract: ${contract.description}`"
      :data-testid="`gnc-chart-contract-toggle-${chartId}`"
    >
      <Info :size="13" :stroke-width="1.8" aria-hidden="true" />
    </summary>
    <dl
      class="absolute right-0 top-7 z-40 grid w-[min(19rem,calc(100vw-2rem))] grid-cols-[4.75rem_minmax(0,1fr)] gap-x-2 gap-y-1 border border-line/80 bg-graphite-deeper p-2 text-left text-[9px] normal-case leading-tight text-text-secondary shadow-xl"
      :data-testid="`gnc-chart-contract-${chartId}`"
    >
      <dt class="text-text-muted">Question</dt>
      <dd>{{ contract.decisionQuestions.join(" · ") }}</dd>
      <dt class="text-text-muted">Signal</dt>
      <dd class="break-words">{{ contract.signalSource }}</dd>
      <dt class="text-text-muted">Axes</dt>
      <dd>
        {{ contract.x.semanticRole }} [{{ contract.x.unit }}] ·
        {{ contract.y.semanticRole }} [{{ contract.y.unit }}]
      </dd>
      <dt class="text-text-muted">Frame</dt>
      <dd>{{ contract.x.frame }} · {{ contract.y.frame }}</dd>
      <dt class="text-text-muted">Cadence</dt>
      <dd>{{ contract.cadence }} · {{ contract.timeBasis }}</dd>
      <dt class="text-text-muted">Compare</dt>
      <dd>{{ contract.comparability }}</dd>
      <dt class="text-text-muted">Limit</dt>
      <dd>{{ normalizationText }}</dd>
      <dt class="text-text-muted">Stacking</dt>
      <dd>
        {{
          contract.stacking.policy === "prohibited"
            ? "prohibited"
            : contract.stacking.rationale
        }}
      </dd>
    </dl>
  </details>
</template>

