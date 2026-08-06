<script setup lang="ts">
/**
 * GUIDANCE_ANALYSIS_COLOCATION_PLAN (Rule #106) — Guidance Analysis
 * panel embedded in the GNC Live Lab design-tools rail.
 *
 * Context bridge (Rule #106 §context-bridge): the segments come from the
 * ACTIVE gnc draft's guidance program (`useGncStore`), the run data from
 * the Live Lab's `currentTrajectory` (`useGncLiveComparison`). Prefers
 * a provided `GUIDANCE_TIMELINE_KEY` (from GncFlowView) so all rail
 * consumers share one selection; falls back to its own composable when
 * mounted standalone.
 */
import { computed, inject } from "vue";
import { useI18n } from "@/i18n/useI18n";
import { useGncStore } from "@/stores/useGncStore";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import {
  GUIDANCE_TIMELINE_KEY,
  PN_FAMILY_LAW_IDS,
  useGuidanceTimeline,
  type UseGuidanceTimelineReturn,
} from "@/composables/useGuidanceTimeline";
import ImpactAnglePredictor from "@/components/guidance/ImpactAnglePredictor.vue";
import ProgramTimeline from "./guidance-analysis/ProgramTimeline.vue";
import PnSegmentView from "./guidance-analysis/PnSegmentView.vue";
import AltHoldSegmentView from "./guidance-analysis/AltHoldSegmentView.vue";
import PitchProgramSegmentView from "./guidance-analysis/PitchProgramSegmentView.vue";
import CruiseSegmentView from "./guidance-analysis/CruiseSegmentView.vue";
import GenericSegmentView from "./guidance-analysis/GenericSegmentView.vue";
import SegmentSummaryFooter from "./guidance-analysis/SegmentSummaryFooter.vue";

const { t } = useI18n();

const gnc = useGncStore();
const lab = useGncLiveComparison();

const injected = inject<UseGuidanceTimelineReturn | null>(
  GUIDANCE_TIMELINE_KEY,
  null,
);

const own: UseGuidanceTimelineReturn =
  injected ??
  useGuidanceTimeline(
    computed(() => gnc.draft.guidance?.program),
    computed(() => lab.currentTrajectory),
  );

const { timeline, selectedIndex, selectedSegment, select } = own;

const guidance = computed(() => gnc.draft.guidance);
const meta = computed(() => lab.currentTrajectory?.meta ?? null);
const missDistanceM = computed(() => {
  const v = meta.value?.missDistanceM;
  return typeof v === "number" && Number.isFinite(v) ? v : null;
});

const hasProgram = computed(() => timeline.value.segments.length > 0);
const hasTrace = computed(
  () => (lab.currentTrajectory?.gncTrace?.length ?? 0) > 0,
);

type ViewKind =
  | "pn"
  | "alt-hold"
  | "pitch-program"
  | "cruise"
  | "glide"
  | "impact-angle"
  | "generic";

const viewKind = computed<ViewKind>(() => {
  const law = selectedSegment.value?.lawId ?? "";
  if (PN_FAMILY_LAW_IDS.has(law)) return "pn";
  if (law === "boost-alt-hold") return "alt-hold";
  if (law === "pitch-program") return "pitch-program";
  if (law === "cruise") return "cruise";
  if (law === "glide") return "glide";
  if (law === "impact-angle") return "impact-angle";
  return "generic";
});
</script>

<template>
  <div class="space-y-3" data-testid="guidance-analysis-panel">
    <div>
      <h3 class="font-display text-sm font-semibold text-text-primary">
        {{ t("gncGuidanceAnalysis.title") }}
      </h3>
      <p class="text-[11px] text-text-secondary">
        {{ t("gncGuidanceAnalysis.lead") }}
      </p>
    </div>

    <p
      v-if="!hasProgram"
      class="rounded border border-line/60 bg-graphite-surface/40 px-2 py-1.5 text-[11px] text-text-secondary"
      data-testid="guidance-analysis-no-program"
    >
      {{ t("gncGuidanceAnalysis.noProgram") }}
    </p>

    <template v-else>
      <ProgramTimeline
        :segments="timeline.segments"
        :selected-index="selectedIndex"
        :has-run="timeline.hasRun"
        :run-failed="timeline.runFailed"
        :source="timeline.source"
        @select="select"
      />

      <template v-if="timeline.hasRun && selectedSegment">
        <p
          v-if="!hasTrace"
          class="text-[11px] text-text-secondary"
          data-testid="guidance-analysis-no-trace"
        >
          {{ t("gncGuidanceAnalysis.noTrace") }}
        </p>

        <p
          v-else-if="!selectedSegment.activated"
          class="text-[11px] text-text-secondary"
          data-testid="guidance-analysis-not-reached"
        >
          {{ t("gncGuidanceAnalysis.notReached") }} —
          {{ t("gncGuidanceAnalysis.segmentNoData") }}
        </p>

        <template v-else>
          <PnSegmentView
            v-if="viewKind === 'pn'"
            :segment="selectedSegment"
            :pn-gain="guidance?.pnGain ?? null"
            :accel-cmd-max="guidance?.accelCmdMax ?? null"
            :miss-distance-m="missDistanceM"
          />
          <AltHoldSegmentView
            v-else-if="viewKind === 'alt-hold'"
            :segment="selectedSegment"
            :target-altitude-m="guidance?.boostAltHoldAltitudeM ?? null"
          />
          <PitchProgramSegmentView
            v-else-if="viewKind === 'pitch-program'"
            :segment="selectedSegment"
          />
          <CruiseSegmentView
            v-else-if="viewKind === 'cruise' || viewKind === 'glide'"
            :segment="selectedSegment"
            :glide="viewKind === 'glide'"
            :cruise-altitude-m="guidance?.cruiseAltitudeM ?? null"
          />
          <!-- Relocated from the retired /guidance-dashboard route
               (Rule #106 — the what-if lives at the decision surface).
               Reference-only sliders; Rule #34 tags inside the widget. -->
          <div
            v-else-if="viewKind === 'impact-angle'"
            class="space-y-2"
            data-testid="impact-angle-segment-view"
          >
            <p class="text-[11px] text-text-secondary">
              {{ t("gncGuidanceAnalysis.impactAngleWhatIf") }}
            </p>
            <ImpactAnglePredictor />
          </div>
          <GenericSegmentView v-else :segment="selectedSegment" />
        </template>
      </template>

      <SegmentSummaryFooter
        v-if="timeline.hasRun"
        :timeline="timeline"
        :miss-distance-m="missDistanceM"
        :impact-event="meta?.impactEvent?.kind ?? null"
        :max-g="meta?.maxG ?? null"
      />
    </template>
  </div>
</template>
