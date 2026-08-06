<script setup lang="ts">
/**
 * Stage 3 — GNC Review Card — `J-GNC-LIVE-LAB.3` (gap B + 3.YAML closure).
 *
 * Seventh card on the GNC Live Lab dock. Bottom of the stack — the
 * sign-off surface where the operator confirms the live tuning is
 * ready for the mission. Five subsurfaces:
 *
 *   1. **Readiness checklist** — derived from `gnc.GNC_READINESS_SECTIONS`
 *      (J-STAGE3-CONSISTENCY.G8 SSOT). Each row marked ✓ / ⚠ from the
 *      `gnc.readinessGaps` Set. Matches the legacy Page 3.7 source
 *      bit-exactly (Rule #23 single source — drift would re-open the
 *      pre-G8 hand-maintained checklist class of bug).
 *   2. **Validation errors panel** — server-side `/api/gnc-config/validate`
 *      reports here. Distinct from readiness gaps (a section can be
 *      present-but-invalid, e.g. ekf15 with a 14-element Q vector).
 *      Force a fresh validation on mount (J-12.6.3 pattern) so the
 *      operator sees the freshest verdict even when navigating here
 *      straight after editing.
 *   3. **RecommendedGncCard** (gap B closure) — operator-orphan card
 *      that imports the verified per-rocket GNC combo
 *      (`recommended_gnc`) graded by `tools/gnc_design_campaign.py`.
 *      Re-applies after manual tuning are a legitimate sandbox
 *      operation (Rule #34) — not a guarded action.
 *   4. **YAML preview + copy/download** — J-GNC-LIVE-LAB.3.YAML
 *      closure. The operator-facing peek at the engine-friendly
 *      `gnc.yaml` the server signs + ships. Rule #94 progressive
 *      disclosure: collapsed by default so the casual operator sees
 *      readiness first; expand on click to copy or download.
 *      Filename `gnc-{cloneSource}-{ISO}.yaml` (Rule #38 — explicit
 *      `.yaml` extension; cloneSource pins the artifact to the same
 *      vehicle the run was sealed against).
 *   5. **ApprovalGate** — the sign-off itself (Rule #50 — content-aware
 *      gate, checks payload hash + acknowledgement before allowing
 *      the audit-row write). `stage-id="gnc"`, `page-number="3.7"`.
 *
 * Out of scope (intentional — kept on the legacy Page 3.7 advanced
 * link until the legacy page retires):
 *
 *   * Fin servo / autothrottle inert advisories (G8/G9 disclosures)
 *   * Pipeline summary grid (the dock already shows the cards above)
 *
 * @req Rule #1 Rule #11 Rule #13 Rule #20 Rule #23 Rule #36 Rule #38
 * @req Rule #50 Rule #94
 */
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Loader2,
  RefreshCw,
} from "lucide-vue-next";
import { computed, onMounted, ref } from "vue";

import ApprovalGate from "@/components/ApprovalGate.vue";
import CompletionMeter from "@/components/wizard/CompletionMeter.vue";
import { validateGncSignOff } from "@/lib/workflowGateValidator";
import RecommendedGncCard from "@/components/wizard/RecommendedGncCard.vue";
import { compileGncConfig } from "@/api/gnc";
import { gncDraftToYaml } from "@/lib/gnc-yaml";
import type { ServerSignResult } from "@/lib/signResult";
import { t } from "@/i18n/useI18n";
import { useGncStore } from "@/stores/useGncStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { resolveLineagePresetId } from "@/composers/lineage";

const gnc = useGncStore();
const vehicle = useVehicleStore();

// J-R7.RULE82.GNC — Rule #82 (Completion-Ratio Transparency).
// `acknowledgePartial` is the operator's explicit decision to seal a
// partial GNC config. Bound to the checkbox inside CompletionMeter +
// forwarded to the ApprovalGate's `acknowledgePartial` prop so the
// backend Rule #82 gate receives it. Default false — the operator must
// positively tick it on a partial draft.
const acknowledgePartial = ref(false);
const completionRatio = computed(() => gnc.completionRatio);
const isPartial = computed(() => completionRatio.value.ratio < 1);

