<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 6 -- shared trajectory charts renderer for PreviewMultiView.

import { computed, nextTick, onBeforeUnmount, onMounted, watch } from "vue";
import type {
  Config,
  Data,
  Layout,
  PlotlyHTMLElement,
  Shape,
} from "plotly.js-dist-min";

import { loadPlotly } from "@/lib/plotly-loader";
import type { TelemetrySample } from "@/lib/mock-telemetry";
import type { TrajectorySource } from "@/lib/preview/trajectoryTypes";

type PreviewTrajectoryChartKind =
  | "speed"
  | "omega"
  | "aoa"
  | "altitude"
  | "dynamic-pressure";
type PreviewFlightChartKind =
  | "flight-path-range"
  | "flight-gload"
  | "flight-attitude"
  | "flight-body-rates"
  | "flight-fin-deflections"
  | "flight-envelope"
  | "flight-body-loads";
type PreviewChartKind = PreviewTrajectoryChartKind | PreviewFlightChartKind;
type PreviewChartsVariant = "full" | "mini";
type PreviewChartSet = "trajectory" | "flight";
type PlotDash =
  | "solid"
  | "dot"
  | "dash"
  | "longdash"
  | "dashdot"
  | "longdashdot";
type NumericPoint = number | null;

interface PreviewChartPanel {
  kind: PreviewChartKind;
  title: string;
  unit: string;
  secondaryUnit?: string;
  xTitle?: string;
  cursorAxis?: "time" | "range";
  xDomain?: { min: number; max: number };
  wide?: boolean;
  traces: Data[];
  hasData: boolean;
}

interface PreviewChartDisplayPanel extends PreviewChartPanel {
  currentValue: string;
  cursorFraction: number | null;
}

type PlotlyModule = Awaited<ReturnType<typeof loadPlotly>>;

const props = withDefaults(
  defineProps<{
    source: TrajectorySource | null;
    currentTimeS: number;
    height?: number;
    compact?: boolean;
    variant?: PreviewChartsVariant;
    chartSet?: PreviewChartSet;
  }>(),
  {
    height: 168,
    compact: false,
    variant: "full",
    chartSet: "trajectory",
  },
);

const chartEls = new Map<PreviewChartKind, HTMLDivElement>();
let plotly: PlotlyModule | null = null;
let disposed = false;

const samples = computed(() => props.source?.samples ?? []);
const currentTick = computed(
  () => props.source?.tickAt(props.currentTimeS) ?? null,
);
const currentSample = computed(() =>
  nearestTelemetrySampleAt(samples.value, props.currentTimeS),
);
const isMini = computed(() => props.variant === "mini");
const chartTitle = computed(() => {
  if (props.chartSet === "flight") {
    return isMini.value ? "Flight" : "Flight data";
  }
  return isMini.value ? "Curves" : "Trajectory charts";
});
const panelHeight = computed(() =>
  isMini.value
    ? Math.max(64, props.height)
    : Math.max(116, props.compact ? 116 : props.height),
);
const releaseTimeS = computed<number | null>(() => {
  const t = props.source?.metadata.launcher_release_metrics?.release_time_s;
  return typeof t === "number" && Number.isFinite(t) && t > 0 ? t : null;
});

const renderPanels = computed<PreviewChartPanel[]>(() => {
  if (props.chartSet === "flight") {
    return flightRenderPanels(samples.value);
  }
  return trajectoryRenderPanels(samples.value);
});

const panels = computed<PreviewChartDisplayPanel[]>(() => {
  const tick = currentTick.value;
  const sample = currentSample.value;
  return renderPanels.value.map((panel) => ({
    ...panel,
    currentValue: currentValueForPanel(panel.kind, tick, sample),
    cursorFraction: cursorFractionForPanel(panel, tick),
  }));
});

