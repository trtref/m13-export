<script setup lang="ts">
/**
 * Stage 2.10 — Review & sign (DESIGN_VISION §4).
 */
import { computed, onMounted, ref } from "vue";
import {
  Copy,
  Check,
  Download,
  AlertTriangle,
  Loader2,
  CheckCircle2,
  XCircle,
  ShieldCheck,
} from "lucide-vue-next";
import ApprovalGate from "@/components/ApprovalGate.vue";
import { validateMissionSignOff } from "@/lib/workflowGateValidator";
import LauncherContributionCard from "@/components/wizard/launchers/LauncherContributionCard.vue";
import MissionCompletionMeter from "@/components/verify/MissionCompletionMeter.vue";
import { t } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import {
  validateSimulationScenarioSignability,
  verifySimulationScenarioSignProvenance,
  type SimulationScenarioSignabilityReport,
  type ProvenanceVerification,
} from "@/api/simulationScenarios";
import { missionDraftToYaml } from "@/lib/mission-yaml";
import type { ServerSignResult } from "@/lib/signResult";
import { launchSiteDisplayName } from "@/lib/launchSiteDisplay";
import { formatRunErrorMessage } from "@/lib/runErrorMessage";
import {
  summarizeReadiness,
  buildMissionReadinessChecklist,
  type ReadinessRow,
} from "@/composers/vehicleReadiness";
import { getVehicle, listVehicles, type VehicleRecord } from "@/api/vehicles";

const mission = useSimulationScenarioStore();
const vehicle = useVehicleStore();

// J-STAGE2-VEHICLE-PICKER — closes MOCK_DEBT::ui-orphan-stage2-vehicle-picker.
// Fetches all signed vehicles on mount so the operator can pick which one
// this mission binds to. Pre-fix the auto-pin in `signMissionOnServer`
// always took `useVehicleStore().serverId` — fine for the linear flow
// (Stage 1 → Stage 2) but invisible when multiple signed vehicles exist.
// The picker sets `mission.draft.vehicleId` explicitly; the auto-pin
// stays as a fallback when no picker selection is made.
const signedVehicles = ref<VehicleRecord[]>([]);
const signedVehiclesLoading = ref(false);
const signedVehiclesError = ref<string | null>(null);
const selectedVehicleFallback = ref<VehicleRecord | null>(null);

const selectedVehicleId = computed<string | null>(() => mission.draft.vehicleId);

const selectedVehicle = computed<VehicleRecord | null>(() => {
  const id = selectedVehicleId.value;
  if (!id) return null;
  return signedVehicles.value.find((v) => v.id === id) ?? selectedVehicleFallback.value;
});

const selectedVehicleSignedAt = computed<string | null>(() => {
  if (selectedVehicle.value) return selectedVehicle.value.signedAt;
  return null;
});

const selectedVehicleFallbackLabel = computed<string | null>(() => {
  if (!selectedVehicle.value) return null;
  if (signedVehicles.value.some((v) => v.id === selectedVehicle.value?.id)) return null;
  return `${selectedVehicle.value.draft.name || selectedVehicle.value.id} · ${
    selectedVehicle.value.signedHash?.slice(0, 8) ?? "—"
  }`;
});

function onVehicleSelect(event: Event): void {
  const target = event.target as HTMLSelectElement;
  const id = target.value || null;
  const prev = mission.draft.vehicleId;
  mission.update({ vehicleId: id });
  // J-GAP18 — changing the Rule #75 pin changes solver physics. Clear a
  // stashed trajectory so feasibility cannot freeze a verdict from the
  // previous vehicle (Rule #15 / #36).
  if (id !== prev && mission.draft.trajectory != null && !isSigned.value) {
    mission.update({ trajectory: null });
  }
}

/**
 * Resolve the Rule-#75 vehicle id exactly once for every side-effect gate.
 * An explicit picker selection always wins; the live Stage-1 id is only the
 * linear-flow fallback when the mission has not captured a pin yet.
 */
