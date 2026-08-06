<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
/**
 * GncSignalExplorer — the "Explore" display mode of the GNC Live Lab.
 *
 * A PlotJuggler-style ad-hoc plotter, native to our own interface: it derives
 * the plottable-signal universe from the active + reference `TelemetryDataset`
 * (via `gncSignalCatalog`) and lets an engineer plot ANY field against time,
 * or ANY field against ANY field (phase-plane), with zero per-signal code and
 * no touch to the fixed `CHART_DEFINITIONS` registry.
 *
 * Deliberately self-contained (Rule #23): it owns its OWN Plotly root and does
 * NOT register in the panel's `livePlotHosts` set, so it is fully outside the
 * `GNC_LIVE_PLOT_ROOT_BUDGET` accounting and the panel's draw dispatch.
 *
 * Honesty (Rule #36): reference traces are drawn only when the reference run
 * actually carries the signal; gaps stay gaps. Fail-loud (Rule #13): an XY
 * request across two different time bases is refused (surfaced as a note),
 * never silently interpolated.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type * as PlotlyTypes from "plotly.js-dist-min";

import { t } from "@/i18n/useI18n";
import { loadPlotly } from "@/lib/plotly-loader";
import type { TelemetryDataset } from "@/lib/mock-telemetry";
import {
  applyTransform,
  buildSignalCatalog,
  buildXySeries,
  extractSignal,
  GROUP_ORDER,
  mergeCatalogs,
  signalByKey,
  signalSourceOf,
  type SignalDescriptor,
  type SignalGroup,
  type SignalSource,
  type SignalTransform,
} from "@/lib/gncSignalCatalog";

interface Props {
  current: TelemetryDataset | null;
  reference: TelemetryDataset | null;
  compact?: boolean;
}
const props = withDefaults(defineProps<Props>(), { compact: false });

// ── Local chart palette (mirrors the panel's PALETTE; a handful of hexes,
//    kept local so this surface stays decoupled from the 10k-line panel). ──
const PALETTE = {
  bg: "#060708",
  line: "#2A2D33",
  text: "#C2C9D8",
  textPrimary: "#F0F1F3",
  reference: "#8A929E",
} as const;
const SERIES_COLORS = [
  "#4FB8D6",
  "#E5B94B",
  "#7FD68A",
  "#D67F9E",
  "#9E86D6",
  "#D6A44F",
  "#5AD6C7",
  "#D65A5A",
] as const;

const MAX_SELECTED = 8;

type PlotMode = "time" | "xy";

// ── State ──────────────────────────────────────────────────────────────
const mode = ref<PlotMode>("time");
const selectedY = ref<string[]>([]);
const xKey = ref<string | null>(null);
const transform = ref<SignalTransform>("raw");
const search = ref<string>("");

// ── Catalog (current ∪ reference) ──────────────────────────────────────
const catalog = computed<SignalDescriptor[]>(() =>
  mergeCatalogs(
    buildSignalCatalog(props.current),
    buildSignalCatalog(props.reference),
  ),
);
const hasData = computed<boolean>(() => catalog.value.length > 0);

const filteredCatalog = computed<SignalDescriptor[]>(() => {
  const q = search.value.trim().toLowerCase();
  if (q === "") return catalog.value;
  return catalog.value.filter(
    (d) =>
      d.label.toLowerCase().includes(q) || d.key.toLowerCase().includes(q),
  );
});

interface SignalGroupBucket {
  group: SignalGroup;
  signals: SignalDescriptor[];
}
const groupedCatalog = computed<SignalGroupBucket[]>(() => {
  const buckets = new Map<SignalGroup, SignalDescriptor[]>();
  for (const d of filteredCatalog.value) {
    const list = buckets.get(d.group) ?? [];
    list.push(d);
    buckets.set(d.group, list);
  }
  return GROUP_ORDER.filter((g) => buckets.has(g)).map((group) => ({
    group,
    signals: buckets.get(group) ?? [],
  }));
});

// ── Selection helpers ──────────────────────────────────────────────────
const xSource = computed<SignalSource | null>(() =>
  xKey.value ? signalSourceOf(xKey.value) : null,
);

/** Y keys that are actually plottable in the current mode. In XY mode a Y
 *  must share the X signal's source (aligned time base), else it is refused. */
