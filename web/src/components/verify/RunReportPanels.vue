<script setup lang="ts">
/**
 * J-R7.RULE82.WIDER-SWEEP — Stage-4 sidecar report panels.
 *
 * Renders the structured post-run reports that `useSimStore.finalize()`
 * carries on the `RunVerdict` but were previously invisible to the
 * operator (only the flat KPI grid was
 * surfaced). Each panel self-hides when its sidecar is `null` (Rule #36
 * — never a fabricated zero).
 *
 * Reports surfaced:
 *   * EnvelopeReport  — max-Q + geofence peaks + violation reason
 *   * GLoadReport     — peak g-load + violation verdict
 *   * WindReport      — variable-wind summary
 *   * SpinReport      — spin-stabilization decay
 *   * AcceptanceReport — controller acceptance (8 Jackson §VII metrics)
 *   * AblationReport  — TPS mass loss + recession
 *   * AeroReport      — aero consumption path audit
 *   * PropulsionReport — burn telemetry
 *   * SeekerReport    — tactical seeker performance
 *   * RcsReport       — cold-gas RCS performance
 *
 * @req SR-CONS-ENVELOPE-001 SR-CONS-GLOAD-001 SR-DSN-ACCEPT-001
 * @req Rule #16 Rule #36 Rule #82
 */
import { computed, onMounted, ref } from "vue";
import { useSimStore } from "@/stores/useSimStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useToastStore } from "@/stores/useToastStore";
import { t } from "@/i18n/useI18n";
import { downloadFlightReportPdf } from "@/api/sim";
// GAP-33 — the ACHIEVED peak-Q must be run through the SAME C++ structural
// Max-Q envelope evaluator the Stage 1.9 Review uses on the PREDICTED peak
// (Rule #1 backend-first + Rule #23 reuse). Pre-fix the design envelope was
// only ever checked at design time on the ballistic estimate, so a run that
// blew 402% past the structural design threshold (e.g. peak 201 kPa vs a
// 50 kPa envelope) was reported as clean because the qualification limit was
// left unset (0). This raises the exceedance on the run result itself.
import {
  evaluateQEnvelopeSync,
  warmUpQEnvelope,
  QEnvelopeVerdict,
} from "@/composers/qEnvelope";
import { useStructuralClassPreference } from "@/composables/useStructuralClassPreference";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Wind,
  Gauge,
  Box,
  Flame,
  Crosshair,
  Zap,
  Shield,
  FileDown,
} from "lucide-vue-next";
// J-REPORT-DISP Work B — per-stage propulsion timeline + vacuum-range
// analytical reference. Both DERIVE from telemetry already on the wire
// (thrust/mass/speed) with zero backend change (Rule #16 — the
// consumer was the gap). Each section self-hides when its source is
// absent (Rule #36); the vacuum figures are marked ESTIMATE (Rule #34).
import EstimateBadge from "@/components/composer/EstimateBadge.vue";
// J-ENV-MSIS Phase 5C — KPI-bar atmosphere provenance chip + Why? tooltips.
import AtmosphereKpiProvenanceChip from "@/components/atmosphere/AtmosphereKpiProvenanceChip.vue";
import {
  reconstructBurnWindows,
  totalPropellantKg,
  type BurnWindow,
} from "@/lib/stagePropulsionTimeline";
import { vacuumRangeReference } from "@/lib/vacuumRange";
// J-MARGINS-MIGRATE §E.1 — '∞' rendering for the unbounded-GM wire sentinel
// (no -180° crossover on the vehicle loop; Rule #90 origin coherence).
import { formatAcceptanceValue } from "@/lib/acceptance";

const sim = useSimStore();
const mission = useSimulationScenarioStore();
const toasts = useToastStore();

const verdict = computed(() => sim.draft.verdict);

const hasResult = computed(() => sim.hasResult);

// ── GAP-33 — achieved-peak-Q structural design-envelope verdict ──────
// The operator's airframe structural class (localStorage-backed, shared with
// Stage 1.9 Review — Rule #23 single source). The WASM core is warmed on
// mount; `qCoreReady` flips the computed reactive once it resolves (the sync
// evaluator returns null until then, so nothing is fabricated — Rule #36).
const structuralClass = useStructuralClassPreference();
const qCoreReady = ref(false);
onMounted(() => {
  // Defensive: the dynamic WASM import is a no-op / graceful reject in the
  // test env (jsdom). Never let a warm-up failure break the report render.
  try {
    warmUpQEnvelope()
      .then(() => {
        qCoreReady.value = true;
      })
      .catch(() => {});
  } catch {
    /* ignore — evaluateQEnvelopeSync stays null, badge self-hides */
  }
});

/**
 * The structural Max-Q envelope verdict for the ACHIEVED peak-Q of the run
 * (Danger / Marginal / Safe / NotEvaluated). `null` until the WASM core is
 * warmed or when there is no finite positive peak. `q_threshold_pa` carries
 * the class design threshold so the panel can render the true exceedance
 * ratio (e.g. 201 kPa / 50 kPa = 402 %).
 */
const achievedQEnvelope = computed(() => {
  // Touch the readiness flag so the computed re-evaluates once WASM loads.
  if (!qCoreReady.value) return null;
  const peak = verdict.value?.envelope?.peak_q_pa;
  if (peak == null || !Number.isFinite(peak) || peak <= 0) return null;
  return evaluateQEnvelopeSync(peak, structuralClass.value);
});

/** True when the achieved peak-Q breached the structural design envelope
 *  (Danger or Marginal) — surfaced even when the mission qualification limit is
 *  unset, so a design-envelope exceedance is never silent (GAP-33). */
