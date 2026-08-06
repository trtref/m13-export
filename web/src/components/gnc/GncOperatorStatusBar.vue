<script setup lang="ts">
import { computed } from "vue";
import { ChevronDown, Cpu, ShieldAlert } from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import type {
  GncAxisId,
  GncAxisStatus,
  GncConnectionState,
  GncDataState,
  GncOperatorIdentityFact,
  GncOperatorViewModel,
  GncWorkMode,
} from "@/types/gncOperatorInterface";

const props = defineProps<{
  model: GncOperatorViewModel;
  activeWorkMode?: GncWorkMode;
  missLabel: string;
  missText: string;
  apogeeText: string;
  detailsOpen?: boolean;
}>();

// J-GNC-UI-05 §5.8 — clicking an axis navigates to the relevant work mode so
// the operator reaches the evidence in two clicks (acceptance #3).
const emit = defineEmits<{
  (event: "axisActivate", axisId: GncAxisId): void;
  (event: "detailsToggle", open: boolean): void;
}>();

function onAxisActivate(axisId: GncAxisId): void {
  emit("axisActivate", axisId);
}

function onDetailsToggle(event: Event): void {
  emit("detailsToggle", (event.currentTarget as HTMLDetailsElement).open);
}

const terminalKpiValid = computed(
  () => props.model.decision.terminal.validity === "valid",
);
const safeMissText = computed(() =>
  terminalKpiValid.value ? props.missText : "—",
);
const safeApogeeText = computed(() =>
  terminalKpiValid.value ? props.apogeeText : "—",
);
// J-GNC-UI-05 §5.3 — when the run did not reach a valid terminal condition the
// operator must SEE why the outcome is withheld and what to do next, not just a
// silent "—". The interim value stays available but explicitly tagged as NOT a
// terminal KPI.
const terminal = computed(() => props.model.decision.terminal);
const terminalGated = computed(() => terminal.value.validity !== "valid");
const terminalErrorState = computed(() => props.model.dataState === "error");
const terminalInterim = computed(() => terminal.value.validity === "interim");
const terminalStatusText = computed(() => terminal.value.reason);
const terminalReasonDuplicatesFirstCause = computed(
  () => terminal.value.reason.trim() === props.model.decision.firstCause.trim(),
);
const interimValueText = computed(() =>
  props.missText !== "—" ? props.missText : props.apogeeText,
);
const terminalGateHasRailContent = computed(
  () =>
    terminalGated.value &&
    (!terminalReasonDuplicatesFirstCause.value ||
      Boolean(terminal.value.recoveryAction) ||
      (terminalInterim.value && interimValueText.value !== "—")),
);
const freshnessDisplay = computed(() => {
  const state = props.model.dataState;
  if (state === "error" || state === "unavailable") {
    return t("gncOperator.identity.noCurrentResult");
  }
  if (state === "loading") return t("gncOperator.states.loading");
  if (state === "pending") return t("gncOperator.states.pending");
  if (state === "stale") return t("gncOperator.states.stale");
  if (state === "degraded") return t("gncOperator.states.degraded");
  if (state === "superseded") return t("gncOperator.states.superseded");
  return t("gncOperator.states.current");
});

type IdentityItem = GncOperatorIdentityFact & {
  readonly id: string;
  readonly label: string;
  readonly connectionState: GncConnectionState | null;
};

