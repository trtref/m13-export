<script setup lang="ts">
// SPDX-License-Identifier: Apache-2.0
// web/src/components/verify/RunWarningsBanner.vue
/**
 * Sandbox Mode — Run-time warnings banner.
 *
 * Displays the non-blocking advisory list returned by `/api/runs`
 * (`RunResponse.warnings[]`). Each warning is a tagged record with
 * rule + severity + message + details. The banner replaces the
 * pre-R7.34 422 errors that blocked the operator mid-experiment.
 *
 * Why a dedicated component (Rule #13 fail-loud + Rule #23 reusable):
 *   The warnings travel through `useSimStore.lastRunWarnings` and any
 *   page that wants to surface them just mounts this. Mounting in
 *   `SimWizardLayout.vue` puts the banner on every Stage 4 view
 *   (Charts, Map, Cinema, Review) without each page re-importing it.
 *
 * Severity-based styling:
 *   - info  → graphite, neutral border (educational, no design concern)
 *   - warn  → amber (Rule #18 / #32 advisory, run proceeded)
 *   - error → red (severe; in default mode still ships in `warnings[]`,
 *             escalated to HTTP 422 only when `strict_physics_check=true`)
 *
 * Each warning row is collapsible (details collapsed by default; the
 * row button toggles). When a rule has a docs entry (`rule-18` →
 * AGENTS.md §Rule #18) a "docs" link is rendered.
 *
 * Determinism (Rule #20): given the same `warnings` prop array the
 * rendered DOM is byte-identical. Internal `expanded` state is a
 * function of operator interaction, not time or RNG.
 *
 * @req SR-DSN-SANDBOX-WARNBAR-005 Rule #13 (loud + visible) Rule #20 Rule #23
 */
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import {
  AlertCircle,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Info,
  X,
} from "lucide-vue-next";
import { useI18n } from "@/i18n/useI18n";
import type { RunWarning, RunWarningSeverity } from "@/api/sim";

const { t } = useI18n();

interface Props {
  warnings: readonly RunWarning[];
  /** Optional title override; defaults to a neutral operator label. */
  title?: string;
  /** Render one collapsed summary card instead of one visible card per warning. */
  summaryCard?: boolean;
  /** Dense summary treatment for embedded tool surfaces. */
  compact?: boolean;
  /** Render a compact annunciator that opens the full payload in a popover. */
  iconPopover?: boolean;
}

const props = defineProps<Props>();

// J-I18N.COMPONENTS wave 13 — the default title flows through `t()`
// (`runWarn.title`); a parent-supplied `title` prop still overrides it
// verbatim (locale-reactive fallback pattern).
const effectiveTitle = computed(() => props.title ?? t("runWarn.title"));

// expanded is a plain Set kept reactive via Vue 3's collection proxy.
// Rule #20: reassigning to `new Set(prev)` after every mutation forces
// reactivity even when running against jsdom where the proxy semantics
// can be flaky; the cost is O(n) per toggle where n is the modal
// expansion count (always small).
const expanded = ref<Set<number>>(new Set());
const summaryExpanded = ref<boolean>(false);
const popoverOpen = ref<boolean>(false);
const popoverRoot = ref<HTMLElement | null>(null);
const popoverTrigger = ref<HTMLButtonElement | null>(null);

const POPOVER_PANEL_ID = "run-warnings-popover-panel";

function toggle(idx: number) {
  const next = new Set(expanded.value);
  if (next.has(idx)) next.delete(idx);
  else next.add(idx);
  expanded.value = next;
}

function isExpanded(idx: number): boolean {
  return expanded.value.has(idx);
}

function toggleSummary() {
  summaryExpanded.value = !summaryExpanded.value;
}

function togglePopover() {
  popoverOpen.value = !popoverOpen.value;
}

function closePopover(restoreFocus = false) {
  if (!popoverOpen.value) return;
  popoverOpen.value = false;
  if (restoreFocus) popoverTrigger.value?.focus();
}

