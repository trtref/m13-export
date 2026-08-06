<script setup lang="ts">
/**
 * GcsLiveView — the live mission monitor (DESIGN_VISION §10.1.3).
 *
 *  Layout (rough):
 *    ┌ TopBar — mission · T+ · phase · link ┐
 *    │                                              │
 *    │ Telemetry strip × 9 KPIs                     │
 *    │ Phase timeline                               │
 *    │ Live charts (alt / v / q / g rolling 60 s)   │
 *    │ Telemetry tools; operational arm / launch contained │
 *    └──────────────────────────────────────────────┘
 *
 * For session A we keep all panes inline + use SVG sparklines instead of
 * Plotly to avoid loading the heavy chunk on this critical path. Cesium
 * + Three.js panes ship in session B.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  ShieldAlert,
  Wifi,
  WifiOff,
  Loader2,
  LockKeyhole,
  Rocket,
  PauseCircle,
  Activity,
  Mountain,
  Gauge,
  Zap,
  Volume2,
  VolumeX,
} from "lucide-vue-next";
import { runEngine } from "@/api/gcs";
import { useFlightStore } from "@/stores/useFlightStore";
import { usePerfStore } from "@/stores/usePerfStore";
import { useSoundStore } from "@/stores/useSoundStore";
import { useToastStore } from "@/stores/useToastStore";
import { t } from "@/i18n/useI18n";
import AttitudeHorizon from "@/components/gcs/AttitudeHorizon.vue";
import GcsAnomalyBanner from "@/components/gcs/GcsAnomalyBanner.vue";
import GcsMapPane from "@/components/gcs/GcsMapPane.vue";
import GcsRecoveryPane from "@/components/gcs/GcsRecoveryPane.vue";
import TelemetrySourceBanner from "@/components/gcs/TelemetrySourceBanner.vue";
import NavigationHealthCard from "@/components/gcs/NavigationHealthCard.vue";
import CalibrationProvenanceWidget from "@/components/gcs/CalibrationProvenanceWidget.vue";
import HudOverlay from "@/components/perceptual/HudOverlay.vue";
import MilSymbolLayer from "@/components/gcs/MilSymbolLayer.vue";
import PerfBadge from "@/components/perf/PerfBadge.vue";
import PredictiveTrajectoryLayer from "@/components/gcs/PredictiveTrajectoryLayer.vue";
import { useFlightAwarenessContext } from "@/composables/useFlightAwarenessContext";
import { useMissionAwareness } from "@/composables/useMissionAwareness";
import { nedToGeographic } from "@/lib/geo-projection";
import { finiteTelemetryValues } from "@/lib/telemetry-values";
import {
  GCS_PHASES,
  gcsPhaseGroup,
  gcsPhaseIndex,
} from "@/lib/flight-phase-display";

const route = useRoute();
const flight = useFlightStore();
const toasts = useToastStore();
const sounds = useSoundStore();
const perf = usePerfStore();

const flightId = computed(() => String(route.params.flightId ?? ""));

onMounted(async () => {
  if (!flightId.value) return;
  // Start the perf monitor first so the cold-mount FPS dip shows up
  // in the badge (we want operators to see the worst case, not hide it).
  perf.start();
  await flight.attach(flightId.value);
});
onBeforeUnmount(() => {
  flight.detach();
  perf.stop();
});

// ── Elapsed clock (re-renders every 100 ms) ────────────────────────────────
const now = ref(Date.now());
let clockTimer = 0;
onMounted(() => {
  // The store also reads `bumpClock()` to keep `secondsSinceLastFrame`
  // and the link-health pill ticking — one timer drives both so we
  // never accumulate per-component intervals.
  clockTimer = window.setInterval(() => {
    now.value = Date.now();
    flight.bumpClock();
  }, 100);
});
onBeforeUnmount(() => window.clearInterval(clockTimer));

const elapsedClock = computed(() => {
  const t0 = flight.detail?.launchedAt;
  if (!t0) return "T-00:00.0";
  const ms = now.value - new Date(t0).getTime();
  if (ms < 0) return "T-00:00.0";
  const sign = "+";
  const totalDeci = Math.floor(ms / 100);
  const mm = String(Math.floor(totalDeci / 600)).padStart(2, "0");
  const ss = String(Math.floor((totalDeci % 600) / 10)).padStart(2, "0");
  const dd = String(totalDeci % 10);
  return `T${sign} ${mm}:${ss}.${dd}`;
});

// ── Phase timeline ─────────────────────────────────────────────────────────
const PHASES = GCS_PHASES;
const phaseIdx = computed(() => gcsPhaseIndex(flight.phase));

// ── R5.14.5 + R5.14.6 — opt-in awareness overlay ───────────────────────────
//
// Per SR-UX-055 every visual addition must be opt-in. The toggle below
// drives both the MIL-STD-2525C symbology layer and the predictive
// trajectory + dispersion ellipses layer. We persist intent in
// LocalStorage so reopening the live view honours the operator's choice.
const PREDICTIVE_LS_KEY = "jihad.gcs.live.predictiveLayer";
const showPredictiveLayer = ref<boolean>(
  (() => {
    if (typeof localStorage === "undefined") return false;
    return localStorage.getItem(PREDICTIVE_LS_KEY) === "1";
  })(),
);
watch(showPredictiveLayer, (v) => {
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(PREDICTIVE_LS_KEY, v ? "1" : "0");
  }
});

// Synthesise a MissionContext + origin from live telemetry. `context`
// stays null until the first WS frame lands, which keeps the predictor
// idle (no spurious POSTs against a half-bootstrapped flight).
const flightAwareness = useFlightAwarenessContext();

// Awareness polling — autostart driven by the opt-in toggle. Dispersion
// is enabled so the response carries σ₁ + σ₃ ellipses for the predictive
// layer; the cost is bounded (50 MC samples per poll @ 1 Hz, ≈ 80 ms).
// 50 = Zarchan Ch.4 endorsed "sufficient" sample count (±10.1% on the
// ellipse semi-axes; 32 was ±12.7%, below the reference). J-R7.48.
const awareness = useMissionAwareness(flightAwareness.context, {
  pollMs: 1000,
  autoStart: false,
  impactOverrides: {
    drag_coeff: 0.3,
    ref_area_m2: 0.05,
    max_horizon_s: 200,
    dispersion: { enabled: true, n_samples: 50, seed: 42 },
  },
});

// Start/stop polling when the operator flips the toggle (or when the
// view mounts with the LS preference set).
watch(
  showPredictiveLayer,
  (on) => {
    if (on) awareness.start();
    else awareness.stop();
  },
  { immediate: true },
);
onBeforeUnmount(() => awareness.stop());

// Predicted impact projected back to lat/lon for the MIL-STD layer's PIP
// billboard. The trajectory layer consumes the NED point directly.
const predictedImpactGeo = computed(() => {
  const imp = awareness.impact.value;
  if (!imp || !flightAwareness.origin.value) return null;
  return nedToGeographic(flightAwareness.origin.value, {
    north_m: imp.predicted_impact_pos_ned_m.x,
    east_m:  imp.predicted_impact_pos_ned_m.y,
    down_m:  imp.predicted_impact_pos_ned_m.z,
  });
});

// ── Sparklines (last 200 samples per channel) ──────────────────────────────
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

// ── Status / link visuals ──────────────────────────────────────────────────
// Drive the pill from `linkHealth` (which folds in the last-frame
// freshness from the store) instead of the raw socket state, so a
// silent socket still goes amber after the 5 s threshold.
const linkColor = computed(() => {
  switch (flight.linkHealth) {
    case 'open':
      return 'text-success'
    case 'stale':
      return 'text-warning'
    case 'lost':
      return 'text-danger'
    case 'connecting':
      return 'text-warning'
    default:
      return 'text-text-muted'
  }
})

const linkLabel = computed(() => {
  if (flight.linkHealth === 'stale' && flight.secondsSinceLastFrame !== null) {
    return `stale ${Math.floor(flight.secondsSinceLastFrame)}s`
  }
  return flight.linkHealth
})

const phaseColor = computed(() => {
  if (flight.phase === 'safe_mode') return 'text-danger'
  switch (gcsPhaseGroup(flight.phase)) {
    case 'boost':
      return 'text-warning'
    case 'coast':
      return 'text-accent'
    case 'apogee':
      return 'text-success'
    case 'terminal':
    case 'recovery':
      return 'text-danger'
    default:
      return 'text-text-secondary'
  }
})

const router = useRouter()
function goPostFlight() {
  if (!flight.detail) return
  router.push({ name: 'gcs.post', params: { flightId: flight.detail.flightId } })
}

// ── Demo telemetry injector (opt-in only) ──────────────────────────────────
//
// J-R7.8.6 BUG-06 fix. Pre-fix this auto-started from `onLaunch()` with
// no badge, no operator confirmation, and no `mock` flag in the wire
// payload — so the cockpit animated through synthetic altitude/speed/G
// curves and a hardcoded Cape Canaveral lat/lon and looked exactly
// like a real flight. Rule #7 (mock-debt visibility) breach + Rule #1
// converse (UI claims a feature with no backend support).
//
// New contract:
//   1. The injector is *never* started from a flight-status event
//      (launch / arm). It is opt-in.
//   2. The operator must click "Inject demo telemetry" and confirm
//      the modal — the modal carries the mock-debt warning + the
//      MOCK_DEBT.yaml entry id so a reviewer can audit the trail.
//   3. Every frame is sent with `mock: true`. The server stores the
//      flag, and the post-flight + cert-pack pipelines exclude
//      mock frames from certifiable evidence.
//   4. While the injector runs, a permanent banner sits below the
//      top bar with the SHIELD-ALERT colour so the operator and
//      anyone shoulder-surfing knows the numbers are synthetic.
//
// This injector remains in the codebase only because Stage 4's real
// engine bridge (`runEngine`, button "Drive engine") still requires a
// pre-locked mission and mission-file. Until P3.5 wires the bridge
// daemon into a *running* flight without a Stage 4 hand-off, demo
// remains the only way to exercise the cockpit charts during dev.
const DEMO_DEBT_ID = "gcs-live-demo-telemetry";
let demoTimer = 0;
const demoConfirmOpen = ref(false);
const isDemoInjecting = computed(() => demoTimer !== 0);

function startDemoTelemetry() {
  if (demoTimer) return;
  let t = 0;
  demoTimer = window.setInterval(async () => {
    if (!flight.isLive || !flight.detail) return;
    t += 0.5;
    const phase =
      t < 6 ? "boost" : t < 30 ? "coast" : t < 36 ? "apogee" : "terminal";
    const alt =
      phase === "boost"
        ? 1500 * (t / 6) ** 2
        : phase === "coast"
          ? 1500 + 12500 * ((t - 6) / 24)
          : phase === "apogee"
            ? 14000 - 200 * Math.cos((t - 30) * 0.5)
            : Math.max(0, 14000 * (1 - ((t - 36) / 100) ** 1.6));
    const speed = phase === "boost" ? 80 + 70 * t : 480 - 8 * (t - 6);
    const g = phase === "boost" ? 12 - 1.5 * t : 1 + 0.05 * Math.sin(t);
    const q = 0.5 * 1.225 * speed * speed * Math.exp(-alt / 8000);
    const pitch = phase === "boost" ? 88 - 4 * t : 60 - 3 * (t - 6);
    try {
      const res = await fetch(
        `/api/gcs/flights/${flight.detail.flightId}/telemetry`,
        {
          method: "POST",
        headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${localStorage.getItem("jihad.auth.token.v1") ?? ""}`,
        },
        body: JSON.stringify({
            t,
            alt,
            speed,
            vz: 0,
            g,
            q,
            thrust: 0,
            pitch,
            roll: 0,
            yaw: 90,
            lat: 28.6,
            lon: -80.6,
            phase,
          // ── J-R7.8.6 — explicit mock provenance (required by Rule #7).
          // The server records this on the frame so post-flight
          // archives + cert-pack exclude it from real-flight evidence.
          mock: true,
            source: "demo",
        }),
        },
      );
      if (!res.ok) {
        clearInterval(demoTimer);
        demoTimer = 0;
        toasts.error(
          "Demo telemetry stopped",
          `Backend rejected frame (${res.status}). Check /api/gcs/${flight.detail.flightId}/telemetry.`,
        );
      }
    } catch (err) {
      clearInterval(demoTimer);
      demoTimer = 0;
      toasts.error(
        "Demo telemetry stopped",
        (err as Error).message ?? "network error",
      );
    }
  }, 250); // 4 Hz
}

function stopDemoTelemetry() {
  if (demoTimer) {
    clearInterval(demoTimer);
    demoTimer = 0;
    toasts.info(
      "Demo telemetry stopped",
      "Synthetic frames will no longer be injected.",
    );
  }
}

function openDemoConfirm() {
  if (!flight.isLive) {
    toasts.warning(
      "Demo telemetry unavailable",
      "The flight must be live (post-launch) before frames can be injected.",
    );
    return;
  }
  demoConfirmOpen.value = true;
}

function confirmStartDemoTelemetry() {
  demoConfirmOpen.value = false;
  startDemoTelemetry();
  toasts.warning(
    "DEMO telemetry running",
    "Synthetic frames are being injected at 4 Hz. Stop before any real flight.",
  );
}

onBeforeUnmount(stopDemoTelemetry);

// ── Real engine bridge — runs the C++17 6-DOF simulator and pipes its
// snapshots through /api/gcs/{id}/telemetry. Replaces the mock injector. ──
const engineBusy = ref(false);
async function onDriveEngine() {
  if (!flight.detail) return;
  engineBusy.value = true;
  try {
    stopDemoTelemetry();
    const res = await runEngine(flight.detail.flightId, {
      preset: "single_stage_tactical",
      duration: 30,
    });
    toasts.success(
      "Engine run complete",
      `${res.snapshots} samples · ${res.anomalies} anomalies · t=${res.final_time.toFixed(1)} s`,
    );
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: string } } };
    toasts.error("Engine run failed", err.response?.data?.detail ?? "unknown");
  } finally {
    engineBusy.value = false;
  }
}
</script>

<template>
  <div class="min-h-screen bg-graphite-deeper">
    <!-- ── TopBar (sticky) ───────────────────────────────────── -->
    <header
      class="sticky top-0 z-20 flex items-center gap-6 border-b border-line bg-graphite-deeper/95 px-6 py-3 backdrop-blur-md"
    >
      <div class="space-y-0.5">
        <div class="text-2xs text-text-muted">
          {{ t("gcs.live.mission") }}
        </div>
        <div class="font-display text-md font-medium text-text-primary">
          {{ flight.detail?.missionName ?? "—" }}
        </div>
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

      <div
        class="flex items-center gap-2 text-2xs"
        :class="linkColor"
        :title="
          flight.secondsSinceLastFrame !== null
          ? `last frame ${Math.floor(flight.secondsSinceLastFrame)}s ago`
            : 'no frames yet'
        "
      >
        <Wifi
          v-if="flight.linkHealth === 'open'"
          :size="11"
          :stroke-width="1.6"
        />
        <Loader2
          v-else-if="flight.linkHealth === 'connecting'"
          :size="11"
          :stroke-width="1.6"
          class="animate-spin"
        />
        <WifiOff v-else :size="11" :stroke-width="1.6" />
        <span>{{ linkLabel }}</span>
      </div>

      <div class="ml-auto flex items-center gap-3">
        <PerfBadge />
        <button
          class="rounded-full border border-line bg-graphite-deeper/40 p-2 text-text-secondary transition-colors hover:text-text-primary"
          :title="sounds.muted ? 'Unmute audio cues' : 'Mute audio cues'"
          :aria-label="sounds.muted ? 'Unmute audio cues' : 'Mute audio cues'"
          :aria-pressed="sounds.muted"
          @click="sounds.toggleMuted()"
        >
          <VolumeX v-if="sounds.muted" :size="13" :stroke-width="1.6" />
          <Volume2 v-else :size="13" :stroke-width="1.6" />
        </button>
        <span class="text-2xs text-text-muted">
          {{ t("gcs.live.status") }} · {{ flight.status ?? "—" }}
        </span>
        <button
          v-if="flight.status === 'recovering' || flight.status === 'recovered'"
          class="inline-flex items-center gap-2 rounded-full border border-line bg-graphite-deeper/40 px-5 py-2 text-2xs text-text-secondary transition-colors hover:text-text-primary"
          aria-label="Open post-flight summary"
          @click="goPostFlight"
        >
          <span>{{ t("gcs.live.postFlight") }}</span>
        </button>
      </div>
    </header>

    <!-- J-TTS Phase 1 (2026-06-23) — telemetry source provenance banner.
         Non-dismissible; colour-coded by source (hardware=green, sim=blue). -->
    <div class="px-6 pt-3">
      <TelemetrySourceBanner :source="flight.telemetrySource" />
    </div>

    <!-- J-CAR Phase 3 (2026-06-27) — CAL provenance widget.
         Shows what calibration the board is actually running. -->
    <div class="px-6 pt-1.5">
      <CalibrationProvenanceWidget :receipt="flight.calLoadResult" />
    </div>

    <!-- J-R7.8.6 — DEMO telemetry banner. Permanent, non-dismissable,
         danger-coloured: visible to operator + anyone shoulder-surfing
         the moment synthetic frames begin streaming. Carries the
         MOCK_DEBT.yaml entry id so a reviewer can audit the trail. -->
    <div
      v-if="isDemoInjecting"
      data-testid="gcs-demo-banner"
      class="sticky top-[57px] z-30 flex items-center gap-3 border-b border-danger bg-danger/[0.18] px-6 py-2.5 text-2xs text-danger"
    >
      <ShieldAlert :size="14" :stroke-width="1.8" class="animate-pulse" />
      <span class="font-mono uppercase tracking-wider">DEMO TELEMETRY</span>
      <span class="text-text-secondary">
        Synthetic frames are being injected at 4 Hz. Charts and KPIs do
        <strong class="text-danger">NOT</strong> reflect a real flight.
      </span>
      <span
        class="ml-auto rounded-full border border-danger/60 bg-danger/[0.12] px-2 py-0.5 font-mono text-3xs"
      >
        MOCK_DEBT: {{ DEMO_DEBT_ID }}
      </span>
      <button
        class="rounded-full border border-danger px-3 py-1 font-medium hover:bg-danger/[0.30]"
        @click="stopDemoTelemetry"
      >
        Stop
      </button>
    </div>

    <!-- Sticky anomaly banner (sits below the top bar, drops in when raised). -->
    <GcsAnomalyBanner />

    <!-- ── Body ─────────────────────────────────────────────────── -->
    <main class="mx-auto max-w-screen-2xl space-y-8 px-6 py-8">
      <!-- Recovery pane (only visible while status === 'recovering'). -->
      <GcsRecoveryPane />

      <!-- Perceptual HUD — Plan §3.2 (telemetry-driven motion) -->
      <HudOverlay :frame="flight.detail?.lastTelemetry ?? null" />

      <NavigationHealthCard :frame="flight.detail?.lastTelemetry ?? null" />

      <!-- Telemetry strip -->
      <section class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <div
          v-for="kpi in [
            {
              label: 'altitude',
              icon: Mountain,
              value: flight.detail?.lastTelemetry?.alt,
              unit: 'm',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: 'speed',
              icon: Gauge,
              value: flight.detail?.lastTelemetry?.speed,
              unit: 'm/s',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: 'g-load',
              icon: Activity,
              value: flight.detail?.lastTelemetry?.g,
              unit: 'g',
              fmt: (v: number) => v.toFixed(2),
            },
            {
              label: 'dyn pres',
              icon: Zap,
              value: flight.detail?.lastTelemetry?.q,
              unit: 'Pa',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: 'pitch',
              icon: Activity,
              value: flight.detail?.lastTelemetry?.pitch,
              unit: '°',
              fmt: (v: number) => v.toFixed(0),
            },
            {
              label: 'samples',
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
        <div class="text-2xs text-text-muted">
          {{ t("gcs.live.flightPhase") }}
        </div>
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

      <!-- Attitude horizon (2D ADI) + sparklines side-by-side.
           J-GCS.LIVE-HORIZON 2026-06-05: replaced the prior `<CinemaPane>`
           (Three.js 3D rocket model) with a standard 2D cockpit ADI.
           Operator feedback: a ground station needs an *instrument*, not
           a cinematic 3D scene. The ADI reads attitude faster under the
           5 Hz telemetry rate and costs nothing on the WebGL path. -->
      <section class="grid grid-cols-1 gap-4 lg:grid-cols-[1.4fr_1fr]">
        <AttitudeHorizon :frame="flight.detail?.lastTelemetry ?? null" />

        <!-- Right column: 2×2 grid of sparklines -->
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div
            v-for="chart in [
              { label: 'altitude (m)', series: altSeries, color: '#4FB8D6' },
              { label: 'speed (m/s)', series: speedSeries, color: '#E0B065' },
              { label: 'dyn-Q (Pa)', series: qSeries, color: '#5DD39E' },
              { label: 'g-load', series: gSeries, color: '#E68080' },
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

      <!-- Geographic context (with optional MIL-STD-2525C symbology + -->
      <!-- predicted trajectory + σ₁/σ₃ dispersion ellipses overlays).  -->
      <section class="space-y-2">
        <div
          class="flex items-center justify-end gap-3 text-2xs text-text-muted"
        >
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input
              v-model="showPredictiveLayer"
              type="checkbox"
              class="accent-accent"
            />
            <span>NATO symbology + predicted trajectory</span>
            <span
              v-if="showPredictiveLayer && awareness.error.value"
              class="rounded-full border border-warning/40 bg-warning/[0.10] px-2 py-0.5 text-warning"
              :title="awareness.error.value"
            >
              awareness offline
            </span>
          </label>
        </div>
        <GcsMapPane>
          <template #layers="{ viewer, Cesium }">
            <MilSymbolLayer
              v-if="showPredictiveLayer"
              :viewer="viewer"
              :Cesium="Cesium"
              :rocket="flightAwareness.current.value"
              :launch="flightAwareness.origin.value"
              :predicted-impact="predictedImpactGeo"
            />
            <PredictiveTrajectoryLayer
              v-if="showPredictiveLayer"
              :viewer="viewer"
              :Cesium="Cesium"
              :origin="flightAwareness.origin.value"
              :current="flightAwareness.current.value"
              :predicted-impact-ned="
                awareness.impact.value?.predicted_impact_pos_ned_m ?? null
              "
              :sigma1="awareness.impact.value?.sigma1_ellipse ?? null"
              :sigma3="awareness.impact.value?.sigma3_ellipse ?? null"
            />
          </template>
        </GcsMapPane>
      </section>

      <!-- Command console -->
      <section class="rounded-lg border border-line bg-graphite-surface/30 p-5">
        <div class="text-2xs text-text-muted">
          {{ t("gcs.live.commandConsole") }}
        </div>
        <div
          class="mt-4 flex items-start gap-3 border border-warning/35 bg-warning/[0.05] p-4"
          role="status"
          data-testid="gcs-live-forward-contained"
        >
          <LockKeyhole :size="15" class="mt-0.5 shrink-0 text-warning" />
          <div>
            <div class="font-mono text-3xs uppercase tracking-[0.14em] text-warning">
              flight_execution_v2_contained
            </div>
            <div class="mt-2 text-xs font-medium text-text-primary">
              {{ t("gcs.containment.liveTitle") }}
            </div>
            <p class="mt-1 text-2xs leading-relaxed text-text-secondary">
              {{ t("gcs.containment.liveHint") }}
            </p>
          </div>
        </div>
        <div class="mt-4 flex flex-wrap items-center gap-3">
          <button
            class="inline-flex items-center gap-2 rounded-full border border-accent/40 bg-accent/[0.08] px-5 py-2 text-2xs text-accent transition-colors hover:bg-accent/[0.18] disabled:cursor-not-allowed disabled:opacity-30"
            :disabled="!flight.isLive || engineBusy"
            @click="onDriveEngine"
          >
            <Loader2
              v-if="engineBusy"
              :size="13"
              :stroke-width="1.6"
              class="animate-spin"
            />
            <Rocket v-else :size="13" :stroke-width="1.6" />
            <span>{{
              engineBusy
                ? t("gcs.live.engineRunning")
                : t("gcs.live.driveEngine")
            }}</span>
          </button>
          <!-- J-R7.8.6 — explicit opt-in to demo telemetry. The button
               only opens a confirmation modal; the modal carries the
               mock-debt warning + the entry id from MOCK_DEBT.yaml. -->
          <button
            v-if="!isDemoInjecting"
            data-testid="gcs-demo-inject-btn"
            class="inline-flex items-center gap-2 rounded-full border border-warning/40 bg-warning/[0.08] px-5 py-2 text-2xs text-warning transition-colors hover:bg-warning/[0.18] disabled:cursor-not-allowed disabled:opacity-30"
            :disabled="!flight.isLive"
            @click="openDemoConfirm"
          >
            <ShieldAlert :size="13" :stroke-width="1.6" />
            <span>Inject demo telemetry</span>
          </button>
          <button
            v-else
            data-testid="gcs-demo-stop-btn"
            class="inline-flex items-center gap-2 rounded-full border border-danger/40 bg-danger/[0.08] px-5 py-2 text-2xs text-danger transition-colors hover:bg-danger/[0.18]"
            @click="stopDemoTelemetry"
          >
            <PauseCircle :size="13" :stroke-width="1.6" />
            <span>Stop demo telemetry</span>
          </button>
        </div>
        <p
          v-if="flight.status === 'created'"
          class="mt-3 text-2xs text-text-muted"
        >
          Complete the pre-flight checklist on the flight detail to enable
          arming. Demo: every checklist item set to
          <code class="font-mono">green</code> auto-promotes the flight to
          <code class="font-mono">ready</code>.
        </p>
      </section>
    </main>

    <!-- J-R7.8.6 — Demo telemetry confirm modal (BUG-06 fix).
         Operator must explicitly opt-in before any synthetic frame
         is generated. The modal carries the mock-debt warning + the
         MOCK_DEBT.yaml entry id so a reviewer screenshot can trace
         the policy entry. -->
    <div
      v-if="demoConfirmOpen"
      data-testid="gcs-demo-confirm-modal"
      class="fixed inset-0 z-50 flex items-center justify-center bg-graphite-deeper/80 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="demo-confirm-title"
      @keydown.esc="demoConfirmOpen = false"
    >
      <div
        class="w-full max-w-lg rounded-2xl border border-warning/40 bg-graphite-surface p-7 shadow-[0_20px_60px_rgba(0,0,0,0.6)]"
      >
        <div class="flex items-center gap-3">
          <ShieldAlert :size="22" :stroke-width="1.8" class="text-warning" />
          <h2
            id="demo-confirm-title"
            class="font-display text-md font-medium text-text-primary"
          >
            Inject demo telemetry?
          </h2>
        </div>
        <div
          class="mt-4 space-y-3 text-2xs leading-relaxed text-text-secondary"
        >
          <p>
            This will stream <strong class="text-warning">synthetic</strong>
            altitude / speed / G / position frames into the cockpit at 4 Hz so
            the live view animates. The numbers are
            <strong class="text-warning">not from a real flight</strong>: launch
            position is hard-coded to Cape Canaveral and the phase profile is a
            closed-form curve, not a 6-DOF integration.
          </p>
          <p>
            Every frame will be tagged
            <code class="font-mono text-warning">mock=true</code>
            on the wire. The post-flight archive and certification pipeline will
            exclude these frames from real-flight evidence.
          </p>
          <p>
            A persistent banner will remain visible until you stop the injector.
            <strong>Do not use this on an operational launch.</strong>
          </p>
          <p
            class="rounded-md border border-line bg-graphite-deeper/40 p-3 font-mono text-3xs text-text-muted"
          >
            MOCK_DEBT entry: <span class="text-warning">{{ DEMO_DEBT_ID }}</span
            ><br />
            See <code>docs/system/MOCK_DEBT.yaml</code> for owner + removal
            session.
          </p>
        </div>
        <div class="mt-6 flex items-center justify-end gap-3">
          <button
            data-testid="gcs-demo-confirm-cancel"
            class="rounded-full border border-line px-5 py-2 text-2xs text-text-secondary transition-colors hover:text-text-primary"
            @click="demoConfirmOpen = false"
          >
            Cancel
          </button>
          <button
            data-testid="gcs-demo-confirm-start"
            class="inline-flex items-center gap-2 rounded-full border border-warning/60 bg-warning/[0.14] px-5 py-2 text-2xs font-medium text-warning transition-colors hover:bg-warning/[0.22]"
            @click="confirmStartDemoTelemetry"
          >
            <ShieldAlert :size="13" :stroke-width="1.8" />
            <span>Yes — inject synthetic frames</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