function ensureMissionVehicleId(): string | null {
  if (!mission.draft.vehicleId && vehicle.serverId) {
    mission.update({ vehicleId: vehicle.serverId });
  }
  return mission.draft.vehicleId;
}

onMounted(async () => {
  signedVehiclesLoading.value = true;
  signedVehiclesError.value = null;
  try {
    signedVehicles.value = await listVehicles({ signed: true, dedupe_by_hash: true });
    selectedVehicleFallback.value = null;
    if (
      mission.draft.vehicleId &&
      !signedVehicles.value.some((v) => v.id === mission.draft.vehicleId)
    ) {
      try {
        selectedVehicleFallback.value = await getVehicle(mission.draft.vehicleId);
      } catch {
        selectedVehicleFallback.value = null;
      }
    }
    // If the current vehicleId isn't in the signed list but the
    // current vehicle store has a serverId, auto-select it as the
    // default (preserves the linear-flow behavior).
    if (
      !mission.draft.vehicleId &&
      vehicle.serverId &&
      signedVehicles.value.some((v) => v.id === vehicle.serverId)
    ) {
      mission.update({ vehicleId: vehicle.serverId });
    }
  } catch (err) {
    signedVehiclesError.value =
      err instanceof Error ? err.message : "Failed to load signed vehicles";
  } finally {
    signedVehiclesLoading.value = false;
  }
});

// J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency).
// `acknowledgePartial` is the operator's explicit decision to seal a
// partial mission. Bound to the checkbox inside MissionCompletionMeter
// + forwarded into `signDraftServer(summary, acknowledgePartial)` so
// the server sees the EXACT decision the operator made + freezes it
// into the audit trail. Default `false` — the operator must
// positively tick it on a partial draft.
const acknowledgePartial = ref(false);
const completionRatio = computed(() => mission.completionRatio);
const isPartial = computed(() => completionRatio.value.ratio < 1);
// J-CAT-CATALOG-SIGN (Rule #15 + Rule #23) — Page 2.10 is the sign WORKFLOW
// page, not a catalog-data page. Its controls (vehicle picker, completion
// meter, approval gate) must stay live in catalog-reference so the operator
// can sign the catalog as-is → their own signed instance, WITHOUT forking.
// The lock predicate here is therefore the canonical signed-mission state
// only (`mission.signedAt`), NOT the central `wizardLocked` that also covers
// read-only catalog references (same reasoning as Page 2.9 Trajectory —
// Finding D). Pre-fix `injectedWizardLocked ?? signedAt` disabled the vehicle
// picker + froze the sign in catalog-reference (the misleading "seal failed").
const isSigned = computed(() => mission.signedAt !== null);
// The explicit server contract check is UX feedback, while sign_mission is
// still the load-bearing authority. Once the operator has run the check, its
// failure must participate in the same ApprovalGate decision instead of
// remaining a disconnected red report beside an enabled Sign button.
const running = ref(false);
interface ScenarioValidationDisplay {
  valid: boolean;
  error_count: number;
  warning_count: number;
  issues: SimulationScenarioSignabilityReport["issues"];
}

const report = ref<ScenarioValidationDisplay | null>(null);
const reportError = ref<string | null>(null);