// J-R7.RULE82.GNC — compose the Rule #50 content validator with the
// Rule #82 completion-ratio acknowledgement gate. The Rule #50 gate
// runs first (missing nav/guidance/control/allocation blocks the sign
// regardless of completion ratio); then the Rule #82 gate checks whether
// the operator visited all authoring cards and, if not, whether they
// ticked the acknowledgement checkbox. Mirrors the mission pattern in
// Page210Review.vue::completionGateValidator.
function gncCompletionGateValidator(payload?: unknown): {
  ok: boolean;
  reason?: string;
} {
  const content = validateGncSignOff(payload ?? gnc.draft);
  if (!content.ok) return content;
  if (!isPartial.value) return { ok: true };
  if (acknowledgePartial.value) return { ok: true };
  const skipped = completionRatio.value.skippedPages;
  return {
    ok: false,
    reason: t("gncReviewBody.signBlocked", { n: skipped.length }),
  };
}

function gncLabelFor(slug: string): string {
  const labels: Record<string, string> = {
    sensors: "3.1 Sensors",
    navigation: "3.2 Navigation",
    guidance: "3.3 Guidance",
    seeker: "3.3b Seeker",
    control: "3.4 Control",
    allocation: "3.5 Allocation",
    "discrete-commands": "3.6 Discrete commands",
  };
  return labels[slug] ?? slug;
}

const props = withDefaults(
  defineProps<{
    /** Marks the card as the currently-focused editing surface. */
    active?: boolean;
    /** Derive and persist sign-time FlightGncPackage qualification evidence. */
    prepareFlightPackageQualification?: () => Promise<void>;
  }>(),
  { active: false },
);
const active = computed(() => props.active);

// Force a fresh validation when the card mounts — the debounced
// auto-validate may not have fired yet if the operator landed here
// straight after editing on another card (J-12.6.3 pattern, lifted
// verbatim from the legacy Page 3.7).
onMounted(() => {
  void gnc.validate();
});

// ── Checklist (Rule #23 — derived from gnc.GNC_READINESS_SECTIONS) ───

const checklist = computed(() => {
  const gaps = new Set(gnc.readinessGaps);
  return gnc.GNC_READINESS_SECTIONS.filter(
    (s) => s.required(gnc.draft) || gaps.has(s.key),
  ).map((s) => ({
    key: s.key,
    label: s.label,
    ok: !gaps.has(s.key),
  }));
});

const ready = computed(() => gnc.isReady);
const missingCount = computed(() => gnc.readinessGaps.length);
const validationErrors = computed(() => gnc.lastValidation?.errors ?? []);
const offline = computed(() => gnc.validationError !== null);
const fusedReserve = computed(() => gnc.draft.gncMode === "fused-reserve");

// Sign-off summary text — matches the legacy Page 3.7 gateSummary
// (Rule #23). The ApprovalGate hashes the full payload, not just
// this string — the string is the audit-row note humans read.
const summaryText = computed(() =>
  t("gncReviewBody.gateSummary", {
    nav: gnc.draft.navigation?.backend ?? "—",
    ctrl: fusedReserve.value
      ? "Fused Reserve core"
      : (gnc.draft.control?.backend ?? "—"),
  }),
);

// ── J-GNC-LIVE-LAB.3.YAML — final-artifact preview ───────────────────
//
// Lets the operator peek at the engine-friendly `gnc.yaml` the server
// signs + ships, copy it to clipboard for a teammate, or download it
// as a standalone file for an offline review. The export uses the
// SAME `gncDraftToYaml` helper the legacy Page 3.7 used (Rule #23
// single source — sibling-drop bugs like J-R7.FINDING8-SIBLING stay
// fixed by construction).
//
// Progressive disclosure (Rule #94): collapsed by default so the
// readiness checklist is what the casual operator sees first; expand
// reveals a syntax-friendly monospace preview + the two action
// buttons. Filename `gnc-{cloneSource}-{ISO}.yaml` (Rule #38 — the
// `.yaml` extension is explicit; the cloneSource pins the artifact
// to the same vehicle the run was sealed against, matching the
// `sim_results.yaml` / `mission.yaml` patterns).

