<script setup lang="ts">
/**
 * GcsPostFlightView — post-flight summary + recovery (DESIGN_VISION §10.1.4d).
 *
 *  • Mission summary card (status · phase · launched/recovered · samples)
 *  • Last-known position (auto-filled from final telemetry, editable)
 *  • Recovery state machine: recovering → recovered → archived
 *  • Black-box download
 */
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  Loader2,
  Download,
  MapPin,
  ChevronLeft,
  Compass,
  CheckCircle2,
  Sparkles,
  ChevronRight,
  Stethoscope,
  AlertTriangle,
  Shield,
} from "lucide-vue-next";
import * as gcsApi from "@/api/gcs";
import type { FlightDetail } from "@/api/gcs";
import { useToastStore } from "@/stores/useToastStore";
import { t } from "@/i18n/useI18n";
import ReplayPlayer from "@/components/gcs/ReplayPlayer.vue";
import TelemetrySourceBanner from "@/components/gcs/TelemetrySourceBanner.vue";
import { telemetrySourceOf } from "@/lib/telemetry-source";
import GcsLocationMap from "@/components/gcs/GcsLocationMap.vue";
import type { GcsMapPoint } from "@/components/gcs/GcsLocationMap.vue";

const route = useRoute();
const router = useRouter();
const toasts = useToastStore();

const flightId = computed(() => String(route.params.flightId ?? ""));

const loading = ref(true);
const detail = ref<FlightDetail | null>(null);

// J-TTS Phase 2 — telemetry source provenance for post-flight view.
const telemetrySource = computed(() =>
  telemetrySourceOf(detail.value?.lastTelemetry),
);

const lat = ref("");
const lon = ref("");
const alt = ref("");
const source = ref<"telemetry" | "rdf" | "visual">("telemetry");
const saving = ref(false);

const RECOVERY_SOURCES = new Set(["telemetry", "rdf", "visual"]);

function isRecoverySource(
  value: string,
): value is "telemetry" | "rdf" | "visual" {
  return RECOVERY_SOURCES.has(value);
}

function parsedRecoveryDraft(): GcsMapPoint | null {
  const latN = Number(lat.value);
  const lonN = Number(lon.value);
  const altN = Number(alt.value);
  if (
    !Number.isFinite(latN) ||
    !Number.isFinite(lonN) ||
    !Number.isFinite(altN)
  )
    return null;
  if (latN < -90 || latN > 90 || lonN < -180 || lonN > 180) return null;
  return { lat: latN, lon: lonN, alt: altN, source: source.value };
}

const recordedRecoveryPoint = computed<GcsMapPoint | null>(() => {
  const saved = detail.value?.lastKnownPosition;
  if (!saved) return null;
  if (
    !Number.isFinite(saved.lat) ||
    !Number.isFinite(saved.lon) ||
    !Number.isFinite(saved.alt)
  )
    return null;
  if (saved.lat < -90 || saved.lat > 90 || saved.lon < -180 || saved.lon > 180)
    return null;
  return saved;
});

const telemetryRecoveryCandidate = computed<GcsMapPoint | null>(() => {
  const telemetry = detail.value?.lastTelemetry;
  const launch = detail.value?.launchSite;
  if (!telemetry || !launch) return null;
  if (
    typeof telemetry.lat !== "number" ||
    !Number.isFinite(telemetry.lat) ||
    typeof telemetry.lon !== "number" ||
    !Number.isFinite(telemetry.lon) ||
    typeof telemetry.alt !== "number" ||
    !Number.isFinite(telemetry.alt)
  )
    return null;
  if (!Number.isFinite(launch.alt)) return null;
  if (
    telemetry.lat < -90 ||
    telemetry.lat > 90 ||
    telemetry.lon < -180 ||
    telemetry.lon > 180
  )
    return null;
  return {
    lat: telemetry.lat,
    lon: telemetry.lon,
    // Telemetry altitude is launch-pad-relative. The recovery record is an
    // absolute/HAE coordinate, so derive it against the authoritative launch
    // datum before displaying or offering it as the initial draft.
    alt: launch.alt + telemetry.alt,
    source: "telemetry",
  };
});

const recoveryDraftValid = computed(() => parsedRecoveryDraft() !== null);

