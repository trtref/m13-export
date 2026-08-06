<script setup lang="ts">
/**
 * Generic suite-runner page reused by Stage 5.1-5.4.
 *
 * Phase 13 J-13.4: all four suites now run through the real
 * ``POST /api/verify/run`` orchestrator. The page reads its target
 * ``SuiteId`` from the route, fires ``verify.runSuite(id)`` on click,
 * and renders the per-suite verdict + backend-supplied metrics/issues
 * as they stream in on the WebSocket.
 */
import { computed } from "vue";
import { useRoute } from "vue-router";
import {
  Play,
  Loader2,
  RotateCw,
  Check,
  X,
  Hourglass,
  AlertTriangle,
  Info,
  Archive,
} from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import { t } from "@/i18n/useI18n";
import { useVerifyStore } from "@/stores/useVerifyStore";
import { VERIFY_PAGE_BY_SLUG, VERIFY_PAGES } from "@/types/verify";
import {
  issueSeverityLabel,
  presentVerifyIssue,
  suiteStatusPresentation,
} from "@/lib/verify-presentation";

const route = useRoute();
const verify = useVerifyStore();

const slug = computed(
  () => (route.meta?.wizardSlug as string | undefined) ?? "",
);

const meta = computed(() => {
  return slug.value ? VERIFY_PAGE_BY_SLUG[slug.value] : null;
});

const pageTitle = computed(() => (meta.value ? t(meta.value.titleKey) : ""));
const pageHint = computed(() => (meta.value ? t(meta.value.hintKey) : ""));

const suite = computed(() => {
  if (!meta.value || !meta.value.suiteId) return null;
  return verify.draft.suites[meta.value.suiteId];
});

const isRunning = computed(() => suite.value?.status === "running");
const hasPass = computed(() => suite.value?.status === "pass");
const hasFail = computed(
  () => suite.value?.status === "fail" || suite.value?.status === "error",
);
const hasSkip = computed(() => suite.value?.status === "skip");

const verdictTone = computed(() => {
  const presentation = suiteStatusPresentation(suite.value?.status ?? "idle");
  const icons = {
    check: Check,
    x: X,
    loader: Loader2,
    info: Info,
    alert: AlertTriangle,
    hourglass: Hourglass,
  };
  const tones = {
    success: "text-success",
    danger: "text-danger",
    accent: "text-accent",
    warning: "text-warning",
    muted: "text-text-muted",
  };
  return {
    Icon: icons[presentation.icon],
    label: presentation.label,
    cls: `${tones[presentation.tone]}${presentation.spinning ? " animate-spin" : ""}`,
  };
});

const canRun = computed(
  () =>
    !verify.runInFlight &&
    !verify.archivingCompletedJobs &&
    !isRunning.value &&
    !!meta.value?.suiteId,
);

async function run() {
  if (!meta.value?.suiteId || !canRun.value) return;
  await verify.runSuite(meta.value.suiteId);
}

// Pretty-printable list of (key, value) metrics. Strips internal knobs
// ('stub', 'configured') that add noise without surfacing physics.
const metricEntries = computed(() => {
  const m = suite.value?.metrics ?? {};
  const hidden = new Set(["stub", "configured"]);
  return Object.entries(m)
    .filter(([k]) => !hidden.has(k))
    .map(([k, v]) => ({ key: k, value: formatMetric(v) }));
});

function formatMetric(v: unknown): string {
  if (typeof v === "number") {
    if (!Number.isFinite(v)) return String(v);
    if (Math.abs(v) >= 1e4 || (v !== 0 && Math.abs(v) < 1e-3)) {
      return v.toExponential(3);
    }
    return Number.isInteger(v) ? String(v) : v.toFixed(4);
  }
  if (typeof v === "boolean" || typeof v === "string") return String(v);
  if (v === null || v === undefined) return "—";
  try {
    const s = JSON.stringify(v);
    return s.length > 80 ? `${s.slice(0, 77)}…` : s;
  } catch {
    return String(v);
  }
}

// Allow continuing even on FAIL — the operator might want to navigate
// to Review to see the consolidated verdict and retry from there.
// SKIP is also a valid "moved forward" state (e.g. sanitizer not
// configured).
const canContinue = computed(
  () => hasPass.value || hasFail.value || hasSkip.value,
);
</script>