const identityItems = computed<IdentityItem[]>(() => [
  {
    id: "vehicle",
    label: t("gncOperator.identity.vehicle"),
    connectionState: null,
    ...props.model.identity.vehicle,
  },
  {
    id: "mission",
    label: t("gncOperator.identity.mission"),
    connectionState: null,
    ...props.model.identity.mission,
  },
  {
    id: "result",
    label: t("gncOperator.identity.result"),
    connectionState: null,
    ...props.model.identity.result,
  },
  {
    id: "source",
    label: t("gncOperator.identity.source"),
    connectionState: null,
    ...props.model.identity.source,
  },
  {
    id: "context",
    label: t("gncOperator.identity.context"),
    connectionState: null,
    ...props.model.identity.context,
  },
  {
    id: "time-basis",
    label: t("gncOperator.identity.timeBasis"),
    connectionState: null,
    ...props.model.identity.timeBasis,
  },
  {
    id: "phase",
    label: t("gncOperator.identity.phase"),
    connectionState: null,
    ...props.model.identity.phase,
  },
  {
    id: "elapsed",
    label: t("gncOperator.identity.elapsed"),
    connectionState: null,
    ...props.model.identity.elapsed,
  },
  {
    id: "freshness",
    label: t("gncOperator.identity.freshness"),
    connectionState: null,
    ...props.model.identity.freshness,
    value: freshnessDisplay.value,
  },
  {
    id: "connection",
    label: t("gncOperator.identity.connection"),
    value: props.model.connection.label,
    detail: props.model.connection.reason,
    state: props.model.connection.displayState,
    connectionState: props.model.connection.state,
    rawValue: null,
  },
]);
const compactIdentityItems = computed(() =>
  identityItems.value.filter((item) =>
    ["vehicle", "mission"].includes(item.id),
  ),
);
const compactFreshnessItem = computed(() =>
  identityItems.value.find((item) => item.id === "freshness"),
);
const detailIdentityItems = computed(() => identityItems.value);
const missionVersionMismatched = computed(
  () => props.model.identity.mission.state === "stale",
);

function compactIdentityLabel(id: string): string {
  return id === "vehicle"
    ? t("gncOperator.identity.vehicleCompact")
    : t("gncOperator.identity.missionCompact");
}

const compactFreshnessText = computed(() => {
  if (
    props.model.dataState === "error" ||
    props.model.dataState === "unavailable"
  ) {
    return t("gncOperator.identity.noResultCompact");
  }
  return freshnessDisplay.value;
});

const compactVerdictText = computed(() => {
  const state = props.model.dataState;
  if (state === "error") return t("gncOperator.compactVerdict.error");
  if (state === "unavailable") {
    return t("gncOperator.compactVerdict.noResult");
  }
  if (state === "loading" || state === "pending") {
    return t("gncOperator.compactVerdict.pending");
  }
  if (state === "stale") return t("gncOperator.compactVerdict.stale");
  if (state === "degraded") return t("gncOperator.compactVerdict.degraded");
  if (state === "superseded") {
    return t("gncOperator.compactVerdict.superseded");
  }
  return props.model.decision.verdict.status === "positive"
    ? t("gncOperator.compactVerdict.pass")
    : t("gncOperator.compactVerdict.blocked");
});

function stateClass(state: GncDataState): string {
  if (state === "error") return "text-danger";
  if (state === "stale" || state === "degraded" || state === "superseded") {
    return "text-warning";
  }
  if (state === "loading" || state === "pending") return "text-accent";
  if (state === "current") return "text-text-primary";
  return "text-text-muted";
}

function identityValueClass(id: string): string {
  return ["result", "elapsed"].includes(id)
    ? "font-mono tabular-nums"
    : "font-sans";
}

function freshnessClass(state: GncDataState): string {
  if (state === "current") {
    return "border-success/25 bg-success/[0.07] text-success";
  }
  if (state === "loading" || state === "pending") {
    return "border-accent/30 bg-accent/[0.07] text-accent";
  }
  if (state === "stale" || state === "degraded" || state === "superseded") {
    return "border-warning/30 bg-warning/[0.07] text-warning";
  }
  return "border-line/80 bg-white/[0.025] text-text-secondary";
}

function axisClass(status: GncAxisStatus): string {
  if (status === "positive") {
    return "border-success/35 bg-success/[0.05] text-success";
  }
  if (status === "negative") {
    return "border-danger/40 bg-danger/[0.07] text-danger";
  }
  if (status === "caution") {
    return "border-warning/40 bg-warning/[0.06] text-warning";
  }
  if (status === "pending") {
    return "border-accent/35 bg-accent/[0.06] text-accent";
  }
  return "border-line/80 bg-graphite-deeper text-text-muted";
}

function verdictSpineClass(status: GncAxisStatus): string {
  if (status === "positive") return "border-success";
  if (status === "negative") return "border-danger";
  if (status === "caution") return "border-warning";
  if (status === "pending") return "border-accent";
  return "border-line-strong";
}

function verdictIconClass(status: GncAxisStatus): string {
  if (status === "positive") {
    return "border-success/35 bg-success/[0.08] text-success";
  }
  if (status === "negative") {
    return "border-danger/40 bg-danger/[0.09] text-danger";
  }
  if (status === "caution") {
    return "border-warning/40 bg-warning/[0.08] text-warning";
  }
  if (status === "pending") {
    return "border-accent/35 bg-accent/[0.08] text-accent";
  }
  return "border-line/80 bg-white/[0.025] text-text-muted";
}
</script>

