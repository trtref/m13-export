<script setup lang="ts">
/**
 * GcsRangeView — Range Safety Officer (RSO) read-only mirror.
 *
 * Subscribes to the same flight WS as `GcsLiveView` via the shared
 * `useFlightStore`, but never sends commands. The RSO can:
 *   - watch the live KPIs, sparklines, and geofence map
 *   - log notes and cautions in their local advisory pad
 *
 * Hides Arm / Launch / Drive controls and has no in-flight command path.
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import {
  Activity,
  AlertTriangle,
  Eye,
  Gauge,
  Loader2,
  Mountain,
  ShieldCheck,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-vue-next";
import { t } from "@/i18n/useI18n";
import { useFlightStore } from "@/stores/useFlightStore";
import { useToastStore } from "@/stores/useToastStore";
import GcsMapPane from "@/components/gcs/GcsMapPane.vue";
import HudOverlay from "@/components/perceptual/HudOverlay.vue";
import { finiteTelemetryValues } from "@/lib/telemetry-values";
import NavigationHealthCard from "@/components/gcs/NavigationHealthCard.vue";
import TelemetrySourceBanner from "@/components/gcs/TelemetrySourceBanner.vue";
import {
  GCS_PHASES,
  gcsPhaseGroup,
  gcsPhaseIndex,
} from "@/lib/flight-phase-display";

const route = useRoute();
const flight = useFlightStore();
const toasts = useToastStore();

const flightId = computed(() => String(route.params.flightId ?? ""));

onMounted(async () => {
  if (!flightId.value) return;
  await flight.attach(flightId.value);
});
onBeforeUnmount(() => flight.detach());

// ── Elapsed clock ────────────────────────────────────────────────────
const now = ref(Date.now());
let clockTimer = 0;
onMounted(() => {
  clockTimer = window.setInterval(() => (now.value = Date.now()), 100);
});
onBeforeUnmount(() => window.clearInterval(clockTimer));

const elapsedClock = computed(() => {
  const t0 = flight.detail?.launchedAt;
  if (!t0) return "T-00:00.0";
  const ms = now.value - new Date(t0).getTime();
  if (ms < 0) return "T-00:00.0";
  const totalDeci = Math.floor(ms / 100);
  const mm = String(Math.floor(totalDeci / 600)).padStart(2, "0");
  const ss = String(Math.floor((totalDeci % 600) / 10)).padStart(2, "0");
  const dd = String(totalDeci % 10);
  return `T+ ${mm}:${ss}.${dd}`;
});

// ── Phase + link visuals (mirror of Live) ─────────────────────────────
const PHASES = GCS_PHASES;
const phaseIdx = computed(() => gcsPhaseIndex(flight.phase));

const linkColor = computed(() => {
  switch (flight.linkState) {
    case "open":
      return "text-success";
    case "lost":
      return "text-danger";
    case "connecting":
      return "text-warning";
    default:
      return "text-text-muted";
  }
});
const phaseColor = computed(() => {
  if (flight.phase === "safe_mode") return "text-danger";
  switch (gcsPhaseGroup(flight.phase)) {
    case "boost":
      return "text-warning";
    case "coast":
      return "text-accent";
    case "apogee":
      return "text-success";
    case "terminal":
    case "recovery":
      return "text-danger";
    default:
      return "text-text-secondary";
  }
});

// ── Sparklines ────────────────────────────────────────────────────────
const SAMPLE_WINDOW = 200;
const recent = computed(() => flight.telemetry.slice(-SAMPLE_WINDOW));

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
  finiteTelemetryValues(recent.value.map((s) => s.alt)),
);
const speedSeries = computed(() =>
  finiteTelemetryValues(recent.value.map((s) => s.speed)),
);
const qSeries = computed(() =>
  finiteTelemetryValues(recent.value.map((s) => s.q)),
);
const gSeries = computed(() =>
  finiteTelemetryValues(recent.value.map((s) => s.g)),
);

// ── RSO advisory pad ──────────────────────────────────────────────────
interface Advisory {
  id: string;
  ts: number;
  level: "note" | "caution";
  text: string;
}
const advisories = ref<Advisory[]>([]);
const draft = ref("");

function addAdvisory(level: Advisory["level"]) {
  const text = draft.value.trim();
  if (!text) {
    toasts.warning(t("gcs.toastEmptyAdvisory"));
    return;
  }
  const entry: Advisory = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    ts: Date.now(),
    level,
    text,
  };
  advisories.value.unshift(entry);
  draft.value = "";
  if (level === "caution") {
    toasts.info(t("gcs.toastCautionLogged"), entry.text);
  } else {
    toasts.success(t("gcs.toastNoteLogged"), entry.text);
  }
}

const advisoryColor = (l: Advisory["level"]) =>
  l === "caution"
    ? "text-warning border-warning/30 bg-warning/[0.06]"
    : "text-text-secondary border-line bg-graphite-deeper/30";

function fmtClock(ts: number) {
  const d = new Date(ts);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
}
</script>

<template>
  <div class="min-h-screen bg-graphite-deeper">
    <!-- TopBar — RSO badge, mission, elapsed, link, phase -->
    <header
      class="sticky top-0 z-20 flex items-center gap-6 border-b border-line bg-graphite-deeper/95 px-6 py-3 backdrop-blur-md"
    >
      <div class="space-y-0.5">
        <div class="text-2xs text-text-muted">{{ t("gcs.rangeOfficer") }}</div>
        <div class="font-display text-md font-medium text-text-primary">
          {{ flight.detail?.missionName ?? "—" }}
        </div>
      </div>

      <div
        class="ml-2 inline-flex items-center gap-2 rounded-full border border-accent/30 bg-accent/[0.05] px-3 py-1 text-2xs text-accent"
      >
        <Eye :size="11" :stroke-width="1.6" />
        <span>{{ t("gcs.readOnly") }}</span>
      </div>

      <div
        class="ml-6 flex items-center gap-3 rounded-full border border-line bg-graphite-deeper/40 px-4 py-1.5"
      >
        <Activity :size="11" :stroke-width="1.6" :class="phaseColor" />
        <span class="text-2xs" :class="phaseColor">
          {{ flight.phase.replace("_", " ") }}
        </span>
      </div>

      <div
        class="rounded-full border border-line bg-graphite-deeper/40 px-4 py-1.5 text-2xs tabular-nums text-text-secondary"
      >
        {{ elapsedClock }}
      </div>

      <div class="flex items-center gap-2 text-2xs" :class="linkColor">
        <Wifi
          v-if="flight.linkState === 'open'"
          :size="11"
          :stroke-width="1.6"
        />
        <Loader2
          v-else-if="flight.linkState === 'connecting'"
          :size="11"
          :stroke-width="1.6"
          class="animate-spin"
        />
        <WifiOff v-else :size="11" :stroke-width="1.6" />
        <span>{{ flight.linkState }}</span>
      </div>
    </header>

    <div class="px-6 pt-3">
      <TelemetrySourceBanner :source="flight.telemetrySource" />
      </div>

    <main class="mx-auto max-w-screen-2xl space-y-8 px-6 py-8">
      <!-- Perceptual HUD — same data the flight director sees, read-only. -->
      <NavigationHealthCard :frame="flight.detail?.lastTelemetry ?? null" />

      <HudOverlay
        :frame="flight.detail?.lastTelemetry ?? null"
        :phase="flight.phase"
      />

      <!-- KPI strip -->
      <section class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <div
          v-for="kpi in [
            {
              label: t('gcs.kpiAltitude'),
              icon: Mountain,
              value: flight.detail?.lastTelemetry?.alt,
              unit: 'm',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: t('gcs.kpiSpeed'),
              icon: Gauge,
              value: flight.detail?.lastTelemetry?.speed,
              unit: 'm/s',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: t('gcs.kpiGLoad'),
              icon: Activity,
              value: flight.detail?.lastTelemetry?.g,
              unit: 'g',
              fmt: (v: number) => v.toFixed(2),
            },
            {
              label: t('gcs.kpiDynPres'),
              icon: Zap,
              value: flight.detail?.lastTelemetry?.q,
              unit: 'Pa',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: t('gcs.kpiPitch'),
              icon: Activity,
              value: flight.detail?.lastTelemetry?.pitch,
              unit: '°',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: t('gcs.kpiSamples'),
              icon: Wifi,
              value: flight.detail?.sampleCount ?? 0,
              unit: '',
              fmt: (v: number) => String(v),
            },
          ]"
          :key="kpi.label"
          class="rounded-lg border border-line bg-graphite-surface/30 p-4"
        >
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <component :is="kpi.icon" :size="11" :stroke-width="1.6" />
            <span>{{ kpi.label }}</span>
          </div>
          <div
            class="mt-2 font-display text-2xl font-light tabular-nums text-text-primary"
          >
            {{
              kpi.value !== undefined && kpi.value !== null
                ? kpi.fmt(Number(kpi.value))
                : "—"
            }}<span class="ml-1 text-xs text-text-muted">{{ kpi.unit }}</span>
          </div>
        </div>
      </section>

      <!-- Phase timeline -->
      <section
        class="space-y-3 rounded-lg border border-line bg-graphite-surface/30 p-5"
      >
        <div class="text-2xs text-text-muted">{{ t("gcs.flightPhase") }}</div>
        <div class="flex items-center gap-3">
          <div
            v-for="(p, i) in PHASES"
            :key="p"
            class="flex flex-1 items-center gap-2"
          >
            <div
              class="h-1.5 flex-1 rounded-full transition-colors duration-500"
              :class="i <= phaseIdx ? 'bg-accent' : 'bg-line'"
            />
            <span
              class="text-2xs"
              :class="i === phaseIdx ? 'text-accent' : 'text-text-muted'"
            >
              {{ p.replace("_", " ") }}
            </span>
          </div>
        </div>
      </section>

      <!-- Map + sparklines -->
      <section class="grid grid-cols-1 gap-4 lg:grid-cols-[1.4fr_1fr]">
        <GcsMapPane />
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div
            v-for="chart in [
              { label: t('gcs.sparkAlt'), series: altSeries, color: '#4FB8D6' },
              {
                label: t('gcs.sparkSpeed'),
                series: speedSeries,
                color: '#E0B065',
              },
              { label: t('gcs.sparkQ'), series: qSeries, color: '#5DD39E' },
              { label: t('gcs.kpiGLoad'), series: gSeries, color: '#E68080' },
            ]"
            :key="chart.label"
            class="rounded-lg border border-line bg-graphite-surface/30 p-4"
          >
            <div class="text-2xs text-text-muted">
              {{ chart.label }}
            </div>
            <svg
              viewBox="0 0 300 80"
              preserveAspectRatio="none"
              class="mt-3 h-20 w-full"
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
            </svg>
          </div>
        </div>
      </section>

      <!-- RSO advisory pad -->
      <section class="rounded-lg border border-line bg-graphite-surface/30 p-5">
        <div class="flex items-center justify-between">
          <div class="text-2xs text-text-muted">{{ t("gcs.rsoPad") }}</div>
          <div class="font-mono text-3xs tabular-nums text-text-muted">
            {{
              advisories.length === 1
                ? t("gcs.entryOne", { n: advisories.length })
                : t("gcs.entryMany", { n: advisories.length })
            }}
          </div>
        </div>

        <div class="mt-4 flex flex-wrap items-center gap-3">
          <input
            v-model="draft"
            type="text"
            :placeholder="t('gcs.advisoryPlaceholder')"
            class="min-w-[260px] flex-1 rounded-md border border-line bg-graphite-deeper/30 px-3 py-2 font-mono text-3xs text-text-primary placeholder:text-text-muted focus:border-accent focus:outline-none focus:ring-0"
            @keydown.enter="addAdvisory('note')"
          />
          <button
            class="inline-flex items-center gap-2 rounded-full border border-line px-4 py-1.5 text-2xs text-text-secondary hover:text-text-primary"
            @click="addAdvisory('note')"
          >
            <ShieldCheck :size="11" :stroke-width="1.6" />
            <span>{{ t("gcs.note") }}</span>
          </button>
          <button
            class="inline-flex items-center gap-2 rounded-full border border-warning/40 bg-warning/[0.06] px-4 py-1.5 text-2xs text-warning hover:bg-warning/[0.12]"
            @click="addAdvisory('caution')"
          >
            <AlertTriangle :size="11" :stroke-width="1.6" />
            <span>{{ t("gcs.caution") }}</span>
          </button>
        </div>

        <ul v-if="advisories.length" class="mt-5 space-y-2">
          <li
            v-for="a in advisories"
            :key="a.id"
            class="flex items-baseline gap-3 rounded-md border px-3 py-2 font-mono text-3xs"
            :class="advisoryColor(a.level)"
          >
            <span class="tabular-nums opacity-70">{{ fmtClock(a.ts) }}</span>
            <span
              class="rounded-full border border-current/40 px-2 py-0.5 text-[10px]"
            >
              {{ a.level.replace("_", " ") }}
            </span>
            <span class="flex-1 leading-relaxed">{{ a.text }}</span>
          </li>
        </ul>
        <div
          v-else
          class="mt-5 rounded-md border border-dashed border-line p-6 text-center text-2xs text-text-muted"
        >
          {{ t("gcs.noAdvisories") }}
        </div>
      </section>
    </main>
  </div>
</template>