<template>
  <div v-if="meta && suite" class="min-w-0 space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: meta.number }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ pageTitle }}.
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ pageHint }}
      </p>
    </header>

    <!-- ── Verdict ───────────────────────────────────────────── -->
    <section class="rounded-lg border border-line bg-graphite-surface/30 p-5">
      <div class="flex items-baseline justify-between">
        <span class="text-2xs text-text-muted">{{
          t("suiteRunnerBody.result")
        }}</span>
        <span class="flex items-center gap-2 text-2xs" :class="verdictTone.cls">
          <component :is="verdictTone.Icon" :size="12" :stroke-width="2" />
          <span>{{ verdictTone.label }}</span>
        </span>
      </div>

      <div
        v-if="hasPass || hasFail"
        class="mt-5 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4"
      >
        <div>
          <div class="text-2xs text-text-muted">
            {{ t("suiteRunnerBody.tests") }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums text-text-primary"
          >
            {{ suite.passed
            }}<span class="text-text-muted">/{{ suite.total }}</span>
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t("suiteRunnerBody.failures") }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="suite.failed > 0 ? 'text-danger' : 'text-text-primary'"
          >
            {{ suite.failed }}
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t("suiteRunnerBody.skipped") }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="suite.skipped > 0 ? 'text-warning' : 'text-text-primary'"
          >
            {{ suite.skipped }}
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t("suiteRunnerBody.duration") }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums text-text-primary"
          >
            {{ suite.durationSec
            }}<span class="text-sm text-text-muted">s</span>
        </div>
        </div>
        <details
          v-if="suite.note"
          class="col-span-2 text-2xs leading-relaxed text-text-secondary sm:col-span-4"
        >
          <summary class="cursor-pointer">
            {{ t("stage5.technicalDetail") }}
          </summary>
          <code
            class="mt-2 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono"
            dir="auto"
            >{{ suite.note }}</code
          >
        </details>
      </div>
    </section>

    <!-- ── Metrics panel (shown once a run has finished) ────────── -->
    <section
      v-if="(hasPass || hasFail || hasSkip) && metricEntries.length > 0"
      class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-3"
    >
      <div class="flex items-baseline justify-between">
        <span class="text-2xs text-text-muted">
          {{ t("suiteRunnerBody.backendMetrics") }}
        </span>
        <span v-if="suite?.jobId" class="font-mono text-3xs text-text-muted">
          {{ t("suiteRunnerBody.job") }} · {{ suite.jobId.slice(0, 8) }}…
        </span>
      </div>
      <dl class="grid min-w-0 grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2">
        <template v-for="m in metricEntries" :key="m.key">
          <dt class="min-w-0 break-all font-mono text-3xs text-text-muted">
            {{ m.key }}
          </dt>
          <dd
            class="min-w-0 break-all font-mono text-3xs tabular-nums text-text-secondary"
          >
            {{ m.value }}
          </dd>
        </template>
      </dl>
    </section>

    <!-- ── Issues panel (FAIL or SKIP with info) ─────────────────── -->
    <section
      v-if="suite.issues && suite.issues.length > 0"
      class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-3"
    >
      <div class="text-2xs text-text-muted">
        {{ t("suiteRunnerBody.findings") }}
      </div>
      <ul class="space-y-2">
        <li
          v-for="(issue, i) in suite.issues"
          :key="i"
          class="rounded-md border px-3 py-2"
          :class="
            issue.severity === 'error'
              ? 'border-danger/40 bg-danger/[0.06]'
              : issue.severity === 'warning'
                ? 'border-warning/40 bg-warning/[0.06]'
                : 'border-line bg-graphite-surface/30'
          "
        >
          <div
            class="flex min-w-0 flex-wrap items-baseline justify-between gap-2"
          >
            <span
              class="text-2xs tracking-wider"
              :class="
                issue.severity === 'error'
                  ? 'text-danger'
                  : issue.severity === 'warning'
                    ? 'text-warning'
                    : 'text-text-secondary'
              "
            >
              {{ issueSeverityLabel(issue.severity) }} · {{ issue.code }}
            </span>
            <span
              v-if="issue.artifact"
              class="max-w-full break-all font-mono text-3xs text-text-muted"
            >
              {{ issue.artifact }}
            </span>
          </div>
          <p class="mt-1 text-2xs leading-relaxed text-text-secondary">
            {{ presentVerifyIssue(issue).summary }}
          </p>
          <details
            v-if="presentVerifyIssue(issue).technicalDetail"
            class="mt-2 text-3xs text-text-muted"
          >
            <summary class="cursor-pointer">
              {{ t("stage5.technicalDetail") }}
            </summary>
            <pre
              class="mt-2 max-w-full overflow-auto whitespace-pre-wrap break-words rounded bg-graphite-deeper p-2 font-mono"
              dir="auto"
              >{{ presentVerifyIssue(issue).technicalDetail }}</pre
            >
          </details>
        </li>
      </ul>
    </section>

    <!-- ── Trigger ─────────────────────────────────── -->
    <section class="border-t border-line pt-6">
      <button
        class="group inline-flex items-center gap-2.5 rounded-full bg-accent px-7 py-3 text-sm font-medium tracking-tight text-graphite-deeper shadow-[0_4px_18px_rgba(79,184,214,0.18)] transition-shadow duration-300 ease-aerospace hover:shadow-[0_8px_28px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none"
        :disabled="!canRun"
        data-testid="suite-runner-button"
        @click="run"
      >
        <Loader2
          v-if="isRunning"
          :size="14"
          :stroke-width="1.8"
          class="animate-spin"
        />
        <RotateCw
          v-else-if="hasPass || hasFail || hasSkip"
          :size="14"
          :stroke-width="1.8"
        />
        <Play v-else :size="14" :stroke-width="1.8" />
        <span>
          {{
            isRunning
              ? t("suiteRunnerBody.running")
              : hasPass || hasFail || hasSkip
                ? t("suiteRunnerBody.rerunSuite")
                : t("suiteRunnerBody.runSuite")
          }}
        </span>
      </button>
      <p class="mt-3 text-2xs leading-relaxed text-text-muted">
        {{ t("suiteRunnerBody.orchestratorPre") }}
        <code>POST /api/verify/run</code>
        {{ t("suiteRunnerBody.orchestratorMid") }}
        <code>{{ meta?.suiteId }}</code
        >{{ t("suiteRunnerBody.orchestratorPost") }}
        <code>WS /api/verify/jobs/&#123;id&#125;/stream</code>.
      </p>
      <p
        v-if="verify.lastError"
        class="mt-2 min-w-0 rounded-md border border-danger/30 bg-danger/[0.06] p-2 text-3xs text-danger"
        role="alert"
        aria-live="assertive"
      >
        <span>{{ t("stage5.serverError") }}</span>
        <code
          class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono text-text-secondary"
          dir="auto"
          >{{ verify.lastError }}</code
        >
      </p>
      <div
        v-if="verify.retainedCapacityReached"
        class="mt-3 rounded-md border border-warning/30 bg-warning/[0.05] p-3"
        data-testid="verify-retention-recovery"
      >
        <p class="text-2xs leading-relaxed text-text-secondary">
          {{ t("suiteRunnerBody.archiveCompletedHint") }}
        </p>
        <button
          class="mt-3 inline-flex items-center gap-2 rounded-full border border-warning/40 px-4 py-2 text-2xs text-warning transition-colors hover:bg-warning/10 disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="verify.archivingCompletedJobs"
          data-testid="archive-completed-verify-jobs"
          @click="verify.archiveCompletedJobs"
        >
          <Loader2
            v-if="verify.archivingCompletedJobs"
            :size="13"
            class="animate-spin"
          />
          <Archive v-else :size="13" />
          {{
            verify.archivingCompletedJobs
              ? t("suiteRunnerBody.archivingCompleted")
              : t("suiteRunnerBody.archiveCompleted")
          }}
        </button>
      </div>
      <p
        v-if="verify.archiveCompletedJobsSucceeded"
        class="mt-3 rounded-md border border-success/30 bg-success/[0.05] p-3 text-2xs text-success"
        role="status"
        aria-live="polite"
      >
        {{ t("suiteRunnerBody.archiveCompletedSuccess") }}
      </p>
    </section>

    <WizardFooter :pages="VERIFY_PAGES" :can-continue="canContinue" />
  </div>
</template>