function trajectoryRenderPanels(
  sourceSamples: readonly TelemetrySample[],
): PreviewChartPanel[] {
  const t = sourceSamples.map((s) => s.t);
  const omegaP = sourceSamples.map((s) => vectorComponent(s.omega_body, 0));
  const omegaQ = sourceSamples.map((s) => vectorComponent(s.omega_body, 1));
  const omegaR = sourceSamples.map((s) => vectorComponent(s.omega_body, 2));
  const speedMps = sourceSamples.map((s) => finiteOrNull(s.speed));
  const aoaDeg = sourceSamples.map((s) => radToDegOrNull(s.alpha));
  const altitudeM = sourceSamples.map((s) => finiteOrNull(s.alt));
  const qPa = sourceSamples.map((s) => finiteOrNull(s.q));

  return [
    {
      kind: "speed",
      title: "Rocket speed",
      unit: "m/s",
      traces: [lineTrace("speed", t, speedMps, "#38bdf8")],
      hasData: hasAnyNumeric(speedMps),
    },
    {
      kind: "omega",
      title: "Body rates",
      unit: "rad/s",
      traces: [
        lineTrace("p", t, omegaP, "#38bdf8"),
        lineTrace("q", t, omegaQ, "#f59e0b"),
        lineTrace("r", t, omegaR, "#a78bfa"),
      ],
      hasData:
        hasAnyNumeric(omegaP) || hasAnyNumeric(omegaQ) || hasAnyNumeric(omegaR),
    },
    {
      kind: "aoa",
      title: "Angle of attack",
      unit: "deg",
      traces: [lineTrace("AoA", t, aoaDeg, "#fb7185")],
      hasData: hasAnyNumeric(aoaDeg),
    },
    {
      kind: "altitude",
      title: "Altitude",
      unit: "m",
      traces: [lineTrace("Altitude", t, altitudeM, "#22c55e")],
      hasData: hasAnyNumeric(altitudeM),
    },
    {
      kind: "dynamic-pressure",
      title: "Dynamic pressure",
      unit: "Pa",
      traces: [lineTrace("q", t, qPa, "#f97316")],
      hasData: hasAnyNumeric(qPa),
    },
  ];
}