const plottableYKeys = computed<string[]>(() => {
  if (mode.value === "time") return selectedY.value;
  if (xKey.value === null) return [];
  return selectedY.value.filter((k) => signalSourceOf(k) === xSource.value);
});
const crossSourceBlocked = computed<number>(() =>
  mode.value === "xy"
    ? selectedY.value.length - plottableYKeys.value.length
    : 0,
);
const hasSelection = computed<boolean>(() =>
  mode.value === "time"
    ? selectedY.value.length > 0
    : xKey.value !== null && plottableYKeys.value.length > 0,
);
const atCap = ref<boolean>(false);

function isSelected(key: string): boolean {
  return selectedY.value.includes(key);
}
function isDisabled(key: string): boolean {
  // In XY mode, Y signals from a different source than X can't be paired.
  if (mode.value !== "xy" || xKey.value === null) return false;
  if (key === xKey.value) return true;
  return signalSourceOf(key) !== xSource.value;
}
function toggleY(key: string): void {
  atCap.value = false;
  if (isSelected(key)) {
    selectedY.value = selectedY.value.filter((k) => k !== key);
    return;
  }
  if (selectedY.value.length >= MAX_SELECTED) {
    atCap.value = true;
    return;
  }
  selectedY.value = [...selectedY.value, key];
}
function removeY(key: string): void {
  selectedY.value = selectedY.value.filter((k) => k !== key);
  atCap.value = false;
}
function clearSelection(): void {
  selectedY.value = [];
  atCap.value = false;
}

watch(mode, (next) => {
  atCap.value = false;
  // Leaving XY: forget the X pick so re-entering starts clean.
  if (next === "time") xKey.value = null;
});

// ── Labels ─────────────────────────────────────────────────────────────
function groupLabel(group: SignalGroup): string {
  return t(`gncLiveLab.explore.group.${group}`);
}
function sourceLabel(source: SignalSource): string {
  return source === "gnc"
    ? t("gncLiveLab.explore.sourceGnc")
    : t("gncLiveLab.explore.sourceSample");
}
function keyLabel(key: string): string {
  return signalByKey(catalog.value, key)?.label ?? key;
}
function keyUnit(key: string): string {
  return signalByKey(catalog.value, key)?.unit ?? "—";
}

// ── Plotly rendering (own root, outside the panel budget) ──────────────
const hostEl = ref<HTMLDivElement | null>(null);
let plotly: Awaited<ReturnType<typeof loadPlotly>> | null = null;
let resizeObserver: ResizeObserver | null = null;
let redrawing = false;
let redrawQueued = false;

const PLOT_CONFIG: Partial<PlotlyTypes.Config> = {
  responsive: true,
  displayModeBar: false,
};

function axisTitle(keys: string[]): string {
  if (keys.length === 0) return t("gncLiveLab.explore.valueAxis");
  const units = new Set(keys.map(keyUnit));
  if (units.size === 1) {
    const unit = [...units][0];
    return unit === "—"
      ? t("gncLiveLab.explore.valueAxis")
      : `${t("gncLiveLab.explore.valueAxis")} (${unit})`;
  }
  return `${t("gncLiveLab.explore.valueAxis")} (${t("gncLiveLab.explore.mixedUnits")})`;
}

function baseAxis(): Partial<PlotlyTypes.LayoutAxis> {
  return {
    showgrid: true,
    gridcolor: PALETTE.line,
    zeroline: false,
    linecolor: PALETTE.line,
    tickfont: {
      family: "JetBrains Mono, ui-monospace",
      size: 10,
      color: PALETTE.text,
    },
    title: { font: { family: "Inter", size: 11, color: PALETTE.text } },
  } as Partial<PlotlyTypes.LayoutAxis>;
}

