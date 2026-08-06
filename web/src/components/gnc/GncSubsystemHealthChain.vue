<script setup lang="ts">
/**
 * Conservative causal diagnosis over the backend-owned subsystem report.
 * `causal_role` controls grouping: candidates are never promoted to confirmed
 * causes, symptoms remain downstream effects, and not-isolated findings stay
 * explicitly unisolated. Raw backend prose/provenance lives in disclosure.
 *
 * @req Rule #36 Rule #56 Rule #88 Rule #94 Rule #102 Rule #114
 */
import { computed } from "vue";

import { t, useLocale } from "@/i18n/useI18n";
import { pluralKey } from "@/i18n/plural";
import type {
  SubsystemHealthReportLite,
  SubsystemNodeHealthLite,
} from "@/lib/mock-telemetry";

const props = withDefaults(
  defineProps<{
    report?: SubsystemHealthReportLite | null;
    compact?: boolean;
    /**
     * Time the shared chart cursor currently holds. A finding whose onset
     * matches it is marked as the instant every chart is showing, so the rail
     * and the plots never disagree about "where are we?" (Rule #73).
     */
    cursorTimeS?: number | null;
  }>(),
  { report: null, compact: false, cursorTimeS: null },
);

const emit = defineEmits<{
  (event: "showEvidence", node: SubsystemNodeHealthLite): void;
  /**
   * Onset activated. The parent pins the linked cursor at this instant so
   * every chart draws a mark there. Deliberately distinct from `showEvidence`:
   * this places the cursor WITHOUT navigating away, so the operator can walk
   * the causal chain in place and watch all charts move together.
   */
  (
    event: "pinTime",
    payload: { timeS: number; node: SubsystemNodeHealthLite },
  ): void;
}>();
const locale = useLocale();

const nodes = computed<readonly SubsystemNodeHealthLite[]>(
  () => props.report?.nodes ?? [],
);
const openLoop = computed(
  () => props.report?.source === "no_closed_loop_trace",
);
const abnormal = (node: SubsystemNodeHealthLite): boolean =>
  node.status !== "ok" && node.status !== "unavailable";
const hasOnset = (node: SubsystemNodeHealthLite): boolean =>
  node.sample_time_s != null && Number.isFinite(node.sample_time_s);

/**
 * Exact equality is correct here: both sides originate from the same published
 * `sample_time_s`, so a pinned cursor set FROM a finding reproduces its value
 * bit-for-bit. No epsilon — an epsilon would light up a neighbouring finding
 * that the operator did not select (Rule #20).
 */
const onsetIsCursor = (node: SubsystemNodeHealthLite): boolean =>
  hasOnset(node) &&
  props.cursorTimeS !== null &&
  Number.isFinite(props.cursorTimeS) &&
  props.cursorTimeS === node.sample_time_s;

function activateOnset(node: SubsystemNodeHealthLite): void {
  if (!hasOnset(node)) return;
  emit("pinTime", { timeS: node.sample_time_s as number, node });
}

function onsetLabel(node: SubsystemNodeHealthLite): string {
  return t("gncLiveLab.subsystemHealth.atTime", {
    time: (node.sample_time_s as number).toFixed(3),
  });
}

function onsetActionLabel(node: SubsystemNodeHealthLite): string {
  return t("gncLiveLab.subsystemHealth.pinOnsetAria", {
    subsystem: subsystemLabel(node),
    time: (node.sample_time_s as number).toFixed(3),
  });
}
const confirmedCauses = computed(() =>
  nodes.value.filter(
    (node) => abnormal(node) && node.causal_role === "confirmed_cause",
  ),
);
const candidateCauses = computed(() =>
  nodes.value.filter(
    (node) => abnormal(node) && node.causal_role === "candidate_cause",
  ),
);
const downstreamEffects = computed(() =>
  nodes.value.filter(
    (node) => abnormal(node) && node.causal_role === "symptom",
  ),
);
const unisolatedFindings = computed(() =>
  nodes.value.filter(
    (node) => abnormal(node) && node.causal_role === "not_isolated",
  ),
);
const clearNodes = computed(() =>
  nodes.value.filter((node) => node.status === "ok"),
);
const unavailableNodes = computed(() =>
  nodes.value.filter((node) => node.status === "unavailable"),
);
const findingGroups = computed(() =>
  [
    { key: "confirmed", nodes: confirmedCauses.value },
    { key: "candidate", nodes: candidateCauses.value },
    { key: "effects", nodes: downstreamEffects.value },
    { key: "unisolated", nodes: unisolatedFindings.value },
  ].filter((group) => group.nodes.length > 0),
);