function onDocumentClick(event: MouseEvent) {
  if (!props.iconPopover || !popoverOpen.value) return;
  const target = event.target;
  if (target instanceof Node && !popoverRoot.value?.contains(target)) {
    closePopover();
  }
}

function onDocumentKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && props.iconPopover && popoverOpen.value) {
    event.preventDefault();
    closePopover(true);
  }
}

onMounted(() => {
  document.addEventListener("click", onDocumentClick);
  document.addEventListener("keydown", onDocumentKeydown);
});

onUnmounted(() => {
  document.removeEventListener("click", onDocumentClick);
  document.removeEventListener("keydown", onDocumentKeydown);
});

watch(
  () => props.warnings.length,
  (warningCount) => {
    if (warningCount === 0) popoverOpen.value = false;
  },
);

const grouped = computed(() => {
  const bySeverity: Record<RunWarningSeverity, RunWarning[]> = {
    error: [],
    warn: [],
    info: [],
  };
  for (const w of props.warnings) {
    bySeverity[w.severity].push(w);
  }
  return bySeverity;
});

const counts = computed(() => ({
  error: grouped.value.error.length,
  warn: grouped.value.warn.length,
  info: grouped.value.info.length,
}));

const hasAny = computed(() => props.warnings.length > 0);
const highestSeverity = computed<RunWarningSeverity>(() => {
  if (counts.value.error > 0) return "error";
  if (counts.value.warn > 0) return "warn";
  return "info";
});

/**
 * Per-rule docs links. Single source of truth: AGENTS.md anchors.
 * Adding a new rule emitter on the backend → add an entry here
 * (Rule #24 extensibility — registry of one). Unknown rules render
 * without a docs link (the operator still sees the message).
 */
const RULE_DOCS: Record<string, { label: string; url: string }> = {
  "rule-18": {
    label: "Rule #18 — Physics-Architecture Coupling",
    url: "/docs/AGENTS.md#rule-18",
  },
  "rule-18-nav": {
    label: "Rule #18 — Estimator ↔ Flight-Regime Coupling",
    url: "/docs/AGENTS.md#rule-18",
  },
  "rule-32": {
    label: "Rule #32 — Physical Envelope Validation",
    url: "/docs/AGENTS.md#rule-32",
  },
  // J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE — Phase 5 closure.
  // Rule #98 (Catalog Field Reach) catalog-reference CEP drift surfaced
  // via the new `MonteCarloResponse.warnings` field. The collector
  // `_warnings.collect_validation_cep_drift_warnings` compares the
  // measured CEP against the catalog `validation.reference_cep_m` (the
  // published spec CEP with a `reference_source` citation per Rule #19)
  // and escalates by ratio (warn @ 1.5x / error @ 2.5x / error-critical
  // @ 4.0x). The banner mounts inside `GncMonteCarloPanel.vue` next to
  // the CEP KPI grid (Rule #88 disclosure proximity — inline, not in
  // a separate banner above the page).
  "rule-98-validation-cep-drift": {
    label: "Rule #98 — Catalog Reference CEP Drift",
    url: "/docs/AGENTS.md#rule-98",
  },
};

function severityIcon(s: RunWarningSeverity) {
  if (s === "error") return AlertCircle;
  if (s === "warn") return AlertTriangle;
  return Info;
}

/**
 * Severity → Tailwind class string. Follows JIHAD palette tokens
 * (`text-danger`, `text-warning`) seen in `Page45Review.vue` so the
 * banner reads as one with the rest of Stage 4.
 */
function severityClass(s: RunWarningSeverity): string {
  if (s === "error") {
    return "border-danger/40 bg-danger/[0.06] text-danger";
  }
  if (s === "warn") {
    return "border-warning/40 bg-warning/[0.06] text-warning";
  }
  return "border-line bg-graphite-surface/40 text-text-secondary";
}