function buildLayout(): Partial<PlotlyTypes.Layout> {
  const keys = plottableYKeys.value;
  const xText =
    mode.value === "time"
      ? t("gncLiveLab.explore.timeAxis")
      : xKey.value
        ? `${keyLabel(xKey.value)}${keyUnit(xKey.value) === "—" ? "" : ` (${keyUnit(xKey.value)})`}`
        : "";
  return {
    paper_bgcolor: PALETTE.bg,
    plot_bgcolor: PALETTE.bg,
    autosize: true,
    margin: props.compact
      ? { t: 6, r: 10, b: 30, l: 46 }
      : { t: 10, r: 18, b: 38, l: 56 },
    showlegend: true,
    legend: {
      orientation: "h",
      font: { family: "Inter", size: 10, color: PALETTE.text },
      bgcolor: "rgba(0,0,0,0)",
    },
    xaxis: { ...baseAxis(), title: { text: xText, font: baseAxis().title?.font } },
    yaxis: {
      ...baseAxis(),
      title: { text: axisTitle(keys), font: baseAxis().title?.font },
    },
  };
}

interface RunRef {
  role: "current" | "reference";
  dataset: TelemetryDataset;
}
function runRefs(): RunRef[] {
  const out: RunRef[] = [];
  if (props.current) out.push({ role: "current", dataset: props.current });
  if (props.reference)
    out.push({ role: "reference", dataset: props.reference });
  return out;
}

function traceName(key: string, role: "current" | "reference"): string {
  const label = keyLabel(key);
  return role === "reference"
    ? `${label} · ${t("gncLiveLab.explore.referenceSuffix")}`
    : label;
}

function buildTimeTraces(): PlotlyTypes.Data[] {
  const traces: PlotlyTypes.Data[] = [];
  selectedY.value.forEach((key, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    for (const run of runRefs()) {
      const series = applyTransform(
        extractSignal(run.dataset, key),
        transform.value,
      );
      if (!series.v.some((x) => x !== null)) continue;
      traces.push({
        x: series.t,
        y: series.v,
        type: "scatter",
        mode: "lines",
        name: traceName(key, run.role),
        connectgaps: false,
        line: {
          color,
          width: run.role === "reference" ? 1.2 : 1.8,
          dash: run.role === "reference" ? "dash" : "solid",
        },
        opacity: run.role === "reference" ? 0.65 : 1,
      } as unknown as PlotlyTypes.Data);
    }
  });
  return traces;
}

function buildXyTraces(): PlotlyTypes.Data[] {
  const traces: PlotlyTypes.Data[] = [];
  const x = xKey.value;
  if (x === null) return traces;
  plottableYKeys.value.forEach((key, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    for (const run of runRefs()) {
      const xy = buildXySeries(run.dataset, x, key, "raw", transform.value);
      if (xy.x.length === 0) continue;
      traces.push({
        x: xy.x,
        y: xy.y,
        type: "scatter",
        mode: "markers",
        name: traceName(key, run.role),
        marker: {
          color,
          size: run.role === "reference" ? 3 : 4,
          opacity: run.role === "reference" ? 0.5 : 0.9,
        },
      } as unknown as PlotlyTypes.Data);
    }
  });
  return traces;
}

function buildTraces(): PlotlyTypes.Data[] {
  return mode.value === "time" ? buildTimeTraces() : buildXyTraces();
}

async function redraw(): Promise<void> {
  if (redrawing) {
    redrawQueued = true;
    return;
  }
  redrawing = true;
  try {
    const host = hostEl.value;
    if (!host || !hasSelection.value) return;
    if (!plotly) plotly = await loadPlotly();
    await plotly.react(host, buildTraces(), buildLayout(), PLOT_CONFIG);
  } finally {
    redrawing = false;
    if (redrawQueued) {
      redrawQueued = false;
      void redraw();
    }
  }
}

watch(
  [mode, selectedY, xKey, transform, () => props.current, () => props.reference],
  () => {
    void redraw();
  },
  { deep: true, flush: "post" },
);

onMounted(() => {
  if (typeof ResizeObserver !== "undefined" && hostEl.value) {
    resizeObserver = new ResizeObserver(() => {
      if (plotly && hostEl.value && hasSelection.value) {
        void plotly.Plots.resize(hostEl.value);
      }
    });
    resizeObserver.observe(hostEl.value);
  }
  if (hasSelection.value) void redraw();
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  if (plotly && hostEl.value) plotly.purge(hostEl.value);
});
</script>

