<script setup lang="ts">
/**
 * GcsDiagnosticView — closed-loop flight diagnosis (DESIGN_VISION §10.2.4).
 *
 *  1. Pulls the real flight log + an expected (nominal) trajectory.
 *  2. Renders KPI deltas, phase windows, and root-cause-classified failures
 *     with suggested-action breadcrumbs (param key + direction + confidence).
 *  3. Lets the engineer pull a tuning patch with a safety-factor slider, a
 *     min-confidence floor, and per-parameter blocklist toggles.
 *  4. Patch download as JSON for direct paste into the rocket library YAML.
 *
 * The expected trajectory defaults to a vertical-launch nominal at the same
 * preset; engineers can override every initial condition inline before
 * triggering the diagnose call.
 */
import { computed, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import {
  Loader2,
  ChevronLeft,
  AlertTriangle,
  Lightbulb,
  CheckCircle2,
  Wrench,
  Stethoscope,
  Sliders,
  Download,
  Copy,
  ChevronRight,
  Activity,
  Target,
} from "lucide-vue-next";
import {
  autoTune,
  diagnoseFlight,
  fetchTuningPatch,
  getFlight,
  getRecordedLaunchPose,
  narrateFlight,
} from "@/api/gcs";
import type {
  DiagnosticFailure,
  DiagnosticReport,
  ExpectedRunSpec,
  FlightDetail,
  FlightNarrative,
  IterativeReport,
  PatchEntry,
  RecordedLaunchPose,
  TuningPatch,
  VerificationReport,
} from "@/api/gcs";
import { t } from "@/i18n/useI18n";
import { useFlightStore } from "@/stores/useFlightStore";
import { useToastStore } from "@/stores/useToastStore";
import HudOverlay from "@/components/perceptual/HudOverlay.vue";
import TelemetrySourceBanner from "@/components/gcs/TelemetrySourceBanner.vue";
import NavigationHealthCard from "@/components/gcs/NavigationHealthCard.vue";
import CalibrationProvenanceWidget from "@/components/gcs/CalibrationProvenanceWidget.vue";
import RecordedLaunchPoseInstrument from "@/components/gcs/RecordedLaunchPose.vue";
import { telemetrySourceOf } from "@/lib/telemetry-source";
import { DEFAULT_SIM_DT_S } from "@/types/sim";

const route = useRoute();
const router = useRouter();
const toasts = useToastStore();
// J-CAR Phase 3 — the CAL provenance widget reads the last cal_load_result
// frame off the flight store (same source GcsLiveView uses).
const flight = useFlightStore();

const flightId = computed(() => String(route.params.flightId ?? ""));
const detail = ref<FlightDetail | null>(null);
const recordedLaunchPose = ref<RecordedLaunchPose | null>(null);
const recordedLaunchPoseLoading = ref(true);
const recordedLaunchPoseError = ref<string | null>(null);

// J-TTS Phase 2 — telemetry source provenance for the diagnostic view.
const telemetrySource = computed(() =>
  telemetrySourceOf(detail.value?.lastTelemetry),
);

// ── Expected-run editor (defaults to vertical nominal) ──────────────────
const expected = ref<ExpectedRunSpec>({
  preset: "single_stage_tactical",
  dt: DEFAULT_SIM_DT_S,
  duration: 30,
  history_min_dt: 0.05,
  stop_on_ground_impact: false,
  launch_pitch_deg: 90,
  launch_heading_deg: 0,
  initial_speed_m_s: 0,
});

// ── State ───────────────────────────────────────────────────────────────
const loading = ref(true);
const diagnosing = ref(false);
const patching = ref(false);
const report = ref<DiagnosticReport | null>(null);
const verification = ref<VerificationReport | null>(null);
const patch = ref<TuningPatch | null>(null);

const safetyFactor = ref(0.5);
const minConfidence = ref(0.5);
const blocklist = ref<Set<string>>(new Set());

// ── Iterative auto-tune state ──────────────────────────────────────────
const tuning = ref(false);
const iterative = ref<IterativeReport | null>(null);
const iterMaxSteps = ref(5);
const iterTolerance = ref(3);

// ── Narrative state ────────────────────────────────────────────────────
const narrating = ref(false);
const narrative = ref<FlightNarrative | null>(null);
const narrativeLocale = ref<"en" | "ar">("en");

async function loadDetail() {
  loading.value = true;
  recordedLaunchPoseLoading.value = true;
  recordedLaunchPoseError.value = null;
  try {
    detail.value = await getFlight(flightId.value);
  } catch (e: unknown) {
    toasts.error(t("gcs.flightNotFound"), (e as Error).message);
  } finally {
    loading.value = false;
  }
  try {
    recordedLaunchPose.value = await getRecordedLaunchPose(flightId.value);
  } catch (e: unknown) {
    recordedLaunchPose.value = null;
    recordedLaunchPoseError.value = (e as Error).message;
  } finally {
    recordedLaunchPoseLoading.value = false;
  }
}
onMounted(loadDetail);
watch(flightId, loadDetail);

async function runDiagnose() {
  if (diagnosing.value) return;
  diagnosing.value = true;
  patch.value = null;
  verification.value = null;
  iterative.value = null;
  try {
    report.value = await diagnoseFlight(flightId.value, {
      expectedRun: expected.value,
    });
    toasts.success(t("gcs.toastDiagnosisComplete"), report.value.summary);
    void refreshNarrative();
  } catch (e: unknown) {
    toasts.error(t("gcs.toastDiagnoseFailed"), (e as Error).message);
  } finally {
    diagnosing.value = false;
  }
}

async function flipLocale() {
  narrativeLocale.value = narrativeLocale.value === "en" ? "ar" : "en";
  await refreshNarrative();
}

async function buildPatch() {
  if (patching.value) return;
  if (!report.value) {
    toasts.warning(t("gcs.toastRunDiagnoseFirst"));
    return;
  }
  patching.value = true;
  try {
    const out = await fetchTuningPatch(flightId.value, {
      diagnostic: report.value,
      safetyFactor: safetyFactor.value,
      minConfidence: minConfidence.value,
      paramBlocklist: Array.from(blocklist.value),
    });
    patch.value = out.patch;
    verification.value = out.verification;
    if (out.patch.entries.length === 0) {
      toasts.info(t("gcs.toastNoChanges"), t("gcs.toastNoParamsCleared"));
    } else {
      toasts.success(t("gcs.toastPatchGenerated"), out.patch.summary);
    }
    // Refresh narrative whenever the patch updates so the hero summary
    // stays in sync with the proposed changes.
    void refreshNarrative();
  } catch (e: unknown) {
    toasts.error(t("gcs.toastTuningPatchFailed"), (e as Error).message);
  } finally {
    patching.value = false;
  }
}

async function runAutoTune() {
  if (tuning.value || !report.value) return;
  tuning.value = true;
  try {
    const out = await autoTune(flightId.value, {
      diagnostic: report.value,
      safetyFactor: safetyFactor.value,
      minConfidence: minConfidence.value,
      maxIterations: iterMaxSteps.value,
      gapTolerancePct: iterTolerance.value,
      paramBlocklist: Array.from(blocklist.value),
    });
    iterative.value = out.iterative;
    if (out.iterative.iterations.length === 0) {
      toasts.info(t("gcs.toastNoDescent"), out.iterative.note);
    } else {
      toasts.success(
        out.iterative.converged
          ? t("gcs.toastConverged")
          : t("gcs.toastStopped"),
        out.iterative.note,
      );
    }
    void refreshNarrative();
  } catch (e: unknown) {
    toasts.error(t("gcs.toastAutoTuneFailed"), (e as Error).message);
  } finally {
    tuning.value = false;
  }
}

async function refreshNarrative() {
  if (!report.value) return;
  narrating.value = true;
  try {
    narrative.value = await narrateFlight(flightId.value, {
      diagnostic: report.value,
      patch: patch.value ?? undefined,
      verification: verification.value ?? undefined,
      locale: narrativeLocale.value,
    });
  } catch (e: unknown) {
    toasts.error(t("gcs.toastNarrativeFailed"), (e as Error).message);
  } finally {
    narrating.value = false;
  }
}

function downloadCumulative() {
  if (!iterative.value || iterative.value.iterations.length === 0) return;
  const wrapper = {
    flightId: flightId.value,
    missionName: detail.value?.missionName ?? "",
    converged: iterative.value.converged,
    initialGapPct: iterative.value.initialGapPct,
    finalGapPct: iterative.value.finalGapPct,
    totalImprovementPct: iterative.value.totalImprovementPct,
    iterations: iterative.value.iterations.length,
    params: iterative.value.finalCumulativeParams,
    generatedAt: new Date().toISOString(),
  };
  const blob = new Blob([JSON.stringify(wrapper, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${flightId.value.slice(0, 8)}_auto_tune.json`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
  toasts.success(t("gcs.toastAutoTuneDownloaded"));
}

function toggleBlock(key: string) {
  if (blocklist.value.has(key)) blocklist.value.delete(key);
  else blocklist.value.add(key);
  blocklist.value = new Set(blocklist.value);
}

function downloadPatch() {
  if (!patch.value) return;
  const obj: Record<string, number> = {};
  for (const e of patch.value.entries) {
    obj[e.paramKey] = e.after;
  }
  const wrapper = {
    flightId: flightId.value,
    missionName: detail.value?.missionName ?? "",
    safetyFactor: patch.value.safetyFactor,
    minConfidence: patch.value.minConfidence,
    summary: patch.value.summary,
    params: obj,
    detailed: patch.value.entries,
    skipped: patch.value.skipped,
    generatedAt: new Date().toISOString(),
  };
  const blob = new Blob([JSON.stringify(wrapper, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${flightId.value.slice(0, 8)}_tuning_patch.json`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
  toasts.success(
    t("gcs.toastPatchDownloaded"),
    t("gcs.toastPatchParams", { n: patch.value.entries.length }),
  );
}

async function copyPatch() {
  if (!patch.value) return;
  const obj: Record<string, number> = {};
  for (const e of patch.value.entries) obj[e.paramKey] = e.after;
  await navigator.clipboard.writeText(JSON.stringify(obj, null, 2));
  toasts.success(t("gcs.toastCopiedClipboard"));
}

// ── Display helpers ─────────────────────────────────────────────────────
const sevIcon = {
  warn: AlertTriangle,
  advice: Lightbulb,
  info: CheckCircle2,
};
const sevClass = {
  warn: "text-warning border-warning/30 bg-warning/[0.06]",
  advice: "text-accent border-accent/30 bg-accent/[0.06]",
  info: "text-text-secondary border-text-muted/30 bg-graphite-deeper/40",
};
const causeColor: Record<DiagnosticFailure["rootCause"], string> = {
  propulsion: "text-warning",
  aero: "text-accent",
  gnc: "text-success",
  mass: "text-warning",
  wind: "text-accent",
  structure: "text-warning",
};
const categoryColor: Record<PatchEntry["category"], string> = {
  gnc: "border-success/30 bg-success/[0.06] text-success",
  aero: "border-accent/30 bg-accent/[0.06] text-accent",
  mass: "border-warning/30 bg-warning/[0.06] text-warning",
  propulsion: "border-warning/30 bg-warning/[0.10] text-warning",
  structure: "border-text-muted/30 bg-graphite-deeper/40 text-text-secondary",
};

const kpiLabel = computed<Record<string, string>>(() => ({
  peakAltitudeM: t("gcs.kpiPeakAlt"),
  apogeeT: t("gcs.kpiApogeeT"),
  maxSpeedMps: t("gcs.kpiMaxSpeed"),
  maxG: t("gcs.kpiMaxG"),
  maxQpa: t("gcs.kpiMaxDynQ"),
  maxPitchDevDeg: t("gcs.cmpPitchDevPeak"),
  rmsPitchDevDeg: t("gcs.cmpPitchDevRms"),
  boostDurationS: t("gcs.diagKpiBoostDur"),
  impulseProxy: t("gcs.cmpImpulse"),
}));

function fmt(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "—";
  const abs = Math.abs(v);
  const d = abs >= 100 ? 0 : abs >= 10 ? digits : 2;
  return v.toFixed(d);
}

function deltaClass(pct: number | null): string {
  if (pct === null || Math.abs(pct) < 0.5) return "text-text-muted";
  if (Math.abs(pct) > 20) return "text-warning";
  if (Math.abs(pct) > 8) return "text-accent";
  return "text-text-secondary";
}

const verdictMeta = computed<
  Record<
    VerificationReport["verdict"],
    { label: string; bg: string; text: string }
  >
>(() => ({
  strong_improvement: {
    label: t("gcs.verdictStrong"),
    bg: "border-success/40 bg-success/[0.08]",
    text: "text-success",
  },
  modest_improvement: {
    label: t("gcs.verdictModest"),
    bg: "border-success/30 bg-success/[0.05]",
    text: "text-success",
  },
  neutral: {
    label: t("gcs.verdictNeutral"),
    bg: "border-text-muted/30 bg-graphite-deeper/40",
    text: "text-text-secondary",
  },
  regression_risk: {
    label: t("gcs.verdictRegression"),
    bg: "border-warning/40 bg-warning/[0.08]",
    text: "text-warning",
  },
  no_change: {
    label: t("gcs.verdictNoChange"),
    bg: "border-line bg-graphite-deeper/40",
    text: "text-text-muted",
  },
}));

function improvementColor(pct: number | null): string {
  if (pct === null || Math.abs(pct) < 1) return "text-text-muted";
  return pct > 0 ? "text-success" : "text-warning";
}
</script>

<template>
  <div class="mx-auto max-w-6xl space-y-10 px-6 pb-24 pt-24">
    <!-- J-TTS Phase 2 — telemetry source banner -->
    <TelemetrySourceBanner :source="telemetrySource" />

    <NavigationHealthCard :frame="detail?.lastTelemetry ?? null" />
    <!-- J-CAR Phase 3 (2026-06-27) — CAL provenance widget -->
    <CalibrationProvenanceWidget :receipt="flight.calLoadResult" />
    <!-- Header -->
    <header
      class="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-8"
    >
      <div class="space-y-3">
        <div class="inline-flex items-center gap-2 text-2xs text-text-muted">
          <Stethoscope :size="12" :stroke-width="1.6" />
          <span>{{ t("gcs.diagHeader") }}</span>
        </div>
        <h1
          class="font-display font-light tracking-tighter text-text-primary"
          style="
            font-size: clamp(1.8rem, 3.5vw, 2.5rem);
            letter-spacing: -0.025em;
          "
        >
          {{ detail?.missionName ?? t("gcs.diagnoseFlight") }}.
        </h1>
        <p
          class="max-w-xl text-sm font-light leading-relaxed text-text-secondary"
        >
          {{ t("gcs.diagSubtitle") }}
        </p>
      </div>
      <button
        class="inline-flex items-center gap-2 text-2xs text-text-muted transition-colors hover:text-text-primary"
        @click="router.push({ name: 'gcs.post', params: { flightId } })"
      >
        <ChevronLeft :size="11" :stroke-width="1.6" />
        <span>{{ t("gcs.backToPost") }}</span>
      </button>
    </header>

    <div v-if="loading" class="grid place-items-center py-32">
      <Loader2
        :size="20"
        :stroke-width="1.5"
        class="animate-spin text-text-muted"
      />
    </div>

    <template v-else>
      <!-- Last-known HUD frame — frozen snapshot of the final telemetry tick -->
      <section
        v-if="detail?.lastTelemetry"
        class="space-y-3"
        :aria-label="t('gcs.lastKnownCockpitAria')"
      >
        <div class="text-2xs text-text-muted">
          {{ t("gcs.lastKnownCockpit") }}
        </div>
        <HudOverlay
          :frame="detail.lastTelemetry"
          :phase="detail.lastTelemetry.phase ?? 'idle'"
        />
      </section>

      <RecordedLaunchPoseInstrument
        :pose="recordedLaunchPose"
        :expected="expected"
        :loading="recordedLaunchPoseLoading"
        :error="recordedLaunchPoseError"
      />

      <!-- Expected-run editor -->
      <section
        class="space-y-4 rounded-2xl border border-line bg-graphite-surface/30 p-6"
      >
        <div class="flex flex-wrap items-end justify-between gap-3">
          <div>
            <div class="text-2xs text-text-muted">
              {{ t("gcs.expectedTrajectory") }}
            </div>
            <div class="mt-1 font-display text-md text-text-primary">
              {{ t("gcs.nominalParams") }}
            </div>
          </div>
          <button
            class="inline-flex items-center gap-2 rounded-full bg-accent px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
            :disabled="diagnosing"
            @click="runDiagnose"
          >
            <Loader2
              v-if="diagnosing"
              :size="13"
              :stroke-width="1.6"
              class="animate-spin"
            />
            <Stethoscope v-else :size="13" :stroke-width="1.6" />
            <span>{{
              diagnosing ? t("gcs.diagnosing") : t("gcs.runDiagnose")
            }}</span>
          </button>
        </div>
        <div class="grid grid-cols-12 gap-3">
          <label class="col-span-6 sm:col-span-3">
            <span class="block text-2xs text-text-muted">{{
              t("gcs.preset")
            }}</span>
            <select
              v-model="expected.preset"
              class="mt-1 block w-full rounded-md border border-line bg-graphite-deeper/40 px-2 py-1.5 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none"
            >
              <option value="single_stage_tactical">
                single_stage_tactical
              </option>
              <option value="boost_glide">boost_glide</option>
            </select>
          </label>
          <label class="col-span-6 sm:col-span-3">
            <span class="block text-2xs text-text-muted">{{
              t("gcs.durationS")
            }}</span>
            <input
              v-model.number="expected.duration"
              type="number"
              min="1"
              max="180"
              class="mt-1 block w-full border-0 border-b border-line bg-transparent py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
            />
          </label>
          <label class="col-span-6 sm:col-span-3">
            <span class="block text-2xs text-text-muted">{{
              t("gcs.launchPitchDeg")
            }}</span>
            <input
              v-model.number="expected.launch_pitch_deg"
              type="number"
              min="-90"
              max="90"
              step="0.1"
              class="mt-1 block w-full border-0 border-b border-line bg-transparent py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
            />
          </label>
          <label class="col-span-6 sm:col-span-3">
            <span class="block text-2xs text-text-muted">{{
              t("gcs.launchHeadingDeg")
            }}</span>
            <input
              v-model.number="expected.launch_heading_deg"
              type="number"
              min="0"
              max="360"
              step="1"
              class="mt-1 block w-full border-0 border-b border-line bg-transparent py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
            />
          </label>
        </div>
      </section>

      <!-- Diagnostic results -->
      <template v-if="report">
        <!-- Plain-language hero narrative -->
        <section
          v-if="narrative"
          class="space-y-4 rounded-2xl border border-accent/30 bg-accent/[0.05] p-6"
          :dir="narrativeLocale === 'ar' ? 'rtl' : 'ltr'"
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="inline-flex items-center gap-2 text-2xs text-accent">
              <Activity :size="12" :stroke-width="1.6" />
              <span>{{
                narrativeLocale === "ar" ? "ملخّص الرحلة" : "flight narrative"
              }}</span>
              <span
                class="rounded-full border border-accent/30 px-2 py-0.5 text-[10px] tracking-[0.16em]"
              >
                {{ (narrative.confidence * 100).toFixed(0) }}% conf
              </span>
            </div>
            <button
              class="rounded-full border border-line px-3 py-1 text-2xs text-text-muted transition-colors hover:text-text-primary"
              :disabled="narrating"
              @click="flipLocale"
            >
              {{ narrativeLocale === "en" ? "العربية" : "English" }}
            </button>
          </div>
          <h2 class="font-display text-lg leading-snug text-text-primary">
            {{ narrative.headline }}
          </h2>
          <div class="space-y-2 text-2xs leading-relaxed text-text-secondary">
            <p
              v-for="(p, i) in narrative.paragraphs"
              :key="i"
              v-html="
                p.replace(
                  /\*\*(.+?)\*\*/g,
                  '<strong class=&quot;text-text-primary&quot;>$1</strong>',
                )
              "
            />
          </div>
          <div
            v-if="narrative.nextSteps.length"
            class="rounded-md border border-line bg-graphite-deeper/40 p-3"
          >
            <div class="mb-2 text-2xs text-text-muted">
              {{ narrativeLocale === "ar" ? "خطوات التنفيذ" : "next steps" }}
            </div>
            <ul
              class="space-y-1.5 text-2xs leading-relaxed text-text-secondary"
            >
              <li
                v-for="(s, i) in narrative.nextSteps"
                :key="i"
                class="flex gap-2"
              >
                <Wrench
                  :size="11"
                  :stroke-width="1.6"
                  class="mt-0.5 shrink-0 text-accent"
                />
                <span
                  v-html="
                    s.replace(
                      /`(.+?)`/g,
                      '<code class=&quot;rounded bg-graphite-deeper px-1 font-mono text-[10px] text-text-primary&quot;>$1</code>',
                    )
                  "
                />
              </li>
            </ul>
          </div>
        </section>

        <!-- Diagnose summary card (always visible) -->
        <section
          class="rounded-2xl border border-line bg-graphite-surface/30 p-6"
        >
          <div class="inline-flex items-center gap-2 text-2xs text-text-muted">
            <Activity :size="12" :stroke-width="1.6" />
            <span>{{ t("gcs.diagnosisSummary") }}</span>
          </div>
          <h2 class="mt-2 font-display text-lg text-text-primary">
            {{ report.summary }}
          </h2>
          <div class="mt-3 font-mono text-3xs tabular-nums text-text-secondary">
            {{
              t("gcs.realExpectedPts", {
                real: report.sampleCountReal,
                expected: report.sampleCountExpected,
              })
            }}
          </div>
        </section>

        <!-- Metric deltas -->
        <section
          class="space-y-3 rounded-lg border border-line bg-graphite-surface/30 p-6"
        >
          <div class="text-2xs text-text-muted">
            {{ t("gcs.kpiDeviations") }}
          </div>
          <div class="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <div
              v-for="m in report.metrics"
              :key="m.key"
              class="rounded-lg border border-line bg-graphite-deeper/40 p-3"
            >
              <div class="text-2xs text-text-muted">
                {{ kpiLabel[m.key] ?? m.key }}
              </div>
              <div
                class="mt-1.5 font-display text-md tabular-nums text-text-primary"
              >
                {{ fmt(m.real) }}
              </div>
              <div class="font-mono text-3xs tabular-nums text-text-muted">
                {{ t("gcs.vsExpected", { n: fmt(m.expected) }) }}
              </div>
              <div
                v-if="m.deltaPct !== null"
                class="mt-1 font-mono text-3xs tabular-nums"
                :class="deltaClass(m.deltaPct)"
              >
                {{ m.deltaPct > 0 ? "+" : "" }}{{ m.deltaPct.toFixed(1) }}%
              </div>
            </div>
          </div>
        </section>

        <!-- Failures -->
        <section class="space-y-4">
          <div class="flex items-end justify-between border-b border-line pb-3">
            <div>
              <div class="text-2xs text-text-muted">
                {{ t("gcs.rootCauseFailures") }}
              </div>
              <div class="mt-1 font-display text-md text-text-primary">
                {{ t("gcs.causesAttributed", { n: report.failures.length }) }}
              </div>
            </div>
          </div>

          <div
            v-if="report.failures.length === 0"
            class="rounded-2xl border border-dashed border-line p-8 text-center"
          >
            <CheckCircle2
              :size="22"
              :stroke-width="1.4"
              class="mx-auto text-success"
            />
            <div class="mt-2 text-2xs text-text-muted">
              {{ t("gcs.matchedExpected") }}
            </div>
          </div>

          <article
            v-for="(fail, i) in report.failures"
            :key="i"
            class="rounded-2xl border p-5"
            :class="sevClass[fail.severity]"
          >
            <div class="flex items-start gap-4">
              <component
                :is="sevIcon[fail.severity]"
                :size="18"
                :stroke-width="1.5"
                class="mt-0.5"
              />
              <div class="flex-1 space-y-3">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-2xs">
                    {{ fail.severity }}
                  </span>
                  <span
                    class="rounded-full border border-line bg-graphite-deeper/60 px-2 py-0.5 text-2xs"
                    :class="causeColor[fail.rootCause]"
                  >
                    {{ fail.rootCause }}
                  </span>
                  <span
                    class="rounded-full border border-line px-2 py-0.5 font-mono text-3xs tabular-nums text-text-muted"
                  >
                    {{
                      t("gcs.confidencePct", {
                        n: (fail.confidence * 100).toFixed(0),
                      })
                    }}
                  </span>
                </div>
                <h3 class="font-display text-md font-medium text-text-primary">
                  {{ fail.title }}
                </h3>
                <p class="text-2xs leading-relaxed text-text-secondary">
                  {{ fail.detail }}
                </p>
                <details
                  class="rounded-md border border-line bg-graphite-deeper/40 px-3 py-2"
                >
                  <summary class="cursor-pointer text-2xs text-text-muted">
                    {{
                      t("gcs.evidenceActions", {
                        ev: fail.evidence.length,
                        act: fail.suggestedActions.length,
                      })
                    }}
                  </summary>
                  <ul
                    class="mt-2 space-y-1 font-mono text-3xs tabular-nums text-text-secondary"
                  >
                    <li v-for="(ev, j) in fail.evidence" :key="`ev-${j}`">
                      {{ ev }}
                    </li>
                  </ul>
                  <ul class="mt-3 space-y-1.5 text-2xs">
                    <li
                      v-for="(a, j) in fail.suggestedActions"
                      :key="`a-${j}`"
                      class="flex items-start gap-2"
                    >
                      <Wrench
                        :size="11"
                        :stroke-width="1.6"
                        class="mt-0.5 text-accent"
                      />
                      <div class="flex-1">
                        <span class="font-mono text-3xs text-text-primary">{{
                          a.paramKey
                        }}</span>
                        <span
                          class="ml-2 font-mono text-3xs tabular-nums"
                          :class="
                            a.direction > 0 ? 'text-success' : 'text-warning'
                          "
                        >
                          {{ a.direction > 0 ? "+" : ""
                          }}{{ a.direction.toFixed(1) }}
                        </span>
                        <span class="ml-2 font-mono text-3xs text-text-muted">{{
                          t("gcs.confShort", {
                            n: (a.confidence * 100).toFixed(0),
                          })
                        }}</span>
                        <div class="mt-0.5 leading-relaxed text-text-secondary">
                          {{ a.rationale }}
                        </div>
                      </div>
                    </li>
                  </ul>
                </details>
              </div>
            </div>
          </article>
        </section>

        <!-- Tuning patch panel -->
        <section
          class="space-y-5 rounded-2xl border border-success/30 bg-success/[0.04] p-6"
        >
          <div class="flex flex-wrap items-end justify-between gap-3">
            <div>
              <div class="inline-flex items-center gap-2 text-2xs text-success">
                <Sliders :size="12" :stroke-width="1.6" />
                <span>{{ t("gcs.autoTuningPatch") }}</span>
              </div>
              <h2 class="mt-1 font-display text-md text-text-primary">
                {{ t("gcs.retuneSystem") }}
              </h2>
            </div>
            <button
              class="inline-flex items-center gap-2 rounded-full bg-success px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(93,211,158,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
              :disabled="patching || report.failures.length === 0"
              @click="buildPatch"
            >
              <Loader2
                v-if="patching"
                :size="13"
                :stroke-width="1.6"
                class="animate-spin"
              />
              <Wrench v-else :size="13" :stroke-width="1.6" />
              <span>{{
                patching ? t("gcs.building") : t("gcs.generatePatch")
              }}</span>
            </button>
          </div>

          <!-- Knobs -->
          <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label class="space-y-2">
              <div
                class="flex items-center justify-between text-2xs text-text-muted"
              >
                <span>{{ t("gcs.safetyFactor") }}</span>
                <span class="tabular-nums text-text-primary">{{
                  safetyFactor.toFixed(2)
                }}</span>
              </div>
              <input
                v-model.number="safetyFactor"
                type="range"
                min="0"
                max="1"
                step="0.05"
                class="w-full accent-success"
              />
              <div class="font-mono text-3xs leading-snug text-text-muted">
                {{ t("gcs.safetyFactorHelp") }}
              </div>
            </label>
            <label class="space-y-2">
              <div
                class="flex items-center justify-between text-2xs text-text-muted"
              >
                <span>{{ t("gcs.minConfidence") }}</span>
                <span class="tabular-nums text-text-primary"
                  >{{ (minConfidence * 100).toFixed(0) }}%</span
                >
              </div>
              <input
                v-model.number="minConfidence"
                type="range"
                min="0"
                max="1"
                step="0.05"
                class="w-full accent-accent"
              />
              <div class="font-mono text-3xs leading-snug text-text-muted">
                {{ t("gcs.minConfidenceHelp") }}
              </div>
            </label>
          </div>

          <!-- Patch entries -->
          <div v-if="patch" class="space-y-3">
            <div
              class="flex items-center justify-between border-t border-line/40 pt-4"
            >
              <div class="font-mono text-3xs tabular-nums text-text-secondary">
                {{ patch.summary }}
              </div>
              <div class="flex items-center gap-2">
                <button
                  class="inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-2xs text-text-muted transition-colors hover:text-text-primary disabled:cursor-not-allowed disabled:opacity-30"
                  :disabled="patch.entries.length === 0"
                  @click="copyPatch"
                >
                  <Copy :size="11" :stroke-width="1.6" />
                  <span>{{ t("gcs.copy") }}</span>
                </button>
                <button
                  class="inline-flex items-center gap-1.5 rounded-full bg-text-primary px-3 py-1.5 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_4px_22px_rgba(255,255,255,0.18)] disabled:cursor-not-allowed disabled:opacity-30"
                  :disabled="patch.entries.length === 0"
                  @click="downloadPatch"
                >
                  <Download :size="11" :stroke-width="1.6" />
                  <span>{{ t("gcs.downloadJson") }}</span>
                </button>
              </div>
            </div>

            <div
              v-if="patch.entries.length === 0"
              class="rounded-md border border-dashed border-line p-6 text-center text-2xs text-text-muted"
            >
              {{ t("gcs.noParamsCleared") }}
            </div>
            <article
              v-for="entry in patch.entries"
              :key="entry.paramKey"
              class="rounded-lg border border-line bg-graphite-deeper/30 p-4"
            >
              <div class="flex items-start gap-3">
                <span
                  class="mt-1 rounded-full border px-2 py-0.5 text-2xs"
                  :class="categoryColor[entry.category]"
                >
                  {{ entry.category }}
                </span>
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-baseline gap-3">
                    <span class="font-mono text-3xs text-text-secondary">{{
                      entry.paramKey
                    }}</span>
                    <span class="font-display text-md text-text-primary">{{
                      entry.label
                    }}</span>
                  </div>
                  <div
                    class="mt-2 flex flex-wrap items-baseline gap-3 font-mono text-2xs tabular-nums"
                  >
                    <span class="text-text-muted">{{ t("gcs.before") }}</span>
                    <span class="text-text-primary">{{
                      fmt(entry.before, 3)
                    }}</span>
                    <ChevronRight
                      :size="11"
                      :stroke-width="1.6"
                      class="text-text-muted"
                    />
                    <span class="text-text-muted">{{ t("gcs.after") }}</span>
                    <span class="text-success">{{ fmt(entry.after, 3) }}</span>
                    <span class="text-text-muted">{{ entry.unit }}</span>
                    <span
                      class="ml-2 rounded-full border border-line px-2 py-0.5 text-3xs"
                      :class="
                        entry.delta > 0
                          ? 'text-success border-success/30'
                          : 'text-warning border-warning/30'
                      "
                    >
                      {{ entry.delta > 0 ? "+" : ""
                      }}{{ entry.deltaPct.toFixed(1) }}%
                    </span>
                  </div>
                  <div
                    class="mt-2 font-mono text-3xs leading-relaxed text-text-secondary"
                  >
                    {{ entry.rationale }}
                  </div>
                  <div class="mt-2 flex flex-wrap items-center gap-2 text-2xs">
                    <span class="text-text-muted">{{
                      t("gcs.confShort", {
                        n: (entry.confidence * 100).toFixed(0),
                      })
                    }}</span>
                    <span class="text-text-muted">·</span>
                    <span class="text-text-muted">{{ t("gcs.from") }}</span>
                    <span
                      v-for="src in entry.sourceFailures"
                      :key="src"
                      class="rounded-full bg-graphite-deeper px-2 py-0.5 text-text-secondary"
                    >
                      {{ src }}
                    </span>
                    <button
                      class="ml-auto text-2xs transition-colors"
                      :class="
                        blocklist.has(entry.paramKey)
                          ? 'text-warning'
                          : 'text-text-muted hover:text-text-primary'
                      "
                      @click="toggleBlock(entry.paramKey)"
                    >
                      {{
                        blocklist.has(entry.paramKey)
                          ? t("gcs.unblock")
                          : t("gcs.block")
                      }}
                    </button>
                  </div>
                </div>
              </div>
            </article>

            <!-- Verification — predicted improvement of the patch -->
            <article
              v-if="verification && verification.contributingParams.length > 0"
              class="rounded-2xl border p-5"
              :class="verdictMeta[verification.verdict].bg"
            >
              <div class="flex items-start gap-4">
                <Activity
                  :size="18"
                  :stroke-width="1.5"
                  :class="verdictMeta[verification.verdict].text"
                  class="mt-0.5"
                />
                <div class="flex-1 space-y-3">
                  <div class="flex flex-wrap items-baseline gap-3">
                    <span
                      class="text-2xs"
                      :class="verdictMeta[verification.verdict].text"
                    >
                      {{ verdictMeta[verification.verdict].label }}
                    </span>
                    <span
                      class="rounded-full border border-line bg-graphite-deeper/60 px-2 py-0.5 text-2xs text-text-muted"
                    >
                      {{ t("gcs.syntheticPrediction") }}
                    </span>
                  </div>
                  <h3
                    class="font-display text-md font-medium text-text-primary"
                  >
                    {{ t("gcs.overallGap") }}
                    <span class="font-mono tabular-nums text-text-muted">
                      {{ verification.overallGapBeforePct.toFixed(1) }}%
                    </span>
                    <ChevronRight
                      :size="14"
                      :stroke-width="1.6"
                      class="-mt-0.5 inline text-text-muted"
                    />
                    <span
                      class="font-mono tabular-nums"
                      :class="
                        improvementColor(verification.overallImprovementPct)
                      "
                    >
                      {{ verification.overallGapAfterPct.toFixed(1) }}%
                    </span>
                    <span
                      class="ml-3 rounded-full border px-2 py-0.5 font-mono text-3xs"
                      :class="
                        verification.overallImprovementPct > 0
                          ? 'text-success border-success/30'
                          : 'text-warning border-warning/30'
                      "
                    >
                      {{ verification.overallImprovementPct > 0 ? "+" : ""
                      }}{{ verification.overallImprovementPct.toFixed(1) }}%
                    </span>
                  </h3>
                  <p class="text-2xs leading-relaxed text-text-secondary">
                    {{ verification.note }}
                  </p>

                  <!-- Per-metric prediction table -->
                  <details
                    class="rounded-md border border-line/40 bg-graphite-deeper/30 px-3 py-2"
                  >
                    <summary class="cursor-pointer text-2xs text-text-muted">
                      {{
                        t("gcs.perKpiProjection", {
                          n: verification.metrics.filter(
                            (m) =>
                              m.improvementPct !== null &&
                              Math.abs(m.improvementPct) >= 0.5,
                          ).length,
                        })
                      }}
                    </summary>
                    <table class="mt-3 w-full font-mono text-3xs tabular-nums">
                      <thead>
                        <tr
                          class="border-b border-line/50 text-left text-text-muted"
                        >
                          <th class="py-1 pr-3">{{ t("gcs.thKpi") }}</th>
                          <th class="py-1 pr-3">{{ t("gcs.thReal") }}</th>
                          <th class="py-1 pr-3">{{ t("gcs.thExpected") }}</th>
                          <th class="py-1 pr-3">{{ t("gcs.thPredicted") }}</th>
                          <th class="py-1 pr-3">{{ t("gcs.thGapBefore") }}</th>
                          <th class="py-1 pr-3">{{ t("gcs.thGapAfter") }}</th>
                          <th class="py-1">{{ t("gcs.thImprovement") }}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr
                          v-for="m in verification.metrics.filter(
                            (m) =>
                              m.improvementPct !== null &&
                              Math.abs(m.improvementPct ?? 0) >= 0.5,
                          )"
                          :key="m.key"
                          class="border-b border-line/20 last:border-b-0"
                        >
                          <td class="py-1 pr-3 text-text-secondary">
                            {{ kpiLabel[m.key] ?? m.key }}
                          </td>
                          <td class="py-1 pr-3 text-text-primary">
                            {{ fmt(m.real, 2) }}
                          </td>
                          <td class="py-1 pr-3 text-text-muted">
                            {{ fmt(m.expected, 2) }}
                          </td>
                          <td class="py-1 pr-3 text-success">
                            {{ fmt(m.predictedAfter, 2) }}
                          </td>
                          <td class="py-1 pr-3 text-text-muted">
                            {{ m.gapBeforePct?.toFixed(1) }}%
                          </td>
                          <td class="py-1 pr-3 text-text-secondary">
                            {{ m.gapAfterPct?.toFixed(1) }}%
                          </td>
                          <td
                            class="py-1"
                            :class="improvementColor(m.improvementPct)"
                          >
                            {{
                              m.improvementPct !== null && m.improvementPct > 0
                                ? "+"
                                : ""
                            }}{{ m.improvementPct?.toFixed(1) }}%
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </details>
                </div>
              </div>
            </article>

            <details
              v-if="patch.skipped.length"
              class="rounded-md border border-line/40 bg-graphite-deeper/20 px-3 py-2"
            >
              <summary class="cursor-pointer text-2xs text-text-muted">
                {{ t("gcs.actionsSkipped", { n: patch.skipped.length }) }}
              </summary>
              <ul
                class="mt-2 space-y-1 font-mono text-3xs tabular-nums text-text-muted"
              >
                <li v-for="(s, i) in patch.skipped" :key="i">
                  {{ s.paramKey }} — {{ s.reason }}
                </li>
              </ul>
            </details>
          </div>
        </section>

        <!-- Iterative auto-tune descent -->
        <section
          class="space-y-5 rounded-2xl border border-warning/30 bg-warning/[0.04] p-6"
        >
          <div class="flex flex-wrap items-end justify-between gap-3">
            <div>
              <div class="inline-flex items-center gap-2 text-2xs text-warning">
                <Sliders :size="12" :stroke-width="1.6" />
                <span>{{ t("gcs.iterativeAutoTune") }}</span>
              </div>
              <h2 class="mt-1 font-display text-md text-text-primary">
                {{ t("gcs.multiStepDescent") }}
              </h2>
              <p
                class="mt-1 max-w-xl text-2xs leading-relaxed text-text-secondary"
              >
                {{ t("gcs.descentHelp") }}
              </p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <RouterLink
                :to="{ name: 'gcs.tuner', params: { flightId } }"
                class="inline-flex items-center gap-2 rounded-full border border-accent/30 bg-accent/[0.05] px-4 py-2 text-2xs text-accent transition-colors hover:bg-accent/[0.10]"
              >
                <Target :size="12" :stroke-width="1.6" />
                <span>{{ t("gcs.openTunerStudio") }}</span>
              </RouterLink>
              <button
                class="inline-flex items-center gap-2 rounded-full bg-warning px-5 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(224,176,101,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="tuning || report.failures.length === 0"
                @click="runAutoTune"
              >
                <Loader2
                  v-if="tuning"
                  :size="13"
                  :stroke-width="1.6"
                  class="animate-spin"
                />
                <Sliders v-else :size="13" :stroke-width="1.6" />
                <span>{{
                  tuning ? t("gcs.descending") : t("gcs.runAutoTune")
                }}</span>
              </button>
            </div>
          </div>

          <!-- Knobs -->
          <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label class="space-y-2">
              <div
                class="flex items-center justify-between text-2xs text-text-muted"
              >
                <span>{{ t("gcs.maxIterations") }}</span>
                <span class="tabular-nums text-text-primary">{{
                  iterMaxSteps
                }}</span>
              </div>
              <input
                v-model.number="iterMaxSteps"
                type="range"
                min="1"
                max="10"
                step="1"
                class="w-full accent-warning"
              />
            </label>
            <label class="space-y-2">
              <div
                class="flex items-center justify-between text-2xs text-text-muted"
              >
                <span>{{ t("gcs.gapTolerance") }}</span>
                <span class="tabular-nums text-text-primary"
                  >{{ iterTolerance }}%</span
                >
              </div>
              <input
                v-model.number="iterTolerance"
                type="range"
                min="0.5"
                max="15"
                step="0.5"
                class="w-full accent-warning"
              />
            </label>
          </div>

          <!-- Iteration trace -->
          <div v-if="iterative" class="space-y-3 border-t border-line/40 pt-4">
            <div class="flex flex-wrap items-baseline justify-between gap-3">
              <div class="font-mono text-3xs tabular-nums text-text-secondary">
                {{ iterative.note }}
              </div>
              <button
                class="inline-flex items-center gap-1.5 rounded-full bg-text-primary px-3 py-1.5 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_4px_22px_rgba(255,255,255,0.18)] disabled:cursor-not-allowed disabled:opacity-30"
                :disabled="iterative.iterations.length === 0"
                @click="downloadCumulative"
              >
                <Download :size="11" :stroke-width="1.6" />
                <span>{{ t("gcs.downloadCumulativeJson") }}</span>
              </button>
            </div>

            <!-- Convergence headline -->
            <div
              class="grid grid-cols-3 gap-3 rounded-md border border-line bg-graphite-deeper/40 p-3"
            >
              <div>
                <div class="text-2xs text-text-muted">
                  {{ t("gcs.initialGap") }}
                </div>
                <div
                  class="mt-1 font-display text-md tabular-nums text-text-primary"
                >
                  {{ iterative.initialGapPct.toFixed(1) }}%
                </div>
              </div>
              <div>
                <div class="text-2xs text-text-muted">
                  {{ t("gcs.finalGap") }}
                </div>
                <div
                  class="mt-1 font-display text-md tabular-nums"
                  :class="
                    iterative.finalGapPct < iterative.initialGapPct
                      ? 'text-success'
                      : 'text-warning'
                  "
                >
                  {{ iterative.finalGapPct.toFixed(1) }}%
                </div>
              </div>
              <div>
                <div class="text-2xs text-text-muted">
                  {{ t("gcs.improvement") }}
                </div>
                <div
                  class="mt-1 font-display text-md tabular-nums"
                  :class="
                    iterative.totalImprovementPct > 0
                      ? 'text-success'
                      : 'text-warning'
                  "
                >
                  {{ iterative.totalImprovementPct > 0 ? "+" : ""
                  }}{{ iterative.totalImprovementPct.toFixed(1) }}%
                </div>
              </div>
            </div>

            <!-- Descent table -->
            <div
              v-if="iterative.iterations.length === 0"
              class="rounded-md border border-dashed border-line p-6 text-center text-2xs text-text-muted"
            >
              {{ t("gcs.noDescentSteps") }}
            </div>
            <table v-else class="w-full font-mono text-3xs tabular-nums">
              <thead>
                <tr class="border-b border-line/50 text-left text-text-muted">
                  <th class="py-1.5 pr-3">{{ t("gcs.thIter") }}</th>
                  <th class="py-1.5 pr-3">{{ t("gcs.thParams") }}</th>
                  <th class="py-1.5 pr-3">{{ t("gcs.thGapBefore") }}</th>
                  <th class="py-1.5 pr-3">{{ t("gcs.thGapAfter") }}</th>
                  <th class="py-1.5 pr-3">{{ t("gcs.thStepDelta") }}</th>
                  <th class="py-1.5">{{ t("gcs.thVerdict") }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="s in iterative.iterations"
                  :key="s.iteration"
                  class="border-b border-line/20 last:border-b-0"
                >
                  <td class="py-1.5 pr-3 text-text-primary">
                    #{{ s.iteration }}
                  </td>
                  <td class="py-1.5 pr-3 text-text-secondary">
                    {{ s.patch.entries.length }}
                  </td>
                  <td class="py-1.5 pr-3 text-text-muted">
                    {{ s.overallGapBeforePct.toFixed(1) }}%
                  </td>
                  <td class="py-1.5 pr-3 text-text-secondary">
                    {{ s.overallGapAfterPct.toFixed(1) }}%
                  </td>
                  <td
                    class="py-1.5 pr-3"
                    :class="
                      s.overallGapAfterPct < s.overallGapBeforePct
                        ? 'text-success'
                        : 'text-warning'
                    "
                  >
                    {{
                      s.overallGapAfterPct - s.overallGapBeforePct >= 0
                        ? "+"
                        : ""
                    }}{{
                      (s.overallGapAfterPct - s.overallGapBeforePct).toFixed(2)
                    }}%
                  </td>
                  <td class="py-1.5">
                    <span
                      class="rounded-full border px-2 py-0.5 text-[10px]"
                      :class="
                        s.verification.verdict === 'strong_improvement' ||
                        s.verification.verdict === 'modest_improvement'
                          ? 'text-success border-success/30'
                          : s.verification.verdict === 'regression_risk'
                            ? 'text-warning border-warning/30'
                            : 'text-text-muted border-line'
                      "
                    >
                      {{ s.verification.verdict.replace("_", " ") }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>

            <!-- Final cumulative params snapshot -->
            <details
              v-if="Object.keys(iterative.finalCumulativeParams).length"
              class="rounded-md border border-line/40 bg-graphite-deeper/20 px-3 py-2"
            >
              <summary class="cursor-pointer text-2xs text-text-muted">
                {{
                  t("gcs.finalCumulativeParams", {
                    n: Object.keys(iterative.finalCumulativeParams).length,
                  })
                }}
              </summary>
              <ul class="mt-2 space-y-1 font-mono text-3xs tabular-nums">
                <li
                  v-for="(v, k) in iterative.finalCumulativeParams"
                  :key="k"
                  class="flex items-baseline gap-2"
                >
                  <span class="text-text-secondary">{{ k }}</span>
                  <span class="text-text-primary">= {{ v.toFixed(4) }}</span>
                </li>
              </ul>
            </details>
          </div>
        </section>
      </template>

      <div
        v-else
        class="rounded-2xl border border-dashed border-line p-10 text-center"
      >
        <Stethoscope
          :size="22"
          :stroke-width="1.4"
          class="mx-auto text-text-muted"
        />
        <div class="mt-2 text-2xs text-text-muted">
          {{ t("gcs.configureAndDiagnosePre")
          }}<span class="text-accent">{{ t("gcs.runDiagnose") }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
