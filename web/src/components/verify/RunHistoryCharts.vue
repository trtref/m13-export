<script setup lang="ts">
/**
 * J-GNC-SURFACE Work B — Stage-4 run-result history curves.
 *
 * Renders the per-sample time-histories that `RunResponse.history[]`
 * (→ `TelemetryDataset.samples[]`) has always carried but the Stage-4
 * review never plotted (only the 3D cinema + KPI grid were surfaced):
 *
 *   * Propulsion — delivered thrust (kN) + cumulative total impulse ∫F dt
 *     (kN·s) + mass-flow ṁ (kg/s).
 *   * Q-α / Q-β aeroelastic load indicator (Pa·deg) — a structural-limit
 *     proxy (max Q-α gates airframe loads).
 *   * Atmosphere state as a function of altitude — density + temperature.
 *   * Ground track (lat/lon) — the projected footprint.
 *
 * Every chart self-hides when its source field is absent on the run
 * (Rule #36 — no fabricated zero). Plotly is dynamic-imported behind the
 * shared loader so the ~3.5 MB bundle stays out of the initial paint
 * budget (Page42Charts / GncLiveComparisonPanel pattern, Rule #23). The
 * numeric projection lives in the pure, unit-tested `runHistoryCurves`
 * helper (Rule #57 + #59); this component only draws.
 *
 * @req Rule #16 Rule #23 Rule #36 Rule #94
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type * as PlotlyTypes from "plotly.js-dist-min";

import { t } from "@/i18n/useI18n";
import { loadPlotly } from "@/lib/plotly-loader";
import { useSimStore } from "@/stores/useSimStore";
import {
  atmosphereVsAltitude,
  cumulativeImpulseSeries,
  groundTrackSeries,
  massFlowSeries,
  qAlphaSeries,
  qBetaSeries,
  thrustSeries,
} from "@/lib/runHistoryCurves";

const sim = useSimStore();

const samples = computed(() => sim.telemetry?.samples ?? []);
const hasData = computed(() => samples.value.length > 0);

const thrust = computed(() => thrustSeries(samples.value));
const impulse = computed(() => cumulativeImpulseSeries(samples.value));
const massFlow = computed(() => massFlowSeries(samples.value));
const qAlpha = computed(() => qAlphaSeries(samples.value));
const qBeta = computed(() => qBetaSeries(samples.value));
const atmo = computed(() => atmosphereVsAltitude(samples.value));
const track = computed(() => groundTrackSeries(samples.value));

const hasPropulsion = computed(
  () => thrust.value.t.length > 0 || massFlow.value.t.length > 0,
);
const hasQAlpha = computed(
  () => qAlpha.value.t.length > 0 || qBeta.value.t.length > 0,
);
const hasAtmo = computed(() =>
  atmo.value.density.some((d) => Number.isFinite(d)),
);
const hasTrack = computed(() => track.value.lat.length > 1);

const propEl = ref<HTMLDivElement | null>(null);
const qAlphaEl = ref<HTMLDivElement | null>(null);
const atmoEl = ref<HTMLDivElement | null>(null);
const trackEl = ref<HTMLDivElement | null>(null);

let plotly: typeof import("plotly.js-dist-min") | null = null;

const PALETTE = {
  bg: "#060708",
  line: "#2A2D33",
  text: "#C2C9D8",
  accent: "#4FB8D6",
  amber: "#d8a83a",
  muted: "#8A929E",
};

const baseAxis = {
  showgrid: true,
  gridcolor: PALETTE.line,
  zeroline: false,
  linecolor: PALETTE.line,
  tickfont: { family: "JetBrains Mono, ui-monospace", size: 11, color: PALETTE.text },
  titlefont: { family: "Inter", size: 12, color: PALETTE.text },
};

function layout(
  xLabel: string,
  yLabel: string,
  extra: Partial<PlotlyTypes.Layout> = {},
): Partial<PlotlyTypes.Layout> {
  return {
    paper_bgcolor: PALETTE.bg,
    plot_bgcolor: PALETTE.bg,
    autosize: true,
    height: 220,
    margin: { t: 8, r: 52, b: 36, l: 56 },
    showlegend: false,
    xaxis: { ...baseAxis, title: { text: xLabel, font: baseAxis.titlefont } },
    yaxis: { ...baseAxis, title: { text: yLabel, font: baseAxis.titlefont } },
    ...extra,
  };
}

function line(x: number[], y: number[], color: string, name: string, axis?: string) {
  return {
    x,
    y,
    type: "scatter",
    mode: "lines",
    line: { color, width: 2 },
    hovertemplate: `%{x} · %{y}<extra>${name}</extra>`,
    name,
    ...(axis ? { yaxis: axis } : {}),
  } as unknown as PlotlyTypes.Data;
}

async function ensurePlotly() {
  if (!plotly) plotly = await loadPlotly();
  return plotly;
}

async function drawPropulsion(): Promise<void> {
  if (!propEl.value || !hasPropulsion.value) return;
  const P = await ensurePlotly();
  const traces: PlotlyTypes.Data[] = [];
  if (thrust.value.t.length > 0)
    traces.push(line(thrust.value.t, thrust.value.v, PALETTE.accent, "thrust (kN)"));
  if (impulse.value.t.length > 0)
    traces.push(
      line(
        impulse.value.t,
        impulse.value.v.map((v) => v / 1000),
        PALETTE.amber,
        "∫F dt (kN·s)",
        "y2",
      ),
    );
  if (massFlow.value.t.length > 0)
    traces.push(line(massFlow.value.t, massFlow.value.v, PALETTE.muted, "ṁ (kg/s)"));
  const lay = layout("t (s)", "thrust (kN) · ṁ (kg/s)", {
    yaxis2: {
      ...baseAxis,
      title: { text: "∫F dt (kN·s)", font: baseAxis.titlefont },
      overlaying: "y",
      side: "right",
    } as Partial<PlotlyTypes.LayoutAxis>,
  });
  await P.react(propEl.value, traces, lay, { responsive: true, displayModeBar: false });
}

async function drawQAlpha(): Promise<void> {
  if (!qAlphaEl.value || !hasQAlpha.value) return;
  const P = await ensurePlotly();
  const traces: PlotlyTypes.Data[] = [];
  if (qAlpha.value.t.length > 0)
    traces.push(line(qAlpha.value.t, qAlpha.value.v, PALETTE.accent, "Q·α (Pa·deg)"));
  if (qBeta.value.t.length > 0)
    traces.push(line(qBeta.value.t, qBeta.value.v, PALETTE.amber, "Q·β (Pa·deg)"));
  await P.react(qAlphaEl.value, traces, layout("t (s)", "Q·α / Q·β (Pa·deg)"), {
    responsive: true,
    displayModeBar: false,
  });
}

async function drawAtmosphere(): Promise<void> {
  if (!atmoEl.value || !hasAtmo.value) return;
  const P = await ensurePlotly();
  const a = atmo.value;
  const traces: PlotlyTypes.Data[] = [
    line(a.altKm, a.density, PALETTE.accent, "ρ (kg/m³)"),
    line(a.altKm, a.temperature, PALETTE.amber, "T (K)", "y2"),
  ];
  const lay = layout("altitude (km)", "ρ (kg/m³)", {
    yaxis2: {
      ...baseAxis,
      title: { text: "T (K)", font: baseAxis.titlefont },
      overlaying: "y",
      side: "right",
    } as Partial<PlotlyTypes.LayoutAxis>,
  });
  await P.react(atmoEl.value, traces, lay, { responsive: true, displayModeBar: false });
}

async function drawTrack(): Promise<void> {
  if (!trackEl.value || !hasTrack.value) return;
  const P = await ensurePlotly();
  const trace = {
    x: track.value.lon,
    y: track.value.lat,
    type: "scatter",
    mode: "lines",
    line: { color: PALETTE.accent, width: 2 },
    hovertemplate: "%{x:.4f}°E · %{y:.4f}°N<extra></extra>",
    name: "ground track",
  } as unknown as PlotlyTypes.Data;
  await P.react(
    trackEl.value,
    [trace],
    layout("longitude (°)", "latitude (°)"),
    { responsive: true, displayModeBar: false },
  );
}

async function drawAll(): Promise<void> {
  if (!hasData.value) return;
  await Promise.all([drawPropulsion(), drawQAlpha(), drawAtmosphere(), drawTrack()]);
}

onMounted(() => void drawAll());
watch(
  () => sim.telemetry,
  () => void drawAll(),
  { flush: "post" },
);

onBeforeUnmount(() => {
  if (!plotly) return;
  if (propEl.value) plotly.purge(propEl.value);
  if (qAlphaEl.value) plotly.purge(qAlphaEl.value);
  if (atmoEl.value) plotly.purge(atmoEl.value);
  if (trackEl.value) plotly.purge(trackEl.value);
});
</script>

<template>
  <section
    v-if="hasData"
    class="space-y-4"
    data-testid="run-history-charts"
    data-rule94-surface="run-history-curves"
  >
    <div class="text-2xs text-text-muted">{{ t("stage4.historyCharts.title") }}</div>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div v-if="hasPropulsion" class="space-y-1" data-testid="history-propulsion">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.historyCharts.propulsion") }}
        </div>
        <div ref="propEl" class="min-h-[220px] w-full" data-plotly-host="run-history-propulsion" />
      </div>

      <div v-if="hasQAlpha" class="space-y-1" data-testid="history-qalpha">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.historyCharts.qAlpha") }}
        </div>
        <div ref="qAlphaEl" class="min-h-[220px] w-full" data-plotly-host="run-history-qalpha" />
      </div>

      <div v-if="hasAtmo" class="space-y-1" data-testid="history-atmosphere">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.historyCharts.atmosphere") }}
        </div>
        <div ref="atmoEl" class="min-h-[220px] w-full" data-plotly-host="run-history-atmosphere" />
      </div>

      <div v-if="hasTrack" class="space-y-1" data-testid="history-track">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.historyCharts.groundTrack") }}
        </div>
        <div ref="trackEl" class="min-h-[220px] w-full" data-plotly-host="run-history-track" />
      </div>
    </div>
  </section>
</template>