<template>
  <div
    class="flex min-h-0 min-w-0 flex-col gap-2"
    data-testid="gnc-signal-explorer"
    :data-mode="mode"
  >
    <!-- ── Controls row ─────────────────────────────────────────── -->
    <div class="flex flex-wrap items-center gap-2">
      <div
        class="inline-flex overflow-hidden rounded border border-line/70 bg-graphite-deeper"
        role="group"
        :aria-label="t('gncLiveLab.explore.title')"
      >
        <button
          type="button"
          class="px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            mode === 'time'
              ? 'bg-accent text-graphite-deeper'
              : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
          "
          :aria-pressed="mode === 'time'"
          data-testid="explore-mode-time"
          @click="mode = 'time'"
        >
          {{ t("gncLiveLab.explore.modeTime") }}
        </button>
        <button
          type="button"
          class="-ms-px border-s border-line/70 px-2.5 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            mode === 'xy'
              ? 'bg-accent text-graphite-deeper'
              : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
          "
          :aria-pressed="mode === 'xy'"
          data-testid="explore-mode-xy"
          @click="mode = 'xy'"
        >
          {{ t("gncLiveLab.explore.modeXy") }}
        </button>
      </div>

      <div
        class="inline-flex overflow-hidden rounded border border-line/70 bg-graphite-deeper"
        role="group"
        :aria-label="t('gncLiveLab.explore.transform')"
      >
        <button
          type="button"
          class="px-2 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            transform === 'raw'
              ? 'bg-accent text-graphite-deeper'
              : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
          "
          :aria-pressed="transform === 'raw'"
          data-testid="explore-transform-raw"
          @click="transform = 'raw'"
        >
          {{ t("gncLiveLab.explore.transformRaw") }}
        </button>
        <button
          type="button"
          class="-ms-px border-s border-line/70 px-2 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            transform === 'abs'
              ? 'bg-accent text-graphite-deeper'
              : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
          "
          :aria-pressed="transform === 'abs'"
          data-testid="explore-transform-abs"
          @click="transform = 'abs'"
        >
          {{ t("gncLiveLab.explore.transformAbs") }}
        </button>
        <button
          type="button"
          class="-ms-px border-s border-line/70 px-2 py-1 text-3xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          :class="
            transform === 'derivative'
              ? 'bg-accent text-graphite-deeper'
              : 'text-text-secondary hover:bg-line/40 hover:text-text-primary'
          "
          :aria-pressed="transform === 'derivative'"
          data-testid="explore-transform-deriv"
          @click="transform = 'derivative'"
        >
          {{ t("gncLiveLab.explore.transformDeriv") }}
        </button>
      </div>

      <label
        v-if="mode === 'xy'"
        class="flex items-center gap-1.5 text-3xs"
      >
        <span class="uppercase tracking-wide text-text-muted">
          {{ t("gncLiveLab.explore.xAxis") }}
        </span>
        <select
          v-model="xKey"
          class="rounded border border-line/70 bg-graphite-deeper px-1.5 py-1 text-2xs text-text-primary focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
          data-testid="explore-x-select"
        >
          <option
            :value="null"
            disabled
          >
            {{ t("gncLiveLab.explore.xAxisPick") }}
          </option>
          <optgroup
            v-for="grp in groupedCatalog"
            :key="`x-${grp.group}`"
            :label="groupLabel(grp.group)"
          >
            <option
              v-for="sig in grp.signals"
              :key="`x-${sig.key}`"
              :value="sig.key"
            >
              {{ sig.label }}{{ sig.unit === "—" ? "" : ` (${sig.unit})` }}
            </option>
          </optgroup>
        </select>
      </label>

      <input
        v-model="search"
        type="search"
        class="min-w-[8rem] flex-1 rounded border border-line/70 bg-graphite-deeper px-2 py-1 text-2xs text-text-primary placeholder:text-text-muted focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
        :placeholder="t('gncLiveLab.explore.searchPlaceholder')"
        data-testid="explore-search"
      >
    </div>

    <!-- ── Selected chips ───────────────────────────────────────── -->
    <div
      v-if="selectedY.length > 0"
      class="flex flex-wrap items-center gap-1.5"
      data-testid="explore-selected"
    >
      <span
        v-for="key in selectedY"
        :key="`chip-${key}`"
        class="inline-flex items-center gap-1 rounded border border-line/60 bg-graphite-deeper/60 px-1.5 py-0.5 text-3xs text-text-secondary"
        :data-chip="key"
      >
        {{ keyLabel(key) }}
        <button
          type="button"
          class="text-text-muted hover:text-danger"
          :aria-label="t('gncLiveLab.explore.remove', { label: keyLabel(key) })"
          @click="removeY(key)"
        >
          ×
        </button>
      </span>
      <button
        type="button"
        class="text-3xs text-text-muted underline-offset-2 hover:text-text-primary hover:underline"
        data-testid="explore-clear"
        @click="clearSelection"
      >
        {{ t("gncLiveLab.explore.clear") }}
      </button>
    </div>

    <!-- ── Notes ────────────────────────────────────────────────── -->
    <p
      v-if="atCap"
      class="text-3xs text-nominal"
      data-testid="explore-cap-note"
    >
      {{ t("gncLiveLab.explore.capNote", { max: MAX_SELECTED }) }}
    </p>
    <p
      v-if="crossSourceBlocked > 0"
      class="text-3xs text-nominal"
      data-testid="explore-crosssource-note"
    >
      {{ t("gncLiveLab.explore.crossSourceBlocked", { count: crossSourceBlocked }) }}
    </p>

    <!-- ── Body: picker + plot ──────────────────────────────────── -->
    <div class="grid min-h-0 flex-1 grid-cols-1 gap-2 md:grid-cols-[minmax(11rem,16rem)_minmax(0,1fr)]">
      <!-- Signal picker -->
      <div
        class="min-h-0 overflow-y-auto rounded border border-line/40 bg-graphite-deeper/35 p-1.5 [scrollbar-width:thin]"
        data-testid="explore-signal-list"
      >
        <p
          v-if="!hasData"
          class="p-2 text-2xs text-text-muted"
        >
          {{ t("gncLiveLab.explore.emptyNoData") }}
        </p>
        <template v-else>
          <div
            v-for="grp in groupedCatalog"
            :key="grp.group"
            class="mb-1.5"
          >
            <div
              class="px-1 py-0.5 text-3xs font-medium uppercase tracking-wide text-text-muted"
            >
              {{ groupLabel(grp.group) }}
            </div>
            <button
              v-for="sig in grp.signals"
              :key="sig.key"
              type="button"
              class="flex w-full items-center justify-between gap-1 rounded px-1.5 py-1 text-start text-2xs transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-35"
              :class="
                isSelected(sig.key)
                  ? 'bg-accent/20 text-text-primary'
                  : 'text-text-secondary hover:bg-line/30 hover:text-text-primary'
              "
              :aria-pressed="isSelected(sig.key)"
              :disabled="isDisabled(sig.key)"
              :data-signal="sig.key"
              @click="toggleY(sig.key)"
            >
              <span class="truncate">{{ sig.label }}</span>
              <span class="flex shrink-0 items-center gap-1 text-3xs text-text-muted">
                <span>{{ sig.unit }}</span>
                <span
                  class="rounded bg-line/40 px-1 py-px uppercase"
                  :title="sourceLabel(sig.source)"
                >
                  {{ sig.source === "gnc" ? "G" : "S" }}
                </span>
              </span>
            </button>
          </div>
        </template>
      </div>

      <!-- Plot -->
      <div
        class="relative min-h-[16rem] overflow-hidden rounded border border-line/40 bg-graphite-deeper/35"
      >
        <div
          v-show="hasSelection"
          ref="hostEl"
          class="h-full w-full"
          data-testid="explore-plot-host"
        />
        <div
          v-if="!hasData"
          class="absolute inset-0 flex items-center justify-center p-4 text-center text-2xs text-text-muted"
        >
          {{ t("gncLiveLab.explore.emptyNoData") }}
        </div>
        <div
          v-else-if="mode === 'xy' && xKey === null"
          class="absolute inset-0 flex items-center justify-center p-4 text-center text-2xs text-text-muted"
          data-testid="explore-hint-nox"
        >
          {{ t("gncLiveLab.explore.emptyNoX") }}
        </div>
        <div
          v-else-if="!hasSelection"
          class="absolute inset-0 flex items-center justify-center p-4 text-center text-2xs text-text-muted"
          data-testid="explore-hint-noselection"
        >
          {{ t("gncLiveLab.explore.emptyNoSelection") }}
        </div>
      </div>
    </div>
  </div>
</template>