const recoveryDraftDirty = computed(() => {
  const draft = parsedRecoveryDraft();
  if (!draft) return false;
  const baseline =
    recordedRecoveryPoint.value ?? telemetryRecoveryCandidate.value;
  if (!baseline) return true;
  return (
    Math.abs(draft.lat - baseline.lat) > 1e-9 ||
    Math.abs(draft.lon - baseline.lon) > 1e-9 ||
    Math.abs(Number(draft.alt) - Number(baseline.alt)) > 1e-6 ||
    draft.source !== (baseline.source ?? "telemetry")
  );
});

const recoveryDraftPoint = computed<GcsMapPoint | null>(() =>
  recoveryDraftDirty.value ? parsedRecoveryDraft() : null,
);

function applyRecoveryPick(point: { lat: number; lon: number }): void {
  if (!Number.isFinite(point.lat) || !Number.isFinite(point.lon)) return;
  if (point.lat < -90 || point.lat > 90 || point.lon < -180 || point.lon > 180)
    return;
  lat.value = point.lat.toFixed(6);
  lon.value = point.lon.toFixed(6);
}

async function load() {
  if (!flightId.value) return;
  loading.value = true;
  try {
    detail.value = await gcsApi.getFlight(flightId.value);
    if (detail.value.lastKnownPosition) {
      lat.value = String(detail.value.lastKnownPosition.lat);
      lon.value = String(detail.value.lastKnownPosition.lon);
      alt.value = String(detail.value.lastKnownPosition.alt);
      source.value = isRecoverySource(detail.value.lastKnownPosition.source)
        ? detail.value.lastKnownPosition.source
        : "telemetry";
    } else if (telemetryRecoveryCandidate.value) {
      lat.value = String(telemetryRecoveryCandidate.value.lat);
      lon.value = String(telemetryRecoveryCandidate.value.lon);
      alt.value = String(telemetryRecoveryCandidate.value.alt);
      source.value = "telemetry";
    } else {
      lat.value = "";
      lon.value = "";
      alt.value = "";
      source.value = "telemetry";
    }
  } catch (e: unknown) {
    toasts.error("Load failed", (e as Error).message);
  } finally {
    loading.value = false;
  }
}
onMounted(load);

async function saveLastKnown() {
  if (!detail.value) return;
  const latN = parseFloat(lat.value);
  const lonN = parseFloat(lon.value);
  const altN = parseFloat(alt.value);
  if (
    !Number.isFinite(latN) ||
    !Number.isFinite(lonN) ||
    !Number.isFinite(altN)
  ) {
    toasts.warning(t("gcs.postflight.numericRequired"));
    return;
  }
  if (latN < -90 || latN > 90 || lonN < -180 || lonN > 180) {
    toasts.warning(t("gcs.postflight.coordinateBounds"));
    return;
  }
  saving.value = true;
  try {
    await gcsApi.recordLastKnown(detail.value.flightId, {
      lat: latN,
      lon: lonN,
      alt: altN,
      source: source.value,
    });
    toasts.success(t("gcs.postflight.saved"));
    await load();
  } catch (e: unknown) {
    const err = e as { response?: { data?: { detail?: string } } };
    toasts.error("Save failed", err.response?.data?.detail ?? "unknown");
  } finally {
    saving.value = false;
  }
}