const achievedQBreached = computed(() => {
  const v = achievedQEnvelope.value?.verdict;
  return v === QEnvelopeVerdict.Danger || v === QEnvelopeVerdict.Marginal;
});

/** Peak-Q as a percentage of the structural design threshold, rounded.
 *  Null when the envelope was not evaluated or the threshold is non-positive. */
const achievedQExceedancePct = computed<number | null>(() => {
  const env = achievedQEnvelope.value;
  if (!env || !Number.isFinite(env.q_threshold_pa) || env.q_threshold_pa <= 0) {
    return null;
  }
  return Math.round((env.max_q_pa / env.q_threshold_pa) * 100);
});

const canExportFlightReport = computed(() => sim.lastRunResponse != null);
const gncExecution = computed(
  () => sim.lastRunResponse?.run_snapshot?.gnc_execution ?? null,
);

const pdfLoading = ref(false);

async function exportFlightReportPdf(): Promise<void> {
  const run = sim.lastRunResponse;
  if (run == null || pdfLoading.value) return;
  pdfLoading.value = true;
  try {
    const { blob, filename, canonicalSha256 } = await downloadFlightReportPdf({
      run,
      provenance: {
        vehicle_id: run.run_snapshot?.vehicle_id ?? null,
        signed_vehicle_hash: run.run_snapshot?.signed_vehicle_hash ?? null,
        catalog_snapshot_sha: run.run_snapshot?.catalog_snapshot_sha256 ?? null,
      },
      title: run.preset ?? undefined,
    });
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
    if (canonicalSha256) {
      toasts.info(
        t("stage4.reportPanels.exportPdfDone"),
        t("stage4.reportPanels.exportPdfSha", {
          sha: canonicalSha256.slice(0, 12),
        }),
      );
    }
  } catch (e: unknown) {
    toasts.error(
      t("stage4.reportPanels.exportPdfFailed"),
      e instanceof Error ? e.message : String(e),
    );
  } finally {
    pdfLoading.value = false;
  }
}

// ── J-REPORT-DISP Work B — per-stage propulsion timeline ──────────────
// Reconstruct each motor-burn window (ignition/burnout/duration/impulse/
// propellant) from the telemetry stream. Shown only for MULTI-burn runs
// (windows.length > 1) — a single-stage boost already has its aggregate
// in the Propulsion section above, so a one-row table would be noise.
const burnWindows = computed<BurnWindow[]>(() => {
  const samples = sim.telemetry?.samples;
  if (!samples || samples.length < 2) return [];
  return reconstructBurnWindows(samples);
});
const showStageTable = computed(() => burnWindows.value.length > 1);
const stagePropellantTotalKg = computed(() =>
  totalPropellantKg(burnWindows.value),
);

// ── J-REPORT-DISP Work B — vacuum-range analytical reference ──────────
// Flat-earth, drag-free ballistic yard-stick (R = v²·sin2θ/g) next to
// the achieved 6-DoF range. ESTIMATE (Rule #34) — a rationality bound,
// not a prediction. Needs peak speed (telemetry) + launch elevation
// (mission Page 2.3, ° from horizontal — AGENTS.md §6.5) + achieved
// range (envelope report). Self-hides when speed is absent (Rule #36).
const vacuumRef = computed(() => {
  const samples = sim.telemetry?.samples;
  if (!samples || samples.length === 0) return null;
  const ls = mission.draft.launchSetup as { elevation_deg?: number } | null;
  const elevationDeg =
    ls != null &&
    typeof ls.elevation_deg === "number" &&
    Number.isFinite(ls.elevation_deg)
      ? ls.elevation_deg
      : null;
  const achievedRangeM =
    verdict.value?.envelope != null &&
    Number.isFinite(verdict.value.envelope.peak_range_m)
      ? verdict.value.envelope.peak_range_m
      : null;
  const ref = vacuumRangeReference(samples, elevationDeg, achievedRangeM);
  // Nothing to show if we couldn't even get a peak speed.
  return ref.peakSpeedMps != null ? ref : null;
});

// ── Collapsible sections ──
const expanded = ref<Set<string>>(new Set(["envelope", "gLoad"]));
function toggle(key: string): void {
  if (expanded.value.has(key)) expanded.value.delete(key);
  else expanded.value.add(key);
}
function isExpanded(key: string): boolean {
  return expanded.value.has(key);
}

function ablationMaterialLabel(material: string): string {
  const keys: Record<string, string> = {
    "carbon-carbon": "ablationBody.matCarbonCarbon",
    pica: "ablationBody.matPica",
    "silica-phenolic": "ablationBody.matSilicaPhenolic",
    cork: "ablationBody.matCork",
  };
  const key = keys[material];
  return key ? t(key) : material;
}

// ── Report availability ──
const reports = computed(() => {
  const v = verdict.value;
  if (!v) return [];
  const list: {
    key: string;
    label: string;
    icon: typeof Gauge;
    available: boolean;
  }[] = [
    {
      key: "envelope",
      label: "Envelope",
      icon: Shield,
      available: v.envelope != null,
    },
    { key: "gLoad", label: "G-Load", icon: Gauge, available: v.gLoad != null },
    { key: "wind", label: "Wind", icon: Wind, available: v.wind != null },
    { key: "spin", label: "Spin", icon: Box, available: v.spin != null },
    {
      key: "acceptance",
      label: "Acceptance",
      icon: CheckCircle2,
      available: v.acceptance != null,
    },
    {
      key: "ablation",
      label: "Ablation",
      icon: Flame,
      available: v.ablation != null,
    },
    { key: "aero", label: "Aero", icon: Gauge, available: v.aero != null },
    {
      key: "propulsion",
      label: "Propulsion",
      icon: Zap,
      available: v.propulsion != null,
    },
    {
      key: "seeker",
      label: "Seeker",
      icon: Crosshair,
      available: v.seeker != null,
    },
    { key: "rcs", label: "RCS", icon: Zap, available: v.rcs != null },
    // J-GNC-SURFACE Work B — previously invisible sidecars (on the wire,
    // never rendered). Each self-hides when its report is null (Rule #36).
    { key: "miss", label: "Miss", icon: Crosshair, available: v.miss != null },
    {
      key: "success",
      label: "Success",
      icon: CheckCircle2,
      available: v.success != null,
    },
    {
      key: "launcher",
      label: "Launcher",
      icon: Gauge,
      available: v.launcher != null,
    },
  ];
  return list.filter((r) => r.available);
});