function flightRenderPanels(
  sourceSamples: readonly TelemetrySample[],
): PreviewChartPanel[] {
  const t = sourceSamples.map((s) => s.t);
  const rangeKm = sourceSamples.map((s) => horizontalRangeKm(s));
  const rangeDomain = finiteDomain(rangeKm);
  const altitudeKm = sourceSamples.map((s) => scaleFinite(s.alt, 0.001));
  const gLoad = sourceSamples.map((s) => finiteOrNull(s.g));
  const pitch = sourceSamples.map((s) => finiteOrNull(s.pitch));
  const roll = sourceSamples.map((s) => finiteOrNull(s.roll));
  const yaw = sourceSamples.map((s) => finiteOrNull(s.yaw));
  const omegaP = sourceSamples.map((s) => vectorComponent(s.omega_body, 0));
  const omegaQ = sourceSamples.map((s) => vectorComponent(s.omega_body, 1));
  const omegaR = sourceSamples.map((s) => vectorComponent(s.omega_body, 2));
  const mach = sourceSamples.map((s) => finiteOrNull(s.mach));
  const qKpa = sourceSamples.map((s) => scaleFinite(s.q, 0.001));
  const forceX = sourceSamples.map((s) =>
    scaleFinite(vectorComponent(s.forces_body, 0), 0.001),
  );
  const forceY = sourceSamples.map((s) =>
    scaleFinite(vectorComponent(s.forces_body, 1), 0.001),
  );
  const forceZ = sourceSamples.map((s) =>
    scaleFinite(vectorComponent(s.forces_body, 2), 0.001),
  );
  const finCount = Math.min(
    4,
    maxArrayLength(sourceSamples, (s) => s.fin_deflections),
  );
  const finTraces: Data[] = [];
  let finHasData = false;
  for (let i = 0; i < finCount; i += 1) {
    const fin = sourceSamples.map((s) =>
      radToDegOrNull(s.fin_deflections?.[i]),
    );
    finHasData = finHasData || hasAnyNumeric(fin);
    finTraces.push(lineTrace(`fin ${i + 1}`, t, fin, finColor(i)));
  }

  return [
    {
      kind: "flight-path-range",
      title: "Flight path -- range x altitude",
      unit: "altitude (km)",
      xTitle: "range (km)",
      cursorAxis: "range",
      xDomain: rangeDomain,
      wide: true,
      traces: [
        lineTrace("range-alt", rangeKm, altitudeKm, "#94a3b8", {
          hoverXLabel: "range",
          hoverYLabel: "altitude",
        }),
      ],
      hasData: hasAnyNumericPair(rangeKm, altitudeKm),
    },
    {
      kind: "flight-gload",
      title: "Acceleration -- G-load over time",
      unit: "g",
      traces: [lineTrace("g-load", t, gLoad, "#94a3b8")],
      hasData: hasAnyNumeric(gLoad),
    },
    {
      kind: "flight-attitude",
      title: "Attitude -- pitch / roll / yaw",
      unit: "deg",
      traces: [
        lineTrace("pitch", t, pitch, "#38bdf8"),
        lineTrace("roll", t, roll, "#f59e0b"),
        lineTrace("yaw", t, yaw, "#a78bfa"),
      ],
      hasData:
        hasAnyNumeric(pitch) || hasAnyNumeric(roll) || hasAnyNumeric(yaw),
    },
    {
      kind: "flight-body-rates",
      title: "Body angular rates -- rate-loop response",
      unit: "rad/s",
      traces: [
        lineTrace("p", t, omegaP, "#38bdf8"),
        lineTrace("q", t, omegaQ, "#f59e0b"),
        lineTrace("r", t, omegaR, "#a78bfa"),
      ],
      hasData:
        hasAnyNumeric(omegaP) || hasAnyNumeric(omegaQ) || hasAnyNumeric(omegaR),
    },
    {
      kind: "flight-fin-deflections",
      title: "Fin deflections -- actuator activity",
      unit: "deg",
      traces: finTraces,
      hasData: finHasData,
    },
    {
      kind: "flight-envelope",
      title: "Flight envelope -- Mach + dynamic pressure",
      unit: "Mach",
      secondaryUnit: "q (kPa)",
      traces: [
        lineTrace("Mach", t, mach, "#38bdf8"),
        lineTrace("q", t, qKpa, "#94a3b8", {
          dash: "dash",
          yaxis: "y2",
        }),
      ],
      hasData: hasAnyNumeric(mach) || hasAnyNumeric(qKpa),
    },
    {
      kind: "flight-body-loads",
      title: "Body loads -- forces",
      unit: "kN",
      traces: [
        lineTrace("Fx", t, forceX, "#38bdf8"),
        lineTrace("Fy", t, forceY, "#f59e0b"),
        lineTrace("Fz", t, forceZ, "#a78bfa"),
      ],
      hasData:
        hasAnyNumeric(forceX) || hasAnyNumeric(forceY) || hasAnyNumeric(forceZ),
    },
  ];
}

function setChartEl(kind: PreviewChartKind, el: Element | null): void {
  if (el instanceof HTMLDivElement) {
    chartEls.set(kind, el);
  } else {
    chartEls.delete(kind);
  }
}

onMounted(async () => {
  plotly = await loadPlotly();
  if (!disposed) {
    await nextTick();
    await renderAll();
  }
});

watch(
  [
    renderPanels,
    () => props.compact,
    () => props.variant,
    panelHeight,
    releaseTimeS,
  ],
  () => {
    void renderAll();
  },
  { flush: "post" },
);

onBeforeUnmount(() => {
  disposed = true;
  if (!plotly) return;
  for (const el of chartEls.values()) {
    plotly.purge(el as unknown as PlotlyHTMLElement);
  }
  chartEls.clear();
});

