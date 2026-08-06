<script setup lang="ts">
/**
 * ThrustCurveChart.vue - catalog thrust-curve visualizer.
 *
 * Backend-first boundary: this component does not compute propulsion
 * preview values or mutate the vehicle. It renders the already-authored
 * catalog CSV points fetched by `loadCatalogPropulsion`; authoritative
 * delta-v / burn / stack mass figures still come from
 * `/api/propulsion/preview`.
 *
 * @req SR-UX-PROP-COMPOSER-001 SR-DSN-CATALOG-PROP-001
 */
import { computed, ref } from "vue";

import type {
  ThrustCurveData,
  ThrustCurvePoint,
} from "@/composers/loadCatalogPropulsion";
import { t } from "@/i18n/useI18n";

const props = defineProps<{
  curve: ThrustCurveData | null;
  loading?: boolean;
  error?: string | null;
  sourceRef?: string | null;
  stageName?: string;
  title?: string;
}>();

const VIEW_W = 720;
const VIEW_H = 260;
const PLOT = {
  left: 54,
  right: 18,
  top: 18,
  bottom: 42,
};
const PLOT_W = VIEW_W - PLOT.left - PLOT.right;
const PLOT_H = VIEW_H - PLOT.top - PLOT.bottom;
const BASELINE_Y = VIEW_H - PLOT.bottom;

const svgEl = ref<SVGSVGElement | null>(null);
const hoverPoint = ref<ThrustCurvePoint | null>(null);

const points = computed(() =>
  (props.curve?.points ?? []).filter(
    (p) => Number.isFinite(p.t_s) && Number.isFinite(p.thrust_N),
  ),
);

const bounds = computed(() => {
  let minT = Number.POSITIVE_INFINITY;
  let maxT = Number.NEGATIVE_INFINITY;
  let maxThrust = 0;

  for (const p of points.value) {
    if (p.t_s < minT) minT = p.t_s;
    if (p.t_s > maxT) maxT = p.t_s;
    if (p.thrust_N > maxThrust) maxThrust = p.thrust_N;
  }

  if (!Number.isFinite(minT) || !Number.isFinite(maxT)) {
    minT = 0;
    maxT = 1;
  }
  if (maxT <= minT) maxT = minT + 1;
  if (maxThrust <= 0) maxThrust = 1;

  return { minT, maxT, maxThrust };
});

const plotReady = computed(
  () => !props.loading && !props.error && points.value.length >= 2,
);

function xFor(p: ThrustCurvePoint): number {
  const b = bounds.value;
  return PLOT.left + ((p.t_s - b.minT) / (b.maxT - b.minT)) * PLOT_W;
}

function yFor(p: ThrustCurvePoint): number {
  return (
    BASELINE_Y - (Math.max(0, p.thrust_N) / bounds.value.maxThrust) * PLOT_H
  );
}

function fmt(n: number | null | undefined, digits = 1): string {
  if (n == null || !Number.isFinite(n)) return "--";
  if (Math.abs(n) >= 100_000) return n.toExponential(2);
  return n.toFixed(digits);
}

const pathD = computed(() =>
  points.value
    .map(
      (p, i) => `${i === 0 ? "M" : "L"} ${fmt(xFor(p), 2)} ${fmt(yFor(p), 2)}`,
    )
    .join(" "),
);

const areaD = computed(() => {
  const ps = points.value;
  if (ps.length < 2 || !pathD.value) return "";
  const first = ps[0]!;
  const last = ps[ps.length - 1]!;
  return `${pathD.value} L ${fmt(xFor(last), 2)} ${fmt(BASELINE_Y, 2)} L ${fmt(xFor(first), 2)} ${fmt(BASELINE_Y, 2)} Z`;
});

const peakPoint = computed(() => {
  let best: ThrustCurvePoint | null = null;
  for (const p of points.value) {
    if (!best || p.thrust_N > best.thrust_N) best = p;
  }
  return best;
});

const averageY = computed(() => {
  const nominal = props.curve?.nominal_thrust_N;
  if (nominal == null || !Number.isFinite(nominal)) return null;
  return BASELINE_Y - (nominal / bounds.value.maxThrust) * PLOT_H;
});

const yGrid = computed(() =>
  [0, 0.25, 0.5, 0.75, 1].map((ratio) => ({
    y: PLOT.top + ratio * PLOT_H,
    value: bounds.value.maxThrust * (1 - ratio),
  })),
);