const STATUS_GLYPH: Record<SubsystemNodeHealthLite["status"], string> = {
  ok: "✓",
  degraded: "▲",
  warning: "!",
  failed: "✕",
  inhibited: "⊘",
  unavailable: "—",
};
const STATUS_CLASS: Record<SubsystemNodeHealthLite["status"], string> = {
  ok: "border-emerald-500/45 text-emerald-300",
  degraded: "border-orange-400/50 text-orange-300",
  warning: "border-amber-400/50 text-amber-300",
  failed: "border-danger/55 text-danger",
  inhibited: "border-sky-400/50 text-sky-300",
  unavailable: "border-line/50 text-text-muted",
};

function subsystemLabel(node: SubsystemNodeHealthLite): string {
  return t(`gncLiveLab.subsystemHealth.subsystem.${node.subsystem}`);
}
function statusLabel(node: SubsystemNodeHealthLite): string {
  return t(`gncLiveLab.subsystemHealth.status.${node.status}`);
}
function causalRoleLabel(node: SubsystemNodeHealthLite): string {
  return t(`gncLiveLab.subsystemHealth.causalRole.${node.causal_role}`);
}
function findingSummary(node: SubsystemNodeHealthLite): string {
  const key = `gncLiveLab.subsystemHealth.summary.${node.reason_code}`;
  const localized = t(key);
  return localized === key
    ? t("gncLiveLab.subsystemHealth.summaryFallback", {
        subsystem: subsystemLabel(node),
        status: statusLabel(node),
      })
    : localized;
}
function groupLabel(key: string): string {
  return t(`gncLiveLab.subsystemHealth.group.${key}`);
}
function sensorLabel(sensor: "gps" | "imu" | "baro" | "mag"): string {
  return t(`gncLiveLab.subsystemHealth.sensor.${sensor}`);
}
function formatEvidenceTime(value: number | null | undefined): string {
  return value != null && Number.isFinite(value) ? value.toFixed(6) : "—";
}
function countPhrase(
  kind: "causes" | "effects" | "unisolated" | "clear",
  count: number,
): string {
  return t(
    pluralKey(`gncLiveLab.subsystemHealth.count.${kind}`, locale.value, count),
    {
      count,
    },
  );
}
function evidenceLabel(node: SubsystemNodeHealthLite): string {
  const onset =
    node.sample_time_s != null && Number.isFinite(node.sample_time_s)
      ? t("gncLiveLab.subsystemHealth.atTime", {
          time: node.sample_time_s.toFixed(3),
        })
      : "";
  return [
    t("gncLiveLab.subsystemHealth.openEvidence"),
    subsystemLabel(node),
    findingSummary(node),
    onset,
  ]
    .filter(Boolean)
    .join(" · ");
}
</script>