// Generic auth-aware downloader — used for both the black-box CSV and
// the KML track. Keeps the bearer token in a header (cookies are not
// scoped to /api in dev) and triggers a Blob download in the browser.
async function authedDownload(url: string, filename: string) {
  const tok = localStorage.getItem("jihad.auth.token.v1") ?? "";
  try {
    const res = await fetch(url, {
      headers: { Authorization: `Bearer ${tok}` },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
  } catch (e: unknown) {
    toasts.error("Download failed", (e as Error).message);
  }
}

function downloadBlackbox() {
  if (!detail.value) return;
  authedDownload(
    gcsApi.blackboxUrl(detail.value.flightId),
    `${detail.value.flightId}_black_box.csv`,
  );
}

function downloadKml() {
  if (!detail.value) return;
  authedDownload(
    gcsApi.trackKmlUrl(detail.value.flightId),
    `${detail.value.flightId}_track.kml`,
  );
}

const summary = computed(() => {
  if (!detail.value) return [];
  const d = detail.value;
  return [
    { label: "status", value: d.status },
    { label: "phase", value: d.phase.replace("_", " ") },
    { label: "samples", value: String(d.sampleCount) },
    {
      label: "launched",
      value: d.launchedAt ? new Date(d.launchedAt).toLocaleString() : "—",
    },
    {
      label: "ended",
      value: d.recoveredAt ? new Date(d.recoveredAt).toLocaleString() : "—",
    },
  ];
});
</script>

<template>
  <div class="mx-auto max-w-5xl space-y-12 px-6 pb-24 pt-24">
    <!-- J-TTS Phase 2 — telemetry source banner -->
    <TelemetrySourceBanner :source="telemetrySource" />
    <div
      v-if="loading"
      class="grid place-items-center py-32"
    >
      <Loader2
        :size="20"
        :stroke-width="1.5"
        class="animate-spin text-text-muted"
      />
    </div>

    <template v-else-if="detail">
      <header
        class="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-8"
      >
        <div class="space-y-3">
          <div class="text-2xs text-text-muted">
            {{ t("gcs.postflight.header") }}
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
            {{ t("gcs.postflight.description") }}
          </p>
        </div>
        <button
          class="inline-flex items-center gap-2 text-2xs text-text-muted transition-colors hover:text-text-primary"
          @click="router.push({ name: 'gcs.list' })"
        >
          <ChevronLeft
            :size="11"
            :stroke-width="1.6"
          />
          <span>{{ t("gcs.postflight.allFlights") }}</span>
        </button>
      </header>

      <!-- Mission summary -->
      <section class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <div
          v-for="kpi in summary"
          :key="kpi.label"
          class="rounded-lg border border-line bg-graphite-surface/30 p-4"
        >
          <div class="text-2xs text-text-muted">
            {{ kpi.label }}
          </div>
          <div class="mt-2 break-words font-display text-md text-text-primary">
            {{ kpi.value }}
          </div>
        </div>
      </section>

      <!-- J-RAG-PHASE5-POSTFLIGHT — Risk assessment + acknowledgement -->
      <section
        v-if="detail.riskAssessment"
        class="space-y-4 rounded-lg border border-line bg-graphite-surface/30 p-6"
        data-testid="postflight-risk-assessment"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <Shield
              :size="11"
              :stroke-width="1.6"
            />
            <span>{{ t("gcs.postflight.riskAssessment") }}</span>
          </div>
          <span
            class="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-2xs"
            :class="{
              'bg-success/[0.10] text-success':
                detail.riskAssessment.recommendation === 'GO',
              'bg-warning/[0.10] text-warning':
                detail.riskAssessment.recommendation === 'CONDITIONAL',
              'bg-danger/[0.10] text-danger':
                detail.riskAssessment.recommendation === 'NO-GO',
            }"
          >
            <CheckCircle2
              v-if="detail.riskAssessment.recommendation === 'GO'"
              :size="11"
              :stroke-width="1.6"
            />
            <AlertTriangle
              v-else
              :size="11"
              :stroke-width="1.6"
            />
            <span>{{ detail.riskAssessment.recommendation }}</span>
          </span>
        </div>

        <div class="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div class="rounded-md border border-line bg-graphite-deeper/40 p-3">
            <div class="text-2xs text-text-muted">
              Risk index
            </div>
            <div class="mt-1 font-mono text-sm tabular-nums text-text-primary">
              {{ detail.riskAssessment.risk_index }}/100
            </div>
          </div>
          <div class="rounded-md border border-line bg-graphite-deeper/40 p-3">
            <div class="text-2xs text-text-muted">
              Assessed
            </div>
            <div class="mt-1 text-2xs text-text-primary">
              {{
                detail.riskAssessment.assessed_at
                  ? new Date(detail.riskAssessment.assessed_at).toLocaleString()
                  : "—"
              }}
            </div>
          </div>
          <div class="rounded-md border border-line bg-graphite-deeper/40 p-3">
            <div class="text-2xs text-text-muted">
              Signals
            </div>
            <div class="mt-1 font-mono text-sm tabular-nums text-text-primary">
              {{ detail.riskAssessment.signals.length }}
            </div>
          </div>
          <div class="rounded-md border border-line bg-graphite-deeper/40 p-3">
            <div class="text-2xs text-text-muted">
              Flight outcome
            </div>
            <div
              class="mt-1 text-2xs"
              :class="
                detail.status === 'recovered'
                  ? 'text-success'
                  : 'text-text-primary'
              "
            >
              {{ detail.status }}
            </div>
          </div>
        </div>

        <!-- Signal breakdown -->
        <ul class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          <li
            v-for="sig in detail.riskAssessment.signals"
            :key="sig.name"
            class="flex items-center gap-2 rounded-md bg-graphite-deeper/40 px-2.5 py-1.5 text-2xs"
          >
            <span
              class="inline-block h-1.5 w-1.5 shrink-0 rounded-full"
              :class="{
                'bg-success': sig.severity < 25,
                'bg-warning': sig.severity >= 25 && sig.severity < 60,
                'bg-danger': sig.severity >= 60,
              }"
            />
            <span class="text-text-secondary">{{ sig.name }}</span>
            <span
              class="ml-auto font-mono tabular-nums"
              :class="
                sig.severity >= 60
                  ? 'text-danger'
                  : sig.severity >= 25
                    ? 'text-warning'
                    : 'text-text-muted'
              "
            >{{ sig.severity }}</span>
          </li>
        </ul>

        <!-- Acknowledgement -->
        <div
          v-if="detail.riskAcknowledgement"
          class="rounded-md border border-line bg-graphite-deeper/40 p-3 space-y-2"
          data-testid="postflight-risk-acknowledgement"
        >
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <CheckCircle2
              :size="11"
              :stroke-width="1.6"
              class="text-success"
            />
            <span>{{ t("gcs.postflight.riskAcknowledged") }}</span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-2xs">
            <div>
              <span class="text-text-muted">Operator: </span>
              <span class="font-mono text-text-primary">{{
                detail.riskAcknowledgement.operator_id
              }}</span>
            </div>
            <div>
              <span class="text-text-muted">Signed: </span>
              <span class="font-mono text-text-primary">{{
                new Date(detail.riskAcknowledgement.signed_at).toLocaleString()
              }}</span>
            </div>
            <div v-if="detail.riskAcknowledgement.override_to_proceed_on_no_go">
              <span class="text-text-muted">Override: </span>
              <span class="text-warning">NO-GO override —
                {{ detail.riskAcknowledgement.override_reason }}</span>
            </div>
          </div>
        </div>
      </section>

      <!-- Last-known position -->
      <section
        class="space-y-5 rounded-lg border border-line bg-graphite-surface/30 p-6"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 text-2xs text-text-muted">
            <MapPin
              :size="11"
              :stroke-width="1.6"
            />
            <span>{{ t("gcs.postflight.lastKnown") }}</span>
          </div>
          <span
            v-if="detail.lastKnownPosition"
            class="inline-flex items-center gap-1 rounded-full bg-success/[0.10] px-2.5 py-0.5 text-2xs text-success"
          >
            <CheckCircle2
              :size="11"
              :stroke-width="1.6"
            />
            <span>{{ t("gcs.postflight.recorded") }}</span>
          </span>
        </div>

        <div class="grid grid-cols-12 gap-5">
          <div
            class="col-span-12 grid grid-cols-12 gap-3 lg:col-span-5 lg:content-start"
          >
            <label class="col-span-6 space-y-1.5">
              <div class="text-2xs text-text-muted">
                {{ t("gcs.postflight.latitude") }}
              </div>
              <input
                v-model="lat"
                data-testid="postflight-recovery-lat"
                type="number"
                step="0.000001"
                min="-90"
                max="90"
                class="w-full border-0 border-b border-line bg-transparent px-0 py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
            </label>
            <label class="col-span-6 space-y-1.5">
              <div class="text-2xs text-text-muted">
                {{ t("gcs.postflight.longitude") }}
              </div>
              <input
                v-model="lon"
                data-testid="postflight-recovery-lon"
                type="number"
                step="0.000001"
                min="-180"
                max="180"
                class="w-full border-0 border-b border-line bg-transparent px-0 py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
            </label>
            <label class="col-span-6 space-y-1.5">
              <div class="text-2xs text-text-muted">
                {{ t("gcs.postflight.altitudeM") }}
              </div>
              <input
                v-model="alt"
                data-testid="postflight-recovery-alt"
                type="number"
                class="w-full border-0 border-b border-line bg-transparent px-0 py-1.5 font-mono text-2xs tabular-nums text-text-primary focus:border-accent focus:outline-none focus:ring-0"
              >
            </label>
            <label class="col-span-6 space-y-1.5">
              <div class="text-2xs text-text-muted">
                {{ t("gcs.postflight.source") }}
              </div>
              <select
                v-model="source"
                data-testid="postflight-recovery-source"
                class="w-full rounded-md border border-line bg-graphite-deeper/60 px-2 py-1.5 font-mono text-2xs text-text-primary focus:border-accent focus:outline-none"
              >
                <option value="telemetry">
                  {{ t("gcs.postflight.sourceTelemetry") }}
                </option>
                <option value="rdf">{{ t("gcs.postflight.sourceRdf") }}</option>
                <option value="visual">
                  {{ t("gcs.postflight.sourceVisual") }}
                </option>
              </select>
            </label>
            <div class="col-span-12 flex items-end">
              <button
                class="inline-flex w-full items-center justify-center gap-2 rounded-full bg-accent px-4 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-30"
                data-testid="postflight-recovery-save"
                :disabled="saving || !recoveryDraftValid"
                @click="saveLastKnown"
              >
                <Loader2
                  v-if="saving"
                  :size="11"
                  :stroke-width="1.6"
                  class="animate-spin"
                />
                <Compass
                  v-else
                  :size="11"
                  :stroke-width="1.6"
                />
                <span>{{ t("gcs.postflight.save") }}</span>
              </button>
            </div>
            <div
              class="col-span-12 rounded border px-3 py-2 font-mono text-3xs tabular-nums"
              :class="
                recoveryDraftValid
                  ? 'border-line bg-graphite-deeper/40 text-text-secondary'
                  : 'border-danger/40 bg-danger/[0.05] text-danger'
              "
              data-testid="postflight-recovery-draft-readout"
            >
              <template v-if="recoveryDraftValid">
                {{ Number(lat).toFixed(6) }} · {{ Number(lon).toFixed(6) }} ·
                {{ Number(alt).toFixed(1) }} m HAE · {{ source }}
                <span
                  v-if="recoveryDraftDirty"
                  class="ml-2 text-accent"
                >{{
                  t("gcs.postflight.unsavedDraft")
                }}</span>
              </template>
              <template v-else>
                {{
                  t("gcs.postflight.coordinateBounds")
                }}
              </template>
            </div>
            <p class="col-span-12 text-3xs leading-relaxed text-text-muted">
              {{ t("gcs.postflight.mapHint") }}
            </p>
          </div>

          <GcsLocationMap
            class="col-span-12 lg:col-span-7"
            mode="recovery"
            :point="recoveryDraftPoint"
            :recorded-point="recordedRecoveryPoint"
            :telemetry-candidate="telemetryRecoveryCandidate"
            height="360px"
            @pick="applyRecoveryPick"
          />
        </div>

        <div
          v-if="detail.lastKnownPosition"
          class="rounded-md border border-line bg-graphite-deeper/40 p-3 font-mono text-2xs tabular-nums text-text-secondary"
        >
          recorded · {{ detail.lastKnownPosition.lat.toFixed(6) }} ·
          {{ detail.lastKnownPosition.lon.toFixed(6) }} ·
          {{ detail.lastKnownPosition.alt.toFixed(0) }} m ·
          {{ detail.lastKnownPosition.source }}
        </div>
        <div
          v-else-if="telemetryRecoveryCandidate"
          class="rounded-md border border-warning/30 bg-warning/[0.05] p-3 font-mono text-2xs tabular-nums text-warning"
          data-testid="postflight-telemetry-candidate"
        >
          {{ t("gcs.postflight.telemetryCandidate") }} ·
          {{ telemetryRecoveryCandidate.lat.toFixed(6) }} ·
          {{ telemetryRecoveryCandidate.lon.toFixed(6) }} ·
          {{ Number(telemetryRecoveryCandidate.alt).toFixed(0) }} m HAE
        </div>
      </section>

      <!-- Smart analysis hand-off -->
      <section class="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div
          class="flex flex-wrap items-center gap-4 rounded-2xl border border-accent/30 bg-accent/[0.05] p-6"
        >
          <Sparkles
            :size="22"
            :stroke-width="1.4"
            class="text-accent"
          />
          <div class="min-w-0 flex-1">
            <div class="text-2xs text-accent">
              {{ t("gcs.postflight.flightIntelligence") }}
            </div>
            <h3 class="mt-1 font-display text-md text-text-primary">
              {{ t("gcs.postflight.mineBlackbox") }}
            </h3>
            <p class="mt-1 text-2xs leading-relaxed text-text-secondary">
              {{ t("gcs.postflight.kpiHint") }}
            </p>
          </div>
          <button
            class="inline-flex items-center gap-2 rounded-full bg-accent px-4 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(79,184,214,0.30)]"
            @click="
              router.push({
                name: 'gcs.analysis',
                params: { flightId: detail.flightId },
              })
            "
          >
            <span>{{ t("gcs.postflight.analysisBtn") }}</span>
            <ChevronRight
              :size="13"
              :stroke-width="1.8"
            />
          </button>
        </div>
        <div
          class="flex flex-wrap items-center gap-4 rounded-2xl border border-success/30 bg-success/[0.05] p-6"
        >
          <Stethoscope
            :size="22"
            :stroke-width="1.4"
            class="text-success"
          />
          <div class="min-w-0 flex-1">
            <div class="text-2xs text-success">
              {{ t("gcs.postflight.diagnoseRetune") }}
            </div>
            <h3 class="mt-1 font-display text-md text-text-primary">
              {{ t("gcs.postflight.closedLoopTuning") }}
            </h3>
            <p class="mt-1 text-2xs leading-relaxed text-text-secondary">
              {{ t("gcs.postflight.diagnoseHint") }}
            </p>
          </div>
          <button
            class="inline-flex items-center gap-2 rounded-full bg-success px-4 py-2 text-2xs text-graphite-deeper transition-shadow hover:shadow-[0_8px_36px_rgba(93,211,158,0.30)]"
            @click="
              router.push({
                name: 'gcs.diagnose',
                params: { flightId: detail.flightId },
              })
            "
          >
            <span>{{ t("gcs.postflight.diagnoseBtn") }}</span>
            <ChevronRight
              :size="13"
              :stroke-width="1.8"
            />
          </button>
        </div>
      </section>

      <!-- Replay -->
      <ReplayPlayer :flight-id="detail.flightId" />

      <!-- Exports -->
      <section
        class="space-y-3 rounded-lg border border-line bg-graphite-surface/30 p-6"
      >
        <div class="text-2xs text-text-muted">
          {{ t("gcs.exports.title") }}
        </div>
        <p class="text-2xs leading-relaxed text-text-secondary">
          {{ t("gcs.exports.description") }}
        </p>
        <div class="mt-2 flex flex-wrap gap-2">
          <button
            class="inline-flex items-center gap-2 rounded-full border border-line bg-graphite-deeper/40 px-4 py-2 text-2xs text-text-secondary transition-colors hover:text-text-primary"
            @click="downloadBlackbox"
          >
            <Download
              :size="13"
              :stroke-width="1.6"
            />
            <span>{{ t("gcs.exports.csv") }}</span>
          </button>
          <button
            class="inline-flex items-center gap-2 rounded-full border border-line bg-graphite-deeper/40 px-4 py-2 text-2xs text-text-secondary transition-colors hover:text-text-primary"
            @click="downloadKml"
          >
            <MapPin
              :size="13"
              :stroke-width="1.6"
            />
            <span>{{ t("gcs.exports.kml") }}</span>
          </button>
        </div>
      </section>
    </template>

    <div
      v-else
      class="grid place-items-center py-32 text-center"
    >
      <div class="text-2xs text-text-muted">
        {{ t("common.flightNotFound") }}
      </div>
    </div>
  </div>
</template>
