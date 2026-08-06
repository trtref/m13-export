<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 8 -- shared synchronized preview orchestrator.

import { computed, ref, useSlots, watch } from "vue";
import {
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Film,
  LineChart,
  Map as MapIcon,
} from "lucide-vue-next";

import PreviewCharts from "./PreviewCharts.vue";
import PreviewLauncherReleaseOverlay from "./PreviewLauncherReleaseOverlay.vue";
import PreviewMap from "./PreviewMap.vue";
import PreviewPlayControls from "./PreviewPlayControls.vue";
import type { TrajectorySource } from "@/lib/preview/trajectoryTypes";

export type PreviewMultiViewPane = "cinematic" | "charts" | "map";
type PreviewChartSet = "trajectory" | "flight";

interface Props {
  source: TrajectorySource | null;
  currentTimeS: number;
  isPlaying: boolean;
  playSpeed: number;
  canPlay?: boolean;
  waitingForRange?: boolean;
  stepS?: number;
  initialView?: PreviewMultiViewPane;
  analysisOpen?: boolean;
  analysisToggleLabel?: string;
  analysisCloseLabel?: string;
  foregroundMinHeight?: string;
  chartHeight?: number;
  mapHeight?: string;
  compact?: boolean;
  showTransport?: boolean;
  showChartsPane?: boolean;
  showMiniCharts?: boolean;
  miniChartsCollapsible?: boolean;
  miniChartsCollapseLabel?: string;
  miniChartsExpandLabel?: string;
  miniChartsHeight?: number;
  showMapTargetAccuracyReadout?: boolean;
  decisionDockActive?: boolean;
  chartSet?: PreviewChartSet;
  immersive?: boolean;
  immersiveHeight?: string;
}

const props = withDefaults(defineProps<Props>(), {
  canPlay: true,
  waitingForRange: false,
  stepS: 0.01,
  initialView: "cinematic",
  analysisOpen: true,
  analysisToggleLabel: "Inspect trajectory",
  analysisCloseLabel: "Hide trajectory",
  foregroundMinHeight: "420px",
  chartHeight: 168,
  mapHeight: "420px",
  compact: false,
  showTransport: true,
  showChartsPane: true,
  showMiniCharts: false,
  miniChartsCollapsible: false,
  miniChartsCollapseLabel: "Hide flight telemetry charts",
  miniChartsExpandLabel: "Show flight telemetry charts",
  miniChartsHeight: 72,
  showMapTargetAccuracyReadout: true,
  decisionDockActive: true,
  chartSet: "trajectory",
  immersive: false,
  immersiveHeight: "calc(100vh - 96px)",
});

const emit = defineEmits<{
  (e: "toggle-play"): void;
  (e: "reset"): void;
  (e: "seek", t_s: number): void;
  (e: "seek-fraction", fraction: number): void;
  (e: "speed-change", speed: number): void;
  (e: "view-change", view: PreviewMultiViewPane): void;
  (e: "pop-out", view: PreviewMultiViewPane): void;
  (e: "analysis-toggle"): void;
}>();

const slots = useSlots();
const hasDecisionDock = computed(
  () => props.decisionDockActive && Boolean(slots.decisionDock),
);

const allPanes = [
  { id: "cinematic", label: "Cinema", icon: Film },
  { id: "charts", label: "Charts", icon: LineChart },
  { id: "map", label: "Map", icon: MapIcon },
] as const;
const panes = computed(() =>
  allPanes.filter((pane) => pane.id !== "charts" || props.showChartsPane),
);

const activeView = ref<PreviewMultiViewPane>(
  props.analysisOpen &&
    (props.initialView !== "charts" || props.showChartsPane)
    ? props.initialView
    : "cinematic",
);
const miniChartsCollapsed = ref(false);
const miniChartsPanelId = "preview-mini-charts-panel";

watch(
  () => props.initialView,
  (next) => {
    if (!props.analysisOpen) return;
    activeView.value =
      next === "charts" && !props.showChartsPane ? "cinematic" : next;
  },
);

watch(
  () => props.showChartsPane,
  (showChartsPane) => {
    if (!showChartsPane && activeView.value === "charts") {
      activeView.value = "cinematic";
      emit("view-change", "cinematic");
    }
  },
);

watch(
  () => props.analysisOpen,
  (open) => {
    if (!open && activeView.value !== "cinematic") {
      activeView.value = "cinematic";
      emit("view-change", "cinematic");
    }
  },
);