// J-R7.RULE50 (Workflow Gate Content-Awareness) + Rule #82 — the
// ApprovalGate's `validator` prop blocks the sign CTA when the
// operator has a partial draft AND has NOT ticked the acknowledge
// checkbox. Pre-fix the gate would let the click-through fire the
// HTTP POST, get a 422 from the server (Rule #82 server-side gate),
// and show the operator a backend error message — wasteful round-
// trip + the UI never reflected the actual blocker. Surfacing the
// block client-side via the validator means the CTA is disabled +
// the operator sees "tick the acknowledgement first" instead of
// "Server-side seal failed".
function completionGateValidator(
  payload?: unknown,
): { ok: boolean; reason?: string } {
  // J-R7.RULE50.5 — the Rule #50 CONTENT gate runs first: a missing
  // regime / launch site / target / success blocks the sign
  // regardless of the completion-ratio acknowledgement below.
  const content = validateMissionSignOff(payload ?? mission.draft);
  if (!content.ok) return content;
  if (running.value) {
    return {
      ok: false,
      reason: "Mission contract validation is still running.",
    };
  }
  if (reportError.value) {
    return {
      ok: false,
      reason: `Mission contract validation failed: ${reportError.value}`,
    };
  }
  if (report.value && !report.value.valid) {
    const issue = report.value.issues.find(
      (candidate) => candidate.severity === "error",
    );
    const label = issue?.code ? `${issue.code}: ` : "";
    return {
      ok: false,
      reason:
        label +
        (issue?.message ??
          "Mission contract validation reported a blocking error."),
    };
  }
  // Then the Rule #82 completion-ratio acknowledgement gate.
  if (!isPartial.value) return { ok: true };
  if (acknowledgePartial.value) return { ok: true };
  const skipped = completionRatio.value.skippedPages;
  return {
    ok: false,
    reason: t("missionReviewBody.signBlocked", { n: skipped.length }),
  };
}
// Finding #3 (Rule #13 + #15) — pass provenance so the preview + download
// both declare they are a projection of the draft, not the signed bytes.
const yamlText = computed(() =>
  missionDraftToYaml(mission.draft, {
    artifact: "mission",
    signedHash: mission.signedHash,
    signedAt: mission.signedAt,
  }),
);

/**
 * ApprovalGate ``serverSign`` hook — see ``useSimulationScenarioStore``
 * ``signDraftServer``. Same pattern as Page 1.9: drain the pending PATCH,
 * freeze the record on the backend, return the canonical ``signedHash``.
 *
 * On failure it returns ``{ ok: false, reason }`` carrying the backend's
 * precise cause from ``mission.lastError`` ("mission draft is incomplete
 * — missing: …", "already signed", or a network message) so the gate
 * stops misreporting an incomplete draft as connectivity (Rule #13 + #15).
 */
async function signMissionOnServer(summary: string): Promise<ServerSignResult> {
  // J-MIS-RULE75-PIN — Cross-Stage Pin Discipline (Rule #75). The mission
  // sign endpoint requires `draft.vehicleId` to reference the Stage-1
  // vehicle this mission was authored against; it folds that vehicle's
  // `signed_hash` into the mission manifest so a later vehicle swap breaks
  // `verify-chain`. The linear wizard flow (Stage 1 vehicle → Stage 2
  // mission) means the in-scope vehicle is the one held in
  // `useVehicleStore`, so pin its server id here when the draft hasn't
  // captured one yet. We key off `serverId` (persisted in localStorage)
  // rather than `signedAt` (NOT persisted — it can read null on a direct
  // Stage-2 load) and let the backend enforce signed-ness: it returns a
  // structured 422 "vehicle dependency not provided" / 409 "pinned vehicle
  // is not signed" which now reaches the operator verbatim through the
  // create/sign error parser (Rule #1 backend-first + Rule #3 SoT). Pre-
  // fix `draft.vehicleId` was permanently null (no Stage-2 picker — see
  // MOCK_DEBT::ui-orphan-stage2-vehicle-picker), so EVERY mission sign hit
  // the Rule #75 422 after the create succeeded.
  ensureMissionVehicleId();
  // J-R7.RULE82.MISSIONS — forward the operator's explicit
  // acknowledgement (or its absence) so the server-side Rule #82 gate
  // either freezes a complete sign (ratio == 1, ack ignored) or a
  // partial sign with `acknowledgePartial=true` captured into the
  // audit trail. The validator above blocks the click when partial +
  // unacknowledged, so by the time this fires either ratio == 1 OR
  // the operator explicitly ticked the checkbox.
  const record = await mission.signDraftServer(
    summary,
    acknowledgePartial.value,
  );
  if (record?.signedHash) return { ok: true, hash: record.signedHash };
  return {
    ok: false,
    reason: mission.lastError ?? t("missionReviewBody.sealFailed"),
  };
}

