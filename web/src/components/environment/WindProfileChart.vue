<script setup lang="ts">
import { computed } from "vue";
import {
  projectWindLayers,
  type WindProfileLayerValue,
} from "@/lib/windProfile";

const props = defineProps<{
  layers: readonly WindProfileLayerValue[];
  selectedIndex: number;
  title: string;
  layersLabel: string;
  altitudeLabel: string;
  speedLabel: string;
  headingLabel: string;
  fromLabel: string;
  towardLabel: string;
  calmLabel: string;
  chartAriaLabel: string;
  layerAriaLabels: readonly string[];
}>();

const emit = defineEmits<{
  select: [index: number];
}>();

const VIEW_W = 760;
const VIEW_H = 360;
const PLOT = Object.freeze({ left: 70, right: 34, top: 22, bottom: 50 });
const PLOT_W = VIEW_W - PLOT.left - PLOT.right;
const PLOT_H = VIEW_H - PLOT.top - PLOT.bottom;
const PLOT_BOTTOM = VIEW_H - PLOT.bottom;

interface ProjectedLayer extends WindProfileLayerValue {
  originalIndex: number;
  x: number;
  y: number;
  fromHeading: number;
  towardHeading: number;
  fromCardinal: string;
  towardCardinal: string;
  arrowLength: number;
}

function finiteOrZero(value: number): number {
  return Number.isFinite(value) ? value : 0;
}

function nonNegative(value: number): number {
  return Math.max(0, finiteOrZero(value));
}

function paddedUpperBound(maxValue: number, minimum: number): number {
  const target = Math.max(minimum, nonNegative(maxValue) * 1.12);
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(1, target)));
  const normalized = target / magnitude;
  const nice = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
  return nice * magnitude;
}

const safeLayers = computed(() =>
  projectWindLayers(props.layers).map((layer) => ({
    originalIndex: layer.originalIndex,
    altitude_m: layer.altitude_m,
    speed_mps: layer.speed_mps,
    heading_deg: layer.from_deg,
    fromHeading: layer.from_deg,
    towardHeading: layer.toward_deg,
    fromCardinal: layer.from_cardinal,
    towardCardinal: layer.toward_cardinal,
  })),
);

const altitudeMax = computed(() =>
  paddedUpperBound(
    Math.max(0, ...safeLayers.value.map((layer) => layer.altitude_m)),
    1000,
  ),
);

const speedMax = computed(() =>
  paddedUpperBound(
    Math.max(0, ...safeLayers.value.map((layer) => layer.speed_mps)),
    10,
  ),
);

function xFor(speedMps: number): number {
  return PLOT.left + (speedMps / speedMax.value) * PLOT_W;
}

function yFor(altitudeM: number): number {
  return PLOT_BOTTOM - (altitudeM / altitudeMax.value) * PLOT_H;
}

const projectedLayers = computed<ProjectedLayer[]>(() =>
  safeLayers.value
    .map((layer) => ({
      ...layer,
      x: xFor(layer.speed_mps),
      y: yFor(layer.altitude_m),
      arrowLength: 11 + (layer.speed_mps / speedMax.value) * 23,
    }))
    .sort(
      (a, b) =>
        a.altitude_m - b.altitude_m || a.originalIndex - b.originalIndex,
    ),
);

const curvePath = computed(() =>
  projectedLayers.value
    .map(
      (layer, index) =>
        `${index === 0 ? "M" : "L"} ${layer.x.toFixed(3)} ${layer.y.toFixed(3)}`,
    )
    .join(" "),
);

const selectedLayer = computed(() =>
  projectedLayers.value.find(
    (layer) => layer.originalIndex === props.selectedIndex,
  ) ?? projectedLayers.value[0] ?? null,
);

const yGrid = computed(() =>
  [0, 0.25, 0.5, 0.75, 1].map((ratio) => ({
    y: PLOT_BOTTOM - ratio * PLOT_H,
    value: altitudeMax.value * ratio,
  })),
);

const xGrid = computed(() =>
  [0, 0.25, 0.5, 0.75, 1].map((ratio) => ({
    x: PLOT.left + ratio * PLOT_W,
    value: speedMax.value * ratio,
  })),
);

function formatExact(value: number): string {
  const safe = finiteOrZero(value);
  return Number.isInteger(safe) ? safe.toFixed(0) : String(safe);
}

function formatAltitudeAxis(value: number): string {
  if (value >= 1000) {
    const km = value / 1000;
    return `${Number.isInteger(km) ? km.toFixed(0) : km.toFixed(1)}k`;
  }
  return value.toFixed(0);
}