<template>
  <section
    :class="[
      'border-y border-line/55 bg-black/10',
      compact ? 'px-2 py-2' : 'py-3',
    ]"
    data-rule94-surface="causal-diagnosis"
    data-testid="gnc-subsystem-health-chain"
    aria-labelledby="gnc-causal-diagnosis-title"
  >
    <header class="flex flex-wrap items-start justify-between gap-2">
      <div class="min-w-0">
        <h4
          id="gnc-causal-diagnosis-title"
          class="font-display text-sm font-medium text-text-primary"
        >
          {{ t("gncLiveLab.subsystemHealth.title") }}
        </h4>
        <p class="mt-0.5 text-xs leading-5 text-text-muted">
          {{ t("gncLiveLab.subsystemHealth.question") }}
        </p>
      </div>
      <dl class="flex shrink-0 gap-3 text-xs tabular-nums">
        <div class="text-amber-300">
          <dt class="sr-only">
            {{ groupLabel("candidate") }}
          </dt>
          <dd data-testid="gnc-subsystem-count-causes">
            {{
              countPhrase(
                "causes",
                confirmedCauses.length + candidateCauses.length,
              )
            }}
          </dd>
        </div>
        <div class="text-orange-300">
          <dt class="sr-only">
            {{ groupLabel("effects") }}
          </dt>
          <dd data-testid="gnc-subsystem-count-effects">
            {{ countPhrase("effects", downstreamEffects.length) }}
          </dd>
        </div>
        <!--
          The tally used to name only causes / effects / clear, so an abnormal
          finding the backend refused to isolate was RENDERED in its own group
          below while appearing in no counter above — the header understated the
          run. Shown only when the group exists, so the common case stays three
          numbers (Rule #36 — the summary must account for what is displayed).
        -->
        <div v-if="unisolatedFindings.length > 0" class="text-text-secondary">
          <dt class="sr-only">
            {{ groupLabel("unisolated") }}
          </dt>
          <dd data-testid="gnc-subsystem-count-unisolated">
            {{ countPhrase("unisolated", unisolatedFindings.length) }}
          </dd>
        </div>
        <div class="text-emerald-300">
          <dt class="sr-only">
            {{ groupLabel("clear") }}
          </dt>
          <dd data-testid="gnc-subsystem-count-clear">
            {{ countPhrase("clear", clearNodes.length) }}
          </dd>
        </div>
      </dl>
    </header>

    <p
      v-if="nodes.length === 0"
      class="mt-2 text-xs text-text-muted"
      data-testid="gnc-subsystem-health-empty"
    >
      {{ t("gncLiveLab.subsystemHealth.unavailableChain") }}
    </p>

    <template v-else>
      <p
        v-if="openLoop"
        class="mt-2 border-s-2 border-line/60 ps-2 text-xs leading-5 text-text-muted"
        data-testid="gnc-subsystem-health-openloop"
      >
        {{ t("gncLiveLab.subsystemHealth.unavailableChain") }}
      </p>

      <div
        v-for="group in findingGroups"
        :key="group.key"
        class="mt-3"
        :data-diagnosis-group="group.key"
      >
        <h5
          class="text-xs font-semibold text-text-secondary"
          :class="
            locale === 'en'
              ? 'uppercase tracking-[0.1em]'
              : 'normal-case tracking-normal'
          "
          data-testid="gnc-subsystem-group-title"
        >
          {{ groupLabel(group.key) }}
        </h5>
        <ol
          class="relative mt-1.5 space-y-0 before:absolute before:bottom-3 before:start-[0.6875rem] before:top-3 before:w-px before:bg-line/70"
          :aria-label="groupLabel(group.key)"
        >
          <li
            v-for="node in group.nodes"
            :key="node.subsystem"
            class="relative grid grid-cols-[1.5rem_minmax(0,1fr)] gap-2 border-b border-line/35 py-2 last:border-b-0"
            :data-subsystem="node.subsystem"
            :data-status="node.status"
            :data-causal-role="node.causal_role"
          >
            <span
              class="relative z-[1] inline-flex h-[1.4rem] w-[1.4rem] items-center justify-center border bg-graphite-deeper font-mono text-[11px] font-semibold"
              :class="STATUS_CLASS[node.status]"
              aria-hidden="true"
            >
              {{ STATUS_GLYPH[node.status] }}
            </span>
            <article class="min-w-0">
              <p class="text-sm font-medium text-text-primary">
                {{ subsystemLabel(node) }}
              </p>
              <div
                class="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs"
                data-testid="gnc-subsystem-finding-meta"
              >
                <span
                  class="font-semibold"
                  :class="STATUS_CLASS[node.status]"
                  data-testid="gnc-subsystem-status-label"
                >
                  {{ statusLabel(node) }}
                </span>
                <span
                  class="border-s border-line/60 ps-1.5 text-text-muted"
                  data-testid="gnc-subsystem-causal-role"
                >
                  {{ causalRoleLabel(node) }}
                </span>
              </div>
              <p
                class="mt-1 line-clamp-2 w-full text-xs leading-5 text-text-secondary"
                data-testid="gnc-subsystem-summary"
              >
                {{ findingSummary(node) }}
              </p>

              <div class="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                <button
                  v-if="hasOnset(node)"
                  type="button"
                  class="inline-flex items-center gap-1 border px-1.5 py-0.5 font-mono text-xs tabular-nums transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                  :class="
                    onsetIsCursor(node)
                      ? 'border-accent bg-accent/15 text-accent'
                      : 'border-accent/35 text-accent hover:border-accent hover:bg-accent/10'
                  "
                  :aria-label="onsetActionLabel(node)"
                  :aria-pressed="onsetIsCursor(node)"
                  :title="t('gncLiveLab.subsystemHealth.pinOnsetHint')"
                  data-testid="gnc-subsystem-onset"
                  @click="activateOnset(node)"
                >
                  <span aria-hidden="true" class="text-[0.9em] leading-none">
                    ⌖
                  </span>
                  <span>{{ onsetLabel(node) }}</span>
                </button>
                <button
                  v-if="node.linked_chart_id"
                  type="button"
                  class="text-xs font-medium text-accent underline decoration-accent/40 underline-offset-2 hover:decoration-accent focus:outline-none focus-visible:ring-1 focus-visible:ring-accent"
                  :aria-label="evidenceLabel(node)"
                  data-testid="gnc-subsystem-open-evidence"
                  @click="emit('showEvidence', node)"
                >
                  {{ t("gncLiveLab.subsystemHealth.openEvidence") }}
                </button>
              </div>

              <details
                class="mt-1.5 text-xs text-text-muted"
                data-testid="gnc-subsystem-details"
              >
                <summary
                  class="w-fit cursor-pointer select-none hover:text-text-secondary"
                >
                  {{ t("gncLiveLab.subsystemHealth.evidenceDetails") }}
                </summary>
                <dl
                  class="mt-1 grid gap-x-2 gap-y-1 border-s border-line/45 ps-2 sm:grid-cols-[auto_1fr]"
                >
                  <dt>{{ t("gncLiveLab.subsystemHealth.reasonCodeLabel") }}</dt>
                  <dd class="break-all font-mono text-text-tertiary">
                    {{ node.reason_code }}
                  </dd>
                  <dt>
                    {{ t("gncLiveLab.subsystemHealth.reasonDetailLabel") }}
                  </dt>
                  <dd
                    class="text-text-tertiary"
                    data-testid="gnc-subsystem-reason"
                  >
                    {{ node.reason_text }}
                  </dd>
                  <dt>{{ t("gncLiveLab.subsystemHealth.sourceLabel") }}</dt>
                  <dd class="break-all font-mono text-text-tertiary">
                    {{ node.source }}
                  </dd>
                  <template v-if="node.inhibited_by">
                    <dt>
                      {{ t("gncLiveLab.subsystemHealth.inhibitedByLabel") }}
                    </dt>
                    <dd
                      class="font-mono text-sky-300"
                      data-testid="gnc-subsystem-inhibited-by"
                    >
                      {{
                        t(
                          `gncLiveLab.subsystemHealth.subsystem.${node.inhibited_by}`,
                        )
                      }}
                    </dd>
                  </template>
                  <template v-if="node.navigation_state_valid != null">
                    <dt>
                      {{ t("gncLiveLab.subsystemHealth.stateValidLabel") }}
                    </dt>
                    <dd
                      class="font-mono text-text-tertiary"
                      data-testid="gnc-subsystem-nav-state-valid"
                    >
                      {{
                        node.navigation_state_valid
                          ? t("gncLiveLab.subsystemHealth.booleanTrue")
                          : t("gncLiveLab.subsystemHealth.booleanFalse")
                      }}
                    </dd>
                  </template>
                  <template v-if="node.navigation_failure_reason != null">
                    <dt>
                      {{
                        t("gncLiveLab.subsystemHealth.failureReasonCodeLabel")
                      }}
                    </dt>
                    <dd
                      class="font-mono text-text-tertiary"
                      data-testid="gnc-subsystem-nav-failure-reason"
                    >
                      {{ node.navigation_failure_reason }}
                    </dd>
                  </template>
                  <template
                    v-if="
                      node.subsystem === 'navigation' &&
                      node.measurement_time_reference_s != null
                    "
                  >
                    <dt>
                      {{
                        t(
                          "gncLiveLab.subsystemHealth.measurementReferenceLabel",
                        )
                      }}
                    </dt>
                    <dd class="font-mono text-text-tertiary">
                      {{
                        formatEvidenceTime(node.measurement_time_reference_s)
                      }}
                      s
                    </dd>
                  </template>
                  <template
                    v-if="
                      node.subsystem === 'navigation' &&
                      node.measurement_freshness.length
                    "
                  >
                    <dt>
                      {{
                        t(
                          "gncLiveLab.subsystemHealth.measurementFreshnessLabel",
                        )
                      }}
                    </dt>
                    <dd data-testid="gnc-subsystem-measurement-freshness">
                      <ul class="space-y-1 font-mono text-text-tertiary">
                        <li
                          v-for="measurement in node.measurement_freshness"
                          :key="measurement.sensor"
                        >
                          <span class="text-text-secondary">
                            {{ sensorLabel(measurement.sensor) }}:
                          </span>
                          <template v-if="!measurement.supported">
                            {{
                              t("gncLiveLab.subsystemHealth.sensorUnsupported")
                            }}
                          </template>
                          <template v-else>
                            {{
                              t("gncLiveLab.subsystemHealth.lastAcceptedAt", {
                                time: formatEvidenceTime(
                                  measurement.last_accepted_time_s,
                                ),
                              })
                            }}
                            ·
                            {{
                              measurement.age_s == null
                                ? t(
                                    "gncLiveLab.subsystemHealth.measurementAgeUnavailable",
                                  )
                                : t(
                                    "gncLiveLab.subsystemHealth.measurementAge",
                                    {
                                      age: formatEvidenceTime(
                                        measurement.age_s,
                                      ),
                                    },
                                  )
                            }}
                            ·
                            {{
                              t("gncLiveLab.subsystemHealth.sensorStatusCode", {
                                code: measurement.last_status,
                              })
                            }}
                          </template>
                        </li>
                      </ul>
                    </dd>
                  </template>
                </dl>
              </details>
            </article>
          </li>
        </ol>
      </div>

      <div
        v-if="clearNodes.length > 0"
        class="mt-3"
        data-diagnosis-group="clear"
      >
        <h5
          class="text-xs font-semibold text-text-secondary"
          :class="
            locale === 'en'
              ? 'uppercase tracking-[0.1em]'
              : 'normal-case tracking-normal'
          "
          data-testid="gnc-subsystem-group-title"
        >
          {{ t("gncLiveLab.subsystemHealth.group.clear") }}
        </h5>
        <ul
          class="mt-1.5 flex flex-wrap gap-1.5"
          :aria-label="t('gncLiveLab.subsystemHealth.group.clear')"
        >
          <li
            v-for="node in clearNodes"
            :key="node.subsystem"
            class="inline-flex items-center gap-1 border border-emerald-500/35 px-2 py-1 text-xs text-emerald-300"
            :data-subsystem="node.subsystem"
            data-status="ok"
            data-causal-role="not_isolated"
          >
            <span aria-hidden="true">✓</span>
            <span>{{ subsystemLabel(node) }}</span>
            <span class="text-text-muted">· {{ findingSummary(node) }}</span>
          </li>
        </ul>
      </div>

      <details
        v-if="unavailableNodes.length > 0"
        class="mt-3 border-t border-line/45 pt-2 text-xs text-text-muted"
        data-diagnosis-group="unavailable"
        data-testid="gnc-subsystem-unavailable-disclosure"
      >
        <summary class="cursor-pointer select-none text-text-secondary">
          {{ t("gncLiveLab.subsystemHealth.group.unavailable") }} ·
          {{ unavailableNodes.length }}
        </summary>
        <ul class="mt-2 space-y-2">
          <li
            v-for="node in unavailableNodes"
            :key="node.subsystem"
            class="border-s border-line/55 ps-2"
            :data-subsystem="node.subsystem"
            data-status="unavailable"
            data-causal-role="not_isolated"
          >
            <p class="text-text-secondary">
              {{ subsystemLabel(node) }} · {{ findingSummary(node) }}
            </p>
            <p class="mt-0.5">
              {{ node.reason_text }}
            </p>
            <p class="mt-0.5 break-all font-mono text-text-tertiary">
              {{ node.source }}
            </p>
          </li>
        </ul>
      </details>
    </template>
  </section>
</template>