const xGrid = computed(() =>
  [0, 0.5, 1].map((ratio) => ({
    x: PLOT.left + ratio * PLOT_W,
    value: bounds.value.minT + ratio * (bounds.value.maxT - bounds.value.minT),
  })),
);

function nearestPoint(targetT: number): ThrustCurvePoint | null {
  const ps = points.value;
  if (ps.length === 0) return null;

  let lo = 0;
  let hi = ps.length - 1;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (ps[mid]!.t_s < targetT) lo = mid + 1;
    else hi = mid;
  }

  const candidate = ps[lo]!;
  const prev = ps[Math.max(0, lo - 1)]!;
  return Math.abs(prev.t_s - targetT) <= Math.abs(candidate.t_s - targetT)
    ? prev
    : candidate;
}

function onPointerMove(ev: PointerEvent) {
  if (!plotReady.value || !svgEl.value) return;
  const rect = svgEl.value.getBoundingClientRect();
  if (rect.width <= 0) return;

  const viewX = ((ev.clientX - rect.left) / rect.width) * VIEW_W;
  const ratio = Math.min(1, Math.max(0, (viewX - PLOT.left) / PLOT_W));
  const b = bounds.value;
  hoverPoint.value = nearestPoint(b.minT + ratio * (b.maxT - b.minT));
}

function onPointerLeave() {
  hoverPoint.value = null;
}

const hoverX = computed(() => (hoverPoint.value ? xFor(hoverPoint.value) : 0));
const hoverY = computed(() => (hoverPoint.value ? yFor(hoverPoint.value) : 0));
const tooltipX = computed(() =>
  Math.min(Math.max(hoverX.value + 8, PLOT.left), VIEW_W - 128),
);
const tooltipY = computed(() => Math.max(PLOT.top + 4, hoverY.value - 42));
</script>