function layerAriaLabel(layer: ProjectedLayer): string {
  const supplied = props.layerAriaLabels[layer.originalIndex] ?? `Layer ${layer.originalIndex + 1}`;
  if (layer.speed_mps === 0) {
    return `${supplied}; ${formatExact(layer.altitude_m)} m; 0 m/s; ${props.calmLabel}`;
  }
  return `${supplied}; ${formatExact(layer.altitude_m)} m; ${formatExact(layer.speed_mps)} m/s; ${props.fromLabel} ${formatExact(layer.fromHeading)}° ${layer.fromCardinal}; ${props.towardLabel} ${formatExact(layer.towardHeading)}° ${layer.towardCardinal}`;
}

function selectLayer(index: number): void {
  emit("select", index);
}

function onLayerKeydown(event: KeyboardEvent, index: number): void {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  selectLayer(index);
}
</script>

<template>
  <section
    class="wind-profile-instrument overflow-hidden rounded-lg border border-line/90 bg-[#070b0e] shadow-[inset_0_1px_0_rgba(255,255,255,0.04),0_16px_38px_rgba(0,0,0,0.28)]"
    data-testid="wind-profile-chart"
  >
    <header
      class="flex flex-wrap items-start justify-between gap-3 border-b border-line/70 bg-graphite-panel/45 px-4 py-3"
    >
      <div class="min-w-0">
        <div class="text-2xs font-medium uppercase tracking-[0.14em] text-accent">
          {{ title }}
        </div>
        <div class="mt-1 font-mono text-3xs text-text-muted">
          {{ layersLabel }}
        </div>
      </div>

      <div
        v-if="selectedLayer"
        class="grid w-full grid-cols-2 gap-x-4 gap-y-2 rounded-md border border-accent/25 bg-accent/[0.045] px-3 py-2 font-mono sm:w-auto sm:grid-cols-3 sm:gap-y-1"
        data-testid="wind-profile-selected-readout"
      >
        <div>
          <div class="text-[9px] uppercase tracking-wider text-text-muted">
            {{ altitudeLabel }}
          </div>
          <div class="text-xs tabular-nums text-text-primary">
            {{ formatExact(selectedLayer.altitude_m) }}
            <span class="text-[9px] text-text-muted">m</span>
          </div>
        </div>
        <div>
          <div class="text-[9px] uppercase tracking-wider text-text-muted">
            {{ speedLabel }}
          </div>
          <div class="text-xs tabular-nums text-text-primary">
            {{ formatExact(selectedLayer.speed_mps) }}
            <span class="text-[9px] text-text-muted">m/s</span>
          </div>
        </div>
        <div class="col-span-2 min-w-0 sm:col-span-1">
          <div class="text-[9px] uppercase tracking-wider text-text-muted">
            {{ headingLabel }}
          </div>
          <div class="whitespace-nowrap text-xs tabular-nums text-accent">
            <template v-if="selectedLayer.speed_mps === 0">
              {{ calmLabel }}
            </template>
            <template v-else>
              <span class="text-[9px] text-text-muted">{{ fromLabel }}</span>
              {{ formatExact(selectedLayer.fromHeading) }}°
              <span class="text-[9px]">{{ selectedLayer.fromCardinal }}</span>
              <span class="text-text-muted">→</span>
              <span class="text-[9px] text-text-muted">{{ towardLabel }}</span>
              {{ formatExact(selectedLayer.towardHeading) }}°
              <span class="text-[9px]">{{ selectedLayer.towardCardinal }}</span>
            </template>
          </div>
        </div>
      </div>
    </header>

    <div class="px-2 pb-2 pt-1 sm:px-3 sm:pb-3">
      <svg
        :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
        class="block h-auto min-h-[250px] w-full"
        role="img"
        :aria-label="chartAriaLabel"
        data-testid="wind-profile-svg"
      >
        <defs>
          <linearGradient
            id="wind-profile-curve-glow"
            x1="0"
            x2="1"
          >
            <stop
              offset="0"
              stop-color="#4dd0e1"
              stop-opacity="0.35"
            />
            <stop
              offset="1"
              stop-color="#67e8f9"
              stop-opacity="0.95"
            />
          </linearGradient>
          <filter
            id="wind-profile-selected-glow"
            x="-100%"
            y="-100%"
            width="300%"
            height="300%"
          >
            <feGaussianBlur
              stdDeviation="3"
              result="blur"
            />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        <g aria-hidden="true">
          <g
            v-for="tick in yGrid"
            :key="`y-${tick.value}`"
          >
            <line
              :x1="PLOT.left"
              :x2="VIEW_W - PLOT.right"
              :y1="tick.y"
              :y2="tick.y"
              stroke="#243039"
              stroke-width="1"
              stroke-dasharray="3 7"
            />
            <text
              :x="PLOT.left - 10"
              :y="tick.y + 4"
              fill="#788892"
              font-size="11"
              font-family="ui-monospace, monospace"
              text-anchor="end"
            >
              {{ formatAltitudeAxis(tick.value) }}
            </text>
          </g>

          <g
            v-for="tick in xGrid"
            :key="`x-${tick.value}`"
          >
            <line
              :x1="tick.x"
              :x2="tick.x"
              :y1="PLOT.top"
              :y2="PLOT_BOTTOM"
              stroke="#18242b"
              stroke-width="1"
            />
            <text
              :x="tick.x"
              :y="PLOT_BOTTOM + 24"
              fill="#788892"
              font-size="11"
              font-family="ui-monospace, monospace"
              text-anchor="middle"
            >
              {{ tick.value.toFixed(tick.value < 10 && tick.value % 1 !== 0 ? 1 : 0) }}
            </text>
          </g>

          <text
            :x="PLOT.left + PLOT_W / 2"
            :y="VIEW_H - 9"
            fill="#8999a3"
            font-size="11"
            font-family="ui-monospace, monospace"
            text-anchor="middle"
          >
            {{ speedLabel }} · m/s
          </text>
          <text
            x="15"
            :y="PLOT.top + PLOT_H / 2"
            fill="#8999a3"
            font-size="11"
            font-family="ui-monospace, monospace"
            text-anchor="middle"
            :transform="`rotate(-90 15 ${PLOT.top + PLOT_H / 2})`"
          >
            {{ altitudeLabel }} · m
          </text>
        </g>

        <path
          v-if="curvePath"
          :d="curvePath"
          fill="none"
          stroke="url(#wind-profile-curve-glow)"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          vector-effect="non-scaling-stroke"
          data-testid="wind-profile-curve"
        />

        <g
          v-for="layer in projectedLayers"
          :key="layer.originalIndex"
          class="wind-profile-layer cursor-pointer outline-none"
          :class="{ 'is-selected': layer.originalIndex === selectedIndex }"
          :transform="`translate(${layer.x.toFixed(3)} ${layer.y.toFixed(3)})`"
          role="button"
          tabindex="0"
          :aria-label="layerAriaLabel(layer)"
          :aria-pressed="layer.originalIndex === selectedIndex"
          :data-layer-index="layer.originalIndex"
          :data-plot-x="layer.x.toFixed(3)"
          :data-plot-y="layer.y.toFixed(3)"
          @mouseenter="selectLayer(layer.originalIndex)"
          @focus="selectLayer(layer.originalIndex)"
          @click="selectLayer(layer.originalIndex)"
          @keydown="onLayerKeydown($event, layer.originalIndex)"
        >
          <circle
            v-if="layer.originalIndex === selectedIndex"
            r="11"
            fill="none"
            stroke="#67e8f9"
            stroke-width="2"
            stroke-dasharray="2 3"
            filter="url(#wind-profile-selected-glow)"
            vector-effect="non-scaling-stroke"
          />
          <circle
            r="4.5"
            fill="#091216"
            :stroke="layer.originalIndex === selectedIndex ? '#a5f3fc' : '#4dd0e1'"
            :stroke-width="layer.originalIndex === selectedIndex ? 3 : 1.5"
            vector-effect="non-scaling-stroke"
          />

          <g
            class="wind-profile-arrow"
            :transform="`rotate(${layer.towardHeading})`"
            :data-arrow-heading="layer.towardHeading"
            :data-from-heading="layer.fromHeading"
            :data-arrow-length="layer.arrowLength.toFixed(3)"
            aria-hidden="true"
          >
            <line
              x1="0"
              y1="7"
              x2="0"
              :y2="-layer.arrowLength"
              :stroke="layer.originalIndex === selectedIndex ? '#a5f3fc' : '#4dd0e1'"
              :stroke-width="layer.originalIndex === selectedIndex ? 2.5 : 1.6"
              stroke-linecap="round"
              vector-effect="non-scaling-stroke"
            />
            <path
              :d="`M -4 ${-layer.arrowLength + 6} L 0 ${-layer.arrowLength} L 4 ${-layer.arrowLength + 6}`"
              fill="none"
              :stroke="layer.originalIndex === selectedIndex ? '#a5f3fc' : '#4dd0e1'"
              :stroke-width="layer.originalIndex === selectedIndex ? 2.5 : 1.6"
              stroke-linecap="round"
              stroke-linejoin="round"
              vector-effect="non-scaling-stroke"
            />
          </g>
        </g>
      </svg>
    </div>
  </section>
</template>

<style scoped>
.wind-profile-layer,
.wind-profile-layer circle,
.wind-profile-arrow {
  transition:
    transform 180ms ease,
    stroke 140ms ease,
    stroke-width 140ms ease,
    opacity 140ms ease;
}

.wind-profile-layer:focus-visible circle:first-of-type {
  stroke: #ffffff;
  stroke-dasharray: none;
}

.wind-profile-layer:hover:not(.is-selected) {
  opacity: 0.86;
}

@media (prefers-reduced-motion: reduce) {
  .wind-profile-layer,
  .wind-profile-layer circle,
  .wind-profile-arrow {
    transition: none;
  }
}
</style>
