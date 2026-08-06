<script setup lang="ts">
/**
 * GcsAnalysisView — post-flight intelligence (DESIGN_VISION §10.2).
 *
 *  • Hero KPI strip: peak altitude · max-Q · max-g · apogee time · impulse proxy
 *  • Phase timeline visualisation
 *  • Pitch-deviation panel (boost-only window)
 *  • Recommendations: rule-based warnings + advice + auto-tuning hints
 *
 * Pulls `/api/gcs/flights/{id}/analysis` (computed server-side from the
 * black-box CSV). Re-runs the rules on every visit so an engineer can
 * iterate the rule book without redeploying.
 */
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  Loader2,
  ChevronLeft,
  Mountain,
  Gauge,
  Zap,
  Activity,
  Clock,
  Flame,
  AlertTriangle,
  CheckCircle2,
  Lightbulb,
  Wrench,
} from "lucide-vue-next";
import { fetchAnalysis, fetchTelemetryLog, getFlight } from "@/api/gcs";
import type {
  FlightAnalysisReport,
  FlightDetail,
  TelemetryFrame,
} from "@/api/gcs";
import { t } from "@/i18n/useI18n";
import { useToastStore } from "@/stores/useToastStore";
import { finiteTelemetryValues } from "@/lib/telemetry-values";

const route = useRoute();
const router = useRouter();
const toasts = useToastStore();

const flightId = computed(() => String(route.params.flightId ?? ""));
const detail = ref<FlightDetail | null>(null);
const report = ref<FlightAnalysisReport | null>(null);
const frames = ref<TelemetryFrame[]>([]);
const loading = ref(true);

async function load() {
  loading.value = true;
  try {
    const [d, r, log] = await Promise.all([
      getFlight(flightId.value),
      fetchAnalysis(flightId.value),
      fetchTelemetryLog(flightId.value),
    ]);
    detail.value = d;
    report.value = r;
    frames.value = log.frames;
  } catch (e: unknown) {
    toasts.error(t("gcs.toastAnalysisFailed"), (e as Error).message);
  } finally {
    loading.value = false;
  }
}
onMounted(load);
watch(flightId, load);

// ── Sparklines (same renderer as ReplayPlayer for consistency) ────────────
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
const gSeries = computed(() =>
  finiteTelemetryValues(frames.value.map((f) => f.g)),
);
const pitchDevSeries = computed(() =>
  finiteTelemetryValues(
  frames.value
      .filter((f) => f.phase === "boost")
      .map((f) =>
        typeof f.pitch === "number" && Number.isFinite(f.pitch)
          ? Math.abs(f.pitch - 90)
          : null,
      ),
  ),
);

// ── Phase timeline visualisation (proportional bar) ───────────────────────
const phaseColours: Record<string, string> = {
  pre_launch: "#3a3d44",
  boost: "#E0B065",
  coast: "#4FB8D6",
  apogee: "#5DD39E",
  terminal: "#E68080",
  recovery: "#7e8290",
};

const phaseSegments = computed(() => {
  const r = report.value;
  if (!r || r.phaseTimeline.length === 0) return [];
  const t0 = r.phaseTimeline[0].t0;
  const t1 = r.phaseTimeline[r.phaseTimeline.length - 1].t1;
  const span = Math.max(0.001, t1 - t0);
  return r.phaseTimeline.map((p) => ({
    phase: p.phase,
    pct: ((p.t1 - p.t0) / span) * 100,
    color: phaseColours[p.phase] ?? "#3a3d44",
    label: p.phase.replace("_", " "),
    duration: p.t1 - p.t0,
  }));
});
const coastDurationS = computed<number | null>(() => {
  const timeline = report.value?.phaseTimeline;
  if (!timeline) return null;
  const durations = timeline
    .filter((phase) => phase.phase === "coast")
    .map((phase) => phase.t1 - phase.t0)
    .filter((duration) => Number.isFinite(duration) && duration >= 0);
  return durations.length > 0
    ? durations.reduce((total, duration) => total + duration, 0)
    : null;
});

// ── Severity badge mapping ────────────────────────────────────────────────
const severityClass: Record<
  string,
  { border: string; bg: string; text: string; icon: typeof AlertTriangle }
> = {
  info: {
    border: "border-text-muted/30",
    bg: "bg-graphite-deeper/40",
    text: "text-text-secondary",
    icon: CheckCircle2,
  },
  advice: {
    border: "border-accent/30",
    bg: "bg-accent/[0.06]",
    text: "text-accent",
    icon: Lightbulb,
  },
  warn: {
    border: "border-warning/30",
    bg: "bg-warning/[0.06]",
    text: "text-warning",
    icon: AlertTriangle,
  },
};
function sev(s: string) {
  return severityClass[s] ?? severityClass.info;
}

const recCount = computed(() => ({
  warn:
    report.value?.recommendations.filter((r) => r.severity === "warn").length ??
    0,
  advice:
    report.value?.recommendations.filter((r) => r.severity === "advice")
      .length ?? 0,
  info:
    report.value?.recommendations.filter((r) => r.severity === "info").length ??
    0,
}));
</script>