const timeRange = computed(
  () => props.source?.timeRange ?? { start_s: 0, end_s: 0 },
);
const canUseTransport = computed(() => props.canPlay && props.source !== null);
const sourceLabel = computed(
  () => props.source?.label ?? "No trajectory source",
);
const activeMapHeight = computed(() =>
  props.immersive ? "100%" : props.mapHeight,
);
const usesInFrameTransport = computed(
  () => props.immersive && !props.showTransport,
);
const showsMiniCharts = computed(
  () =>
    props.showMiniCharts &&
    props.source !== null &&
    activeView.value !== "charts",
);
const miniChartsAreCollapsed = computed(
  () => props.miniChartsCollapsible && miniChartsCollapsed.value,
);

function selectView(view: PreviewMultiViewPane): void {
  if (!props.analysisOpen && view !== "cinematic") return;
  if (view === "charts" && !props.showChartsPane) return;
  if (activeView.value === view) return;
  activeView.value = view;
  emit("view-change", view);
}

function toggleAnalysis(): void {
  if (!props.analysisOpen) {
    const analysisView: PreviewMultiViewPane = props.showChartsPane
      ? "charts"
      : "map";
    activeView.value = analysisView;
    emit("view-change", analysisView);
  } else if (activeView.value !== "cinematic") {
    activeView.value = "cinematic";
    emit("view-change", "cinematic");
  }
  emit("analysis-toggle");
}

function collapseMiniCharts(): void {
  if (!props.miniChartsCollapsible) return;
  miniChartsCollapsed.value = true;
}

function expandMiniCharts(): void {
  miniChartsCollapsed.value = false;
}
</script>