async function renderAll(): Promise<void> {
  if (!plotly) return;
  await nextTick();
  await Promise.all(
    renderPanels.value.map(async (panel) => {
      const el = chartEls.get(panel.kind);
      if (!el) return;
      await plotly!.react(el, panel.traces, layoutFor(panel), plotConfig);
    }),
  );
}

function normalizedCursorTime(): number {
  if (Number.isFinite(props.currentTimeS)) return props.currentTimeS;
  return props.source?.timeRange.start_s ?? 0;
}

function layoutFor(panel: PreviewChartPanel): Partial<Layout> {
  const mini = isMini.value;
  const shapes: Partial<Shape>[] = [];
  const usesTimeAxis = panel.xTitle == null;
  const releaseT = releaseTimeS.value;
  if (releaseT != null && usesTimeAxis) {
    shapes.push(releaseShape(releaseT));
  }
  const layout: Partial<Layout> = {
    autosize: true,
    height: panelHeight.value,
    margin: mini
      ? { l: 26, r: 6, t: 4, b: 16, pad: 0 }
      : { l: props.compact ? 38 : 52, r: 16, t: 10, b: 28, pad: 0 },
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: "#cbd5e1", size: mini ? 8 : 10 },
    showlegend: panel.traces.length > 1 && !props.compact && !mini,
    legend: { orientation: "h", x: 0, y: 1.18 },
    xaxis: {
      title:
        props.compact || mini ? undefined : { text: panel.xTitle ?? "t (s)" },
      showgrid: true,
      showticklabels: !mini,
      gridcolor: "rgba(148,163,184,0.14)",
      zeroline: false,
      color: "#94a3b8",
      fixedrange: true,
    },
    yaxis: {
      title: props.compact || mini ? undefined : { text: panel.unit },
      showgrid: true,
      showticklabels: !mini,
      gridcolor: "rgba(148,163,184,0.14)",
      zeroline: true,
      zerolinecolor: "rgba(148,163,184,0.25)",
      color: "#94a3b8",
      fixedrange: true,
    },
    shapes,
  };
  if (panel.secondaryUnit) {
    layout.yaxis2 = {
      title: props.compact || mini ? undefined : { text: panel.secondaryUnit },
      overlaying: "y",
      side: "right",
      showgrid: false,
      showticklabels: !mini,
      zeroline: false,
      color: "#94a3b8",
      fixedrange: true,
    };
  }
  return layout;
}

const plotConfig: Partial<Config> = {
  displayModeBar: false,
  responsive: true,
  scrollZoom: false,
};

function releaseShape(t_s: number): Partial<Shape> {
  return {
    type: "line",
    xref: "x",
    yref: "paper",
    x0: t_s,
    x1: t_s,
    y0: 0,
    y1: 1,
    line: {
      color: "rgba(251,113,133,0.85)",
      width: 1.5,
      dash: "dash",
    },
  };
}

function lineTrace(
  name: string,
  x: NumericPoint[],
  y: NumericPoint[],
  color: string,
  options: {
    dash?: PlotDash;
    hoverXLabel?: string;
    hoverYLabel?: string;
    yaxis?: "y" | "y2";
  } = {},
): Data {
  const line = options.dash
    ? { color, width: isMini.value ? 1.5 : 2, dash: options.dash }
    : { color, width: isMini.value ? 1.5 : 2 };
  const hoverXLabel = options.hoverXLabel ?? "t";
  const hoverYLabel = options.hoverYLabel ?? name;
  const hoverXSuffix = hoverXLabel === "range" ? " km" : " s";
  return {
    type: isMini.value ? "scatter" : "scattergl",
    mode: "lines",
    name,
    x,
    y,
    yaxis: options.yaxis,
    line,
    connectgaps: false,
    hoverinfo: isMini.value ? "skip" : undefined,
    hovertemplate: isMini.value
      ? undefined
      : `${hoverYLabel}: %{y:.3f}<br>${hoverXLabel}: %{x:.2f}${hoverXSuffix}<extra></extra>`,
  };
}

