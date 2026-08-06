<script setup lang="ts">
/**
 * ReplayPlayer — scrub through a finished flight's black-box CSV.
 *
 *  • Timeline scrubber (0..N-1 frame index)
 *  • Play/pause + 0.5×/1×/2×/4× speed
 *  • Live KPIs animated to the current frame
 *  • Sparklines for the full window with a moving cursor
 *  • Event lane: launch / anomaly markers along the bar
 *
 * Loads `/api/gcs/flights/{id}/telemetry-log` + `/events` once and renders
 * everything client-side — fast even for 5k-frame flights.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  Play,
  Pause,
  Rewind,
  FastForward,
  Loader2,
  Activity,
  Mountain,
  Gauge,
  Zap,
  AlertTriangle,
  Flag,
} from "lucide-vue-next";
import { fetchEvents, fetchTelemetryLog } from "@/api/gcs";
import type { FlightEvent, TelemetryFrame } from "@/api/gcs";
import { t } from "@/i18n/useI18n";
import { finiteTelemetryValues } from "@/lib/telemetry-values";
import NavigationHealthCard from "@/components/gcs/NavigationHealthCard.vue";

const props = defineProps<{ flightId: string }>();

const loading = ref(true);
const frames = ref<TelemetryFrame[]>([]);
const events = ref<FlightEvent[]>([]);

const idx = ref(0);
const playing = ref(false);
const speed = ref(1);
let raf = 0;
let lastT = 0;

async function load() {
  loading.value = true;
  try {
    const [logRes, evRes] = await Promise.all([
      fetchTelemetryLog(props.flightId),
      fetchEvents(props.flightId),
    ]);
    frames.value = logRes.frames;
    events.value = evRes.events;
    idx.value = 0;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
watch(() => props.flightId, load);

// ── Playback loop — advances `idx` based on wall-clock × `speed` ──────────
function tick(ts: number) {
  raf = requestAnimationFrame(tick);
  if (!playing.value || frames.value.length < 2) return;
  if (lastT === 0) {
    lastT = ts;
    return;
  }
  const dtWall = (ts - lastT) / 1000;
  lastT = ts;
  // Map wall time → telemetry time using the *flight's own* timestamps.
  const cur = frames.value[idx.value];
  const next = frames.value[idx.value + 1];
  if (!cur || !next) {
    playing.value = false;
    return;
  }
  const dtTelemetry = next.t - cur.t;
  if (dtTelemetry <= 0) {
    idx.value += 1;
    return;
  }
  const advance = (dtWall * speed.value) / dtTelemetry;
  // Use a fractional accumulator stored on the function via closure.
  (tick as unknown as { acc: number }).acc =
    ((tick as unknown as { acc: number }).acc ?? 0) + advance;
  while ((tick as unknown as { acc: number }).acc >= 1) {
    idx.value = Math.min(frames.value.length - 1, idx.value + 1);
    (tick as unknown as { acc: number }).acc -= 1;
    if (idx.value >= frames.value.length - 1) {
      playing.value = false;
      break;
    }
  }
}
onMounted(() => {
  raf = requestAnimationFrame(tick);
});
onBeforeUnmount(() => cancelAnimationFrame(raf));

function togglePlay() {
  if (idx.value >= frames.value.length - 1) idx.value = 0;
  playing.value = !playing.value;
  lastT = 0;
}
function rewind() {
  idx.value = 0;
  playing.value = false;
}
function setSpeed(s: number) {
  speed.value = s;
}

// ── Derived: current frame + sparkline data ─────────────────────────────
const current = computed<TelemetryFrame | null>(
  () => frames.value[idx.value] ?? null,
);
const tCurrent = computed(() => current.value?.t ?? 0);
const tMax = computed(() =>
  frames.value.length ? frames.value[frames.value.length - 1].t : 0,
);
const tMin = computed(() => (frames.value.length ? frames.value[0].t : 0));

function sparklinePath(values: number[], w: number, h: number): string {
  if (values.length < 2) return "";
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  return values
    .map((v, i) => {
      const x = (i / (values.length - 1)) * w;
      const y = h - ((v - min) / range) * h;
      return `${i === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

const altSeries = computed(() =>
  finiteTelemetryValues(frames.value.map((f) => f.alt)),
);
const speedSeries = computed(() =>
  finiteTelemetryValues(frames.value.map((f) => f.speed)),
);
const qSeries = computed(() =>
  finiteTelemetryValues(frames.value.map((f) => f.q)),
);
const gSeries = computed(() =>
  finiteTelemetryValues(frames.value.map((f) => f.g)),
);

const cursorPct = computed(() => {
  if (frames.value.length < 2) return 0;
  return (idx.value / (frames.value.length - 1)) * 100;
});

// Map an event → percentage along the bar.
// Events that carry a `t` (sim seconds) — e.g. anomalies — interpolate
// against the telemetry window. Status transitions land on the edges.
function eventPct(ev: FlightEvent): number {
  if (frames.value.length < 2) return 0;
  const first = frames.value[0];
  const last = frames.value[frames.value.length - 1];
  if (ev.type === "created" || ev.type === "launched") return 0;
  const t = (ev.t as number | undefined) ?? null;
  if (typeof t === "number") {
    return ((t - first.t) / (last.t - first.t)) * 100;
  }
  return 50;
}

const markers = computed(() => {
  return events.value
    .filter((e) =>
      ["launched", "anomaly", "armed", "engine_start"].includes(e.type),
    )
    .map((e) => ({
      ev: e,
      pct: Math.max(0, Math.min(100, eventPct(e))),
    }));
});

function markerColor(t: string): string {
  if (t === "anomaly") return "bg-warning";
  if (t === "launched" || t === "engine_start") return "bg-success";
  return "bg-accent";
}
function markerIcon(t: string) {
  if (t === "anomaly") return AlertTriangle;
  return Flag;
}

const hasData = computed(() => frames.value.length > 0);

// Format sim seconds as mm:ss.d
function formatT(t: number): string {
  if (!Number.isFinite(t)) return "--:--.-";
  const sign = t < 0 ? "-" : "+";
  const abs = Math.abs(t);
  const mm = String(Math.floor(abs / 60)).padStart(2, "0");
  const ss = (abs % 60).toFixed(1).padStart(4, "0");
  return `T${sign} ${mm}:${ss}`;
}
</script>

<template>
  <section
    class="space-y-6 rounded-lg border border-line bg-graphite-surface/30 p-6"
  >
    <div class="flex items-center justify-between">
      <div>
        <div class="text-2xs text-text-muted">
          {{ t("replayPlayer.subtitle") }}
        </div>
        <div
          v-if="hasData"
          class="mt-1 font-mono text-2xs tabular-nums text-text-secondary"
        >
          {{
            t("replayPlayer.framesRange", {
              n: frames.length,
              min: tMin.toFixed(1),
              max: tMax.toFixed(1),
            })
          }}
        </div>
      </div>
      <button
        v-if="hasData"
        class="rounded-full border border-line px-3 py-1.5 text-2xs text-text-muted transition-colors hover:text-text-primary"
        @click="load"
      >
        {{ t("replayPlayer.refresh") }}
      </button>
    </div>

    <div v-if="loading" class="grid place-items-center py-12">
      <Loader2
        :size="18"
        :stroke-width="1.5"
        class="animate-spin text-text-muted"
      />
    </div>

    <div
      v-else-if="!hasData"
      class="grid place-items-center py-12 text-2xs text-text-muted"
    >
      {{ t("replayPlayer.noTelemetry") }}
    </div>

    <template v-else>
      <NavigationHealthCard :frame="current" />

      <!-- KPIs animated to current frame -->
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-5">
        <div class="rounded-lg border border-line bg-graphite-deeper/40 p-3">
          <div class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Mountain :size="11" :stroke-width="1.6" />
            <span>{{ t("replayPlayer.alt") }}</span>
          </div>
          <div
            class="mt-1.5 font-display text-lg tabular-nums text-text-primary"
          >
            {{ current?.alt?.toFixed(0) ?? "—"
            }}<span class="ml-1 text-2xs text-text-muted">m</span>
          </div>
        </div>
        <div class="rounded-lg border border-line bg-graphite-deeper/40 p-3">
          <div class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Gauge :size="11" :stroke-width="1.6" />
            <span>{{ t("replayPlayer.speed") }}</span>
          </div>
          <div
            class="mt-1.5 font-display text-lg tabular-nums text-text-primary"
          >
            {{ current?.speed?.toFixed(0) ?? "—"
            }}<span class="ml-1 text-2xs text-text-muted">m/s</span>
          </div>
        </div>
        <div class="rounded-lg border border-line bg-graphite-deeper/40 p-3">
          <div class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Activity :size="11" :stroke-width="1.6" />
            <span>{{ t("replayPlayer.gLoad") }}</span>
          </div>
          <div
            class="mt-1.5 font-display text-lg tabular-nums text-text-primary"
          >
            {{ current?.g?.toFixed(2) ?? "—" }}
          </div>
        </div>
        <div class="rounded-lg border border-line bg-graphite-deeper/40 p-3">
          <div class="flex items-center gap-1.5 text-2xs text-text-muted">
            <Zap :size="11" :stroke-width="1.6" />
            <span>{{ t("replayPlayer.dynQ") }}</span>
          </div>
          <div
            class="mt-1.5 font-display text-lg tabular-nums text-text-primary"
          >
            {{ current?.q?.toFixed(0) ?? "—"
            }}<span class="ml-1 text-2xs text-text-muted">Pa</span>
          </div>
        </div>
        <div class="rounded-lg border border-line bg-graphite-deeper/40 p-3">
          <div class="text-2xs text-text-muted">
            {{ t("replayPlayer.phase") }}
          </div>
          <div class="mt-1.5 font-display text-lg text-text-primary">
            {{ current?.phase?.replace("_", " ") ?? "—" }}
          </div>
        </div>
      </div>

      <!-- Sparklines with a vertical cursor -->
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div
          v-for="chart in [
            {
              label: t('replayPlayer.chartAlt'),
              series: altSeries,
              color: '#4FB8D6',
            },
            {
              label: t('replayPlayer.chartSpeed'),
              series: speedSeries,
              color: '#E0B065',
            },
            {
              label: t('replayPlayer.chartDynQ'),
              series: qSeries,
              color: '#5DD39E',
            },
            {
              label: t('replayPlayer.chartGLoad'),
              series: gSeries,
              color: '#E68080',
            },
          ]"
          :key="chart.label"
          class="relative rounded-lg border border-line bg-graphite-deeper/40 p-3"
        >
          <div class="text-2xs text-text-muted">
            {{ chart.label }}
          </div>
          <svg
            viewBox="0 0 300 80"
            preserveAspectRatio="none"
            class="mt-2 h-16 w-full"
          >
            <line
              x1="0"
              y1="40"
              x2="300"
              y2="40"
              stroke="#222428"
              stroke-dasharray="2 4"
              stroke-width="0.4"
            />
            <path
              :d="sparklinePath(chart.series, 300, 80)"
              :stroke="chart.color"
              stroke-width="1.4"
              fill="none"
              stroke-linejoin="round"
            />
            <line
              :x1="(cursorPct / 100) * 300"
              y1="0"
              :x2="(cursorPct / 100) * 300"
              y2="80"
              stroke="#ffffff"
              stroke-width="0.5"
              opacity="0.5"
            />
          </svg>
        </div>
      </div>

      <!-- Event lane + scrubber -->
      <div class="space-y-2">
        <div class="relative h-6">
          <!-- markers -->
          <div
            v-for="(m, i) in markers"
            :key="`m-${i}`"
            class="pointer-events-none absolute -top-1 grid h-5 w-5 -translate-x-1/2 place-items-center"
            :style="{ left: `${m.pct}%` }"
            :title="m.ev.type"
          >
            <div
              class="grid h-3.5 w-3.5 place-items-center rounded-full"
              :class="markerColor(m.ev.type)"
            >
              <component
                :is="markerIcon(m.ev.type)"
                :size="8"
                :stroke-width="2"
                class="text-graphite-deeper"
              />
            </div>
          </div>
        </div>
        <input
          type="range"
          :min="0"
          :max="frames.length - 1"
          v-model.number="idx"
          step="1"
          class="w-full accent-accent"
          @input="playing = false"
        />
        <div
          class="flex items-center justify-between font-mono text-3xs tabular-nums text-text-muted"
        >
          <span>{{ formatT(tMin) }}</span>
          <span class="text-text-secondary">{{ formatT(tCurrent) }}</span>
          <span>{{ formatT(tMax) }}</span>
        </div>
      </div>

      <!-- Transport -->
      <div class="flex items-center justify-center gap-3">
        <button
          class="grid h-9 w-9 place-items-center rounded-full border border-line text-text-muted transition-colors hover:text-text-primary"
          :aria-label="t('replayPlayer.rewind')"
          @click="rewind"
        >
          <Rewind :size="14" :stroke-width="1.6" />
        </button>
        <button
          class="grid h-11 w-11 place-items-center rounded-full bg-accent text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)]"
          :aria-label="
            playing ? t('replayPlayer.pause') : t('replayPlayer.play')
          "
          @click="togglePlay"
        >
          <Pause v-if="playing" :size="16" :stroke-width="1.8" />
          <Play v-else :size="16" :stroke-width="1.8" />
        </button>
        <div
          class="ml-3 flex items-center gap-1 rounded-full border border-line p-0.5"
        >
          <button
            v-for="s in [0.5, 1, 2, 4]"
            :key="s"
            class="rounded-full px-2.5 py-1 text-2xs transition-colors"
            :class="
              speed === s
                ? 'bg-text-primary text-graphite-deeper'
                : 'text-text-muted hover:text-text-primary'
            "
            @click="setSpeed(s)"
          >
            {{ s }}×
          </button>
        </div>
        <span
          class="ml-3 inline-flex items-center gap-1 text-2xs text-text-muted"
        >
          <FastForward :size="11" :stroke-width="1.6" />
          {{ t("replayPlayer.frameCount", { i: idx + 1, n: frames.length }) }}
        </span>
      </div>
    </template>
  </section>
</template>
