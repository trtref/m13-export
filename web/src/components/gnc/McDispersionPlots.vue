<script setup lang="ts">
/**
 * J-REPORT-DISP Work A — Monte-Carlo dispersion visuals.
 *
 * Child of `GncMonteCarloPanel`. Consumes the raw per-trial data the
 * MC harness already ships on `MonteCarloResponse` (Rule #16 — the
 * consumer was the gap, not the backend):
 *
 *   * impact scatter   — one marker per trial from `impact_xy_m`
 *                        (Δeast = x cross-range, Δnorth = y down-range),
 *                        target at the origin + centroid marker.
 *   * CEP ellipse      — 50% bivariate-Gaussian confidence ellipse of the
 *                        impact cloud (the geometric companion of the
 *                        scalar `miss_cep_bivariate_m`, RAND R-234).
 *   * radial histogram — `per_run_miss_m` binned, with median (p50) +
 *                        95% bootstrap-CI guide lines.
 *   * per-variable stats table — mean/std/SE/min/q25/median/q75/max of
 *                        the radial-miss + each impact axis (east/north).
 *
 * Every surface self-hides when its source data is absent or too small
 * (Rule #36 — no fabricated scatter / ellipse; an explicit "small-N"
 * badge fires when `n_valid < 20` per Zarchan Ch.4). Plotly is
 * dynamic-imported behind the shared loader (Rule #23 — same boundary
 * `RunEnvelopeCharts` / `RunHistoryCharts` use). The numeric projection
 * lives in the pure, unit-tested `mcDispersion` helper (Rule #57 + #59);
 * this component only draws. Design-time / verification view (Rule #6
 * design_only — no C++, no flight binary).
 *
 * @req Rule #6 Rule #16 Rule #23 Rule #36 Rule #54 Rule #57 Rule #94
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type * as PlotlyTypes from "plotly.js-dist-min";

import { t } from "@/i18n/useI18n";
import { loadPlotly } from "@/lib/plotly-loader";
import type { MonteCarloResponse } from "@/api/sim";
import {
  centroid,
  confidenceEllipse,
  describe as describeStats,
  impactPoints,
  histogram,
  type SampleStats,
} from "@/lib/mcDispersion";

const props = defineProps<{
  result: MonteCarloResponse | null;
}>();

// ── Small-N advisory threshold (Zarchan Ch.4 — sigma/CEP estimate
//    statistically unreliable below ~20 valid samples).
const SMALL_N_THRESHOLD = 20;

// ── Pure projections (Rule #57 — all guarded in the helper) ──────────
const points = computed(() =>
  impactPoints(props.result?.impact_xy_m ?? []),
);
const cloudCentroid = computed(() => centroid(points.value));
const ellipse = computed(() => confidenceEllipse(points.value, 0.5));
const radialHist = computed(() =>
  histogram(props.result?.per_run_miss_m ?? []),
);

// Statistics rows (Rule #36 — each self-describes null fields as "—").
interface StatRow {
  key: string;
  label: string;
  stats: SampleStats;
}
const statRows = computed<StatRow[]>(() => {
  const r = props.result;
  if (r === null) return [];
  const rows: StatRow[] = [];
  const radial = describeStats(r.per_run_miss_m ?? []);
  if (radial.n > 0) {
    rows.push({ key: "radial", label: t("mcDisp.varRadial"), stats: radial });
  }
  const pts = points.value;
  if (pts.length > 0) {
    rows.push({
      key: "east",
      label: t("mcDisp.varEast"),
      stats: describeStats(pts.map((p) => p.east)),
    });
    rows.push({
      key: "north",
      label: t("mcDisp.varNorth"),
      stats: describeStats(pts.map((p) => p.north)),
    });
  }
  return rows;
});

// ── Availability flags (Rule #36 self-hide) ──────────────────────────
const hasScatter = computed(() => points.value.length > 0);
const hasHistogram = computed(
  () => radialHist.value.counts.length > 0 && radialHist.value.binWidth !== null,
);
const hasStats = computed(() => statRows.value.length > 0);
const hasAny = computed(
  () => hasScatter.value || hasHistogram.value || hasStats.value,
);
const smallN = computed<boolean>(() => {
  const r = props.result;
  if (r === null) return false;
  return r.n_valid > 0 && r.n_valid < SMALL_N_THRESHOLD;
});

// Honest "why nothing to plot" note when a completed batch produced no
// 2-D impacts (e.g. open-loop / no aim point) — Rule #36 + Rule #94.
const emptyReason = computed<string | null>(() => {
  const r = props.result;
  if (r === null) return null;
  if (hasAny.value) return null;
  return t("mcDisp.noDispersionData");
});

// ── Formatting helper for the stats table ────────────────────────────
function fmt(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return "—";
  return v.toFixed(2);
}

// ── Plotly drawing (Rule #23 shared loader) ──────────────────────────
const scatterEl = ref<HTMLDivElement | null>(null);
const histEl = ref<HTMLDivElement | null>(null);

let plotly: typeof import("plotly.js-dist-min") | null = null;

const PALETTE = {
  bg: "#060708",
  line: "#2A2D33",
  text: "#C2C9D8",
  accent: "#4FB8D6",
  amber: "#d8a83a",
  danger: "#e0574f",
  muted: "#8A929E",
};

const baseAxis = {
  showgrid: true,
  gridcolor: PALETTE.line,
  zeroline: true,
  zerolinecolor: PALETTE.muted,
  linecolor: PALETTE.line,
  tickfont: {
    family: "JetBrains Mono, ui-monospace",
    size: 11,
    color: PALETTE.text,
  },
  titlefont: { family: "Inter", size: 12, color: PALETTE.text },
};

async function ensurePlotly() {
  if (!plotly) plotly = await loadPlotly();
  return plotly;
}

async function drawScatter(): Promise<void> {
  if (!scatterEl.value || !hasScatter.value) return;
  const P = await ensurePlotly();
  const pts = points.value;
  const traces: PlotlyTypes.Data[] = [
    // The impact cloud.
    {
      x: pts.map((p) => p.east),
      y: pts.map((p) => p.north),
      type: "scattergl",
      mode: "markers",
      marker: { color: PALETTE.accent, size: 6, opacity: 0.65 },
      name: t("mcDisp.impactsTrace"),
      hovertemplate: "Δeast %{x:.1f} m · Δnorth %{y:.1f} m<extra></extra>",
    } as unknown as PlotlyTypes.Data,
    // The aim point (target) at the origin.
    {
      x: [0],
      y: [0],
      type: "scatter",
      mode: "markers",
      marker: {
        color: PALETTE.danger,
        size: 12,
        symbol: "x",
        line: { width: 2 },
      },
      name: t("mcDisp.targetTrace"),
      hovertemplate: t("mcDisp.targetTrace") + "<extra></extra>",
    } as unknown as PlotlyTypes.Data,
  ];
  // Centroid (mean impact — the systematic bias marker).
  const c = cloudCentroid.value;
  if (c !== null) {
    traces.push({
      x: [c.east],
      y: [c.north],
      type: "scatter",
      mode: "markers",
      marker: {
        color: PALETTE.amber,
        size: 11,
        symbol: "diamond",
        line: { width: 1 },
      },
      name: t("mcDisp.centroidTrace"),
      hovertemplate:
        "centroid Δeast %{x:.1f} m · Δnorth %{y:.1f} m<extra></extra>",
    } as unknown as PlotlyTypes.Data);
  }
  // The 50% CEP ellipse (self-hides when degenerate — Rule #36).
  const e = ellipse.value;
  if (e !== null) {
    traces.push({
      x: e.east,
      y: e.north,
      type: "scatter",
      mode: "lines",
      line: { color: PALETTE.amber, width: 2, dash: "dot" },
      name: t("mcDisp.cepTrace"),
      hoverinfo: "skip",
    } as unknown as PlotlyTypes.Data);
  }
  const layout: Partial<PlotlyTypes.Layout> = {
    paper_bgcolor: PALETTE.bg,
    plot_bgcolor: PALETTE.bg,
    autosize: true,
    height: 300,
    margin: { t: 8, r: 16, b: 44, l: 60 },
    showlegend: true,
    legend: {
      font: { size: 10, color: PALETTE.text },
      orientation: "h",
      y: -0.2,
    },
    xaxis: {
      ...baseAxis,
      title: { text: t("mcDisp.axisEast"), font: baseAxis.titlefont },
    },
    yaxis: {
      ...baseAxis,
      title: { text: t("mcDisp.axisNorth"), font: baseAxis.titlefont },
      scaleanchor: "x", // equal aspect ratio → the ellipse reads true
      scaleratio: 1,
    },
  };
  await P.react(scatterEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawHistogram(): Promise<void> {
  if (!histEl.value || !hasHistogram.value) return;
  const P = await ensurePlotly();
  const h = radialHist.value;
  const traces: PlotlyTypes.Data[] = [
    {
      x: h.centers,
      y: h.counts,
      type: "bar",
      marker: { color: PALETTE.accent, opacity: 0.75 },
      width: h.binWidth ?? undefined,
      name: t("mcDisp.missHistTrace"),
      hovertemplate: "%{x:.1f} m · %{y} trials<extra></extra>",
    } as unknown as PlotlyTypes.Data,
  ];
  const shapes: Partial<PlotlyTypes.Shape>[] = [];
  const r = props.result;
  const maxCount = Math.max(...h.counts, 1);
  // Median (p50) guide line.
  if (r?.miss_radial_p50_m != null && Number.isFinite(r.miss_radial_p50_m)) {
    shapes.push({
      type: "line",
      x0: r.miss_radial_p50_m,
      x1: r.miss_radial_p50_m,
      y0: 0,
      y1: maxCount,
      line: { color: PALETTE.amber, width: 2 },
    });
  }
  // 95% bootstrap CI band (Rule #36 — surfaces the uncertainty).
  const lo = r?.miss_radial_p50_ci_low_m;
  const hi = r?.miss_radial_p50_ci_high_m;
  if (lo != null && hi != null && Number.isFinite(lo) && Number.isFinite(hi)) {
    shapes.push({
      type: "rect",
      x0: lo,
      x1: hi,
      y0: 0,
      y1: maxCount,
      fillcolor: PALETTE.amber,
      opacity: 0.1,
      line: { width: 0 },
    });
  }
  const layout: Partial<PlotlyTypes.Layout> = {
    paper_bgcolor: PALETTE.bg,
    plot_bgcolor: PALETTE.bg,
    autosize: true,
    height: 240,
    margin: { t: 8, r: 16, b: 40, l: 52 },
    showlegend: false,
    bargap: 0.04,
    shapes,
    xaxis: {
      ...baseAxis,
      zeroline: false,
      title: { text: t("mcDisp.axisMiss"), font: baseAxis.titlefont },
    },
    yaxis: {
      ...baseAxis,
      zeroline: false,
      title: { text: t("mcDisp.axisCount"), font: baseAxis.titlefont },
    },
  };
  await P.react(histEl.value, traces, layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawAll(): Promise<void> {
  if (!hasAny.value) return;
  await Promise.all([drawScatter(), drawHistogram()]);
}

onMounted(() => void drawAll());
watch(
  () => props.result,
  () => void drawAll(),
  { flush: "post", deep: false },
);

onBeforeUnmount(() => {
  if (!plotly) return;
  if (scatterEl.value) plotly.purge(scatterEl.value);
  if (histEl.value) plotly.purge(histEl.value);
});
</script>

<template>
  <section
    v-if="result"
    class="mc-disp"
    data-testid="mc-dispersion-plots"
    data-rule94-surface="mc-dispersion"
  >
    <div class="mc-disp-head">
      <span class="mc-disp-title">{{ t("mcDisp.title") }}</span>
      <span
        v-if="smallN"
        class="mc-disp-smalln"
        data-testid="mc-dispersion-small-n"
      >{{ t("mcDisp.smallNBadge", { n: result.n_valid, threshold: SMALL_N_THRESHOLD }) }}</span>
    </div>

    <!-- Honest empty state (completed batch, but no 2-D impacts). -->
    <p
      v-if="emptyReason"
      class="mc-disp-empty"
      data-testid="mc-dispersion-empty"
    >{{ emptyReason }}</p>

    <div v-if="hasScatter || hasHistogram" class="mc-disp-grid">
      <div
        v-if="hasScatter"
        class="mc-disp-cell"
        data-testid="mc-dispersion-scatter"
      >
        <div class="mc-disp-cell-label">{{ t("mcDisp.scatterLabel") }}</div>
        <div
          ref="scatterEl"
          class="mc-disp-plot mc-disp-plot-tall"
          data-plotly-host="mc-dispersion-scatter"
        />
      </div>

      <div
        v-if="hasHistogram"
        class="mc-disp-cell"
        data-testid="mc-dispersion-histogram"
      >
        <div class="mc-disp-cell-label">{{ t("mcDisp.histLabel") }}</div>
        <div
          ref="histEl"
          class="mc-disp-plot"
          data-plotly-host="mc-dispersion-histogram"
        />
      </div>
    </div>

    <!-- Per-variable statistics table (Rule #36 — "—" for null fields). -->
    <div
      v-if="hasStats"
      class="mc-disp-stats"
      data-testid="mc-dispersion-stats"
    >
      <div class="mc-disp-cell-label">{{ t("mcDisp.statsLabel") }}</div>
      <table class="mc-disp-table">
        <thead>
          <tr>
            <th class="mc-disp-th-left">{{ t("mcDisp.colVariable") }}</th>
            <th>n</th>
            <th>{{ t("mcDisp.colMean") }}</th>
            <th>{{ t("mcDisp.colStd") }}</th>
            <th>{{ t("mcDisp.colSem") }}</th>
            <th>{{ t("mcDisp.colMin") }}</th>
            <th>q25</th>
            <th>{{ t("mcDisp.colMedian") }}</th>
            <th>q75</th>
            <th>{{ t("mcDisp.colMax") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in statRows"
            :key="row.key"
            :data-stat-row="row.key"
          >
            <td class="mc-disp-th-left">{{ row.label }}</td>
            <td>{{ row.stats.n }}</td>
            <td>{{ fmt(row.stats.mean) }}</td>
            <td>{{ fmt(row.stats.std) }}</td>
            <td>{{ fmt(row.stats.sem) }}</td>
            <td>{{ fmt(row.stats.min) }}</td>
            <td>{{ fmt(row.stats.q25) }}</td>
            <td>{{ fmt(row.stats.median) }}</td>
            <td>{{ fmt(row.stats.q75) }}</td>
            <td>{{ fmt(row.stats.max) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.mc-disp {
  display: grid;
  gap: 0.7rem;
  margin-top: 0.4rem;
  padding-top: 0.7rem;
  border-top: 1px solid rgb(255 255 255 / 0.07);
}

.mc-disp-head {
  display: flex;
  align-items: center;
  gap: 0.55rem;
}

.mc-disp-title {
  color: rgb(196 205 216);
  font-size: 0.7rem;
  font-weight: 600;
  letter-spacing: 0;
}

.mc-disp-smalln {
  display: inline-flex;
  align-items: center;
  min-height: 1.35rem;
  padding: 0 0.45rem;
  border: 1px solid rgb(245 199 69 / 0.42);
  border-radius: 999px;
  color: rgb(251 215 101);
  background: rgb(245 199 69 / 0.09);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas,
    "Liberation Mono", monospace;
  font-size: 0.63rem;
  letter-spacing: 0;
}

.mc-disp-empty {
  margin: 0;
  color: rgb(151 163 178);
  font-size: 0.69rem;
  line-height: 1.45;
  letter-spacing: 0;
}

.mc-disp-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 0.7rem;
}

.mc-disp-cell {
  display: grid;
  gap: 0.3rem;
  min-width: 0;
}

.mc-disp-cell-label {
  color: rgb(143 155 169);
  font-size: 0.63rem;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}

.mc-disp-plot {
  width: 100%;
  min-height: 240px;
}

.mc-disp-plot-tall {
  min-height: 300px;
}

.mc-disp-stats {
  display: grid;
  gap: 0.35rem;
}

.mc-disp-table {
  width: 100%;
  border-collapse: collapse;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas,
    "Liberation Mono", monospace;
  font-size: 0.65rem;
}

.mc-disp-table th,
.mc-disp-table td {
  padding: 0.28rem 0.4rem;
  text-align: right;
  color: rgb(220 229 237);
  border-bottom: 1px solid rgb(255 255 255 / 0.06);
  white-space: nowrap;
}

.mc-disp-table th {
  color: rgb(143 155 169);
  font-weight: 600;
}

.mc-disp-th-left {
  text-align: left !important;
}

@container (max-width: 42rem) {
  .mc-disp-grid {
    grid-template-columns: 1fr;
  }
}
</style>