<template>
  <div
    class="gnc-operator-status relative grid min-w-0 grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] items-center xl:grid-cols-[minmax(18rem,1fr)_minmax(22rem,1.15fr)_auto]"
    style="contain: inline-size"
    data-testid="gnc-command-identity"
  >
    <div
      class="relative flex min-h-12 min-w-0 items-center gap-1.5 border-e border-line/60 px-1.5 sm:px-2"
      data-testid="gnc-operator-identity-summary"
    >
      <span
        class="hidden h-7 w-7 shrink-0 place-items-center rounded-sm border border-accent/30 bg-accent/[0.08] text-accent 2xl:grid"
        aria-hidden="true"
      >
        <Cpu :size="14" :stroke-width="1.6" />
      </span>
      <div class="min-w-0 flex-1">
        <p class="sr-only" data-testid="gnc-operator-title">
          {{ t("gncOperator.workspaceTitle") }}
        </p>
        <p class="sr-only" data-testid="gnc-operator-subtitle">
          {{ t("gncOperator.workspaceMeta") }}
        </p>
        <dl
          class="grid min-w-0 grid-cols-2 gap-x-2 gap-y-1 overflow-hidden"
          :aria-label="t('gncOperator.identity.aria')"
          data-testid="gnc-operator-identity-spine"
        >
          <div
            v-for="item in compactIdentityItems"
            :key="item.id"
            class="flex min-w-0 items-center gap-1"
            :data-summary-identity="item.id"
            :data-identity="item.id"
            :data-state="item.state"
            :data-connection-state="item.connectionState ?? undefined"
            :data-raw-identity="item.rawValue ?? undefined"
            :title="`${item.label}: ${item.value}. ${item.detail ?? ''}`"
          >
            <dt
              class="shrink-0 text-xs font-semibold leading-none text-text-muted"
              :title="item.label"
            >
              {{ compactIdentityLabel(item.id) }}
              <span aria-hidden="true">·</span>
            </dt>
            <dd
              class="min-w-0 truncate text-xs font-semibold leading-none"
              :class="[stateClass(item.state), identityValueClass(item.id)]"
            >
              {{ item.value }}
            </dd>
            <dd
              v-if="item.id === 'mission' && missionVersionMismatched"
              class="sr-only"
              data-testid="gnc-mission-mismatch-warning"
              role="alert"
            >
              {{ t("gncOperator.identity.missionMismatch") }}
            </dd>
          </div>
          <div
            v-if="compactFreshnessItem"
            class="col-span-2 flex min-w-0 items-center"
            data-summary-identity="freshness"
            data-identity="freshness"
            :data-state="compactFreshnessItem.state"
            :title="`${compactFreshnessItem.label}: ${compactFreshnessItem.value}`"
          >
            <dt class="sr-only">{{ compactFreshnessItem.label }}</dt>
            <dd
              class="inline-flex h-5 min-w-0 max-w-full items-center gap-1 rounded-full border px-1.5 text-xs font-semibold leading-none"
              :class="freshnessClass(compactFreshnessItem.state)"
              data-testid="gnc-freshness-badge"
            >
              <span
                class="h-1.5 w-1.5 shrink-0 rounded-full bg-current"
                aria-hidden="true"
              />
              <span class="truncate">{{ compactFreshnessText }}</span>
            </dd>
          </div>
        </dl>
        <span class="sr-only" data-testid="gnc-command-scenario-summary">
          <slot name="scenario" />
        </span>
      </div>
    </div>

    <div class="min-w-0" data-testid="gnc-command-work-modes">
      <slot name="navigation" />
    </div>

    <div
      class="col-span-2 flex h-[52px] min-w-0 flex-nowrap items-center justify-start gap-0.5 overflow-visible border-t border-line/60 bg-graphite-panel/25 px-1 text-xs xl:col-span-1 xl:h-12 xl:justify-end xl:gap-1.5 xl:border-s xl:border-t-0 xl:px-2"
      data-testid="gnc-operator-primary-actions"
      data-mobile-lane="commands"
    >
      <details
        class="group static shrink-0"
        :open="detailsOpen"
        data-testid="gnc-identity-disclosure"
        @toggle="onDetailsToggle"
      >
        <summary
          class="inline-flex h-11 w-11 cursor-pointer list-none items-center justify-center gap-1 rounded-sm border px-0 text-xs font-semibold transition-colors hover:bg-white/[0.04] focus:outline-none focus-visible:ring-1 focus-visible:ring-accent sm:w-auto sm:max-w-44 sm:gap-1.5 sm:px-2 xl:h-7"
          :class="verdictIconClass(model.decision.verdict.status)"
          :aria-label="`${compactVerdictText}. ${t('gncOperator.detailsAria')}`"
          :title="compactVerdictText"
          data-testid="gnc-identity-disclosure-toggle"
          data-verdict-chip
        >
          <ShieldAlert :size="12" :stroke-width="1.7" aria-hidden="true" />
          <span class="hidden truncate sm:inline">{{
            compactVerdictText
          }}</span>
          <ChevronDown
            :size="12"
            :stroke-width="1.6"
            class="hidden shrink-0 transition-transform group-open:rotate-180 sm:block"
            aria-hidden="true"
          />
        </summary>

        <div
          class="absolute start-0 top-full z-[90] mt-1 max-h-[min(36rem,70vh)] w-[min(64rem,calc(100vw-1rem))] overflow-y-auto border border-line bg-graphite-panel p-2 shadow-2xl shadow-black/70"
          data-testid="gnc-operator-identity-details"
        >
          <dl
            class="grid min-w-0 grid-cols-2 gap-px overflow-hidden border border-line/80 bg-line/80 sm:grid-cols-3 xl:grid-cols-6"
            :aria-label="t('gncOperator.identity.aria')"
          >
            <div
              v-for="item in detailIdentityItems"
              :key="item.id"
              class="min-w-0 bg-graphite-panel px-2 py-1.5"
              :data-detail-identity="item.id"
              :data-identity="item.id"
              :data-state="item.state"
              :data-connection-state="item.connectionState ?? undefined"
              :data-raw-identity="item.rawValue ?? undefined"
              :title="item.detail ?? item.value"
            >
              <dt class="text-xs font-medium leading-tight text-text-muted">
                {{ item.label }}
              </dt>
              <dd
                class="mt-0.5 break-words text-xs font-medium leading-tight"
                :class="[stateClass(item.state), identityValueClass(item.id)]"
              >
                {{ item.value }}
              </dd>
              <dd
                v-if="item.rawValue && item.rawValue !== item.value"
                class="mt-1 break-all font-mono text-xs leading-snug text-text-secondary"
                :data-full-identity="item.id"
              >
                {{ item.rawValue }}
              </dd>
              <dd
                v-if="item.detail"
                class="mt-1 break-words text-xs leading-snug text-text-muted"
              >
                {{ item.detail }}
              </dd>
            </div>
          </dl>

          <div
            class="mt-2 min-w-0 border-s-[3px] bg-graphite-deeper px-3 py-2.5"
            role="region"
            aria-live="polite"
            aria-atomic="true"
            :class="verdictSpineClass(model.decision.verdict.status)"
            :data-verdict="model.decision.verdict.kind"
            :data-verdict-status="model.decision.verdict.status"
            data-testid="gnc-live-verdict"
            :aria-label="t('gncOperator.decision.aria')"
          >
            <div class="flex min-w-0 items-start gap-2.5">
              <span
                class="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-sm border"
                :class="verdictIconClass(model.decision.verdict.status)"
                data-testid="gnc-verdict-signal-icon"
                aria-hidden="true"
              >
                <ShieldAlert :size="14" :stroke-width="1.7" />
              </span>
              <div class="min-w-0 flex-1">
                <p
                  class="font-display text-sm font-semibold leading-tight text-text-primary"
                >
                  {{ model.decision.verdict.label }}
                </p>
                <p
                  class="mt-1 whitespace-normal break-words text-xs leading-snug text-text-secondary"
                  data-testid="gnc-operator-first-cause"
                  :title="model.decision.firstCause"
                >
                  {{ model.decision.firstCause }}
                </p>
                <div
                  v-if="terminalGateHasRailContent"
                  class="mt-1 min-w-0"
                  data-testid="gnc-terminal-gate"
                  :data-terminal-validity="terminal.validity"
                >
                  <p
                    v-if="!terminalReasonDuplicatesFirstCause"
                    :class="
                      terminalErrorState
                        ? 'sr-only'
                        : 'text-xs leading-snug text-warning'
                    "
                    data-testid="gnc-terminal-gate-reason"
                  >
                    {{ terminalStatusText }}
                  </p>
                  <p
                    v-if="terminal.recoveryAction"
                    class="mt-1 inline-flex max-w-full items-start gap-1.5 border-s border-accent/50 ps-2 text-xs leading-snug text-text-secondary"
                    data-testid="gnc-terminal-gate-recovery"
                  >
                    <span class="shrink-0 text-accent" aria-hidden="true"
                      >↳</span
                    >
                    <span>{{ terminal.recoveryAction }}</span>
                  </p>
                  <p
                    v-if="terminalInterim && interimValueText !== '—'"
                    class="mt-1 text-xs leading-snug tabular-nums text-text-muted"
                    data-testid="gnc-terminal-interim-value"
                  >
                    {{ interimValueText }} ·
                    {{ t("gncOperator.reasons.terminalInterimTag") }}
                  </p>
                </div>
                <p
                  v-else-if="
                    !terminalGated && !terminalReasonDuplicatesFirstCause
                  "
                  class="mt-1 text-xs leading-snug text-text-muted"
                  data-testid="gnc-terminal-reason"
                >
                  {{ terminal.reason }}
                </p>
              </div>
            </div>
          </div>

          <section
            class="mt-2 grid min-w-0 grid-cols-2 gap-px overflow-hidden border border-line/80 bg-line/80 sm:grid-cols-4"
            :aria-label="t('gncOperator.axes.aria')"
            aria-live="polite"
            data-testid="gnc-command-kpis"
          >
            <button
              v-for="axis in model.axes"
              :key="axis.id"
              type="button"
              class="min-w-0 cursor-pointer border-s-2 bg-graphite-panel px-2 py-1.5 text-start transition-colors hover:bg-line/20 focus:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent"
              :class="axisClass(axis.status)"
              :data-axis="axis.id"
              :data-status="axis.status"
              :title="axis.reason"
              :aria-label="`${axis.label}: ${axis.value}. ${axis.reason}`"
              @click="onAxisActivate(axis.id)"
            >
              <p class="text-xs font-semibold leading-tight text-text-muted">
                {{ axis.label }}
              </p>
              <p
                class="mt-0.5 truncate font-mono text-xs font-semibold leading-tight tabular-nums text-current"
              >
                {{ axis.value }}
              </p>
              <p class="sr-only" data-testid="gnc-axis-reason">
                {{ axis.reason }}
              </p>
            </button>
            <span class="sr-only" :aria-label="`${missLabel}: ${safeMissText}`">
              <span data-kpi="miss">{{ safeMissText }}</span>
              <span data-kpi="apogee">{{ safeApogeeText }}</span>
            </span>
            <div
              class="col-span-full flex min-w-0 flex-wrap items-center gap-1 border-t border-line/70 bg-graphite-deeper px-2 py-1.5"
              data-testid="gnc-kpi-disclosure-strip"
            >
              <slot name="disclosures" />
            </div>
          </section>

          <div
            v-if="terminalGated || terminalReasonDuplicatesFirstCause"
            class="mt-2 border-s-[3px] bg-graphite-deeper px-2.5 py-2"
            :class="terminalGated ? 'border-warning/70' : 'border-line/80'"
            data-testid="gnc-terminal-detail"
            :data-terminal-validity="terminal.validity"
          >
            <p
              class="text-xs font-semibold leading-snug"
              :class="terminalGated ? 'text-warning' : 'text-text-secondary'"
            >
              {{ terminalStatusText }}
            </p>
            <p
              v-if="terminal.recoveryAction"
              class="mt-1 text-xs leading-snug text-text-secondary"
            >
              {{ terminal.recoveryAction }}
            </p>
            <p
              v-if="terminalInterim && interimValueText !== '—'"
              class="mt-1 text-xs leading-snug tabular-nums text-text-muted"
            >
              {{ interimValueText }} ·
              {{ t("gncOperator.reasons.terminalInterimTag") }}
            </p>
          </div>
        </div>
      </details>
      <slot name="primary-actions" />
    </div>
  </div>
</template>
