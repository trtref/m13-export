<script setup lang="ts">
import { ref } from "vue";
import { ChevronDown, LocateFixed, PinOff } from "lucide-vue-next";

import type { MomentInspectorSnapshot } from "@/composables/useGncLinkedChartCursor";
import { t } from "@/i18n/useI18n";
import type {
  GncMomentEvidenceChartId,
  GncMomentExplanation,
  GncMomentLimitContext,
  GncMomentMetricContext,
  GncMomentSequencePoint,
} from "@/lib/gncMomentExplanation";
import type { GncEngineeringEvent } from "@/lib/gncEngineeringEvents";

const props = withDefaults(
  defineProps<{
    snapshot: MomentInspectorSnapshot;
    pinned: boolean;
    sourceTitle: string;
    explanation?: GncMomentExplanation | null;
    layout?: "inline" | "focus";
    explanationLayout?: "compact" | "responsive";
    compactHeader?: boolean;
    eventContext?: GncEngineeringEvent | null;
  }>(),
  {
    explanation: null,
    layout: "inline",
    explanationLayout: "responsive",
    compactHeader: false,
    eventContext: null,
  },
);

const emit = defineEmits<{
  (event: "release"): void;
  (event: "showEvidence", chartId: GncMomentEvidenceChartId): void;
}>();

const explanationExpanded = ref(true);

function formatValue(value: number | null, decimals: number): string {
  return value === null || !Number.isFinite(value)
    ? "—"
    : value.toFixed(decimals);
}

function formatDelta(value: number | null, decimals: number): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const roundedText = value.toFixed(decimals);
  const roundedValue = Number(roundedText);
  if (roundedValue === 0) return (0).toFixed(decimals);
  const sign = roundedValue > 0 ? "+" : "";
  return `${sign}${roundedText}`;
}

function formatSampleTime(value: number | null): string {
  return value === null || !Number.isFinite(value)
    ? "—"
    : `${value.toFixed(3)} s`;
}

function formatSigned(value: number | null, decimals: number): string {
  if (value === null || !Number.isFinite(value)) {
    return t("gncLiveLab.momentExplanation.notAvailable");
  }
  const roundedText = value.toFixed(decimals);
  const roundedValue = Number(roundedText);
  if (roundedValue === 0) return (0).toFixed(decimals);
  return `${roundedValue > 0 ? "+" : ""}${roundedText}`;
}

function phaseLabel(phase: string): string {
  return t(`gncLiveLab.engineeringEvents.phase.${phase}`);
}

function phaseContextText(): string {
  const phase = props.explanation?.phase;
  if (!phase || phase.kind === "unavailable") {
    return t("gncLiveLab.momentExplanation.phaseUnavailable");
  }
  if (phase.kind === "first-published") {
    return t("gncLiveLab.momentExplanation.phaseFirstPublished", {
      current: phaseLabel(phase.currentPhase),
      previous: phaseLabel(phase.adjacentPhase),
    });
  }
  if (phase.kind === "next-published") {
    return t("gncLiveLab.momentExplanation.phaseNextPublished", {
      current: phaseLabel(phase.currentPhase),
      next: phaseLabel(phase.adjacentPhase),
    });
  }
  return t("gncLiveLab.momentExplanation.phaseCurrent", {
    current: phaseLabel(phase.currentPhase),
  });
}

function pointValue(
  point: GncMomentSequencePoint | null,
  metric: GncMomentMetricContext,
): string {
  return point?.value === null || point?.value === undefined
    ? "—"
    : point.value.toFixed(metric.decimals);
}

function pointTime(point: GncMomentSequencePoint | null): string {
  return point?.timeS === null || point?.timeS === undefined
    ? "—"
    : `${point.timeS.toFixed(3)} s`;
}

function sequenceAriaLabel(metric: GncMomentMetricContext): string {
  return t("gncLiveLab.momentExplanation.sequenceAria", {
    metric: t(`gncLiveLab.momentMetricLabel.${metric.key}`),
    before: `${pointValue(metric.before, metric)} ${metric.unit}, ${pointTime(metric.before)}`,
    pinned: `${pointValue(metric.pinned, metric)} ${metric.unit}, ${pointTime(metric.pinned)}`,
    after: `${pointValue(metric.after, metric)} ${metric.unit}, ${pointTime(metric.after)}`,
  });
}