function currentValueForPanel(
  kind: PreviewChartKind,
  tick: ReturnType<TrajectorySource["tickAt"]>,
  sample: TelemetrySample | null,
): string {
  switch (kind) {
    case "speed":
      return tick ? `${tick.speed.toFixed(1)} m/s` : "no speed";
    case "omega":
      return tick?.omega_body
        ? tick.omega_body.map((v) => v.toFixed(2)).join(" / ")
        : "no rate samples";
    case "aoa":
      return tick?.alpha != null
        ? `${radToDeg(tick.alpha).toFixed(2)} deg`
        : "no AoA samples";
    case "altitude":
      return tick ? `${tick.alt.toFixed(0)} m` : "no altitude";
    case "dynamic-pressure":
      return tick ? `${tick.q.toFixed(0)} Pa` : "no q";
    case "flight-path-range": {
      const rangeKm = tick ? horizontalRangeKm(tick) : null;
      return tick && rangeKm != null
        ? `${rangeKm.toFixed(2)} / ${(tick.alt * 0.001).toFixed(2)} km`
        : "no range";
    }
    case "flight-gload":
      return tick ? `${tick.g.toFixed(2)} g` : "no g-load";
    case "flight-attitude":
      return tick
        ? `${tick.pitch.toFixed(1)} / ${tick.roll.toFixed(1)} / ${tick.yaw.toFixed(1)} deg`
        : "no attitude";
    case "flight-body-rates":
      return tick?.omega_body
        ? tick.omega_body.map((v) => v.toFixed(2)).join(" / ")
        : "no rate samples";
    case "flight-fin-deflections": {
      const maxDeflectionDeg = maxAbsDeg(tick?.finDeflections);
      return maxDeflectionDeg == null
        ? "no fin deflections"
        : `max ${maxDeflectionDeg.toFixed(1)} deg${
            tick?.anySaturated ? " SAT" : ""
          }`;
    }
    case "flight-envelope":
      return tick
        ? `M ${formatOptional(tick.mach, 2)} / q ${(tick.q * 0.001).toFixed(1)} kPa`
        : "no envelope";
    case "flight-body-loads": {
      const norm = vectorNorm(sample?.forces_body);
      return norm == null
        ? "no body forces"
        : `|F| ${(norm * 0.001).toFixed(2)} kN`;
    }
  }
}

function cursorFractionForPanel(
  panel: PreviewChartPanel,
  tick: ReturnType<TrajectorySource["tickAt"]>,
): number | null {
  if (panel.cursorAxis === "range") {
    const rangeKm = tick ? horizontalRangeKm(tick) : null;
    return domainFraction(rangeKm, panel.xDomain);
  }
  return timelineCursorFraction();
}

function timelineCursorFraction(): number | null {
  const range = props.source?.timeRange;
  if (!range) return null;
  const span = range.end_s - range.start_s;
  if (!Number.isFinite(span) || span <= 0) return null;
  return clamp01((normalizedCursorTime() - range.start_s) / span);
}

function cursorStyle(panel: PreviewChartDisplayPanel): Record<string, string> {
  const fraction = panel.cursorFraction ?? 0;
  const margin = plotMargins();
  return {
    left: `calc(${margin.left}px + (100% - ${
      margin.left + margin.right
    }px) * ${fraction})`,
    top: `${margin.top}px`,
    bottom: `${margin.bottom}px`,
  };
}

function plotMargins(): {
  left: number;
  right: number;
  top: number;
  bottom: number;
} {
  if (isMini.value) {
    return { left: 26, right: 6, top: 4, bottom: 16 };
  }
  return {
    left: props.compact ? 38 : 52,
    right: 16,
    top: 10,
    bottom: 28,
  };
}

