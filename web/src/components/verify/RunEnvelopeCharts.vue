<script setup lang="ts">
/**
 * J-GNC-SURFACE Work D (part 1) — Stage-4 engineering envelope diagrams.
 *
 * The standard NON-TIME verification views, aggregated from the run's
 * `history[]` with ZERO new backend (Rule #16 — the data was on the wire,
 * only the aggregation + plot were missing):
 *
 *   * Drag polar        — CN vs CA (aero operating envelope).
 *   * V-n diagram       — load factor vs airspeed (AIAA G-077 structural
 *                         manoeuvre envelope).
 *   * Q-α envelope      — dynamic pressure vs angle of attack (aeroelastic
 *                         structural-limit corner).
 *
 * Design-time / verification views (Rule #6 design_only — no C++, no
 * flight binary). Each self-hides when its source coefficients are absent
 * (Rule #36). Plotly is dynamic-imported behind the shared loader. The
 * pure aggregation lives in the unit-tested `runEnvelopeCurves` helper.
 *
 * @req Rule #6 Rule #16 Rule #23 Rule #36 Rule #94
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type * as PlotlyTypes from "plotly.js-dist-min";

import { t } from "@/i18n/useI18n";
import { loadPlotly } from "@/lib/plotly-loader";
import { useSimStore } from "@/stores/useSimStore";
import {
  dragPolarPoints,
  qAlphaEnvelopePoints,
  vnDiagramPoints,
} from "@/lib/runEnvelopeCurves";

const sim = useSimStore();
const samples = computed(() => sim.telemetry?.samples ?? []);

const polar = computed(() => dragPolarPoints(samples.value));
const vn = computed(() => vnDiagramPoints(samples.value));
const qAlpha = computed(() => qAlphaEnvelopePoints(samples.value));

const hasPolar = computed(() => polar.value.x.length > 1);
const hasVn = computed(() => vn.value.x.length > 1);
const hasQAlpha = computed(() => qAlpha.value.x.length > 1);
const hasAny = computed(() => hasPolar.value || hasVn.value || hasQAlpha.value);

const polarEl = ref<HTMLDivElement | null>(null);
const vnEl = ref<HTMLDivElement | null>(null);
const qAlphaEl = ref<HTMLDivElement | null>(null);

let plotly: typeof import("plotly.js-dist-min") | null = null;

const PALETTE = {
  bg: "#060708",
  line: "#2A2D33",
  text: "#C2C9D8",
  accent: "#4FB8D6",
};

const baseAxis = {
  showgrid: true,
  gridcolor: PALETTE.line,
  zeroline: false,
  linecolor: PALETTE.line,
  tickfont: { family: "JetBrains Mono, ui-monospace", size: 11, color: PALETTE.text },
  titlefont: { family: "Inter", size: 12, color: PALETTE.text },
};

function layout(xLabel: string, yLabel: string): Partial<PlotlyTypes.Layout> {
  return {
    paper_bgcolor: PALETTE.bg,
    plot_bgcolor: PALETTE.bg,
    autosize: true,
    height: 240,
    margin: { t: 8, r: 16, b: 40, l: 56 },
    showlegend: false,
    xaxis: { ...baseAxis, title: { text: xLabel, font: baseAxis.titlefont } },
    yaxis: { ...baseAxis, title: { text: yLabel, font: baseAxis.titlefont } },
  };
}

function scatter(x: number[], y: number[], name: string): PlotlyTypes.Data {
  return {
    x,
    y,
    type: "scattergl",
    mode: "markers",
    marker: { color: PALETTE.accent, size: 4, opacity: 0.65 },
    hovertemplate: "%{x} · %{y}<extra></extra>",
    name,
  } as unknown as PlotlyTypes.Data;
}

async function ensurePlotly() {
  if (!plotly) plotly = await loadPlotly();
  return plotly;
}

async function drawPolar(): Promise<void> {
  if (!polarEl.value || !hasPolar.value) return;
  const P = await ensurePlotly();
  await P.react(
    polarEl.value,
    [scatter(polar.value.x, polar.value.y, "drag polar")],
    layout("CA (axial)", "CN (normal)"),
    { responsive: true, displayModeBar: false },
  );
}

async function drawVn(): Promise<void> {
  if (!vnEl.value || !hasVn.value) return;
  const P = await ensurePlotly();
  await P.react(
    vnEl.value,
    [scatter(vn.value.x, vn.value.y, "V-n")],
    layout("airspeed (m/s)", "load factor n (g)"),
    { responsive: true, displayModeBar: false },
  );
}

async function drawQAlpha(): Promise<void> {
  if (!qAlphaEl.value || !hasQAlpha.value) return;
  const P = await ensurePlotly();
  await P.react(
    qAlphaEl.value,
    [scatter(qAlpha.value.x, qAlpha.value.y, "Q-α")],
    layout("α (deg)", "Q (Pa)"),
    { responsive: true, displayModeBar: false },
  );
}

async function drawAll(): Promise<void> {
  if (!hasAny.value) return;
  await Promise.all([drawPolar(), drawVn(), drawQAlpha()]);
}

onMounted(() => void drawAll());
watch(
  () => sim.telemetry,
  () => void drawAll(),
  { flush: "post" },
);

onBeforeUnmount(() => {
  if (!plotly) return;
  if (polarEl.value) plotly.purge(polarEl.value);
  if (vnEl.value) plotly.purge(vnEl.value);
  if (qAlphaEl.value) plotly.purge(qAlphaEl.value);
});
</script>

<template>
  <section
    v-if="hasAny"
    class="space-y-4"
    data-testid="run-envelope-charts"
    data-rule94-surface="run-envelope-diagrams"
  >
    <div class="text-2xs text-text-muted">{{ t("stage4.envelopeCharts.title") }}</div>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-3">
      <div v-if="hasPolar" class="space-y-1" data-testid="envelope-drag-polar">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.envelopeCharts.dragPolar") }}
        </div>
        <div ref="polarEl" class="min-h-[240px] w-full" data-plotly-host="run-envelope-drag-polar" />
      </div>

      <div v-if="hasVn" class="space-y-1" data-testid="envelope-vn">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.envelopeCharts.vnDiagram") }}
        </div>
        <div ref="vnEl" class="min-h-[240px] w-full" data-plotly-host="run-envelope-vn" />
      </div>

      <div v-if="hasQAlpha" class="space-y-1" data-testid="envelope-qalpha">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t("stage4.envelopeCharts.qAlpha") }}
        </div>
        <div ref="qAlphaEl" class="min-h-[240px] w-full" data-plotly-host="run-envelope-qalpha" />
      </div>
    </div>
  </section>
</template>