function limitText(
  limit: GncMomentLimitContext,
  metric: GncMomentMetricContext,
): string {
  if (limit.kind === "none") {
    return t("gncLiveLab.momentExplanation.noNumericLimit");
  }
  if (limit.kind === "missing") {
    return t("gncLiveLab.momentExplanation.noAuthoredLimit");
  }
  if (limit.kind === "disabled") {
    return t("gncLiveLab.momentExplanation.limitDisabled");
  }
  return t("gncLiveLab.momentExplanation.configuredLimit", {
    limit: limit.configuredValue.toFixed(metric.decimals),
    margin: formatSigned(limit.remainingMargin, metric.decimals),
    unit: metric.unit,
  });
}

function peakText(
  limit: GncMomentLimitContext,
  metric: GncMomentMetricContext,
): string | null {
  if (limit.kind !== "configured" || limit.fullRatePeakValue === null) {
    return null;
  }
  return limit.fullRatePeakTimeS === null
    ? t("gncLiveLab.momentExplanation.fullRatePeak", {
        value: limit.fullRatePeakValue.toFixed(metric.decimals),
        unit: metric.unit,
      })
    : t("gncLiveLab.momentExplanation.fullRatePeakAt", {
        value: limit.fullRatePeakValue.toFixed(metric.decimals),
        unit: metric.unit,
        time: limit.fullRatePeakTimeS.toFixed(3),
      });
}

function violationText(limit: GncMomentLimitContext): string | null {
  if (limit.kind !== "configured" || !limit.violated) return null;
  return limit.violationReason
    ? t("gncLiveLab.momentExplanation.backendViolationReason", {
        reason: t(
          `gncLiveLab.momentExplanation.violationReason.${limit.violationReason}`,
        ),
      })
    : t("gncLiveLab.momentExplanation.backendViolation");
}

function eventTitle(event: GncEngineeringEvent): string {
  if (event.kind === "end-state" && event.endStateKind) {
    return t(`gncLiveLab.engineeringEvents.endState.${event.endStateKind}`);
  }
  return t(`gncLiveLab.engineeringEvents.label.${event.kind}`);
}
</script>

