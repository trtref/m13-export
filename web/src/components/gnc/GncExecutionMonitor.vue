<script setup lang="ts">
/**
 * J-GNC-UI-05 §5.11 — execution / service monitoring drill-down.
 *
 * Presentational only (Rule #22): renders the `GncExecutionMonitorModel` that
 * `deriveGncExecutionMonitor` produces. A domain with no source shows
 * «unavailable» + its reason as TEXT (never colour alone, never a borrowed
 * value); `flight_target_wcet` is already omitted upstream when it lacks target
 * evidence. Each fact is echoed verbatim WITH its window + sample count so no
 * percentile ever appears without context (§5.11).
 *
 * @req Rule #22 Rule #36 Rule #94
 */
import { computed } from "vue";

import { t } from "@/i18n/useI18n";
import type {
  GncExecutionMonitorModel,
  GncTimingDomainReport,
  GncTimingFact,
} from "@/types/gncOperatorInterface";

const props = defineProps<{
  model: GncExecutionMonitorModel;
}>();

const domains = computed<readonly GncTimingDomainReport[]>(
  () => props.model.domains,
);

function domainLabel(report: GncTimingDomainReport): string {
  return t(`gncLiveLab.executionMonitor.domain.${report.domain}`);
}

/** HH:MM:SS out of an ISO timestamp; falls back to the raw value. */
function windowShort(iso: string): string {
  const match = /T(\d{2}:\d{2}:\d{2})/.exec(iso);
  return match ? match[1] : iso;
}

function factValueText(fact: GncTimingFact): string {
  const unit = fact.unit ? ` ${fact.unit}` : "";
  return `${fact.value}${unit}`;
}

function sampleWindowText(fact: GncTimingFact | undefined): string {
  if (!fact) return "—";
  return typeof fact.windowMaxDispatches === "number"
    ? `${fact.sampleCount}/${fact.windowMaxDispatches}`
    : String(fact.sampleCount);
}

function firstFact(
  report: GncTimingDomainReport,
): GncTimingFact | undefined {
  return report.facts[0];
}

function percentileProgress(
  report: GncTimingDomainReport,
): { current: number; minimum: number } | null {
  if (report.domain !== "host_simulation_service") return null;
  const fact = firstFact(report);
  if (
    !fact ||
    fact.percentileWindowComplete === true ||
    typeof fact.minimumPercentileSamples !== "number"
  ) {
    return null;
  }
  return {
    current: fact.sampleCount,
    minimum: fact.minimumPercentileSamples,
  };
}

function percentileProgressText(report: GncTimingDomainReport): string {
  const progress = percentileProgress(report);
  if (!progress) return "";
  return t("gncLiveLab.executionMonitor.percentileProgress", progress);
}

function factMetricLabel(fact: GncTimingFact): string {
  if (fact.aggregation === "raw") {
    const rawLabels: Readonly<Record<string, string>> = {
      dispatches: t("gncLiveLab.executionMonitor.metric.dispatchCount"),
      settled: t("gncLiveLab.executionMonitor.metric.settledCount"),
      completed: t("gncLiveLab.executionMonitor.metric.completedCount"),
      failed: t("gncLiveLab.executionMonitor.metric.failedCount"),
      "superseded/cancelled": t(
        "gncLiveLab.executionMonitor.metric.supersededCount",
      ),
    };
    return rawLabels[fact.unit] ?? fact.unit;
  }
  return t(`gncLiveLab.executionMonitor.metric.${fact.aggregation}`);
}

function factWindowText(fact: GncTimingFact): string {
  return `${windowShort(fact.windowStart)}–${windowShort(fact.windowEnd)}`;
}

function domainWindowText(report: GncTimingDomainReport): string {
  const fact = firstFact(report);
  return fact ? factWindowText(fact) : "—";
}

function serviceSloText(): string {
  const serviceSlo = props.model.serviceSlo;
  if (serviceSlo.status === "unavailable") {
    return t("gncLiveLab.executionMonitor.serviceSloUnavailable");
  }
  return `${serviceSlo.status.toUpperCase()} · ${serviceSlo.owner} ${serviceSlo.version} · ${serviceSlo.threshold} ${serviceSlo.unit} · ${serviceSlo.reason}`;
}
</script>