// J-ENV-MSIS Phase 5C — the sealed atmosphere provenance echoed by the server
// on the run (null on a legacy ISA run; the chip then states "US Standard
// 1976 (ISA)"). Read from the verbatim RunResponse (Rule #36 — never
// reconstructed from telemetry).
const atmosphereProvenance = computed(
  () => sim.lastRunResponse?.atmosphere_provenance ?? null,
);

const showPanels = computed(
  () =>
    hasResult.value &&
    (reports.value.length > 0 ||
      gncExecution.value != null ||
      showStageTable.value ||
      vacuumRef.value != null),
);
</script>

<template>
  <div v-if="showPanels" class="mt-4 space-y-2">
    <div class="flex items-center justify-between gap-2">
      <div class="text-2xs text-text-muted">
        {{ t("stage4.reportPanels.title") }}
      </div>
      <button
        v-if="canExportFlightReport"
        type="button"
        class="inline-flex items-center gap-1 rounded border border-line bg-graphite-surface/80 px-2 py-1 text-3xs font-medium text-text-secondary transition hover:border-accent/40 hover:text-text-primary disabled:opacity-50"
        data-testid="export-flight-report-pdf"
        :disabled="pdfLoading"
        @click="exportFlightReportPdf"
      >
        <FileDown :size="11" :stroke-width="1.6" />
        <span>{{
          pdfLoading
            ? t("stage4.reportPanels.exportPdfLoading")
            : t("stage4.reportPanels.exportPdf")
        }}</span>
      </button>
    </div>

    <!-- J-ENV-MSIS Phase 5C — atmosphere provenance chip on the KPI bar +
         Why? tooltips for apogee & max-Q (Rule #36/#88/#94). -->
    <AtmosphereKpiProvenanceChip :provenance="atmosphereProvenance" />

    <!-- Execution-derived identity, never reconstructed from the mutable GNC
         draft. This remains visible beside the KPIs and is also embedded in
         the verbatim RunResponse sent to the signed PDF exporter. -->
    <div
      v-if="gncExecution"
      class="rounded-md border border-accent/25 bg-graphite-surface/60 p-2"
      data-testid="report-gnc-execution"
    >
      <div class="mb-2 flex items-center gap-2 text-3xs font-medium text-text-secondary">
        <Gauge :size="11" :stroke-width="1.6" class="text-accent" />
        <span>{{ t("stage4.reportPanels.gncExecution.title") }}</span>
        <span
          v-if="gncExecution.derived_from_mission_type"
          class="ml-auto rounded border border-info/30 px-1 py-0.5 font-mono text-info"
          data-testid="report-gnc-derived"
        >
          {{ t("stage4.reportPanels.gncExecution.missionDerived") }}
        </span>
      </div>
      <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs sm:grid-cols-5">
        <div>
          <dt class="text-text-muted">{{ t("stage4.reportPanels.gncExecution.mode") }}</dt>
          <dd class="font-mono text-text-primary" data-testid="report-gnc-mode">
            {{ gncExecution.mode }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">{{ t("stage4.reportPanels.gncExecution.navigation") }}</dt>
          <dd class="font-mono text-text-primary" data-testid="report-gnc-navigation">
            {{ gncExecution.navigation_backend ?? "—" }}<template
              v-if="gncExecution.navigation_chain_stages"
            > · {{ gncExecution.navigation_chain_stages.length }}</template>
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">{{ t("stage4.reportPanels.gncExecution.guidance") }}</dt>
          <dd class="font-mono text-text-primary" data-testid="report-gnc-guidance">
            {{ gncExecution.guidance_laws.join(" → ") || "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">{{ t("stage4.reportPanels.gncExecution.control") }}</dt>
          <dd class="font-mono text-text-primary" data-testid="report-gnc-control">
            {{ gncExecution.control_backend ?? "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">{{ t("stage4.reportPanels.gncExecution.allocation") }}</dt>
          <dd class="font-mono text-text-primary" data-testid="report-gnc-allocation">
            {{ gncExecution.allocation_backend ?? "—" }}
          </dd>
        </div>
        <div data-testid="report-actuator-realization">
          <dt class="text-text-muted">
            {{ t("stage4.reportPanels.gncExecution.actuatorRealization") }}
          </dt>
          <dd class="font-mono text-text-primary">
            {{ gncExecution.actuator_realization?.status ?? "unknown" }}
          </dd>
          <dd class="text-text-muted">
            {{ t("stage4.reportPanels.gncExecution.configuredChannels") }}:
            {{
              gncExecution.actuator_realization?.configured_channels.join(", ") ||
              t("stage4.reportPanels.gncExecution.noChannels")
            }}
            ·
            {{ t("stage4.reportPanels.gncExecution.plantBackedChannels") }}:
            {{
              gncExecution.actuator_realization?.plant_backed_channels.join(", ") ||
              t("stage4.reportPanels.gncExecution.noChannels")
            }}
          </dd>
          <dd
            v-if="gncExecution.actuator_realization?.reason"
            class="text-warning-foreground"
          >
            {{ gncExecution.actuator_realization.reason }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- Envelope Report -->
    <div
      v-if="verdict?.envelope"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-envelope"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('envelope')"
      >
        <component
          :is="isExpanded('envelope') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Shield :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Envelope</span>
        <span class="ml-auto flex items-center gap-2">
          <span
            v-if="verdict.envelope.violated"
            class="flex items-center gap-1 text-warning"
          >
            <AlertTriangle :size="10" :stroke-width="1.8" />
            <span class="font-mono">violated</span>
          </span>
          <!-- GAP-33 — design-envelope breach badge. Visible WITHOUT expanding,
               so an achieved peak-Q that exceeded the structural design
               threshold is raised even when the configured limit is unset. -->
          <span
            v-if="achievedQBreached"
            class="flex items-center gap-1"
            :class="
              achievedQEnvelope?.verdict === QEnvelopeVerdict.Danger
                ? 'text-danger'
                : 'text-warning'
            "
            data-testid="report-envelope-design-breach"
          >
            <AlertTriangle :size="10" :stroke-width="1.8" />
            <span class="font-mono"
              >design Q<template v-if="achievedQExceedancePct != null">
                {{ achievedQExceedancePct }}%</template
              ></span
            >
          </span>
        </span>
      </button>
      <dl
        v-if="isExpanded('envelope')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Peak Q</dt>
          <dd
            class="font-mono tabular-nums"
            :class="
              achievedQBreached
                ? achievedQEnvelope?.verdict === QEnvelopeVerdict.Danger
                  ? 'text-danger'
                  : 'text-warning'
                : 'text-text-primary'
            "
            data-testid="report-envelope-peak-q"
          >
            {{ Math.round(verdict.envelope.peak_q_pa) }} Pa
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Q limit</dt>
          <!-- GAP-33 — a 0 configured limit means envelope evaluation is DISABLED,
               not that the limit is zero. Render "not set" (Rule #36 — never a
               fabricated 0 masquerading as a real limit). -->
          <dd
            class="font-mono tabular-nums"
            :class="
              verdict.envelope.violated ? 'text-warning' : 'text-text-secondary'
            "
            data-testid="report-envelope-q-limit"
          >
            {{
              verdict.envelope.max_q_pa_configured > 0
                ? Math.round(verdict.envelope.max_q_pa_configured) + " Pa"
                : "not set"
            }}
          </dd>
        </div>
        <!-- GAP-33 — structural design envelope verdict for the ACHIEVED peak-Q
             (the C++ evaluator, Rule #1). Shows the class design threshold + the
             true exceedance ratio so a 402%-over run is never silent. Self-hides
             until the WASM core is warmed / when not evaluated (Rule #36). -->
        <div
          v-if="
            achievedQEnvelope &&
            achievedQEnvelope.verdict !== QEnvelopeVerdict.NotEvaluated
          "
          data-testid="report-envelope-design"
        >
          <dt class="text-text-muted">Design envelope</dt>
          <dd
            class="font-mono tabular-nums"
            :class="
              achievedQBreached
                ? achievedQEnvelope.verdict === QEnvelopeVerdict.Danger
                  ? 'text-danger'
                  : 'text-warning'
                : 'text-success'
            "
          >
            {{ Math.round(achievedQEnvelope.q_threshold_pa) }} Pa<template
              v-if="achievedQExceedancePct != null"
            >
              · {{ achievedQExceedancePct }}%</template
            >
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Peak range</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ Math.round(verdict.envelope.peak_range_m) }} m
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Peak altitude</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ Math.round(verdict.envelope.peak_altitude_m) }} m
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Peak lateral</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ Math.round(verdict.envelope.peak_lateral_m) }} m
          </dd>
        </div>
        <div v-if="verdict.envelope.violation_reason">
          <dt class="text-text-muted">Violation reason</dt>
          <dd class="font-mono text-warning">
            {{ verdict.envelope.violation_reason }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- G-Load Report -->
    <div
      v-if="verdict?.gLoad"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-gload"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('gLoad')"
      >
        <component
          :is="isExpanded('gLoad') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Gauge :size="11" :stroke-width="1.6" class="text-accent" />
        <span>G-Load</span>
        <span
          v-if="verdict.gLoad.violated"
          class="ml-auto flex items-center gap-1 text-warning"
        >
          <AlertTriangle :size="10" :stroke-width="1.8" />
          <span class="font-mono">violated</span>
        </span>
      </button>
      <dl
        v-if="isExpanded('gLoad')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Peak g</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.gLoad.peak_g_load.toFixed(1) }} g
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">g limit</dt>
          <!-- GAP-33 — 0 configured means no g-load evaluation limit. -->
          <dd
            class="font-mono tabular-nums"
            :class="
              verdict.gLoad.violated ? 'text-warning' : 'text-text-secondary'
            "
            data-testid="report-gload-limit"
          >
            {{
              verdict.gLoad.g_load_max_configured > 0
                ? verdict.gLoad.g_load_max_configured.toFixed(1) + " g"
                : "not set"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Peak time</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.gLoad.peak_time_s.toFixed(2) }} s
          </dd>
        </div>
      </dl>
    </div>

    <!-- Wind Report -->
    <div
      v-if="verdict?.wind"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-wind"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('wind')"
      >
        <component
          :is="isExpanded('wind') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Wind :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Wind</span>
      </button>
      <dl
        v-if="isExpanded('wind')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Profile</dt>
          <dd class="font-mono text-text-primary">
            {{ verdict.wind.profile_active ? "active" : "inactive" }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Nodes</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.wind.nodes_supplied }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Max wind</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.wind.max_wind_speed_m_s.toFixed(1) }} m/s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Max alt</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ Math.round(verdict.wind.max_wind_altitude_m) }} m
          </dd>
        </div>
      </dl>
    </div>

    <!-- Spin Report -->
    <div
      v-if="verdict?.spin"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-spin"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('spin')"
      >
        <component
          :is="isExpanded('spin') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Box :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Spin</span>
      </button>
      <dl
        v-if="isExpanded('spin')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Initial ω</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.spin.initial_spin_rate_rad_s.toFixed(3) }} rad/s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Final ω</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.spin.final_spin_rate_rad_s.toFixed(3) }} rad/s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Stability</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.spin.final_stability_factor_sg.toFixed(2) }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Decay</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ (verdict.spin.decay_fraction * 100).toFixed(1) }}%
          </dd>
        </div>
      </dl>
    </div>

    <!-- Acceptance Report -->
    <div
      v-if="verdict?.acceptance"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-acceptance"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('acceptance')"
      >
        <component
          :is="isExpanded('acceptance') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <CheckCircle2 :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Acceptance</span>
      </button>
      <dl
        v-if="isExpanded('acceptance')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Rise time</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.rise_time_s.toFixed(3) }} s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Settling</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.settling_time_s.toFixed(3) }} s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Overshoot</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.overshoot_pct.toFixed(1) }}%
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">SS error</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.steady_state_error_pct.toFixed(2) }}%
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Gain margin</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ formatAcceptanceValue(verdict.acceptance.gain_margin_db, 1) }} dB
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Phase margin</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.phase_margin_deg.toFixed(1) }}°
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Cross-couple</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.cross_coupling_pct.toFixed(1) }}%
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Cmd lag</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.acceptance.command_to_motion_lag_ms.toFixed(1) }} ms
          </dd>
        </div>
        <!-- J-MARGINS-MIGRATE §E.1 — GM/PM origin stamp (Rule #36/#90):
             vehicle-derived trajectory margins vs canonical-plant class
             characterisation must never be read interchangeably. -->
        <div class="col-span-2" data-testid="acceptance-margin-source">
          <dt class="text-text-muted">GM/PM source</dt>
          <dd class="font-mono text-3xs text-text-secondary">
            <template
              v-if="verdict.acceptance.margin_source === 'vehicle_trajectory'"
            >
              vehicle trajectory ({{
                verdict.acceptance.margin_points_swept ?? "?"
              }}
              pts<template
                v-if="verdict.acceptance.margin_worst_pm_mach != null"
                >, worst PM @ M{{
                  verdict.acceptance.margin_worst_pm_mach.toFixed(2)
                }}</template
              >)
              <template
                v-if="verdict.acceptance.margin_gm_crossover_found === false"
              >
                · GM ∞ (no −180° crossover)</template
              >
            </template>
            <template v-else
              >canonical plant (controller-class estimate)</template
            >
          </dd>
        </div>
      </dl>
    </div>

    <!-- Ablation Report -->
    <div
      v-if="verdict?.ablation"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-ablation"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('ablation')"
      >
        <component
          :is="isExpanded('ablation') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Flame :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Ablation</span>
      </button>
      <dl
        v-if="isExpanded('ablation')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">
            {{ t("ablationBody.activeStage") }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-primary"
            data-testid="ablation-stage-index"
          >
            {{ verdict.ablation.stage_index + 1 }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">
            {{ t("ablationBody.material") }}
          </dt>
          <dd class="text-text-primary" data-testid="ablation-material">
            {{ ablationMaterialLabel(verdict.ablation.material) }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">
            {{ t("ablationBody.initialThickness") }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-primary"
            data-testid="ablation-thickness"
          >
            {{ verdict.ablation.tps_thickness_mm.toFixed(2) }} mm
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">
            {{ t("ablationBody.noseRadius") }}
          </dt>
          <dd
            class="font-mono tabular-nums text-text-primary"
            data-testid="ablation-nose-radius"
          >
            {{ verdict.ablation.nose_radius_m.toFixed(3) }} m
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Mass loss</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.ablation.final_mass_loss_kg.toFixed(3) }} kg
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Recession</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ (verdict.ablation.final_recession_m * 1000).toFixed(2) }} mm
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Remaining</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ (verdict.ablation.fraction_remaining * 100).toFixed(1) }}%
          </dd>
        </div>
        <div v-if="verdict.ablation.burn_through">
          <dt class="text-text-muted">Burn-through</dt>
          <dd class="font-mono text-danger">YES</dd>
        </div>
      </dl>
    </div>

    <!-- Aero Report -->
    <div
      v-if="verdict?.aero"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-aero"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('aero')"
      >
        <component
          :is="isExpanded('aero') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Gauge :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Aero</span>
        <!-- GAP-32 — aero-table clamp fidelity flag, visible WITHOUT expanding.
             When the C++ aero table Mach envelope was exceeded (mach_raw >
             grid Mach max, high-Mach correction off) the CN/CM/CA force was
             pinned at the table edge for that tick — the run's accuracy is
             degraded there. Pre-fix this count was only shown once the Aero
             section was expanded, so a 22,855-tick clamp read as a clean run
             (Rule #13 fail-loud + Rule #36). The layout-level RunWarningsBanner
             carries the full ERROR sentence; this keeps it attached to the
             number's own card. -->
        <span
          v-if="verdict.aero.envelope_exceeded_count > 0"
          class="ml-auto flex items-center gap-1 text-warning"
          data-testid="report-aero-fidelity-degraded"
        >
          <AlertTriangle :size="10" :stroke-width="1.8" />
          <span class="font-mono">fidelity degraded</span>
        </span>
      </button>
      <dl
        v-if="isExpanded('aero')"
        class="mt-2 grid grid-cols-1 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Source</dt>
          <dd class="font-mono text-text-primary">{{ verdict.aero.source }}</dd>
        </div>
        <div>
          <dt class="text-text-muted">CA multiplier</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.aero.user_ca_multiplier.toFixed(3) }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Fin control table</dt>
          <dd
            class="font-mono"
            :class="
              verdict.aero.fin_control_live ? 'text-success' : 'text-text-muted'
            "
          >
            {{ verdict.aero.fin_control_live ? "LIVE" : "not available" }}
          </dd>
        </div>
        <div data-testid="report-aero-fin-drag">
          <dt class="text-text-muted">Deflection drag (CAD)</dt>
          <dd
            class="font-mono"
            :class="
              verdict.aero.fin_drag_live ? 'text-success' : 'text-text-muted'
            "
          >
            <template v-if="verdict.aero.fin_drag_live">
              LIVE · {{ verdict.aero.fin_drag_mach_count }}×{{
                verdict.aero.fin_drag_delta_count
              }}
            </template>
            <template v-else>not available · no added fin drag</template>
          </dd>
        </div>
        <div data-testid="report-aero-hinge-load">
          <dt class="text-text-muted">Servo hinge load (CH)</dt>
          <dd
            class="font-mono"
            :class="
              verdict.aero.fin_hinge_moment_live
                ? 'text-success'
                : 'text-text-muted'
            "
          >
            {{ verdict.aero.fin_hinge_moment_live ? "LIVE" : "not available" }}
          </dd>
        </div>
        <div v-if="verdict.aero.envelope_exceeded_count > 0">
          <dt class="text-text-muted">Table-clamped ticks</dt>
          <dd class="font-mono tabular-nums text-warning">
            {{ verdict.aero.envelope_exceeded_count
            }}<template v-if="verdict.aero.grid_mach_max != null">
              · past Mach {{ verdict.aero.grid_mach_max.toFixed(2) }}</template
            >
          </dd>
        </div>
        <p
          v-if="verdict.aero.envelope_exceeded_count > 0"
          class="flex items-start gap-1 text-3xs text-warning"
          data-testid="report-aero-fidelity-note"
        >
          <AlertTriangle
            :size="10"
            :stroke-width="1.8"
            class="mt-0.5 shrink-0"
          />
          <span>{{ t("stage4.reportPanels.aeroFidelityNote") }}</span>
        </p>
      </dl>
    </div>

    <!-- Propulsion Report -->
    <div
      v-if="verdict?.propulsion"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-propulsion"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('propulsion')"
      >
        <component
          :is="isExpanded('propulsion') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Zap :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Propulsion</span>
      </button>
      <dl
        v-if="isExpanded('propulsion')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Burn time</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.propulsion.burn_time_s.toFixed(2) }} s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Total impulse</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ (verdict.propulsion.total_impulse_Ns / 1000).toFixed(1) }} kN·s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Propellant</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.propulsion.propellant_consumed_kg.toFixed(2) }} kg
          </dd>
        </div>
        <!-- J-GNC-SURFACE Work B — engine diagnostics (were on the wire,
             never shown): avg Isp + throttle envelope + cutoff count. -->
        <div>
          <dt class="text-text-muted">Avg Isp</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.propulsion.avg_isp_s.toFixed(0) }} s
          </dd>
        </div>
        <div v-if="verdict.propulsion.used_throttle_profile">
          <dt class="text-text-muted">Throttle range</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              ((verdict.propulsion.min_throttle_commanded ?? 0) * 100).toFixed(
                0,
              )
            }}–{{
              ((verdict.propulsion.max_throttle_commanded ?? 1) * 100).toFixed(
                0,
              )
            }}%
          </dd>
        </div>
        <div
          v-if="(verdict.propulsion.cutoff_below_min_throttle_count ?? 0) > 0"
        >
          <dt class="text-text-muted">Min-throttle cutoffs</dt>
          <dd class="font-mono tabular-nums text-warning">
            {{ verdict.propulsion.cutoff_below_min_throttle_count }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- ── J-REPORT-DISP Work B — Per-stage propulsion timeline ─────────
         Reconstructed motor-burn windows (ignition/burnout/duration/
         impulse/propellant) from the telemetry thrust+mass discontinuities.
         Shown only for multi-burn runs (2-stage / multi-pulse / dual-
         thrust); a single-stage boost is fully described by the aggregate
         Propulsion section above. Propellant DERIVES from the mass delta
         across each window (Rule #37) and shows "—" when the source
         carries neither mass nor mass-flow (Rule #36 — no fabricated 0). -->
    <div
      v-if="showStageTable"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-stage-propulsion"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('stagePropulsion')"
      >
        <component
          :is="isExpanded('stagePropulsion') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Zap :size="11" :stroke-width="1.6" class="text-accent" />
        <span>{{ t("stage4.reportPanels.stagePropulsion.title") }}</span>
        <span class="ml-auto font-mono text-text-muted"
          >{{ burnWindows.length }}×</span
        >
      </button>
      <div v-if="isExpanded('stagePropulsion')" class="mt-2 overflow-x-auto">
        <table
          class="w-full text-3xs tabular-nums"
          data-testid="stage-propulsion-table"
        >
          <thead>
            <tr class="text-text-muted">
              <th class="py-1 pr-2 text-left font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colBurn") }}
              </th>
              <th class="py-1 pr-2 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colIgnition") }}
              </th>
              <th class="py-1 pr-2 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colBurnout") }}
              </th>
              <th class="py-1 pr-2 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colDuration") }}
              </th>
              <th class="py-1 pr-2 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colPeakThrust") }}
              </th>
              <th class="py-1 pr-2 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colImpulse") }}
              </th>
              <th class="py-1 text-right font-medium">
                {{ t("stage4.reportPanels.stagePropulsion.colPropellant") }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="w in burnWindows"
              :key="w.index"
              class="border-t border-line/50 text-text-primary"
              data-testid="stage-propulsion-row"
            >
              <td class="py-1 pr-2 text-left font-mono">#{{ w.index }}</td>
              <td class="py-1 pr-2 text-right font-mono">
                {{ w.ignitionTimeS.toFixed(2) }}
              </td>
              <td class="py-1 pr-2 text-right font-mono">
                {{ w.burnoutTimeS.toFixed(2) }}
              </td>
              <td class="py-1 pr-2 text-right font-mono">
                {{ w.burnDurationS.toFixed(2) }}
              </td>
              <td class="py-1 pr-2 text-right font-mono">
                {{ (w.peakThrustN / 1000).toFixed(1) }}
              </td>
              <td class="py-1 pr-2 text-right font-mono">
                {{ (w.impulseNs / 1000).toFixed(1) }}
              </td>
              <td class="py-1 text-right font-mono">
                {{ w.propellantKg != null ? w.propellantKg.toFixed(2) : "—" }}
              </td>
            </tr>
          </tbody>
          <tfoot v-if="stagePropellantTotalKg != null">
            <tr class="border-t border-line text-text-secondary">
              <td class="py-1 pr-2 text-left font-medium" colspan="6">
                {{ t("stage4.reportPanels.stagePropulsion.totalPropellant") }}
              </td>
              <td
                class="py-1 text-right font-mono"
                data-testid="stage-propulsion-total"
              >
                {{ stagePropellantTotalKg.toFixed(2) }}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>

    <!-- ── J-REPORT-DISP Work B — Vacuum-range analytical reference ─────
         Flat-earth drag-free ballistic yard-stick (R = v²·sin2θ/g +
         R_max = v²/g at 45°) next to the achieved 6-DoF range. ESTIMATE
         (Rule #34): a rationality bound, not a prediction — a real
         flight is always below the vacuum figure. exceedsVacuum flags a
         non-physical achieved range loudly (Rule #38). -->
    <div
      v-if="vacuumRef"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-vacuum-range"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('vacuumRange')"
      >
        <component
          :is="isExpanded('vacuumRange') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Gauge :size="11" :stroke-width="1.6" class="text-accent" />
        <span>{{ t("stage4.reportPanels.vacuumRange.title") }}</span>
        <EstimateBadge
          class="ml-auto"
          :label="t('stage4.reportPanels.vacuumRange.estimateLabel')"
          truth-source="6-DoF simulation"
        />
      </button>
      <div v-if="isExpanded('vacuumRange')" class="mt-2 space-y-2">
        <p class="text-3xs text-text-muted">
          {{ t("stage4.reportPanels.vacuumRange.note") }}
        </p>
        <dl class="grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs">
          <div>
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.peakSpeed") }}
            </dt>
            <dd class="font-mono tabular-nums text-text-primary">
              {{
                vacuumRef.peakSpeedMps != null
                  ? vacuumRef.peakSpeedMps.toFixed(1) + " m/s"
                  : "—"
              }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.elevation") }}
            </dt>
            <dd class="font-mono tabular-nums text-text-primary">
              {{
                vacuumRef.elevationDeg != null
                  ? vacuumRef.elevationDeg.toFixed(1) + "°"
                  : "—"
              }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.vacuumRange") }}
            </dt>
            <dd
              class="font-mono tabular-nums text-text-primary"
              data-testid="vacuum-range-value"
            >
              {{
                vacuumRef.vacuumRangeM != null
                  ? (vacuumRef.vacuumRangeM / 1000).toFixed(2) + " km"
                  : "—"
              }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.maxVacuumRange") }}
            </dt>
            <dd class="font-mono tabular-nums text-text-primary">
              {{
                vacuumRef.maxVacuumRangeM != null
                  ? (vacuumRef.maxVacuumRangeM / 1000).toFixed(2) + " km"
                  : "—"
              }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.achievedRange") }}
            </dt>
            <dd class="font-mono tabular-nums text-text-primary">
              {{
                vacuumRef.achievedRangeM != null
                  ? (vacuumRef.achievedRangeM / 1000).toFixed(2) + " km"
                  : "—"
              }}
            </dd>
          </div>
          <div v-if="vacuumRef.efficiencyPct != null">
            <dt class="text-text-muted">
              {{ t("stage4.reportPanels.vacuumRange.efficiency") }}
            </dt>
            <dd
              class="font-mono tabular-nums"
              :class="
                vacuumRef.exceedsVacuum ? 'text-danger' : 'text-text-primary'
              "
              data-testid="vacuum-range-efficiency"
            >
              {{ vacuumRef.efficiencyPct.toFixed(0) }}%
            </dd>
          </div>
        </dl>
        <p
          v-if="vacuumRef.exceedsVacuum"
          class="flex items-center gap-1 text-3xs text-danger"
          data-testid="vacuum-range-warning"
        >
          <AlertTriangle :size="10" :stroke-width="1.8" />
          <span>{{ t("stage4.reportPanels.vacuumRange.exceedsWarning") }}</span>
        </p>
      </div>
    </div>

    <!-- Seeker Report -->
    <div
      v-if="verdict?.seeker"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-seeker"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('seeker')"
      >
        <component
          :is="isExpanded('seeker') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Crosshair :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Seeker</span>
      </button>
      <dl
        v-if="isExpanded('seeker')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Peak SNR</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.seeker.peak_snr_db.toFixed(1) }} dB
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Max lock range</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ Math.round(verdict.seeker.max_range_during_lock_m) }} m
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Lock duration</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.seeker.lock_duration_s.toFixed(2) }} s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Lost lock</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.seeker.lost_of_lock_count }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- RCS Report -->
    <div
      v-if="verdict?.rcs"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-rcs"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('rcs')"
      >
        <component
          :is="isExpanded('rcs') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Zap :size="11" :stroke-width="1.6" class="text-accent" />
        <span>RCS</span>
      </button>
      <dl
        v-if="isExpanded('rcs')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Impulse</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ (verdict.rcs.cumulative_impulse_Ns / 1000).toFixed(2) }} kN·s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Propellant</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.rcs.propellant_consumed_kg.toFixed(4) }} kg
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Verdict</dt>
          <dd
            class="font-mono"
            :class="
              verdict.rcs.verdict === 'Nominal'
                ? 'text-success'
                : verdict.rcs.verdict === 'Depleted'
                  ? 'text-danger'
                  : 'text-warning'
            "
          >
            {{ verdict.rcs.verdict }}
          </dd>
        </div>
        <!-- J-GNC-SURFACE Work B — peak thruster utilization (uneven wear). -->
        <div v-if="verdict.rcs.thruster_utilization.length > 0">
          <dt class="text-text-muted">Peak thruster use</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              (Math.max(...verdict.rcs.thruster_utilization) * 100).toFixed(0)
            }}%
          </dd>
        </div>
      </dl>
    </div>

    <!-- ── J-GNC-SURFACE Work B — Miss Report (Rule #17 core) ──────── -->
    <div
      v-if="verdict?.miss"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-miss"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('miss')"
      >
        <component
          :is="isExpanded('miss') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Crosshair :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Miss</span>
        <span
          v-if="verdict.miss.physical_hit === true"
          class="ml-auto flex items-center gap-1 text-success"
        >
          <CheckCircle2 :size="10" :stroke-width="1.8" />
          <span class="font-mono">physical footprint hit</span>
        </span>
      </button>
      <dl
        v-if="isExpanded('miss')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Miss distance</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              verdict.miss.miss_distance_m != null
                ? verdict.miss.miss_distance_m.toFixed(2) + " m"
                : "—"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Vertical miss</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              verdict.miss.miss_vertical_m != null
                ? verdict.miss.miss_vertical_m.toFixed(2) + " m"
                : "—"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Min range</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              verdict.miss.min_range_m != null
                ? verdict.miss.min_range_m.toFixed(2) + " m"
                : "—"
            }}
          </dd>
        </div>
        <div v-if="verdict.miss.hit != null">
          <dt class="text-text-muted">Accuracy gate</dt>
          <dd
            class="font-mono"
            :class="verdict.miss.hit ? 'text-success' : 'text-danger'"
          >
            {{ verdict.miss.hit ? "PASS" : "FAIL" }}
          </dd>
        </div>
        <div v-if="verdict.miss.tof_met != null">
          <dt class="text-text-muted">Time-on-target</dt>
          <dd
            class="font-mono"
            :class="verdict.miss.tof_met ? 'text-success' : 'text-danger'"
          >
            {{ verdict.miss.tof_met ? "PASS" : "FAIL" }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- ── J-GNC-SURFACE Work B — Success Report (terminal-speed gate) ─ -->
    <div
      v-if="verdict?.success"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-success"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('success')"
      >
        <component
          :is="isExpanded('success') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <CheckCircle2 :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Success</span>
      </button>
      <dl
        v-if="isExpanded('success')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Terminal speed</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              verdict.success.terminal_velocity_mps != null
                ? verdict.success.terminal_velocity_mps.toFixed(1) + " m/s"
                : "—"
            }}
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Min required</dt>
          <dd class="font-mono tabular-nums text-text-secondary">
            {{
              verdict.success.min_terminal_velocity_mps != null
                ? verdict.success.min_terminal_velocity_mps.toFixed(1) + " m/s"
                : "—"
            }}
          </dd>
        </div>
        <div v-if="verdict.success.terminal_velocity_met != null">
          <dt class="text-text-muted">Gate</dt>
          <dd
            class="font-mono"
            :class="
              verdict.success.terminal_velocity_met
                ? 'text-success'
                : 'text-danger'
            "
          >
            {{ verdict.success.terminal_velocity_met ? "PASS" : "FAIL" }}
          </dd>
        </div>
      </dl>
    </div>

    <!-- ── J-GNC-SURFACE Work B — Launcher release metrics ─────────── -->
    <div
      v-if="verdict?.launcher"
      class="rounded-md border border-line bg-graphite-surface/60 p-2"
      data-testid="report-launcher"
    >
      <button
        type="button"
        class="flex w-full items-center gap-2 text-3xs font-medium text-text-secondary"
        @click="toggle('launcher')"
      >
        <component
          :is="isExpanded('launcher') ? ChevronDown : ChevronRight"
          :size="11"
          :stroke-width="1.6"
        />
        <Gauge :size="11" :stroke-width="1.6" class="text-accent" />
        <span>Launcher</span>
      </button>
      <dl
        v-if="isExpanded('launcher')"
        class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-3xs"
      >
        <div>
          <dt class="text-text-muted">Exit velocity</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.launcher.exit_velocity_mps.toFixed(1) }} m/s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Tip-off rate</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{
              ((verdict.launcher.tip_off_omega_rad_s * 180) / Math.PI).toFixed(
                2,
              )
            }}
            °/s
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Dispersion CEP</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.launcher.initial_dispersion_cep_m.toFixed(2) }} m
          </dd>
        </div>
        <div>
          <dt class="text-text-muted">Release time</dt>
          <dd class="font-mono tabular-nums text-text-primary">
            {{ verdict.launcher.release_time_s.toFixed(3) }} s
          </dd>
        </div>
      </dl>
    </div>
  </div>
</template>