const yamlOpen = ref(false);
const copyState = ref<"idle" | "copied" | "failed">("idle");
let copyResetTimer: ReturnType<typeof setTimeout> | null = null;

const yamlPreview = computed<string>(() => gncDraftToYaml(gnc.draft));

const yamlByteCount = computed<number>(
  () => new TextEncoder().encode(yamlPreview.value).length,
);

function toggleYamlPreview(): void {
  yamlOpen.value = !yamlOpen.value;
}

/**
 * Filename for the YAML download. The cloneSource slug pins the
 * artifact to the same vehicle the run was sealed against (matches
 * `sim_results-{cloneSource}-{ISO}.yaml` from the deleted Stage 4.5
 * page — Rule #23 reuse, mirror the pattern). The ISO timestamp is
 * compressed to `YYYY-MM-DDTHH-MM-SS` (no colons + no millis) so it
 * survives Windows / older Linux filesystems intact.
 */
function downloadFilename(): string {
  // J-CLONESOURCE-SEMANTIC-SPLIT — slug honours family-default reps too.
  const slug =
    (vehicle.draft && resolveLineagePresetId(vehicle.draft)) || "untitled";
  const iso = new Date().toISOString().replace(/[:.]/g, "-").replace(/Z$/, "");
  // Rule #38 — explicit `.yaml` extension (NOT `.yml`) so a download
  // round-trip lands on the exact MIME the server's YAML loaders
  // already expect.
  return `gnc-${slug}-${iso}.yaml`;
}

async function copyYaml(): Promise<void> {
  if (copyResetTimer !== null) {
    clearTimeout(copyResetTimer);
    copyResetTimer = null;
  }
  try {
    // Modern path — clipboard API. Available in every browser the
    // wizard supports + jsdom (test env) shims it via `vitest.setup`.
    await navigator.clipboard.writeText(yamlPreview.value);
    copyState.value = "copied";
  } catch {
    // Rule #13 — surface the failure inline instead of crashing the
    // panel. The operator can fall back to "Download" + open in editor.
    copyState.value = "failed";
  }
  copyResetTimer = setTimeout(() => {
    copyState.value = "idle";
    copyResetTimer = null;
  }, 2500);
}