<template>
  <section
    class="flex min-h-0 flex-col rounded border border-line/60 bg-graphite-surface/40 p-2"
    role="region"
    data-rule94-surface="execution-monitor"
    data-testid="gnc-execution-monitor"
    aria-labelledby="gnc-execution-monitor-title"
  >
    <header class="mb-1.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <h4
        id="gnc-execution-monitor-title"
        class="font-display text-xs font-medium text-text-primary"
      >
        {{ t("gncLiveLab.executionMonitor.title") }}
      </h4>
      <span
        class="text-[10px] text-text-muted"
        data-testid="gnc-execution-monitor-trigger"
      >
        {{ t("gncLiveLab.executionMonitor.triggerLabel") }}:
        {{ t(`gncLiveLab.executionMonitor.trigger.${model.trigger}`) }}
      </span>
    </header>

    <ol
      class="max-h-[min(14rem,32vh)] min-h-0 overflow-y-auto pe-1"
      data-testid="gnc-execution-monitor-list"
      aria-live="polite"
    >
      <li
        v-for="report in domains"
        :key="report.domain"
        class="border-b border-line/50 px-1.5 py-1.5 last:border-b-0"
        :class="
          report.available
            ? 'border-line/60'
            : 'border-line/40 text-text-muted'
        "
        :data-domain="report.domain"
        :data-available="report.available"
      >
        <div class="flex items-center gap-1.5">
          <span
            class="inline-flex h-4 w-4 shrink-0 items-center justify-center border font-mono text-[10px] font-semibold"
            :class="
              report.available
                ? 'border-accent/45 text-accent'
                : 'border-line/50 text-text-muted'
            "
            aria-hidden="true"
          >
            {{ report.available ? "▮" : "—" }}
          </span>
          <span class="font-display text-[11px] text-text-primary">
            {{ domainLabel(report) }}
          </span>
        </div>

        <div
          v-if="report.available"
          class="mt-1 min-w-0"
          data-testid="gnc-execution-monitor-facts"
        >
          <div
            class="grid gap-x-3 gap-y-0.5 border-s-2 border-line/60 ps-2 text-[10px] leading-snug text-text-tertiary md:grid-cols-2"
            data-testid="gnc-execution-monitor-domain-metadata"
          >
            <p>
              {{ t("gncLiveLab.executionMonitor.sourceLabel") }}:
              <span class="text-text-secondary">{{
                firstFact(report)?.source ?? "—"
              }}</span>
            </p>
            <p>
              {{ t("gncLiveLab.executionMonitor.windowLabel") }}:
              <span class="font-mono text-text-secondary">{{
                domainWindowText(report)
              }}</span>
              · {{ t("gncLiveLab.executionMonitor.samplesLabel") }}={{
                sampleWindowText(firstFact(report))
              }}
            </p>
          </div>

          <p
            v-if="percentileProgress(report)"
            class="mt-1 border-s-2 border-accent/50 ps-2 text-[10px] leading-snug text-text-secondary"
            data-testid="gnc-execution-monitor-percentile-progress"
          >
            {{ percentileProgressText(report) }}
          </p>

          <div
            v-if="
              report.domain === 'host_simulation_service' &&
                firstFact(report)?.operationId
            "
            class="mt-1 flex min-w-0 items-baseline gap-2 border border-line/50 bg-graphite-deeper px-2 py-1 text-[10px]"
            data-testid="gnc-execution-monitor-key-operation"
          >
            <span class="shrink-0 font-semibold text-text-primary">
              {{ t("gncLiveLab.executionMonitor.keyOperationsLabel") }}
            </span>
            <code class="min-w-0 truncate font-mono text-accent">{{
              firstFact(report)?.operationId
            }}</code>
          </div>

          <div class="mt-1 overflow-x-auto">
            <table
              class="w-full min-w-[34rem] border-collapse text-[10px]"
              data-testid="gnc-execution-monitor-fact-table"
            >
              <thead>
                <tr class="border-b border-line/60 text-start text-text-muted">
                  <th class="px-1.5 py-1 text-start font-medium">
                    {{ t("gncLiveLab.executionMonitor.metricLabel") }}
                  </th>
                  <th class="px-1.5 py-1 text-start font-medium">
                    {{ t("gncLiveLab.executionMonitor.valueLabel") }}
                  </th>
                  <th class="px-1.5 py-1 text-start font-medium">
                    {{ t("gncLiveLab.executionMonitor.windowDenominatorLabel") }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="fact in report.facts"
                  :key="`${fact.aggregation}-${fact.unit}-${fact.source}`"
                  class="border-b border-line/30 last:border-b-0"
                  :data-agg="fact.aggregation"
                >
                  <th class="px-1.5 py-1 text-start font-medium text-text-secondary">
                    {{ factMetricLabel(fact) }}
                  </th>
                  <td class="px-1.5 py-1 font-mono tabular-nums text-text-primary">
                    {{ factValueText(fact) }}
                  </td>
                  <td class="px-1.5 py-1 text-text-tertiary">
                    <span class="font-mono">{{ factWindowText(fact) }}</span>
                    <span v-if="fact.denominator"> · {{ fact.denominator }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Unavailable: state + reason, never a borrowed value (§5.11). -->
        <p
          v-else
          class="mt-0.5 text-[10px] leading-snug"
          data-testid="gnc-execution-monitor-unavailable"
        >
          {{ t("gncLiveLab.executionMonitor.unavailable") }} ·
          {{ report.unavailableReason }}
        </p>
        <p
          v-if="report.domain === 'host_simulation_service'"
          class="mt-1 text-[10px] text-text-muted"
          data-testid="gnc-execution-monitor-service-slo"
        >
          {{ t("gncLiveLab.executionMonitor.serviceSloLabel") }}:
          <span
            :data-service-slo-status="model.serviceSlo.status"
          >{{ serviceSloText() }}</span>
        </p>
      </li>
    </ol>
  </section>
</template>