// Every row is BLOCKING — the checklist mirrors the server sign gate
// `missions.py::_check_completeness` EXACTLY: the 3 mandatory items PLUS the
// regime↔target consistency invariant (J-R7.52), which `buildMissionReadiness
// Checklist` adds only once both regime + target type are set (Rule #11 doc-
// drift closure — the inline 3-row version claimed "exactly" but omitted the
// consistency check, so an inconsistent combo previewed all-green then 400'd on
// sign). A missing/incompatible row is a hard 400, not a default-able advisory
// (Mission has no advisory bucket; `summarizeReadiness` handles that generically).
const checklist = computed(() => buildMissionReadinessChecklist(mission.draft));
const readiness = computed(() => summarizeReadiness(checklist.value));

function readinessLabel(row: ReadinessRow): string {
  return row.labelKey ? t(row.labelKey, row.labelParams) : row.label;
}

function readinessList(rows: ReadinessRow[]): string {
  return rows.map(readinessLabel).join(" · ");
}

// ── Canonical simulation-scenario signability check ───────────────────
// The persisted scenario endpoint is the single source of truth.
async function runServerValidation() {
  running.value = true;
  reportError.value = null;
  report.value = null;
  try {
    // The signability endpoint reads the PERSISTED SimulationScenarioRecord. Pin the same
    // vehicle the picker/sign hook uses, create the record if this is a fresh
    // local draft, then drain every debounced/in-flight PATCH before asking the
    // server for a verdict (Rules #70/#75/#81). A failed drain must fail loud;
    // otherwise Page 2.10 could show green for stale trajectory bytes.
    ensureMissionVehicleId();
    await mission.ensureCreated();
    const scenarioId = mission.serverId;
    if (!scenarioId) {
      throw new Error(
        mission.lastError
          ? `Contract check blocked: ${mission.lastError}`
          : "Contract check blocked: simulation scenario has not been saved",
      );
    }
    const flushOk = await mission.flush();
    if (!flushOk) {
      throw new Error(
        `Contract check blocked: pending scenario changes failed to save${
          mission.lastError ? ` (${mission.lastError})` : ""
        }`,
      );
    }

    const signability = await validateSimulationScenarioSignability(scenarioId);
    report.value = {
      valid: signability.valid,
      error_count: signability.errorCount,
      warning_count: signability.warningCount,
      issues: signability.issues,
    };
  } catch (err) {
    reportError.value = formatRunErrorMessage(err);
  } finally {
    running.value = false;
  }
}

// ── Rule #67 — Verify sign provenance ────────────────────────────────────────
// J-R7.RULE67.MISSIONS-UI — closes MOCK_DEBT::ui-orphan-missions-verify-sign-
// provenance. The `verifySimulationScenarioSignProvenance` wrapper shipped + was wire-
// tested in J-R7.RULE67.MISSIONS but had no Vue caller (Rule #49 orphan). This
// is a READ-ONLY drift probe: it never re-signs, it re-computes the captured
// build environment + draft hash and reports whether the sealed manifest still
// matches today's server. It is only meaningful once the mission is server-
// signed, so the surface renders only when `mission.signedAt` is set.
const provVerifying = ref(false);
const provResult = ref<ProvenanceVerification | null>(null);
const provError = ref<string | null>(null);

async function verifySignProvenance() {
  if (!mission.serverId) {
    provError.value = t("missionReviewBody.provNoServer");
    return;
  }
  provVerifying.value = true;
  provError.value = null;
  provResult.value = null;
  try {
    provResult.value = await verifySimulationScenarioSignProvenance(mission.serverId);
  } catch (err) {
    provError.value =
      err instanceof Error ? err.message : t("missionReviewBody.provFailed");
  } finally {
    provVerifying.value = false;
  }
}