function vectorComponent(
  v: readonly number[] | undefined,
  index: 0 | 1 | 2,
): NumericPoint {
  return v ? finiteOrNull(v[index]) : null;
}

function vectorNorm(v: readonly number[] | undefined): NumericPoint {
  if (!v || v.length === 0) return null;
  let sumSq = 0;
  for (const component of v) {
    if (typeof component !== "number" || !Number.isFinite(component)) {
      return null;
    }
    sumSq += component * component;
  }
  return Math.sqrt(sumSq);
}

function maxArrayLength<T>(
  values: readonly T[],
  pick: (value: T) => readonly number[] | undefined,
): number {
  let max = 0;
  for (const value of values) {
    const arr = pick(value);
    if (Array.isArray(arr) && arr.length > max) max = arr.length;
  }
  return max;
}

function maxAbsDeg(values: readonly number[] | undefined): number | null {
  if (!values || values.length === 0) return null;
  let max = 0;
  let hasValue = false;
  for (const value of values) {
    const finite = finiteOrNull(value);
    if (finite == null) continue;
    max = Math.max(max, Math.abs(radToDeg(finite)));
    hasValue = true;
  }
  return hasValue ? max : null;
}

function nearestTelemetrySampleAt(
  values: readonly TelemetrySample[],
  t_s: number,
): TelemetrySample | null {
  if (values.length === 0) return null;
  const target = Number.isFinite(t_s) ? t_s : values[0]!.t;
  let best = values[0]!;
  let bestDt = Math.abs(best.t - target);
  for (const sample of values) {
    if (!Number.isFinite(sample.t)) continue;
    const dt = Math.abs(sample.t - target);
    if (dt < bestDt) {
      best = sample;
      bestDt = dt;
    }
  }
  return best;
}

function horizontalRangeKm(value: {
  north_m?: number;
  east_m?: number;
}): NumericPoint {
  const north_m = finiteOrNull(value.north_m);
  const east_m = finiteOrNull(value.east_m);
  if (north_m == null || east_m == null) return null;
  return Math.hypot(north_m, east_m) * 0.001;
}

function finiteDomain(
  values: readonly NumericPoint[],
): { min: number; max: number } | undefined {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const value of values) {
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    min = Math.min(min, value);
    max = Math.max(max, value);
  }
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) {
    return undefined;
  }
  return { min, max };
}

function domainFraction(
  value: NumericPoint,
  domain: { min: number; max: number } | undefined,
): number | null {
  if (value == null || !domain) return null;
  const span = domain.max - domain.min;
  if (!Number.isFinite(span) || span <= 0) return null;
  return clamp01((value - domain.min) / span);
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

function scaleFinite(
  value: number | undefined | null,
  scale: number,
): NumericPoint {
  const finite = finiteOrNull(value);
  return finite == null ? null : finite * scale;
}

function formatOptional(value: number | undefined, digits: number): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(digits)
    : "--";
}

function finColor(index: number): string {
  const colors = ["#38bdf8", "#f59e0b", "#a78bfa", "#22c55e"];
  return colors[index % colors.length]!;
}