function downloadYaml(): void {
  // `text/yaml` is the standard YAML MIME (RFC 9512). Older Chrome
  // sometimes labels it `application/x-yaml`; both round-trip in
  // every editor we ship around. We stick to RFC 9512 here.
  const blob = new Blob([yamlPreview.value], { type: "text/yaml" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = downloadFilename();
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  // Free the object URL on the next tick so the click handler has
  // already started the download (browsers race the revocation
  // otherwise — same pattern Page56Lock / cert_pack export uses).
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

const copyButtonText = computed<string>(() => {
  if (copyState.value === "copied") return t("gncReviewCard.yamlCopied");
  if (copyState.value === "failed") return t("gncReviewCard.yamlCopyFailed");
  return t("gncReviewCard.yamlCopy");
});

// ── J-GNC.G2 — Download compiled config ──────────────────────────────
//
// Closes MOCK_DEBT::ui-orphan-gnc-compileGncConfig. `compileGncConfig`
// (POST /api/gnc-config/compile-to-sim) flattens the GNC draft into the
// canonical key/value map the C++ adapter consumes ("navigation.backend",
// "control.gains.kp", …). The wrapper shipped + was wire-tested but no
// Vue surface invoked it (Rule #49 orphan), so the operator never saw the
// compiled artifact the YAML preview promises. This CTA — sibling to the
// raw-YAML copy/download above — surfaces it: it compiles the live draft
// and downloads `{summary, compiled}` as JSON. Distinct from the raw YAML
// (the operator-edited draft) — this is the engine-canonical flattening.
//
// Ungated like the YAML buttons (an incomplete draft can still be
// exported); the server's 422 on an invalid draft surfaces inline
// (Rule #13 fail-loud) instead of being pre-empted by a readiness gate.
const compiling = ref(false);
const compileError = ref<string | null>(null);

function compiledFilename(): string {
  // J-CLONESOURCE-SEMANTIC-SPLIT — slug honours family-default reps too.
  const slug =
    (vehicle.draft && resolveLineagePresetId(vehicle.draft)) || "untitled";
  const iso = new Date().toISOString().replace(/[:.]/g, "-").replace(/Z$/, "");
  return `gnc-compiled-${slug}-${iso}.json`;
}

async function downloadCompiledConfig(): Promise<void> {
  compiling.value = true;
  compileError.value = null;
  try {
    const result = await compileGncConfig(gnc.draft);
    const blob = new Blob([JSON.stringify(result, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = compiledFilename();
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 0);
  } catch (e) {
    // Rule #13 — surface the backend 422 (e.g. "navigation.backend is
    // not a runnable id") inline instead of crashing the card.
    compileError.value =
      e instanceof Error ? e.message : t("gncReviewCard.compileFailed");
  } finally {
    compiling.value = false;
  }
}

async function signWithQualification(
  summary: string,
): Promise<ServerSignResult> {
  try {
    await props.prepareFlightPackageQualification?.();
  } catch (e) {
    return {
      ok: false,
      reason: e instanceof Error ? e.message : String(e),
    };
  }
  return gnc.signDraftServer(summary, acknowledgePartial.value);
}
</script>

<template>
  <section
    class="rounded-xl border border-line bg-graphite-surface p-3 transition-colors"
    :class="{ 'border-accent/40': active }"
    data-rule94-surface="gnc-review-card"
    :data-card="'review'"
    :data-active-edge="active ? 'true' : 'false'"
  >
    <!-- ── Header ─────────────────────────────────────────────────── -->
    <header class="mb-3 flex items-center justify-between gap-2">
      <h3
        class="text-xs font-medium uppercase tracking-wide text-text-secondary"
      >
        {{ t("gncReviewCard.title") }}
      </h3>
      <span class="font-mono text-3xs text-text-tertiary" data-state="summary">
        {{
          ready
            ? t("gncReviewCard.statusReady")
            : t("gncReviewCard.statusMissing", { n: missingCount })
        }}
      </span>
    </header>

    <!-- ── 1. Readiness checklist ─────────────────────────────────── -->
    <div class="mb-4 space-y-2" data-section="checklist">
      <p class="text-3xs text-text-muted">
        {{ t("gncReviewCard.checklistHelp") }}
      </p>
      <ul class="grid grid-cols-1 gap-1 sm:grid-cols-2">
        <li
          v-for="c in checklist"
          :key="c.key"
          class="flex items-center gap-2 rounded-md bg-graphite-deeper/40 px-2 py-1 text-3xs"
          :data-checklist-row="c.key"
          :data-ok="c.ok ? 'true' : 'false'"
        >
          <Check
            v-if="c.ok"
            :size="11"
            :stroke-width="2"
            class="shrink-0 text-success"
          />
          <AlertTriangle
            v-else
            :size="11"
            :stroke-width="1.6"
            class="shrink-0 text-warning"
          />
          <span :class="c.ok ? 'text-text-secondary' : 'text-warning'">
            {{ c.label }}
          </span>
        </li>
      </ul>
      <p
        v-if="fusedReserve"
        class="rounded-md border border-accent/25 bg-accent/[0.06] px-2 py-1.5 text-3xs text-text-secondary"
        data-state="fused-reserve-readiness"
      >
        Fused Reserve owns guidance, control, and direct-fin allocation as one
        catalog-backed core; the inert separated-stack sections are not release
        requirements.
      </p>
      <p
        v-if="!ready && missingCount > 0"
        class="rounded-md border border-warning/30 bg-warning/[0.06] px-2 py-1 text-3xs text-warning"
        data-state="missing-banner"
      >
        {{
          missingCount === 1
            ? t("gncReviewBody.backendsUnsetSingular", { n: missingCount })
            : t("gncReviewBody.backendsUnsetPlural", { n: missingCount })
        }}
      </p>
    </div>

    <!-- ── 2. Validation errors (server-side validate) ─────────────── -->
    <div
      v-if="validationErrors.length > 0"
      class="mb-4 space-y-1.5 rounded-md border border-danger/40 bg-danger/[0.06] p-2"
      role="alert"
      aria-live="polite"
      data-state="validation-errors"
    >
      <div class="flex items-center gap-1.5 text-3xs text-danger">
        <AlertTriangle :size="11" :stroke-width="1.8" />
        <span>
          {{
            validationErrors.length === 1
              ? t("gncReviewBody.validationErrorSingular", {
                  n: validationErrors.length,
                })
              : t("gncReviewBody.validationErrorPlural", {
                  n: validationErrors.length,
                })
          }}
        </span>
      </div>
      <ul class="space-y-1 font-mono text-3xs leading-relaxed text-danger/90">
        <li v-for="(err, i) in validationErrors" :key="i" class="flex gap-1.5">
          <span class="shrink-0 text-danger/70">{{ err.loc.join(".") }}</span>
          <span class="text-text-secondary">·</span>
          <span class="break-words">{{ err.msg }}</span>
        </li>
      </ul>
    </div>

    <!-- Validation in flight -->
    <p
      v-if="gnc.validating"
      class="mb-3 flex items-center gap-1.5 text-3xs text-text-muted"
      data-state="validating"
    >
      <Loader2 :size="11" :stroke-width="1.8" class="animate-spin" />
      <span>{{ t("gncReviewBody.validatingServer") }}</span>
    </p>

    <!-- Server unreachable — fall back to local readiness -->
    <p
      v-else-if="offline"
      class="mb-3 flex items-center gap-1.5 rounded-md border border-line bg-graphite-deeper/40 px-2 py-1 text-3xs text-text-muted"
      role="status"
      data-state="offline"
    >
      <RefreshCw :size="11" :stroke-width="1.6" />
      <span>
        {{ t("gncReviewBody.serverUnreachablePre") }}
        <button
          class="font-mono text-accent hover:underline focus:outline-none focus:ring-1 focus:ring-accent"
          data-action="retry-validate"
          @click="gnc.validate()"
        >
          {{ t("gncReviewBody.retry") }}
        </button>
        {{ t("gncReviewBody.serverUnreachablePost") }}
      </span>
    </p>

    <!-- ── 3. RecommendedGncCard (gap B closure) ──────────────────── -->
    <div class="mb-4" data-section="recommended">
      <RecommendedGncCard />
    </div>

    <!-- ── 4. YAML preview + copy/download (J-GNC-LIVE-LAB.3.YAML) ── -->
    <div class="mb-4 space-y-2" data-section="yaml-preview">
      <div
        class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1"
      >
        <button
          type="button"
          class="flex items-center gap-1.5 text-3xs font-medium uppercase tracking-wide text-text-secondary transition-colors hover:text-accent"
          :aria-expanded="yamlOpen"
          aria-controls="gnc-yaml-preview-region"
          :data-action="yamlOpen ? 'yaml-collapse' : 'yaml-expand'"
          @click="toggleYamlPreview"
        >
          <component
            :is="yamlOpen ? ChevronDown : ChevronRight"
            :size="11"
            :stroke-width="1.6"
            aria-hidden="true"
          />
          <span>{{ t("gncReviewCard.yamlTitle") }}</span>
        </button>
        <span
          class="font-mono text-3xs text-text-tertiary"
          data-stat="yaml-bytes"
          >{{ yamlByteCount }} B</span
        >
      </div>
      <p class="text-3xs text-text-muted">
        {{ t("gncReviewCard.yamlHelp") }}
      </p>
      <div
        v-if="yamlOpen"
        id="gnc-yaml-preview-region"
        class="space-y-2"
        data-state="yaml-open"
      >
        <pre
          class="max-h-72 overflow-auto rounded-md border border-line bg-graphite-deeper/60 p-2 font-mono text-3xs leading-relaxed text-text-secondary"
          data-yaml-preview
          aria-label="GNC YAML preview"
          >{{ yamlPreview }}</pre
        >
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="flex items-center gap-1.5 rounded-md border border-line bg-graphite-panel px-2.5 py-1 text-3xs text-text-secondary transition-colors hover:border-accent hover:text-accent"
            :class="{
              'border-success text-success': copyState === 'copied',
              'border-danger text-danger': copyState === 'failed',
            }"
            :data-action="'yaml-copy'"
            :data-copy-state="copyState"
            @click="copyYaml"
          >
            <Copy :size="11" :stroke-width="1.6" aria-hidden="true" />
            <span>{{ copyButtonText }}</span>
          </button>
          <button
            type="button"
            class="flex items-center gap-1.5 rounded-md border border-line bg-graphite-panel px-2.5 py-1 text-3xs text-text-secondary transition-colors hover:border-accent hover:text-accent"
            :data-action="'yaml-download'"
            @click="downloadYaml"
          >
            <Download :size="11" :stroke-width="1.6" aria-hidden="true" />
            <span>{{ t("gncReviewCard.yamlDownload") }}</span>
          </button>
          <!--
            J-GNC.G2 — Download compiled config (closes
            ui-orphan-gnc-compileGncConfig). Sibling to the raw-YAML
            actions: this one POSTs the live draft to
            /api/gnc-config/compile-to-sim and downloads the flattened
            engine-canonical map the C++ adapter consumes.
          -->
          <button
            type="button"
            class="flex items-center gap-1.5 rounded-md border border-accent/50 bg-accent/[0.08] px-2.5 py-1 text-3xs text-accent transition-colors hover:bg-accent/[0.16] disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="compiling"
            :data-action="'compiled-download'"
            @click="downloadCompiledConfig"
          >
            <Loader2
              v-if="compiling"
              :size="11"
              :stroke-width="1.8"
              class="animate-spin"
              aria-hidden="true"
            />
            <Download
              v-else
              :size="11"
              :stroke-width="1.6"
              aria-hidden="true"
            />
            <span>{{
              compiling
                ? t("gncReviewCard.compiling")
                : t("gncReviewCard.compiledDownload")
            }}</span>
          </button>
        </div>
        <p
          v-if="compileError"
          class="rounded-md border border-danger/40 bg-danger/[0.06] px-2 py-1 font-mono text-3xs text-danger"
          data-state="compile-error"
        >
          {{ compileError }}
        </p>
      </div>
    </div>

    <!-- ── 5. CompletionMeter + ApprovalGate (sign-off) ─────────────── -->
    <!--
      J-R7.RULE82.GNC — Rule #82 completion-ratio transparency.
      Surfaces how many Stage-3 authoring cards the operator opened before
      the sign gate. When ratio < 1.0, the operator must explicitly
      acknowledge defaults before the sign can proceed.
    -->
    <div data-section="completion-ratio">
      <CompletionMeter
        :ratio="completionRatio"
        :acknowledged="acknowledgePartial"
        :label-for="gncLabelFor"
        test-id-prefix="gnc"
        @update:acknowledged="acknowledgePartial = $event"
      />
    </div>

    <div data-section="approval">
      <ApprovalGate
        stage-id="gnc"
        :payload="gnc.draft"
        page-number="3.7"
        :summary="summaryText"
        :validator="gncCompletionGateValidator"
        :acknowledge-partial="acknowledgePartial"
        :server-sign="signWithQualification"
      />
    </div>
  </section>
</template>