<template>
  <section
    :class="[
      'border border-accent/35 bg-graphite-deeper/92',
      layout === 'focus'
        ? 'max-h-[42%] shrink-0 overflow-y-auto border-x-0 border-b-0'
        : 'shrink-0 rounded',
    ]"
    role="region"
    :aria-labelledby="`gnc-moment-inspector-title-${layout}`"
    data-testid="gnc-moment-inspector"
  >
    <header
      class="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line/55 px-2.5 py-1.5"
    >
      <h4
        :id="`gnc-moment-inspector-title-${layout}`"
        :class="
          compactHeader
            ? 'sr-only'
            : 'text-[11px] font-medium uppercase tracking-[0.12em] text-text-secondary'
        "
      >
        {{ t("gncLiveLab.momentInspectorTitle") }}
      </h4>
      <span class="font-mono text-xs tabular-nums text-accent">
        t = {{ snapshot.selectedTimeS.toFixed(3) }} s
      </span>
      <span
        v-if="!compactHeader"
        class="rounded border border-accent/35 bg-accent/10 px-1.5 py-0.5 text-[10px] font-medium text-accent"
        data-testid="gnc-moment-state"
      >
        {{
          pinned ? t("gncLiveLab.momentPinned") : t("gncLiveLab.momentPreview")
        }}
      </span>
      <span
        class="order-last w-full break-words text-[10px] leading-tight text-text-muted sm:order-none sm:w-auto"
        data-testid="gnc-moment-source"
      >
        {{ t("gncLiveLab.momentSource") }}:
        <span class="text-text-secondary">{{ sourceTitle }}</span>
      </span>
      <span class="text-[10px] text-text-muted">
        {{ t("gncLiveLab.momentPhase") }}:
        <span class="font-mono text-text-secondary">{{
          snapshot.phase ?? "—"
        }}</span>
      </span>
      <span class="text-[10px] text-text-muted">
        {{ t("gncLiveLab.momentGuidance") }}:
        <span class="font-mono text-text-secondary">{{
          snapshot.guidanceLaw ?? "—"
        }}</span>
      </span>
      <button
        v-if="pinned"
        type="button"
        class="ml-auto inline-flex h-7 items-center gap-1.5 rounded border border-accent/45 px-2 text-[11px] text-accent transition-colors hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
        data-testid="gnc-moment-release"
        @click="emit('release')"
      >
        <PinOff :size="12" :stroke-width="1.8" aria-hidden="true" />
        {{ t("gncLiveLab.momentRelease") }}
      </button>
    </header>

    <div
      v-if="eventContext"
      class="flex flex-wrap items-center gap-x-2 gap-y-0.5 border-b border-line/45 bg-accent/[0.04] px-2.5 py-1 text-[9px]"
      :data-event-id="eventContext.id"
      :data-event-chart="eventContext.chartId"
      data-testid="gnc-moment-event-context"
    >
      <span class="font-medium text-accent">{{
        eventTitle(eventContext)
      }}</span>
      <span class="text-text-muted">
        {{ t(`gncLiveLab.engineeringEvents.domain.${eventContext.domain}`) }}
      </span>
      <span class="font-mono tabular-nums text-text-secondary">
        {{ eventContext.timeS.toFixed(3) }} s
      </span>
      <span class="min-w-0 break-words text-text-muted">
        {{ eventContext.sourceDisclosure }}
      </span>
      <span class="font-mono text-text-tertiary">
        {{ eventContext.runIdentity }} · {{ eventContext.timeBasis }}
      </span>
    </div>

    <section
      v-if="pinned && explanation"
      class="gnc-moment-context-container border-b border-line/45 bg-black/10"
      aria-labelledby="gnc-moment-explanation-title"
      :data-explanation-layout="explanationLayout"
      data-testid="gnc-moment-explanation"
    >
      <div class="flex items-start gap-2 px-2.5 py-2">
        <div class="min-w-0 flex-1">
          <h5
            id="gnc-moment-explanation-title"
            class="text-[10px] font-medium uppercase tracking-[0.12em] text-text-secondary"
          >
            {{ t("gncLiveLab.momentExplanation.title") }}
          </h5>
          <p
            class="mt-0.5 text-[10px] leading-snug text-text-tertiary"
            data-testid="gnc-moment-phase-context"
          >
            {{ phaseContextText() }}
          </p>
        </div>
        <button
          type="button"
          class="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-line/60 px-2 text-[10px] text-text-secondary transition-colors hover:border-accent/45 hover:text-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :aria-expanded="explanationExpanded"
          aria-controls="gnc-moment-explanation-metrics"
          data-testid="gnc-moment-explanation-toggle"
          @click="explanationExpanded = !explanationExpanded"
        >
          {{
            explanationExpanded
              ? t("gncLiveLab.momentExplanation.collapse")
              : t("gncLiveLab.momentExplanation.expand")
          }}
          <ChevronDown
            :size="12"
            :class="explanationExpanded ? 'rotate-180' : ''"
            class="transition-transform"
            aria-hidden="true"
          />
        </button>
      </div>

      <div
        v-show="explanationExpanded"
        id="gnc-moment-explanation-metrics"
        class="divide-y divide-line/35 border-t border-line/35"
      >
        <article
          v-for="metric in explanation.metrics"
          :key="metric.key"
          class="gnc-moment-context-row grid min-w-0 gap-x-2 gap-y-1 px-2.5 py-2"
          :data-explanation-metric="metric.key"
        >
          <div class="gnc-moment-context-heading min-w-0">
            <h6 class="text-[10px] font-medium text-text-secondary">
              {{ t(`gncLiveLab.momentMetricLabel.${metric.key}`) }}
            </h6>
            <p class="mt-0.5 text-[9px] leading-tight text-text-muted">
              {{
                t(
                  `gncLiveLab.momentExplanation.disclosure.${metric.disclosure}`,
                )
              }}
            </p>
          </div>

          <div
            class="gnc-moment-context-sequence grid min-w-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-1"
            :aria-label="sequenceAriaLabel(metric)"
            role="group"
          >
            <div class="min-w-0 text-center">
              <div
                class="font-mono text-[10px] tabular-nums text-text-tertiary"
              >
                {{ pointValue(metric.before, metric) }}
                <span class="text-[8px] text-text-muted">{{
                  metric.unit
                }}</span>
              </div>
              <div class="font-mono text-[8px] tabular-nums text-text-muted">
                {{ pointTime(metric.before) }}
              </div>
            </div>
            <span class="text-[9px] text-text-muted" aria-hidden="true">→</span>
            <div
              class="min-w-0 border-x border-accent/25 bg-accent/5 px-1 text-center"
            >
              <div class="font-mono text-[10px] tabular-nums text-accent">
                {{ pointValue(metric.pinned, metric) }}
                <span class="text-[8px] text-accent/70">{{ metric.unit }}</span>
              </div>
              <div class="font-mono text-[8px] tabular-nums text-accent/70">
                {{ pointTime(metric.pinned) }}
              </div>
            </div>
            <span class="text-[9px] text-text-muted" aria-hidden="true">→</span>
            <div class="min-w-0 text-center">
              <div
                class="font-mono text-[10px] tabular-nums text-text-tertiary"
              >
                {{ pointValue(metric.after, metric) }}
                <span class="text-[8px] text-text-muted">{{
                  metric.unit
                }}</span>
              </div>
              <div class="font-mono text-[8px] tabular-nums text-text-muted">
                {{ pointTime(metric.after) }}
              </div>
            </div>
          </div>

          <div class="gnc-moment-context-rate min-w-0">
            <p class="text-[9px] uppercase tracking-wide text-text-muted">
              {{ t("gncLiveLab.momentExplanation.localRate") }}
            </p>
            <p class="font-mono text-[10px] tabular-nums text-text-secondary">
              {{ formatSigned(metric.signedRatePerS, metric.decimals) }}
              <span
                v-if="metric.signedRatePerS !== null"
                class="text-text-muted"
              >
                {{ metric.unit }}/s
              </span>
            </p>
          </div>

          <button
            type="button"
            class="gnc-moment-context-action inline-flex h-7 items-center justify-center gap-1 whitespace-nowrap rounded border border-accent/45 px-2 text-[10px] text-accent transition-colors hover:bg-accent/10 focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
            :aria-label="
              t('gncLiveLab.momentExplanation.showEvidenceFor', {
                metric: t(`gncLiveLab.momentMetricLabel.${metric.key}`),
              })
            "
            :data-evidence-chart="metric.chartId"
            @click="emit('showEvidence', metric.chartId)"
          >
            <LocateFixed :size="11" :stroke-width="1.8" aria-hidden="true" />
            {{ t("gncLiveLab.momentExplanation.showEvidence") }}
          </button>

          <div
            class="gnc-moment-context-limit min-w-0"
            :data-limit-state="metric.limit.kind"
          >
            <p class="text-[9px] leading-tight text-text-tertiary">
              {{ limitText(metric.limit, metric) }}
              <span
                v-if="metric.limit.kind === 'configured'"
                class="text-text-muted"
              >
                · {{ t("gncLiveLab.momentExplanation.authoredLimitSource") }}
              </span>
            </p>
            <p
              v-if="peakText(metric.limit, metric)"
              class="mt-0.5 text-[9px] leading-tight text-text-muted"
            >
              {{ peakText(metric.limit, metric) }}
            </p>
            <p
              v-if="violationText(metric.limit)"
              class="mt-0.5 text-[9px] leading-tight text-text-secondary"
              data-testid="gnc-moment-backend-violation"
            >
              {{ violationText(metric.limit) }}
            </p>
          </div>
        </article>
      </div>
    </section>

    <div class="hidden overflow-x-auto sm:block" data-testid="gnc-moment-table">
      <table class="w-full min-w-[560px] table-fixed text-[10px]">
        <thead class="text-left uppercase tracking-wide text-text-muted">
          <tr class="border-b border-line/35">
            <th class="w-[30%] px-2.5 py-1 font-medium">
              {{ t("gncLiveLab.momentMetric") }}
            </th>
            <th class="px-2 py-1 text-right font-medium">
              {{ t("gncLiveLab.legendCurrent") }}
            </th>
            <th class="px-2 py-1 text-right font-medium">
              {{ t("gncLiveLab.resultsReference") }}
            </th>
            <th class="px-2 py-1 text-right font-medium">
              {{ t("gncLiveLab.resultsDelta") }}
            </th>
            <th class="w-[12%] px-2 py-1 text-right font-medium">
              {{ t("gncLiveLab.momentUnit") }}
            </th>
          </tr>
        </thead>
        <tbody class="font-mono tabular-nums text-text-secondary">
          <tr
            v-for="row in snapshot.rows"
            :key="row.key"
            class="border-b border-line/25 last:border-b-0"
            :data-moment-metric="row.key"
          >
            <th
              class="px-2.5 py-1 text-left font-sans font-normal text-text-muted"
            >
              {{ t(`gncLiveLab.momentMetricLabel.${row.key}`) }}
            </th>
            <td class="px-2 py-1 text-right">
              {{ formatValue(row.current, row.decimals) }}
            </td>
            <td class="px-2 py-1 text-right text-text-tertiary">
              {{ formatValue(row.reference, row.decimals) }}
            </td>
            <td class="px-2 py-1 text-right text-text-primary">
              {{ formatDelta(row.delta, row.decimals) }}
            </td>
            <td class="px-2 py-1 text-right text-text-muted">
              {{ row.unit }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div
      class="divide-y divide-line/35 sm:hidden"
      data-testid="gnc-moment-stacked"
    >
      <article
        v-for="row in snapshot.rows"
        :key="row.key"
        class="px-2.5 py-2"
        :data-mobile-moment-metric="row.key"
      >
        <h5 class="mb-1.5 text-[10px] font-medium text-text-secondary">
          {{ t(`gncLiveLab.momentMetricLabel.${row.key}`) }}
        </h5>
        <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5">
          <div class="min-w-0">
            <dt class="text-[9px] uppercase tracking-wide text-text-muted">
              {{ t("gncLiveLab.legendCurrent") }}
            </dt>
            <dd class="font-mono text-[10px] tabular-nums text-text-secondary">
              {{ formatValue(row.current, row.decimals) }}
            </dd>
          </div>
          <div class="min-w-0">
            <dt class="text-[9px] uppercase tracking-wide text-text-muted">
              {{ t("gncLiveLab.resultsReference") }}
            </dt>
            <dd class="font-mono text-[10px] tabular-nums text-text-tertiary">
              {{ formatValue(row.reference, row.decimals) }}
            </dd>
          </div>
          <div class="min-w-0">
            <dt class="text-[9px] uppercase tracking-wide text-text-muted">
              {{ t("gncLiveLab.resultsDelta") }}
            </dt>
            <dd
              class="font-mono text-[10px] tabular-nums text-text-primary"
              data-mobile-moment-delta
            >
              {{ formatDelta(row.delta, row.decimals) }}
            </dd>
          </div>
          <div class="min-w-0">
            <dt class="text-[9px] uppercase tracking-wide text-text-muted">
              {{ t("gncLiveLab.momentUnit") }}
            </dt>
            <dd class="font-mono text-[10px] text-text-muted">
              {{ row.unit }}
            </dd>
          </div>
        </dl>
      </article>
    </div>

    <p
      class="border-t border-line/35 px-2.5 py-1 font-mono text-[9px] tabular-nums text-text-muted"
      data-testid="gnc-moment-provenance"
    >
      {{ t("gncLiveLab.momentNearestSamples") }} ·
      {{ t("gncLiveLab.legendCurrent") }}
      {{ formatSampleTime(snapshot.currentSampleTimeS) }} ·
      {{ t("gncLiveLab.resultsReference") }}
      {{ formatSampleTime(snapshot.referenceSampleTimeS) }}
    </p>
  </section>
</template>

<style scoped>
.gnc-moment-context-container {
  container-type: inline-size;
}

/*
 * Compact is the safe base: the 350 px analysis dock exists beside a wide
 * viewport, so viewport breakpoints cannot describe the available row width.
 */
.gnc-moment-context-row {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
}

.gnc-moment-context-heading,
.gnc-moment-context-sequence,
.gnc-moment-context-limit {
  grid-column: 1 / -1;
}

.gnc-moment-context-rate {
  grid-column: 1;
}

.gnc-moment-context-action {
  grid-column: 2;
}

/* Wide document/focus surfaces opt in only when this inspector is wide. */
@container (min-width: 620px) {
  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-row {
    grid-template-columns:
      minmax(7rem, 0.75fr) minmax(15rem, 1.6fr) minmax(7rem, 0.8fr)
      auto;
  }

  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-heading,
  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-sequence,
  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-rate,
  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-action {
    grid-column: auto;
  }

  .gnc-moment-context-container[data-explanation-layout="responsive"]
    .gnc-moment-context-limit {
    grid-column: 2 / -1;
  }
}
</style>
