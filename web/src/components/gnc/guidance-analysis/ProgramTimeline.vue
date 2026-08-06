<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN Phase C — program timeline chips.
 *
 * One chip per authored guidance segment. When a run exists, each chip
 * shows its measured activation window (from `guidanceProgramEffective`
 * or the legacy trace fallback — resolved upstream in
 * `useGuidanceTimeline`); otherwise the awaiting-run copy shows.
 */
import { computed } from "vue";
import { useI18n } from "@/i18n/useI18n";
import type { ResolvedSegment } from "@/composables/useGuidanceTimeline";

const { t } = useI18n();

const props = defineProps<{
  segments: ResolvedSegment[];
  selectedIndex: number;
  hasRun: boolean;
  runFailed: boolean;
  source: "authored" | "template" | "single_law_default" | null;
}>();

const emit = defineEmits<{ (e: "select", index: number): void }>();

const sourceLabel = computed(() => {
  switch (props.source) {
    case "authored":
      return t("gncGuidanceAnalysis.sourceAuthored");
    case "template":
      return t("gncGuidanceAnalysis.sourceTemplate");
    case "single_law_default":
      return t("gncGuidanceAnalysis.sourceSingleLaw");
    default:
      return "";
  }
});

function fmtS(v: number | null): string {
  return v === null ? "—" : `${v.toFixed(1)}s`;
}

function windowLabel(seg: ResolvedSegment): string {
  if (!props.hasRun) return "";
  if (!seg.activated) return t("gncGuidanceAnalysis.notReached");
  return `${fmtS(seg.tStart)} → ${fmtS(seg.tEnd)}`;
}
</script>

<template>
  <div data-testid="guidance-analysis-timeline">
    <div class="mb-1 flex items-center justify-between">
      <span
        class="text-3xs font-medium uppercase tracking-wider text-text-secondary"
      >
        {{ t("gncGuidanceAnalysis.timelineTitle") }}
      </span>
      <span
        v-if="sourceLabel"
        class="rounded bg-graphite-surface/60 px-1.5 py-0.5 text-[10px] text-text-secondary"
        data-testid="guidance-analysis-source"
      >
        {{ sourceLabel }}
      </span>
    </div>

    <p
      v-if="runFailed"
      class="mb-1.5 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200"
      data-testid="guidance-analysis-failed"
    >
      {{ t("gncGuidanceAnalysis.runFailed") }}
    </p>

    <div class="flex flex-wrap gap-1.5">
      <button
        v-for="seg in segments"
        :key="seg.index"
        type="button"
        class="rounded border px-2 py-1 text-left text-[11px] transition-colors"
        :class="
          seg.index === selectedIndex
            ? 'border-cyan-400/70 bg-cyan-500/10 text-cyan-100'
            : 'border-line/60 bg-graphite-surface/40 text-text-secondary hover:border-line'
        "
        :aria-label="
          t('gncGuidanceAnalysis.segmentChipAria', {
            n: seg.index + 1,
            law: seg.lawId,
          })
        "
        :aria-pressed="seg.index === selectedIndex"
        data-testid="guidance-analysis-segment-chip"
        @click="emit('select', seg.index)"
      >
        <span class="block font-medium text-text-primary">
          {{ seg.index + 1 }}. {{ seg.lawId }}
        </span>
        <span v-if="hasRun" class="block tabular-nums opacity-80">
          {{ windowLabel(seg) }}
        </span>
      </button>
    </div>

    <p
      v-if="!hasRun"
      class="mt-1.5 text-[11px] text-text-secondary"
      data-testid="guidance-analysis-awaiting-run"
    >
      {{ t("gncGuidanceAnalysis.awaitingRun") }}
    </p>
  </div>
</template>