function finiteOrNull(value: number | undefined | null): NumericPoint {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function radToDeg(valueRad: number): number {
  return (valueRad * 180) / Math.PI;
}

function radToDegOrNull(valueRad: number | undefined | null): NumericPoint {
  return valueRad != null && Number.isFinite(valueRad)
    ? radToDeg(valueRad)
    : null;
}

function hasAnyNumeric(values: readonly NumericPoint[]): boolean {
  return values.some((v) => typeof v === "number" && Number.isFinite(v));
}

function hasAnyNumericPair(
  xs: readonly NumericPoint[],
  ys: readonly NumericPoint[],
): boolean {
  return xs.some(
    (x, index) =>
      typeof x === "number" &&
      Number.isFinite(x) &&
      typeof ys[index] === "number" &&
      Number.isFinite(ys[index]),
  );
}
</script>

<template>
  <section
    class="flex flex-col rounded-lg border border-line bg-graphite-surface"
    :class="[
      isMini
        ? 'preview-charts--mini min-h-0 overflow-hidden bg-graphite/90 shadow-xl backdrop-blur-md'
        : compact
          ? 'min-h-0 overflow-visible'
          : 'h-full min-h-[420px] overflow-hidden',
    ]"
    data-testid="preview-charts"
    :data-variant="variant"
    :data-chart-set="chartSet"
  >
    <header
      class="flex items-center justify-between gap-3 border-b border-line"
      :class="isMini ? 'px-2.5 py-2' : 'px-4 py-3'"
    >
      <div class="min-w-0">
        <h3
          class="font-semibold text-text-primary"
          :class="isMini ? 'text-2xs' : 'text-sm'"
        >
          {{ chartTitle }}
        </h3>
        <p
          class="truncate text-text-muted"
          :class="isMini ? 'font-mono text-3xs' : 'text-2xs'"
        >
          {{ source?.label ?? "No source" }}
        </p>
      </div>
      <div
        class="shrink-0 text-right font-mono tabular-nums text-text-secondary"
        :class="isMini ? 'text-3xs' : 'text-2xs'"
      >
        {{ normalizedCursorTime().toFixed(2) }} s
      </div>
    </header>

    <div
      class="grid flex-1"
      :class="
        isMini
          ? 'grid-cols-2 gap-1.5 p-2'
          : compact
            ? 'grid-cols-1 gap-2 p-3'
            : 'grid-cols-1 gap-2 p-3 xl:grid-cols-2'
      "
    >
      <section
        v-for="panel in panels"
        :key="panel.kind"
        class="min-h-0 rounded-md border border-line/80 bg-graphite-panel/60"
        :class="[
          isMini ? 'overflow-hidden' : '',
          panel.wide && !isMini && !compact ? 'xl:col-span-2' : '',
        ]"
        :data-testid="`preview-chart-panel-${panel.kind}`"
      >
        <header
          class="flex items-center justify-between border-b border-line/70"
          :class="isMini ? 'gap-1.5 px-2 py-1.5' : 'gap-3 px-3 py-2'"
        >
          <div class="min-w-0">
            <h4
              class="truncate font-medium text-text-primary"
              :class="isMini ? 'text-3xs' : 'text-xs'"
            >
              {{ panel.title }}
            </h4>
            <p
              v-if="!isMini"
              class="text-3xs uppercase text-text-tertiary"
            >
              {{ panel.unit }}
            </p>
          </div>
          <span
            class="shrink-0 truncate font-mono tabular-nums"
            :class="[
              isMini ? 'max-w-16 text-3xs' : 'text-2xs',
              panel.hasData ? 'text-text-secondary' : 'text-warning',
            ]"
            :data-testid="`preview-chart-current-${panel.kind}`"
          >
            {{ panel.currentValue }}
          </span>
        </header>
        <div class="relative">
          <div
            :ref="(el) => setChartEl(panel.kind, el as Element | null)"
            class="w-full"
            :style="{ height: `${panelHeight}px` }"
            :data-testid="`preview-chart-plot-${panel.kind}`"
          />
          <div
            v-if="panel.cursorFraction != null"
            class="pointer-events-none absolute z-20 w-px bg-sky-100/90 shadow-[0_0_8px_rgba(125,211,252,0.85)]"
            :style="cursorStyle(panel)"
            :data-testid="`preview-chart-cursor-${panel.kind}`"
            :data-cursor-axis="panel.cursorAxis ?? 'time'"
            :data-cursor-fraction="panel.cursorFraction.toFixed(6)"
          >
            <span
              class="absolute -left-1 top-0 h-2 w-2 -translate-y-1/2 rounded-full border border-sky-100/90 bg-graphite"
            />
          </div>
        </div>
      </section>
    </div>
  </section>
</template>