<template>
  <section
    class="preview-multiview overflow-hidden"
    :class="[
      props.compact ? 'preview-multiview--compact' : '',
      props.immersive
        ? 'rounded-none border-0 bg-transparent'
        : 'rounded-lg border border-line bg-graphite-surface/70',
    ]"
    data-testid="preview-multiview"
    :data-active-view="activeView"
    :data-compact="props.compact ? 'true' : 'false'"
    :data-has-decision-dock="hasDecisionDock ? 'true' : 'false'"
    :style="props.immersive ? { height: props.immersiveHeight } : undefined"
  >
    <div
      class="grid"
      :class="[
        props.immersive
          ? 'h-full min-h-0 gap-0 border-0 bg-transparent p-0'
          : 'gap-3 p-3',
        hasDecisionDock ? 'grid-rows-[auto_minmax(0,1fr)]' : '',
      ]"
      :style="{
        minHeight: props.immersive
          ? props.immersiveHeight
          : props.foregroundMinHeight,
        height: props.immersive ? props.immersiveHeight : undefined,
        maxHeight:
          props.compact && activeView !== 'cinematic' ? '520px' : undefined,
      }"
      data-testid="preview-foreground"
      :data-view="activeView"
      :data-immersive="props.immersive ? 'true' : 'false'"
    >
      <div
        v-if="hasDecisionDock"
        class="relative z-40 min-w-0 border-b border-line/70 bg-graphite-deeper/95 p-2"
        data-testid="preview-decision-dock"
      >
        <slot
          name="decisionDock"
          :active-view="activeView"
          :compact="props.compact"
          :immersive="props.immersive"
        />
      </div>

      <section
        class="relative min-w-0"
        :class="[
          props.immersive
            ? 'rounded-none border-0 bg-transparent'
            : 'rounded-lg border border-line/80 bg-graphite-deeper/35',
          props.compact && activeView !== 'cinematic'
            ? 'overflow-y-auto overscroll-contain'
            : 'overflow-hidden',
        ]"
        :style="{
          minHeight: props.immersive
            ? hasDecisionDock
              ? '0'
              : props.immersiveHeight
            : props.foregroundMinHeight,
          height: props.immersive
            ? hasDecisionDock
              ? '100%'
              : props.immersiveHeight
            : undefined,
          maxHeight:
            props.compact && activeView !== 'cinematic' ? '520px' : undefined,
        }"
        data-testid="preview-canvas-surface"
      >
        <header
          class="pointer-events-none absolute top-2 z-30 flex flex-wrap gap-2"
          :class="
            props.immersive
              ? 'left-2 w-auto items-start'
              : 'left-2 right-14 items-center justify-between rounded-md border border-white/10 bg-graphite/80 px-2 py-2 shadow-lg backdrop-blur-md'
          "
          data-testid="preview-overlay-toolbar"
        >
          <div
            v-if="props.analysisOpen"
            class="pointer-events-auto flex min-h-8 items-center gap-1 rounded-md border border-white/10 p-1 backdrop-blur-md"
            :class="
              props.immersive
                ? 'bg-graphite/75 shadow-sm'
                : 'bg-graphite-deeper/55'
            "
            role="tablist"
            aria-label="Preview views"
            data-testid="preview-view-switcher"
          >
            <button
              v-for="pane in panes"
              :key="pane.id"
              type="button"
              class="inline-flex h-6 items-center gap-1.5 rounded-md px-2 text-2xs transition-colors"
              :class="
                activeView === pane.id
                  ? 'bg-accent/[0.18] text-accent ring-1 ring-accent/45'
                  : 'text-text-muted hover:bg-white/[0.06] hover:text-text-primary'
              "
              role="tab"
              :aria-selected="activeView === pane.id"
              :data-testid="`preview-view-tab-${pane.id}`"
              @click="selectView(pane.id)"
            >
              <component
                :is="pane.icon"
                :size="12"
                :stroke-width="1.8"
                aria-hidden="true"
              />
              <span>{{ pane.label }}</span>
            </button>
          </div>
          <div
            v-else
            class="pointer-events-auto inline-flex min-h-8 items-center gap-1.5 rounded-md border border-accent/35 bg-accent/[0.10] px-3 font-mono text-2xs text-accent backdrop-blur-md"
            data-testid="preview-focus-label"
          >
            <Film :size="12" :stroke-width="1.8" aria-hidden="true" />
            <span>Cinema</span>
          </div>

          <button
            v-if="props.immersive && !props.analysisOpen"
            type="button"
            class="pointer-events-auto inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-white/10 bg-graphite/75 px-2 font-mono text-2xs text-text-secondary backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent"
            data-testid="preview-analysis-toggle"
            :aria-expanded="props.analysisOpen"
            @click="toggleAnalysis"
          >
            <LineChart :size="12" :stroke-width="1.8" aria-hidden="true" />
            <span>{{ props.analysisToggleLabel }}</span>
          </button>

          <div
            v-if="!props.immersive"
            class="pointer-events-auto flex min-w-0 items-center gap-2"
          >
            <span
              class="hidden truncate font-mono text-2xs text-text-tertiary md:block"
              data-testid="preview-source-label"
            >
              {{ sourceLabel }}
            </span>
            <button
              type="button"
              class="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-white/10 bg-graphite-deeper/55 px-2 font-mono text-2xs text-text-secondary transition-colors hover:border-accent/50 hover:text-accent"
              data-testid="preview-analysis-toggle"
              :aria-expanded="props.analysisOpen"
              @click="toggleAnalysis"
            >
              <LineChart :size="12" :stroke-width="1.8" aria-hidden="true" />
              <span>
                {{
                  props.analysisOpen
                    ? props.analysisCloseLabel
                    : props.analysisToggleLabel
                }}
              </span>
            </button>
            <button
              type="button"
              class="grid h-7 w-7 shrink-0 place-items-center rounded-full border border-white/10 bg-graphite-deeper/55 text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
              data-testid="preview-popout"
              aria-label="Pop out active preview view"
              title="Pop out active preview view"
              @click="emit('pop-out', activeView)"
            >
              <ExternalLink :size="12" :stroke-width="1.8" aria-hidden="true" />
            </button>
          </div>
        </header>

        <div :class="activeView === 'cinematic' ? '' : 'h-full min-h-0 pt-14'">
          <slot
            v-if="activeView === 'cinematic'"
            name="cinematic"
            :active="true"
            :compact="props.compact"
          >
            <div
              class="grid min-h-[420px] place-items-center text-2xs text-text-muted"
              data-testid="preview-cinematic-empty"
            >
              No cinematic renderer
            </div>
          </slot>

          <PreviewCharts
            v-else-if="activeView === 'charts'"
            :source="props.source"
            :current-time-s="props.currentTimeS"
            :height="props.chartHeight"
            :compact="props.compact"
            :chart-set="props.chartSet"
          />

          <PreviewMap
            v-else
            :source="props.source"
            :current-time-s="props.currentTimeS"
            :height="activeMapHeight"
            :compact="props.compact"
            :show-target-accuracy-readout="props.showMapTargetAccuracyReadout"
          />
        </div>

        <div
          v-if="showsMiniCharts"
          :id="miniChartsPanelId"
          class="preview-mini-charts-panel pointer-events-none absolute left-3 right-3 top-14 z-20 transform-gpu transition-[transform,opacity,visibility] duration-200 ease-out motion-reduce:transition-none sm:left-auto sm:right-4 sm:top-16 sm:w-[min(420px,38vw)]"
          :class="[
            props.miniChartsCollapsible
              ? 'preview-mini-charts-panel--collapsible'
              : '',
            miniChartsAreCollapsed
              ? 'invisible translate-x-[calc(100%+1rem)] opacity-0'
              : 'visible translate-x-0 opacity-100',
          ]"
          data-testid="preview-mini-charts-shell"
          :data-view="activeView"
          :data-collapsed="miniChartsAreCollapsed ? 'true' : 'false'"
          :aria-hidden="miniChartsAreCollapsed ? 'true' : undefined"
        >
          <PreviewCharts
            class="pointer-events-auto"
            :source="props.source"
            :current-time-s="props.currentTimeS"
            :height="props.miniChartsHeight"
            :compact="true"
            variant="mini"
            :chart-set="props.chartSet"
          />
          <button
            v-if="props.miniChartsCollapsible"
            type="button"
            class="pointer-events-auto absolute right-1.5 top-1.5 z-10 grid h-7 w-7 place-items-center rounded-md border border-white/10 bg-graphite text-text-secondary shadow-sm transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:ring-offset-1 focus-visible:ring-offset-graphite"
            data-testid="preview-mini-charts-collapse"
            :aria-expanded="true"
            :aria-controls="miniChartsPanelId"
            :aria-label="props.miniChartsCollapseLabel"
            :title="props.miniChartsCollapseLabel"
            @click="collapseMiniCharts"
          >
            <ChevronRight
              :size="14"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
        </div>

        <button
          v-if="showsMiniCharts && miniChartsAreCollapsed"
          type="button"
          class="absolute right-0 top-20 z-20 flex h-20 w-8 flex-col items-center justify-center gap-1 rounded-l-md border-y border-l border-white/10 bg-graphite/90 text-text-secondary shadow-lg backdrop-blur-md transition-colors hover:border-accent/50 hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/70"
          data-testid="preview-mini-charts-restore"
          :aria-expanded="false"
          :aria-controls="miniChartsPanelId"
          :aria-label="props.miniChartsExpandLabel"
          :title="props.miniChartsExpandLabel"
          @click="expandMiniCharts"
        >
          <ChevronLeft
            :size="13"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          <LineChart
            :size="14"
            :stroke-width="1.8"
            aria-hidden="true"
          />
        </button>

        <PreviewLauncherReleaseOverlay
          v-if="activeView === 'cinematic'"
          :source="props.source"
          :current-time-s="props.currentTimeS"
        />

        <div
          v-if="$slots.sharedOverlay"
          class="pointer-events-none absolute inset-0 z-10"
          data-testid="preview-shared-overlay-shell"
        >
          <slot
            name="sharedOverlay"
            :active-view="activeView"
            :compact="props.compact"
            :immersive="props.immersive"
          />
        </div>

        <div
          v-if="usesInFrameTransport"
          class="pointer-events-none absolute bottom-4 left-1/2 z-30 w-[min(720px,86vw)] -translate-x-1/2"
          data-testid="preview-inframe-transport-shell"
        >
          <PreviewPlayControls
            class="pointer-events-auto flex flex-col gap-2 rounded-lg border border-white/10 bg-graphite/85 px-4 py-3 backdrop-blur-md"
            :current-time-s="props.currentTimeS"
            :start-s="timeRange.start_s"
            :end-s="timeRange.end_s"
            :is-playing="props.isPlaying"
            :play-speed="props.playSpeed"
            :can-play="canUseTransport"
            :waiting-for-range="props.waitingForRange"
            :step-s="props.stepS"
            @toggle-play="emit('toggle-play')"
            @reset="emit('reset')"
            @seek="(t_s) => emit('seek', t_s)"
            @seek-fraction="(fraction) => emit('seek-fraction', fraction)"
            @speed-change="(speed) => emit('speed-change', speed)"
          />
        </div>
      </section>
    </div>

    <div
      v-if="props.showTransport"
      class="border-t border-line p-3"
      data-testid="preview-transport-shell"
    >
      <PreviewPlayControls
        :current-time-s="props.currentTimeS"
        :start-s="timeRange.start_s"
        :end-s="timeRange.end_s"
        :is-playing="props.isPlaying"
        :play-speed="props.playSpeed"
        :can-play="canUseTransport"
        :waiting-for-range="props.waitingForRange"
        :step-s="props.stepS"
        @toggle-play="emit('toggle-play')"
        @reset="emit('reset')"
        @seek="(t_s) => emit('seek', t_s)"
        @seek-fraction="(fraction) => emit('seek-fraction', fraction)"
        @speed-change="(speed) => emit('speed-change', speed)"
      />
    </div>
  </section>
</template>

<style scoped>
.preview-mini-charts-panel--collapsible :deep(.preview-charts--mini > header) {
  padding-right: 2.75rem;
}
</style>