function annunciatorClass(s: RunWarningSeverity): string {
  if (s === "error") {
    return "border-danger/60 bg-danger/10 text-danger hover:bg-danger/20 focus-visible:ring-danger/60";
  }
  if (s === "warn") {
    return "border-warning/60 bg-warning/10 text-warning hover:bg-warning/20 focus-visible:ring-warning/60";
  }
  return "border-line bg-graphite-surface/80 text-text-secondary hover:border-text-muted hover:text-text-primary focus-visible:ring-text-muted/60";
}

function severityLabel(s: RunWarningSeverity): string {
  if (s === "error") return "ERROR";
  if (s === "warn") return "WARN";
  return "INFO";
}

interface DetailEntry {
  key: string;
  value: string;
}

/**
 * Render `payload` into a list of {key, value} rows. Strings pass
 * through; everything else is JSON-stringified with 2-space indent
 * so nested objects (e.g. `applicable_classifications: [...]`) stay
 * readable. Rule #25 — payload keys already carry unit suffix where
 * applicable (mass_kg, mach, alpha_deg, …); we preserve them verbatim.
 */
function detailEntries(w: RunWarning): DetailEntry[] {
  return Object.entries(w.details).map(([k, v]) => ({
    key: k,
    value: typeof v === "string" ? v : JSON.stringify(v, null, 2),
  }));
}
</script>