const copied = ref(false);
async function copyYaml() {
  try {
    await navigator.clipboard.writeText(yamlText.value);
    copied.value = true;
    setTimeout(() => (copied.value = false), 1500);
  } catch {
    /* clipboard blocked */
  }
}
function downloadYaml() {
  const blob = new Blob([yamlText.value], { type: "text/yaml" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "mission.yaml";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.10" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page210.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page210.subtitle") }}
      </p>
    </header>

    <!-- Readiness -->
    <section class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("missionReviewBody.readiness") }}
      </div>
      <ul class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        <li
          v-for="c in checklist"
          :key="c.labelKey ?? c.label"
          class="flex items-center gap-2.5 rounded-md bg-graphite-surface/40 px-3 py-2 text-2xs"
        >
          <Check
            v-if="c.ok"
            :size="13"
            :stroke-width="2"
            class="shrink-0 text-success"
          />
          <AlertTriangle
            v-else
            :size="13"
            :stroke-width="1.6"
            class="shrink-0 text-warning"
          />
          <span :class="c.ok ? 'text-text-secondary' : 'text-warning'">{{
            readinessLabel(c)
          }}</span>
        </li>
      </ul>
      <!-- BLOCKING gaps — `missions.py::_check_completeness` returns 400 for any
           of these, so signing WILL be rejected. EVERY mission row is blocking
           (the 3 mandatory items + the regime↔target consistency row), so there
           is no advisory bucket — `advisoryMissing` is always empty and the
           "optional items" banner the vehicle review (Page 1.9) shows would be
           dead here, so it is intentionally omitted (Rule #22 — no dead UI). -->
      <p
        v-if="readiness.blockingMissing.length > 0"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 text-2xs text-danger"
        data-testid="readiness-blocking-banner"
      >
        {{ t("missionReviewBody.signingRejectedPre") }}
        {{ readiness.blockingMissing.length }}
        {{
          readiness.blockingMissing.length === 1
            ? t("missionReviewBody.requiredItemSingular")
            : t("missionReviewBody.requiredItemPlural")
        }}
        {{ t("missionReviewBody.stillIncomplete") }}
        <span class="text-danger/85">{{
          readinessList(readiness.blockingMissing)
        }}</span>.
        {{
          readiness.blockingMissing.length === 1
            ? t("missionReviewBody.setItSingular")
            : t("missionReviewBody.setThemPlural")
        }}
      </p>
    </section>

    <!-- Summary -->
    <section class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("missionReviewBody.summary") }}
      </div>
      <dl class="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3">
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("missionReviewBody.missionType") }}
          </dt>
          <dd class="mt-1 font-display text-base text-text-primary">
            {{ mission.draft.missionType ?? "—" }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("missionReviewBody.launchSite") }}
          </dt>
          <dd
            class="mt-1 font-display text-base text-text-primary"
            data-testid="mission-review-launch-site-name"
          >
            {{ launchSiteDisplayName(mission.draft.launchSite?.siteName) }}
          </dd>
        </div>
        <div>
          <dt class="text-2xs text-text-muted">
            {{ t("missionReviewBody.targetType") }}
          </dt>
          <dd class="mt-1 font-display text-base text-text-primary">
            {{ mission.draft.targetType ?? "—" }}
          </dd>
        </div>
        <div
          v-if="mission.draft.launchSite"
          class="col-span-2 sm:col-span-3"
        >
          <dt class="text-2xs text-text-muted">
            {{ t("missionReviewBody.coordinates") }}
          </dt>
          <dd class="mt-1 font-mono text-sm tabular-nums text-text-secondary">
            {{ mission.draft.launchSite.lat_deg.toFixed(4) }}°,
            {{ mission.draft.launchSite.lon_deg.toFixed(4) }}°,
            {{ mission.draft.launchSite.alt_m.toFixed(0) }} m MSL
          </dd>
        </div>
      </dl>
    </section>

    <!-- J-STAGE2-VEHICLE-PICKER — Vehicle binding (Rule #75 Cross-Stage Pin).
         Lets the operator choose which signed vehicle this mission binds to.
         Pre-fix the binding was invisible (auto-pinned at sign time). -->
    <section class="space-y-3" data-testid="vehicle-picker-section">
      <div class="text-2xs text-text-muted">
        {{ t("missionReviewBody.vehicleBinding") }}
      </div>
      <div v-if="signedVehiclesLoading" class="flex items-center gap-2 text-2xs text-text-muted">
        <Loader2 :size="12" :stroke-width="1.8" class="animate-spin" />
        <span>{{ t("missionReviewBody.vehicleLoading") }}</span>
      </div>
      <div v-else-if="signedVehiclesError" class="text-2xs text-danger">
        {{ signedVehiclesError }}
      </div>
      <div v-else-if="signedVehicles.length === 0" class="text-2xs text-text-muted">
        {{ t("missionReviewBody.vehicleNone") }}
      </div>
      <div v-else class="space-y-2">
        <select
          class="w-full max-w-sm rounded-md border border-line bg-graphite-surface/40 px-3 py-2 text-2xs text-text-primary focus:border-accent focus:outline-none"
          data-testid="vehicle-picker-select"
          :value="selectedVehicleId ?? ''"
          :disabled="isSigned"
          @change="onVehicleSelect"
        >
          <option value="" disabled>
            {{ t("missionReviewBody.vehiclePlaceholder") }}
          </option>
          <option
            v-if="selectedVehicleFallbackLabel"
            :key="'selected-vehicle-fallback'"
            :value="selectedVehicleId ?? ''"
          >
            {{ selectedVehicleFallbackLabel }}
          </option>
          <option v-for="v in signedVehicles" :key="v.id" :value="v.id">
            {{ v.draft.name || v.id }} · {{ v.signedHash?.slice(0, 8) ?? "—" }}
          </option>
        </select>
        <div v-if="selectedVehicleSignedAt" class="text-2xs text-text-muted" data-testid="vehicle-picker-info">
          {{ t("missionReviewBody.vehicleSignedAt", { date: selectedVehicleSignedAt ?? "—" }) }}
        </div>
      </div>
    </section>

    <!-- J-MOC Phase 4 — Launcher contribution card. Renders the 4
         release-event metrics (post-run) or the textbook reference
         envelope (pre-run); collapses to a one-line "no contribution"
         notice when launcher_type is free_body or unset. -->
    <LauncherContributionCard />

    <!-- ── Server contract check — Phase 10 Backend-First ─────────────────── -->
    <section class="space-y-3">
      <div class="flex items-baseline justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <ShieldCheck
            :size="11"
            :stroke-width="1.6"
          />
          <span>{{ t("missionReviewBody.contractCheck") }}</span>
        </div>
        <button
          class="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/[0.14] disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="running"
          @click="runServerValidation"
        >
          <Loader2
            v-if="running"
            :size="11"
            :stroke-width="1.8"
            class="animate-spin"
          />
          <ShieldCheck
            v-else
            :size="11"
            :stroke-width="1.8"
          />
          <span>{{
            running
              ? t("missionReviewBody.checking")
              : t("missionReviewBody.runCheck")
          }}</span>
        </button>
      </div>

      <!-- Error bubble -->
      <p
        v-if="reportError"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 font-mono text-3xs text-danger"
      >
        {{ reportError }}
      </p>

      <!-- Report summary -->
      <div
        v-if="report"
        class="rounded-md border p-3"
        :class="
          report.valid
            ? 'border-success/40 bg-success/[0.06]'
            : 'border-warning/40 bg-warning/[0.06]'
        "
      >
        <div class="flex items-center gap-2 text-2xs">
          <CheckCircle2
            v-if="report.valid"
            :size="12"
            :stroke-width="1.8"
            class="text-success"
          />
          <XCircle
            v-else
            :size="12"
            :stroke-width="1.8"
            class="text-warning"
          />
          <span
            class="tabular-nums"
            :class="report.valid ? 'text-success' : 'text-warning'"
          >
            {{
              report.valid
                ? t("missionReviewBody.pass")
                : report.error_count === 1
                  ? t("missionReviewBody.errorSingular", {
                    n: report.error_count,
                  })
                  : t("missionReviewBody.errorPlural", {
                    n: report.error_count,
                  })
            }}
            <span
              v-if="report.warning_count > 0"
              class="ml-2 text-text-muted"
            >{{
              report.warning_count === 1
                ? t("missionReviewBody.warningSingular", {
                  n: report.warning_count,
                })
                : t("missionReviewBody.warningPlural", {
                  n: report.warning_count,
                })
            }}</span>
          </span>
        </div>

        <ul
          v-if="report.issues.length > 0"
          class="mt-3 space-y-1.5 font-mono text-3xs"
        >
          <li
            v-for="(issue, idx) in report.issues"
            :key="idx"
            class="flex items-start gap-2 leading-snug"
            :class="
              issue.severity === 'error'
                ? 'text-warning'
                : issue.severity === 'warning'
                  ? 'text-text-secondary'
                  : 'text-text-muted'
            "
          >
            <span class="shrink-0 tabular-nums">{{ issue.code }}</span>
            <span>{{ issue.message }}</span>
          </li>
        </ul>
      </div>
      <p
        v-else-if="!reportError"
        class="text-2xs text-text-muted"
      >
        {{ t("missionReviewBody.validateHint") }}
      </p>
    </section>

    <!-- YAML preview -->
    <section class="space-y-3">
      <div class="flex items-center justify-between">
        <div class="space-y-0.5">
          <div class="text-2xs text-text-muted">
            {{ t("missionReviewBody.yamlPreview") }}
          </div>
          <!-- Finding #3 (Rule #13 + #15) — preview, not the sealed bytes. -->
          <div
            class="font-mono text-3xs text-text-muted"
            data-testid="yaml-provenance-note"
          >
            <template v-if="mission.signedHash">
              {{
                t("missionReviewBody.sealedNote", {
                  hash: mission.signedHash.slice(0, 10),
                })
              }}
            </template>
            <template v-else>
              {{ t("missionReviewBody.draftNote") }}
            </template>
          </div>
        </div>
        <div class="flex items-center gap-1">
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="copyYaml"
          >
            <Copy
              v-if="!copied"
              :size="11"
              :stroke-width="1.6"
            />
            <Check
              v-else
              :size="11"
              :stroke-width="2"
              class="text-success"
            />
            <span>{{
              copied
                ? t("missionReviewBody.copied")
                : t("missionReviewBody.copy")
            }}</span>
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="downloadYaml"
          >
            <Download
              :size="11"
              :stroke-width="1.6"
            />
            <span>{{ t("missionReviewBody.download") }}</span>
          </button>
        </div>
      </div>
      <pre
        class="overflow-x-auto rounded-lg border border-line bg-graphite-deeper p-5 font-mono text-2xs leading-relaxed text-text-secondary"
        style="max-height: 22rem"
      ><code>{{ yamlText }}</code></pre>
    </section>

    <!--
      J-R7.RULE67.MISSIONS-UI — Verify sign provenance (Rule #67).
      Closes MOCK_DEBT::ui-orphan-missions-verify-sign-provenance. Only
      meaningful once the mission is server-signed (the manifest the
      probe re-checks is captured at sign time), so the whole section
      is gated on `mission.signedAt`. Read-only — it never re-signs.
    -->
    <section
      v-if="mission.signedAt"
      class="space-y-3"
      data-testid="sign-provenance-section"
    >
      <div class="flex items-baseline justify-between">
        <div class="flex items-center gap-2 text-2xs text-text-muted">
          <ShieldCheck
            :size="11"
            :stroke-width="1.6"
          />
          <span>{{ t("missionReviewBody.provTitle") }}</span>
        </div>
        <button
          class="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/[0.08] px-3 py-1.5 text-2xs text-accent transition-colors hover:bg-accent/[0.14] disabled:cursor-not-allowed disabled:opacity-30"
          :disabled="provVerifying"
          data-testid="verify-sign-provenance-button"
          @click="verifySignProvenance"
        >
          <Loader2
            v-if="provVerifying"
            :size="11"
            :stroke-width="1.8"
            class="animate-spin"
          />
          <ShieldCheck
            v-else
            :size="11"
            :stroke-width="1.8"
          />
          <span>{{
            provVerifying
              ? t("missionReviewBody.provVerifying")
              : t("missionReviewBody.provVerify")
          }}</span>
        </button>
      </div>

      <!-- Error bubble -->
      <p
        v-if="provError"
        class="rounded-md border border-danger/40 bg-danger/[0.06] p-3 font-mono text-3xs text-danger"
        data-testid="prov-error"
      >
        {{ provError }}
      </p>

      <!-- OK — manifest unchanged -->
      <div
        v-else-if="provResult?.ok"
        class="flex items-center gap-2 rounded-md border border-success/40 bg-success/[0.06] p-3 text-2xs text-success"
        data-testid="prov-ok-badge"
      >
        <CheckCircle2
          :size="12"
          :stroke-width="1.8"
        />
        <span>{{ t("missionReviewBody.provOk") }}</span>
      </div>

      <!-- Drift — manifest changed -->
      <div
        v-else-if="provResult"
        class="space-y-2 rounded-md border border-warning/40 bg-warning/[0.06] p-3 text-2xs text-warning"
        data-testid="prov-drift"
      >
        <div class="flex items-center gap-2">
          <XCircle
            :size="12"
            :stroke-width="1.8"
          />
          <span>{{ t("missionReviewBody.provDrift") }}</span>
        </div>
        <p
          v-if="provResult.reason"
          class="font-mono text-3xs leading-snug text-text-secondary"
          data-testid="prov-reason"
        >
          {{ provResult.reason }}
        </p>
        <ul
          v-if="provResult.drift.length > 0"
          class="space-y-1 font-mono text-3xs text-text-secondary"
          data-testid="prov-drift-list"
        >
          <li
            v-for="(d, idx) in provResult.drift"
            :key="idx"
            class="flex items-start gap-2 leading-snug"
          >
            <span class="shrink-0 uppercase text-warning">{{ d.changeKind }}</span>
            <span>{{ d.path }}</span>
          </li>
        </ul>
      </div>

      <!-- Idle hint -->
      <p
        v-else
        class="text-2xs text-text-muted"
      >
        {{ t("missionReviewBody.provHint") }}
      </p>
    </section>

    <!--
      J-R7.RULE82.MISSIONS — Completion-Ratio Transparency (D-MIS-5).
      Surfaces "did the operator open every authoring page?" BEFORE
      the sign CTA fires + exposes the explicit-acknowledgement
      checkbox required for a partial sign. The ratio is the canonical
      one the backend will freeze into `signedManifest.completionRatio`
      (Rule #20 deterministic — both sides compute the same projection
      from the same `visitedPages` set).
    -->
    <MissionCompletionMeter
      v-model:acknowledged="acknowledgePartial"
      :ratio="completionRatio"
      :disabled="isSigned"
    />

    <!--
      Approval gate — payload includes mission draft (cascades from vehicle pin).
      ``server-sign`` mirrors Page 1.9: the canonical hash returned by
      the backend ``POST /design/simulation-scenarios/{id}/sign`` is what gets pinned.

      J-R7.RULE82.MISSIONS — `:validator` blocks the CTA when the
      draft is partial AND the operator has not ticked the
      acknowledgement checkbox, so the click never reaches the server
      in that state (server-side gate is the load-bearing defense; the
      validator is fast-feedback UX).
    -->
    <ApprovalGate
      stage-id="mission"
      :payload="mission.draft"
      page-number="2.10"
      :summary="
        t('missionReviewBody.gateSummary', {
          type: mission.draft.missionType ?? '—',
          target: mission.draft.targetType ?? '—',
        })
      "
      :server-sign="signMissionOnServer"
      :validator="completionGateValidator"
    />
  </div>
</template>