<template>
  <div class="mx-auto max-w-6xl space-y-12 px-6 pb-24 pt-24">
    <!-- Loading -->
    <div v-if="loading" class="grid place-items-center py-32">
      <Loader2
        :size="20"
        :stroke-width="1.5"
        class="animate-spin text-text-muted"
      />
    </div>

    <template v-else-if="report && detail">
      <!-- Header -->
      <header
        class="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-8"
      >
        <div class="space-y-3">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.groundControlIntel") }}
          </div>
          <h1
            class="font-display font-light tracking-tighter text-text-primary"
            style="
              font-size: clamp(1.8rem, 3.5vw, 2.5rem);
              letter-spacing: -0.025em;
            "
          >
            {{ detail.missionName }}.
          </h1>
          <p
            class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
          >
            {{ t("gcs.analysisSubtitle") }}
          </p>
        </div>
        <div class="flex items-center gap-3">
          <button
            class="inline-flex items-center gap-2 text-2xs text-text-muted transition-colors hover:text-text-primary"
            @click="router.push({ name: 'gcs.post', params: { flightId } })"
          >
            <ChevronLeft :size="11" :stroke-width="1.6" />
            <span>{{ t("gcs.postFlight") }}</span>
          </button>
          <button
            class="rounded-full border border-line px-3 py-1.5 text-2xs text-text-muted transition-colors hover:text-text-primary"
            @click="load"
          >
            {{ t("gcs.rerunRules") }}
          </button>
        </div>
      </header>

      <!-- Empty data guard -->
      <div
        v-if="report.sampleCount === 0"
        class="grid place-items-center rounded-2xl border border-dashed border-line py-20 text-center"
      >
        <div class="text-2xs text-text-muted">
          {{ t("gcs.noTelemetry") }}
        </div>
        <p class="mt-3 max-w-md text-2xs leading-relaxed text-text-secondary">
          {{ t("gcs.noTelemetryBodyPre")
          }}<code class="font-mono">POST /flights/{id}/telemetry</code
          >{{ t("gcs.noTelemetryBodyPost") }}
        </p>
      </div>

      <template v-else>
        <!-- Hero KPIs -->
        <section class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
          <div
            v-for="kpi in [
              {
                label: t('gcs.kpiPeakAlt'),
                icon: Mountain,
                value: report.peakAltitudeM.toFixed(0),
                unit: 'm',
              },
              {
                label: t('gcs.kpiApogeeT'),
                icon: Clock,
                value:
                  report.apogeeT !== null ? report.apogeeT.toFixed(1) : '—',
                unit: 's',
              },
              {
                label: t('gcs.kpiMaxSpeed'),
                icon: Gauge,
                value: report.maxSpeedMps.toFixed(0),
                unit: 'm/s',
              },
              {
                label: t('gcs.kpiMaxG'),
                icon: Activity,
                value: report.maxG.toFixed(2),
                unit: '',
              },
              {
                label: t('gcs.kpiMaxDynQ'),
                icon: Zap,
                value: report.maxQpa.toFixed(0),
                unit: 'Pa',
              },
              {
                label: t('gcs.kpiImpulse'),
                icon: Flame,
                value: report.impulseProxy.toFixed(0),
                unit: 'm',
              },
            ]"
            :key="kpi.label"
            class="rounded-lg border border-line bg-graphite-surface/30 p-4"
          >
            <div class="flex items-center gap-1.5 text-2xs text-text-muted">
              <component :is="kpi.icon" :size="11" :stroke-width="1.6" />
              <span>{{ kpi.label }}</span>
            </div>
            <div
              class="mt-2 font-display text-2xl font-light tabular-nums text-text-primary"
            >
              {{ kpi.value
              }}<span class="ml-1 text-xs text-text-muted">{{ kpi.unit }}</span>
            </div>
          </div>
        </section>

        <!-- Phase timeline -->
        <section
          class="space-y-4 rounded-lg border border-line bg-graphite-surface/30 p-6"
        >
          <div class="flex items-center justify-between">
            <div class="text-2xs text-text-muted">
              {{ t("gcs.phaseDistribution") }}
            </div>
            <div class="font-mono text-3xs tabular-nums text-text-muted">
              {{ t("gcs.totalS", { n: report.durationS.toFixed(1) }) }}
            </div>
          </div>
          <div class="flex h-3 w-full overflow-hidden rounded-full">
            <div
              v-for="(seg, i) in phaseSegments"
              :key="i"
              :style="{ width: `${seg.pct}%`, background: seg.color }"
              :title="`${seg.phase} — ${seg.duration.toFixed(2)} s`"
            />
          </div>
          <div
            class="flex flex-wrap gap-x-6 gap-y-1.5 text-2xs text-text-muted"
          >
            <div
              v-for="(seg, i) in phaseSegments"
              :key="`leg-${i}`"
              class="inline-flex items-center gap-1.5"
            >
              <span
                class="h-2 w-2 rounded-full"
                :style="{ background: seg.color }"
              />
              <span>{{ seg.label }} · {{ seg.duration.toFixed(2) }} s</span>
            </div>
          </div>
        </section>

        <!-- Trends -->
        <section class="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div
            v-for="chart in [
              { label: t('gcs.sparkAlt'), series: altSeries, color: '#4FB8D6' },
              {
                label: t('gcs.sparkSpeed'),
                series: speedSeries,
                color: '#E0B065',
              },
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
              class="mt-2 h-20 w-full"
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
        </section>

        <!-- Pitch deviation panel -->
        <section
          class="space-y-4 rounded-lg border border-line bg-graphite-surface/30 p-6"
        >
          <div class="flex flex-wrap items-end justify-between gap-3">
            <div>
              <div class="text-2xs text-text-muted">
                {{ t("gcs.pitchDevBoost") }}
              </div>
              <div class="mt-1 font-display text-md text-text-primary">
                {{
                  t("gcs.peakRms", {
                    peak: report.maxPitchDevDeg.toFixed(1),
                    rms: report.rmsPitchDevDeg.toFixed(1),
                  })
                }}
              </div>
            </div>
            <div class="font-mono text-2xs tabular-nums text-text-secondary">
              {{
                t("gcs.boostCoast", {
                  boost: report.boostDurationS?.toFixed(1) ?? "—",
                  coast: coastDurationS?.toFixed(1) ?? "—",
                })
              }}
            </div>
          </div>
          <svg
            v-if="pitchDevSeries.length > 1"
            viewBox="0 0 600 120"
            preserveAspectRatio="none"
            class="h-32 w-full"
          >
            <line
              x1="0"
              y1="60"
              x2="600"
              y2="60"
              stroke="#222428"
              stroke-dasharray="3 6"
              stroke-width="0.5"
            />
            <path
              :d="sparklinePath(pitchDevSeries, 600, 120)"
              stroke="#E0B065"
              stroke-width="1.6"
              fill="none"
              stroke-linejoin="round"
            />
          </svg>
          <div v-else class="text-2xs text-text-muted">
            {{ t("gcs.noBoostSamples") }}
          </div>
        </section>

        <!-- Recommendations -->
        <section class="space-y-4">
          <div class="flex items-end justify-between border-b border-line pb-3">
            <div>
              <div class="text-2xs text-text-muted">
                {{ t("gcs.tuningRecs") }}
              </div>
              <div class="mt-1 font-display text-md text-text-primary">
                {{ t("gcs.rulesFired", { n: report.recommendations.length }) }}
              </div>
            </div>
            <div class="flex gap-3 text-2xs">
              <span class="text-warning">{{
                t("gcs.warnCount", { n: recCount.warn })
              }}</span>
              <span class="text-accent">{{
                t("gcs.adviceCount", { n: recCount.advice })
              }}</span>
              <span class="text-text-muted">{{
                t("gcs.infoCount", { n: recCount.info })
              }}</span>
            </div>
          </div>

          <div
            v-if="report.recommendations.length === 0"
            class="rounded-2xl border border-dashed border-line p-8 text-center"
          >
            <CheckCircle2
              :size="22"
              :stroke-width="1.4"
              class="mx-auto text-success"
            />
            <div class="mt-2 text-2xs text-text-muted">
              {{ t("gcs.noFindings") }}
            </div>
          </div>

          <div v-else class="grid grid-cols-1 gap-4">
            <article
              v-for="(rec, i) in report.recommendations"
              :key="i"
              class="rounded-2xl border p-5"
              :class="[sev(rec.severity).border, sev(rec.severity).bg]"
            >
              <div class="flex items-start gap-4">
                <component
                  :is="sev(rec.severity).icon"
                  :size="18"
                  :stroke-width="1.5"
                  :class="sev(rec.severity).text"
                  class="mt-0.5"
                />
                <div class="flex-1 space-y-2">
                  <div class="flex items-center gap-2">
                    <span class="text-2xs" :class="sev(rec.severity).text">
                      {{ rec.severity }}
                    </span>
                    <span
                      v-for="t in rec.tags"
                      :key="t"
                      class="rounded-full border border-line px-2 py-0.5 text-2xs text-text-muted"
                    >
                      {{ t }}
                    </span>
                  </div>
                  <h3
                    class="font-display text-md font-medium text-text-primary"
                  >
                    {{ rec.title }}
                  </h3>
                  <p class="text-2xs leading-relaxed text-text-secondary">
                    {{ rec.detail }}
                  </p>
                  <div
                    v-if="rec.action"
                    class="mt-3 inline-flex items-start gap-2 rounded-md border border-line bg-graphite-deeper/40 px-3 py-2 font-mono text-3xs leading-relaxed text-text-primary"
                  >
                    <Wrench
                      :size="11"
                      :stroke-width="1.6"
                      class="mt-0.5 text-accent"
                    />
                    <span>{{ rec.action }}</span>
                  </div>
                </div>
              </div>
            </article>
          </div>
        </section>
      </template>
    </template>

    <div v-else class="grid place-items-center py-32 text-center">
      <div class="text-2xs text-text-muted">
        {{ t("gcs.flightNotFound") }}
      </div>
    </div>
  </div>
</template>