<template>
  <section
    v-if="hasAny"
    ref="popoverRoot"
    :aria-label="effectiveTitle"
    role="region"
    :class="
      iconPopover
        ? 'relative inline-flex'
        : summaryCard
        ? props.compact
          ? [
              'inline-block max-w-full rounded border px-2 py-1 text-3xs',
              severityClass(highestSeverity),
            ]
          : [
              'rounded-md border px-3 py-2 text-2xs',
              severityClass(highestSeverity),
            ]
        : 'space-y-2'
    "
    data-testid="run-warnings-banner"
  >
    <template v-if="iconPopover">
      <button
        ref="popoverTrigger"
        type="button"
        :class="[
          'relative grid h-8 w-8 shrink-0 place-items-center rounded border shadow-lg shadow-black/20 transition duration-150 hover:-translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-offset-graphite',
          annunciatorClass(highestSeverity),
        ]"
        :aria-label="`${effectiveTitle}: ${t('runWarn.summary', { n: warnings.length })}`"
        :aria-expanded="popoverOpen"
        :aria-controls="POPOVER_PANEL_ID"
        aria-haspopup="dialog"
        data-testid="run-warnings-popover-trigger"
        @click="togglePopover"
      >
        <component
          :is="severityIcon(highestSeverity)"
          :size="16"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <span
          class="absolute -end-1.5 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full border border-graphite bg-current px-1 font-mono text-[9px] font-semibold leading-none shadow-sm"
          data-testid="run-warnings-popover-total"
        >
          <span class="text-graphite">{{ warnings.length }}</span>
        </span>
      </button>

      <div
        v-if="popoverOpen"
        :id="POPOVER_PANEL_ID"
        role="dialog"
        aria-modal="false"
        :aria-label="effectiveTitle"
        class="absolute end-0 top-full z-[60] mt-2 max-h-[60vh] w-[min(40rem,calc(100vw-2rem))] overflow-y-auto rounded-md border border-line bg-graphite/95 text-text-secondary shadow-elevated backdrop-blur-xl"
        data-testid="run-warnings-popover-panel"
      >
        <header
          class="sticky top-0 z-10 flex items-center justify-between gap-4 border-b border-line bg-graphite/95 px-3 py-2.5 backdrop-blur-xl"
        >
          <div class="min-w-0">
            <h3
              class="truncate text-2xs font-medium uppercase tracking-[0.12em] text-text-primary"
            >
              {{ effectiveTitle }}
            </h3>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-[10px]">
              <span
                v-if="counts.error > 0"
                class="text-danger"
                data-testid="run-warnings-count-error"
                >{{ t("runWarn.errorCount", { n: counts.error }) }}</span
              >
              <span
                v-if="counts.warn > 0"
                class="text-warning"
                data-testid="run-warnings-count-warn"
                >{{ t("runWarn.warnCount", { n: counts.warn }) }}</span
              >
              <span
                v-if="counts.info > 0"
                class="text-text-muted"
                data-testid="run-warnings-count-info"
                >{{ t("runWarn.infoCount", { n: counts.info }) }}</span
              >
            </div>
          </div>
          <button
            type="button"
            class="grid h-7 w-7 shrink-0 place-items-center rounded border border-line text-text-muted transition hover:border-text-muted hover:bg-white/[0.04] hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
            :aria-label="t('common.close')"
            data-testid="run-warnings-popover-close"
            @click="closePopover(true)"
          >
            <X :size="14" :stroke-width="1.6" aria-hidden="true" />
          </button>
        </header>

        <ul class="space-y-2 p-2.5">
          <li
            v-for="(w, idx) in warnings"
            :key="`${w.rule}-${idx}`"
            :class="[
              'rounded border px-3 py-2.5 text-2xs',
              severityClass(w.severity),
            ]"
            :data-testid="`run-warning-${idx}`"
            :data-rule="w.rule"
            :data-severity="w.severity"
          >
            <div class="flex items-start gap-2">
              <component
                :is="severityIcon(w.severity)"
                :size="14"
                :stroke-width="1.7"
                class="mt-0.5 shrink-0"
                aria-hidden="true"
              />
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span
                    class="font-mono text-[10px] uppercase tracking-wide opacity-80"
                  >
                    {{ w.rule }}
                  </span>
                  <span class="opacity-50" aria-hidden="true">·</span>
                  <span class="text-[10px] uppercase tracking-wide opacity-80">
                    {{ severityLabel(w.severity) }}
                  </span>
                </div>
                <p class="mt-1 leading-snug" data-testid="run-warning-message">
                  {{ w.message }}
                </p>
              </div>
            </div>
            <dl
              v-if="detailEntries(w).length > 0"
              class="mt-2 space-y-1 border-t border-current/20 pt-2 text-[10px]"
              data-testid="run-warning-details-list"
            >
              <div
                v-for="entry in detailEntries(w)"
                :key="entry.key"
                class="flex gap-2"
              >
                <dt class="shrink-0 font-mono text-text-muted">
                  {{ entry.key }}:
                </dt>
                <dd class="min-w-0 break-words font-mono whitespace-pre-wrap">
                  {{ entry.value }}
                </dd>
              </div>
            </dl>
            <a
              v-if="RULE_DOCS[w.rule]"
              :href="RULE_DOCS[w.rule].url"
              target="_blank"
              rel="noopener noreferrer"
              class="mt-2 inline-flex items-center gap-1 text-[10px] underline opacity-90 hover:no-underline hover:opacity-100"
              :data-testid="`run-warning-${idx}-docs-link`"
            >
              {{ RULE_DOCS[w.rule].label }}
              <ExternalLink :size="10" :stroke-width="1.6" aria-hidden="true" />
            </a>
          </li>
        </ul>
      </div>
    </template>
    <template v-else-if="summaryCard">
      <button
        type="button"
        :class="
          props.compact
            ? 'flex max-w-full items-center gap-1.5 text-left'
            : 'flex w-full items-start gap-2 text-left'
        "
        :aria-expanded="summaryExpanded"
        aria-controls="run-warnings-summary-details"
        data-testid="run-warnings-summary-toggle"
        @click="toggleSummary"
      >
        <component
          :is="severityIcon(highestSeverity)"
          :size="props.compact ? 11 : 14"
          :stroke-width="1.6"
          :class="props.compact ? 'shrink-0' : 'mt-0.5 shrink-0'"
          aria-hidden="true"
        />
        <div class="min-w-0 flex-1">
          <div
            :class="
              props.compact
                ? 'flex items-center gap-1.5 whitespace-nowrap'
                : 'flex flex-wrap items-center gap-x-2 gap-y-1'
            "
          >
            <h3
              :class="
                props.compact
                  ? 'text-[10px] font-medium uppercase tracking-wide opacity-80'
                  : 'text-[10px] font-medium uppercase tracking-wide opacity-80'
              "
            >
              {{ effectiveTitle }}
            </h3>
            <span
              v-if="counts.error > 0"
              class="text-danger"
              data-testid="run-warnings-count-error"
              >{{ t("runWarn.errorCount", { n: counts.error }) }}</span
            >
            <span
              v-if="counts.warn > 0"
              class="text-warning"
              data-testid="run-warnings-count-warn"
              >{{ t("runWarn.warnCount", { n: counts.warn }) }}</span
            >
            <span
              v-if="counts.info > 0"
              class="opacity-75"
              data-testid="run-warnings-count-info"
              >{{ t("runWarn.infoCount", { n: counts.info }) }}</span
            >
          </div>
          <p
            :class="props.compact ? 'sr-only' : 'mt-1 leading-snug opacity-90'"
            data-testid="run-warnings-summary-message"
          >
            {{ t("runWarn.summary", { n: warnings.length }) }}
          </p>
        </div>
        <span class="sr-only">
          {{
            summaryExpanded
              ? t("runWarn.hideDetails")
              : t("runWarn.showDetails")
          }}
        </span>
        <component
          :is="summaryExpanded ? ChevronDown : ChevronRight"
          :size="props.compact ? 11 : 14"
          :stroke-width="1.6"
          :class="props.compact ? 'shrink-0' : 'mt-0.5 shrink-0'"
          aria-hidden="true"
        />
      </button>
      <div
        v-if="summaryExpanded"
        id="run-warnings-summary-details"
        :class="
          props.compact
            ? 'mt-1 w-[min(34rem,calc(100vw-8rem))] border-t border-current/20 pt-1.5'
            : 'mt-2 border-t border-current/20 pt-2'
        "
        data-testid="run-warnings-summary-details"
      >
        <ul :class="props.compact ? 'space-y-2' : 'space-y-3'">
          <li
            v-for="(w, idx) in warnings"
            :key="`${w.rule}-${idx}`"
            :class="props.compact ? 'space-y-1.5' : 'space-y-2'"
            :data-testid="`run-warning-${idx}`"
            :data-rule="w.rule"
            :data-severity="w.severity"
          >
            <div class="flex items-start gap-2">
              <component
                :is="severityIcon(w.severity)"
                :size="13"
                :stroke-width="1.6"
                class="mt-0.5 shrink-0"
                aria-hidden="true"
              />
              <div class="min-w-0">
                <div class="flex items-center gap-1.5">
                  <span
                    class="font-mono text-[10px] uppercase tracking-wide opacity-80"
                  >
                    {{ w.rule }}
                  </span>
                  <span class="opacity-50" aria-hidden="true">·</span>
                  <span class="text-[10px] uppercase tracking-wide opacity-80">
                    {{ severityLabel(w.severity) }}
                  </span>
                </div>
                <div
                  class="mt-1 leading-snug"
                  data-testid="run-warning-message"
                >
                  {{ w.message }}
                </div>
              </div>
            </div>
            <dl
              v-if="detailEntries(w).length > 0"
              class="ml-5 space-y-1 text-[10px]"
              data-testid="run-warning-details-list"
            >
              <div
                v-for="entry in detailEntries(w)"
                :key="entry.key"
                class="flex gap-2"
              >
                <dt class="shrink-0 font-mono text-text-muted">
                  {{ entry.key }}:
                </dt>
                <dd class="min-w-0 break-words font-mono whitespace-pre-wrap">
                  {{ entry.value }}
                </dd>
              </div>
            </dl>
            <a
              v-if="RULE_DOCS[w.rule]"
              :href="RULE_DOCS[w.rule].url"
              target="_blank"
              rel="noopener noreferrer"
              class="ml-5 inline-flex items-center gap-1 text-[10px] underline opacity-90 hover:no-underline hover:opacity-100"
              :data-testid="`run-warning-${idx}-docs-link`"
            >
              {{ RULE_DOCS[w.rule].label }}
              <ExternalLink :size="10" :stroke-width="1.6" aria-hidden="true" />
            </a>
          </li>
        </ul>
      </div>
    </template>
    <template v-else>
      <header class="flex items-center justify-between">
        <h3
          class="text-2xs font-medium uppercase tracking-wide text-text-muted"
        >
          {{ effectiveTitle }}
        </h3>
        <div class="flex items-center gap-2 text-2xs">
          <span
            v-if="counts.error > 0"
            class="text-danger"
            data-testid="run-warnings-count-error"
            >{{ t("runWarn.errorCount", { n: counts.error }) }}</span
          >
          <span
            v-if="counts.warn > 0"
            class="text-warning"
            data-testid="run-warnings-count-warn"
            >{{ t("runWarn.warnCount", { n: counts.warn }) }}</span
          >
          <span
            v-if="counts.info > 0"
            class="text-text-muted"
            data-testid="run-warnings-count-info"
            >{{ t("runWarn.infoCount", { n: counts.info }) }}</span
          >
        </div>
      </header>
      <ul class="space-y-2">
        <li
          v-for="(w, idx) in warnings"
          :key="`${w.rule}-${idx}`"
          :class="[
            'rounded-md border px-3 py-2 text-2xs',
            severityClass(w.severity),
          ]"
          :data-testid="`run-warning-${idx}`"
          :data-rule="w.rule"
          :data-severity="w.severity"
        >
          <button
            type="button"
            class="flex w-full items-start gap-2 text-left"
            :aria-expanded="isExpanded(idx)"
            :aria-controls="`run-warning-${idx}-details`"
            :data-testid="`run-warning-${idx}-toggle`"
            @click="toggle(idx)"
          >
            <component
              :is="severityIcon(w.severity)"
              :size="14"
              :stroke-width="1.6"
              class="mt-0.5 shrink-0"
              aria-hidden="true"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5">
                <span
                  class="font-mono text-[10px] uppercase tracking-wide opacity-80"
                >
                  {{ w.rule }}
                </span>
                <span class="opacity-50" aria-hidden="true">·</span>
                <span class="text-[10px] uppercase tracking-wide opacity-80">
                  {{ severityLabel(w.severity) }}
                </span>
              </div>
              <div class="mt-1 leading-snug" data-testid="run-warning-message">
                {{ w.message }}
              </div>
            </div>
            <component
              :is="isExpanded(idx) ? ChevronDown : ChevronRight"
              :size="14"
              :stroke-width="1.6"
              class="mt-0.5 shrink-0"
              aria-hidden="true"
            />
          </button>
          <div
            v-if="isExpanded(idx)"
            :id="`run-warning-${idx}-details`"
            class="mt-2 space-y-2 border-t border-current/20 pt-2"
            :data-testid="`run-warning-${idx}-details`"
          >
            <dl
              v-if="detailEntries(w).length > 0"
              class="space-y-1 text-[10px]"
              data-testid="run-warning-details-list"
            >
              <div
                v-for="entry in detailEntries(w)"
                :key="entry.key"
                class="flex gap-2"
              >
                <dt class="shrink-0 font-mono text-text-muted">
                  {{ entry.key }}:
                </dt>
                <dd class="min-w-0 break-words font-mono whitespace-pre-wrap">
                  {{ entry.value }}
                </dd>
              </div>
            </dl>
            <a
              v-if="RULE_DOCS[w.rule]"
              :href="RULE_DOCS[w.rule].url"
              target="_blank"
              rel="noopener noreferrer"
              class="inline-flex items-center gap-1 text-[10px] underline opacity-90 hover:no-underline hover:opacity-100"
              :data-testid="`run-warning-${idx}-docs-link`"
            >
              {{ RULE_DOCS[w.rule].label }}
              <ExternalLink :size="10" :stroke-width="1.6" aria-hidden="true" />
            </a>
          </div>
        </li>
      </ul>
    </template>
  </section>
</template>