<template>
  <section
    class="rounded border border-slate-700 bg-slate-950/50 p-3"
    data-testid="thrust-curve-chart"
  >
    <header class="flex flex-wrap items-start justify-between gap-2">
      <div class="min-w-0">
        <div class="text-xs font-semibold text-emerald-200">
          {{ title || t("propComposer.curveChartTitle") }}
        </div>
        <div
          v-if="sourceRef"
          class="mt-0.5 truncate font-mono text-[10px] text-slate-500"
          :title="sourceRef"
          data-testid="thrust-curve-source"
        >
          {{ sourceRef }}
        </div>
      </div>
      <div
        v-if="curve"
        class="rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[10px] text-slate-300"
        data-testid="thrust-curve-sample-count"
      >
        {{ t("propComposer.curveChartSamples", { n: curve.sample_count }) }}
      </div>
    </header>

    <div
      v-if="loading"
      class="mt-3 rounded border border-slate-800 bg-slate-900/70 px-3 py-4 text-xs text-slate-400"
      data-testid="thrust-curve-loading"
    >
      {{ t("propComposer.curveChartLoading") }}
    </div>
    <div
      v-else-if="error"
      class="mt-3 rounded border border-amber-900/70 bg-amber-950/30 px-3 py-4 text-xs text-amber-200"
      data-testid="thrust-curve-error"
    >
      {{ error }}
    </div>
    <div
      v-else-if="!plotReady"
      class="mt-3 rounded border border-slate-800 bg-slate-900/70 px-3 py-4 text-xs text-slate-400"
      data-testid="thrust-curve-empty"
    >
      {{ t("propComposer.curveChartUnavailable") }}
    </div>

    <div v-else class="mt-3">
      <svg
        ref="svgEl"
        :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
        class="h-56 w-full rounded border border-slate-800 bg-slate-950 sm:h-64"
        role="img"
        :aria-label="
          t('propComposer.curveChartAria', {
            name: stageName || t('propComposer.thrustCurve'),
          })
        "
        data-testid="thrust-curve-svg"
        @pointermove="onPointerMove"
        @pointerleave="onPointerLeave"
      >
        <line
          :x1="PLOT.left"
          :x2="VIEW_W - PLOT.right"
          :y1="BASELINE_Y"
          :y2="BASELINE_Y"
          stroke="#334155"
          stroke-width="1"
        />
        <line
          :x1="PLOT.left"
          :x2="PLOT.left"
          :y1="PLOT.top"
          :y2="BASELINE_Y"
          stroke="#334155"
          stroke-width="1"
        />

        <g v-for="g in yGrid" :key="`y-${g.y}`">
          <line
            :x1="PLOT.left"
            :x2="VIEW_W - PLOT.right"
            :y1="g.y"
            :y2="g.y"
            stroke="#1e293b"
            stroke-width="1"
          />
          <text
            :x="PLOT.left - 6"
            :y="g.y + 3"
            text-anchor="end"
            fill="#64748b"
            font-size="9"
          >
            {{ fmt(g.value, 0) }}
          </text>
        </g>

        <g v-for="g in xGrid" :key="`x-${g.x}`">
          <line
            :x1="g.x"
            :x2="g.x"
            :y1="PLOT.top"
            :y2="BASELINE_Y"
            stroke="#172033"
            stroke-width="1"
          />
          <text
            :x="g.x"
            :y="VIEW_H - 12"
            text-anchor="middle"
            fill="#64748b"
            font-size="9"
          >
            {{ fmt(g.value, 1) }}s
          </text>
        </g>

        <path
          :d="areaD"
          fill="#10b981"
          opacity="0.13"
          data-testid="thrust-curve-area"
        />
        <path
          :d="pathD"
          fill="none"
          stroke="#22d3ee"
          stroke-linecap="round"
          stroke-linejoin="round"
          stroke-width="2.4"
          data-testid="thrust-curve-path"
        />

        <line
          v-if="averageY != null"
          :x1="PLOT.left"
          :x2="VIEW_W - PLOT.right"
          :y1="averageY"
          :y2="averageY"
          stroke="#f59e0b"
          stroke-dasharray="4 4"
          stroke-width="1"
        />
        <text
          v-if="averageY != null"
          :x="VIEW_W - PLOT.right - 4"
          :y="averageY - 4"
          text-anchor="end"
          fill="#fbbf24"
          font-size="9"
        >
          {{ t("propComposer.curveChartAvg") }}
        </text>

        <circle
          v-if="peakPoint"
          :cx="xFor(peakPoint)"
          :cy="yFor(peakPoint)"
          r="4.5"
          fill="#67e8f9"
          stroke="#082f49"
          stroke-width="1"
          data-testid="thrust-curve-peak"
        />

        <g v-if="hoverPoint">
          <line
            :x1="hoverX"
            :x2="hoverX"
            :y1="PLOT.top"
            :y2="BASELINE_Y"
            stroke="#94a3b8"
            stroke-dasharray="3 4"
            stroke-width="1"
          />
          <circle :cx="hoverX" :cy="hoverY" r="4" fill="#e0f2fe" />
          <rect
            :x="tooltipX"
            :y="tooltipY"
            width="120"
            height="34"
            rx="4"
            fill="#020617"
            stroke="#334155"
          />
          <text
            :x="tooltipX + 8"
            :y="tooltipY + 14"
            fill="#e2e8f0"
            font-size="10"
            font-family="monospace"
          >
            t={{ fmt(hoverPoint.t_s, 2) }} s
          </text>
          <text
            :x="tooltipX + 8"
            :y="tooltipY + 27"
            fill="#67e8f9"
            font-size="10"
            font-family="monospace"
          >
            F={{ fmt(hoverPoint.thrust_N, 1) }} N
          </text>
        </g>
      </svg>

      <div class="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div
          class="rounded border border-slate-800 bg-slate-900/70 px-2 py-1.5"
        >
          <div class="text-[10px] text-slate-500">
            {{ t("propComposer.curveChartPeak") }}
          </div>
          <div class="font-mono text-xs text-slate-100">
            {{ fmt(curve?.peak_thrust_N, 1) }} N
          </div>
        </div>
        <div
          class="rounded border border-slate-800 bg-slate-900/70 px-2 py-1.5"
        >
          <div class="text-[10px] text-slate-500">
            {{ t("propComposer.curveChartAvg") }}
          </div>
          <div class="font-mono text-xs text-slate-100">
            {{ fmt(curve?.nominal_thrust_N, 1) }} N
          </div>
        </div>
        <div
          class="rounded border border-slate-800 bg-slate-900/70 px-2 py-1.5"
        >
          <div class="text-[10px] text-slate-500">
            {{ t("propComposer.curveChartBurn") }}
          </div>
          <div class="font-mono text-xs text-slate-100">
            {{ fmt(curve?.burn_time_s, 2) }} s
          </div>
        </div>
        <div
          class="rounded border border-slate-800 bg-slate-900/70 px-2 py-1.5"
        >
          <div class="text-[10px] text-slate-500">
            {{ t("propComposer.curveChartImpulse") }}
          </div>
          <div class="font-mono text-xs text-slate-100">
            {{ fmt(curve?.total_impulse_Ns, 1) }} N*s
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
