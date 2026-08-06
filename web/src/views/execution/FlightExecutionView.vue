<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { isAxiosError } from "axios";
import {
  AlertTriangle,
  Archive,
  Ban,
  CheckCircle2,
  Clock3,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
} from "lucide-vue-next";

import {
  getFlightExecutionAuthoringStatus,
  isFlightExecutionV2Contained,
  listFlightExecutionPackages,
  type FlightExecutionAuthoringStatus,
  type FlightExecutionPackageRecord,
} from "@/api/flightPackages";
import { useI18n } from "@/i18n/useI18n";
import FlightAuthorityMap from "./FlightAuthorityMap.vue";
import FlightGncCompiler from "./FlightGncCompiler.vue";

const { t, isRtl } = useI18n();

const boundGncPackageId = ref<string | null>(null);
const containmentStatus = ref<FlightExecutionAuthoringStatus | null>(null);
const containmentLoading = ref(true);
const containmentError = ref<string | null>(null);
const history = ref<FlightExecutionPackageRecord[]>([]);
const loadingHistory = ref(true);
const historyError = ref<string | null>(null);

const containmentVerified = computed(() => {
  return isFlightExecutionV2Contained(containmentStatus.value);
});

const containmentReason = "flight_execution_v2_contained";

const containmentMessage = computed(() => {
  if (containmentError.value) {
    return t("executionVisual.containment.statusFetchFailed");
  }
  if (!containmentLoading.value && !containmentVerified.value) {
    return t("executionVisual.containment.statusInconsistent");
  }
  return containmentLoading.value
    ? t("executionVisual.containment.statusVerifying")
    : t("executionVisual.containment.statusVerified");
});

function bindSignedGncPackage(packageId: string): void {
  boundGncPackageId.value = packageId;
}

function errorMessage(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object") {
      const reason = (detail as { reason?: unknown }).reason;
      if (typeof reason === "string") return reason.replaceAll("_", " ");
    }
    return error.message;
  }
  return error instanceof Error
    ? error.message
    : "Unknown FlightExecution authority error.";
}

async function loadContainmentStatus(): Promise<void> {
  containmentLoading.value = true;
  containmentError.value = null;
  containmentStatus.value = null;
  try {
    containmentStatus.value = await getFlightExecutionAuthoringStatus();
  } catch (error) {
    containmentError.value = errorMessage(error);
  } finally {
    containmentLoading.value = false;
  }
}

async function loadHistory(): Promise<void> {
  loadingHistory.value = true;
  historyError.value = null;
  try {
    history.value = await listFlightExecutionPackages();
  } catch (error) {
    historyError.value = errorMessage(error);
  } finally {
    loadingHistory.value = false;
  }
}

function shortHash(value: string): string {
  return `${value.slice(0, 10)}…${value.slice(-8)}`;
}

onMounted(() => {
  void loadContainmentStatus();
  void loadHistory();
});
</script>

<template>
  <main
    class="min-h-screen bg-graphite pb-20 pt-16 text-text-primary"
    :dir="isRtl ? 'rtl' : 'ltr'"
  >
    <div class="mx-auto w-full max-w-screen-2xl px-4 sm:px-6 lg:px-8">
      <header class="border-b border-white/[0.08] pb-5">
        <div
          class="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between"
        >
          <div class="min-w-0">
            <p
              class="mb-2 text-[10px] text-accent"
              :class="isRtl ? 'font-display' : 'font-mono tracking-[0.1em]'"
            >
              {{ t("executionVisual.stage") }} ·
              {{ t("executionVisual.containment.panelKicker") }}
            </p>
            <h1
              class="font-display text-lg font-semibold tracking-tight sm:text-xl"
            >
              {{ t("executionVisual.containment.headerTitle") }}
            </h1>
            <p class="mt-2 max-w-4xl text-sm leading-6 text-text-secondary">
              {{ t("executionVisual.containment.headerSubtitle") }}
            </p>
          </div>
          <div
            class="inline-flex w-fit items-center gap-2 border px-3 py-2 font-mono text-[10px] font-semibold"
            :class="
              containmentVerified
                ? 'border-warning/45 bg-warning/[0.08] text-warning'
                : 'border-danger/45 bg-danger/[0.08] text-danger'
            "
            data-testid="execution-containment-badge"
          >
            <LoaderCircle
              v-if="containmentLoading"
              :size="14"
              class="animate-spin"
              aria-hidden="true"
            />
            <LockKeyhole
              v-else
              :size="14"
              aria-hidden="true"
            />
            {{
              containmentLoading
                ? t("executionVisual.containment.badgeVerifying")
                : containmentVerified
                  ? t("executionVisual.containment.badgeContained")
                  : t("executionVisual.containment.badgeUnverified")
            }}
          </div>
        </div>
      </header>

      <FlightAuthorityMap
        :gnc-bound="boundGncPackageId !== null"
      />

      <section
        class="post-gnc-contract mt-5"
        aria-labelledby="post-gnc-contract-title"
        data-testid="post-gnc-contract"
      >
        <header>
          <div>
            <p class="eyebrow text-accent">
              {{ t("executionVisual.postGnc.kicker") }}
            </p>
            <h2 id="post-gnc-contract-title">
              {{ t("executionVisual.postGnc.title") }}
            </h2>
          </div>
          <p>{{ t("executionVisual.postGnc.subtitle") }}</p>
        </header>
        <div class="post-gnc-grid">
          <article class="post-gnc-card post-gnc-card--active">
            <span class="post-gnc-index">01</span>
            <ShieldCheck
              :size="18"
              aria-hidden="true"
            />
            <div>
              <h3>{{ t("executionVisual.postGnc.gncTitle") }}</h3>
              <p>{{ t("executionVisual.postGnc.gncBody") }}</p>
            </div>
          </article>
          <article class="post-gnc-card post-gnc-card--event">
            <span class="post-gnc-index">02</span>
            <Clock3
              :size="18"
              aria-hidden="true"
            />
            <div>
              <h3>{{ t("executionVisual.postGnc.eventTitle") }}</h3>
              <p>{{ t("executionVisual.postGnc.eventBody") }}</p>
              <div
                class="post-gnc-command"
                data-testid="post-gnc-separation-command"
              >
                <span>{{ t("executionVisual.postGnc.eventCommandLabel") }}</span>
                <code>{{ t("executionVisual.postGnc.eventCommandChain") }}</code>
                <small>{{ t("executionVisual.postGnc.eventCommandHint") }}</small>
              </div>
            </div>
          </article>
          <article class="post-gnc-card post-gnc-card--hardware">
            <span class="post-gnc-index">03</span>
            <LockKeyhole
              :size="18"
              aria-hidden="true"
            />
            <div>
              <h3>{{ t("executionVisual.postGnc.hardwareTitle") }}</h3>
              <p>{{ t("executionVisual.postGnc.hardwareBody") }}</p>
            </div>
          </article>
        </div>
      </section>

      <FlightGncCompiler
        id="flight-gnc-step"
        @use-package="bindSignedGncPackage"
      />

      <section
        id="execution-policy-step"
        class="containment-panel mt-6 scroll-mt-24"
        aria-labelledby="execution-containment-title"
        data-testid="execution-containment-panel"
      >
        <div class="containment-heading">
          <div class="flex min-w-0 items-start gap-3">
            <span
              class="containment-icon"
              aria-hidden="true"
            >
              <Ban :size="18" />
            </span>
            <div>
              <p class="eyebrow text-warning">
                {{ t("executionVisual.containment.panelKicker") }}
              </p>
              <h2 id="execution-containment-title">
                {{ t("executionVisual.containment.title") }}
              </h2>
              <p class="mt-1 max-w-4xl text-xs leading-5 text-text-secondary">
                {{ t("executionVisual.containment.cause") }}
              </p>
            </div>
          </div>
          <code>{{ containmentReason }}</code>
        </div>

        <div
          v-if="
            containmentError || (!containmentLoading && !containmentVerified)
          "
          class="containment-alert"
          role="alert"
          data-testid="execution-containment-error"
        >
          <AlertTriangle
            :size="16"
            aria-hidden="true"
          />
          <span>{{ containmentMessage }}</span>
        </div>
        <p
          v-else
          class="containment-message"
          aria-live="polite"
        >
          {{ containmentMessage }}
        </p>

        <ol
          class="authority-rail"
          :aria-label="t('executionVisual.containment.railAria')"
          data-testid="execution-authority-rail"
        >
          <li class="rail-state rail-valid">
            <span class="rail-index">01</span>
            <CheckCircle2
              :size="17"
              aria-hidden="true"
            />
            <div>
              <strong>{{ t("executionVisual.containment.gncAvailable") }}</strong>
              <small>{{ t("executionVisual.containment.gncAvailableHint") }}</small>
            </div>
          </li>
          <li class="rail-state rail-contained">
            <span class="rail-index">02</span>
            <LockKeyhole
              :size="17"
              aria-hidden="true"
            />
            <div>
              <strong>{{ t("executionVisual.containment.executionReadOnly") }}</strong>
              <small>{{ t("executionVisual.containment.executionReadOnlyHint") }}</small>
            </div>
          </li>
          <li class="rail-state rail-pending">
            <span class="rail-index">03</span>
            <Clock3
              :size="17"
              aria-hidden="true"
            />
            <div>
              <strong>{{ t("executionVisual.containment.eventPlanPending") }}</strong>
              <small>{{ t("executionVisual.containment.eventPlanPendingHint") }}</small>
            </div>
          </li>
        </ol>

        <div
          class="enforcement-strip"
          :aria-label="t('executionVisual.containment.enforcementAria')"
        >
          <span><Ban :size="13" />{{ t("executionVisual.containment.compileBlocked") }}</span>
          <span><Ban :size="13" />{{ t("executionVisual.containment.signBlocked") }}</span>
          <span><Ban :size="13" />{{ t("executionVisual.containment.releaseBuildBlocked") }}</span>
          <span><ShieldCheck :size="13" />{{ t("executionVisual.containment.boardRejects") }}</span>
        </div>

        <div
          class="gnc-continuity"
          data-testid="gnc-unaffected-note"
        >
          <ShieldCheck
            :size="16"
            aria-hidden="true"
          />
          <p>
            <strong>{{ t("executionVisual.containment.gncUnaffected") }}</strong>
            <span v-if="boundGncPackageId">
              {{ t("executionVisual.containment.gncSelected") }}
              <code>{{ boundGncPackageId }}</code>
            </span>
            <span v-else>
              {{ t("executionVisual.containment.gncContinue") }}
            </span>
          </p>
        </div>
      </section>

      <section
        class="history-section mt-6"
        aria-labelledby="history-title"
      >
        <div class="section-heading">
          <div>
            <p class="eyebrow">
              {{ t("executionVisual.containment.historyKicker") }}
            </p>
            <h2 id="history-title">
              {{ t("executionVisual.containment.historyTitle") }}
            </h2>
            <p>
              {{ t("executionVisual.containment.historySubtitle") }}
            </p>
          </div>
          <button
            class="secondary-action"
            type="button"
            :disabled="loadingHistory"
            @click="loadHistory"
          >
            <RefreshCw
              :size="14"
              :class="loadingHistory ? 'animate-spin' : ''"
              aria-hidden="true"
            />
            {{ t("executionVisual.containment.refreshHistory") }}
          </button>
        </div>

        <div
          v-if="loadingHistory"
          class="empty-state"
          aria-live="polite"
        >
          <LoaderCircle
            :size="18"
            class="animate-spin"
            aria-hidden="true"
          />
          {{ t("executionVisual.containment.loadingHistory") }}
        </div>
        <div
          v-else-if="historyError"
          class="empty-state text-danger"
          role="alert"
        >
          <AlertTriangle
            :size="18"
            aria-hidden="true"
          /> {{ historyError }}
        </div>
        <div
          v-else-if="history.length === 0"
          class="empty-state"
        >
          <Archive
            :size="18"
            aria-hidden="true"
          />
          {{ t("executionVisual.containment.emptyHistory") }}
        </div>
        <ul
          v-else
          class="history-list"
          data-testid="execution-history-list"
        >
          <li
            v-for="record in history"
            :key="record.package.package_id"
            class="history-row"
          >
            <Archive
              :size="16"
              class="text-text-muted"
              aria-hidden="true"
            />
            <div class="min-w-0">
              <p class="truncate font-mono text-xs text-text-primary">
                {{ record.package.package_id }}
              </p>
              <p class="mt-1 text-[11px] text-text-muted">
                {{ record.package.created_at }} ·
                {{ record.package.capabilities.length }} capabilities ·
                {{ record.package.event_profiles.length }} profiles
              </p>
            </div>
            <code :title="record.payload_sha256">
              {{ shortHash(record.payload_sha256) }}
            </code>
            <span class="history-status">
              {{
                t("executionVisual.containment.historicalStatus", {
                  status: record.status,
                })
              }}
            </span>
            <span class="non-release-label">
              {{ t("executionVisual.containment.nonReleasable") }}
            </span>
          </li>
        </ul>
      </section>
    </div>
  </main>
</template>

<style scoped>
.containment-panel {
  @apply overflow-hidden border border-warning/40 bg-white/[0.018];
  box-shadow: inset 3px 0 0 rgb(var(--color-warning, 245 158 11) / 0.7);
}
.post-gnc-contract {
  @apply overflow-hidden border border-accent/25 bg-accent/[0.025];
}
.post-gnc-contract > header {
  @apply grid gap-3 border-b border-accent/15 px-4 py-4 lg:grid-cols-[minmax(0,0.95fr)_minmax(18rem,1.05fr)] lg:items-end;
}
.post-gnc-contract h2 {
  @apply mt-1 font-display text-lg font-semibold text-text-primary;
}
.post-gnc-contract > header > p {
  @apply max-w-4xl text-xs leading-5 text-text-secondary lg:justify-self-end;
}
.post-gnc-grid {
  @apply grid gap-px bg-white/[0.07] lg:grid-cols-3;
}
.post-gnc-card {
  @apply grid min-h-[116px] grid-cols-[auto_auto_minmax(0,1fr)] items-start gap-3 bg-graphite px-4 py-4;
}
.post-gnc-card svg {
  @apply mt-0.5;
}
.post-gnc-index {
  @apply font-mono text-[9px] font-semibold text-text-muted;
}
.post-gnc-card h3 {
  @apply font-display text-sm font-semibold text-text-primary;
}
.post-gnc-card p {
  @apply mt-1 text-xs leading-5 text-text-muted;
}
.post-gnc-command {
  @apply mt-3 grid gap-1 border border-accent/25 bg-accent/[0.055] px-3 py-2;
}
.post-gnc-command span {
  @apply font-display text-[10px] font-semibold text-accent;
}
.post-gnc-command code {
  @apply font-mono text-[11px] text-text-primary;
}
.post-gnc-command small {
  @apply text-[11px] leading-4 text-text-muted;
}
.post-gnc-card--active {
  @apply text-success;
}
.post-gnc-card--event {
  @apply text-accent;
}
.post-gnc-card--hardware {
  @apply text-warning;
}
.containment-heading {
  @apply flex flex-col gap-4 border-b border-warning/20 px-4 py-4 sm:flex-row sm:items-start sm:justify-between;
}
.containment-heading h2 {
  @apply mt-1 font-display text-lg font-semibold text-text-primary;
}
.containment-heading > code {
  @apply w-fit shrink-0 border border-warning/25 bg-warning/[0.06] px-2 py-1 font-mono text-[9px] text-warning;
}
.containment-icon {
  @apply flex h-9 w-9 shrink-0 items-center justify-center border border-warning/35 bg-warning/[0.08] text-warning;
}
.containment-message,
.containment-alert {
  @apply border-b border-white/[0.06] px-4 py-3 text-xs leading-5 text-text-secondary;
}
.containment-alert {
  @apply flex items-start gap-2 border-danger/30 bg-danger/[0.07] text-danger;
}
.authority-rail {
  @apply grid gap-px bg-white/[0.08] lg:grid-cols-3;
}
.rail-state {
  @apply relative grid min-h-[92px] grid-cols-[auto_auto_minmax(0,1fr)] items-start gap-3 bg-graphite px-4 py-4;
}
.rail-state:not(:last-child)::after {
  content: "→";
  @apply absolute -right-2 top-1/2 z-10 hidden -translate-y-1/2 bg-graphite px-0.5 font-mono text-sm text-text-muted lg:block;
}
.rail-index {
  @apply font-mono text-[9px] text-text-muted;
}
.rail-state strong {
  @apply block font-display text-sm font-semibold;
}
.rail-state small {
  @apply mt-1 block text-[11px] leading-4 text-text-muted;
}
.rail-valid {
  @apply text-success;
}
.rail-contained {
  @apply text-warning;
}
.rail-pending {
  @apply text-accent;
}
.enforcement-strip {
  @apply grid gap-px border-t border-white/[0.07] bg-white/[0.07] sm:grid-cols-2 xl:grid-cols-4;
}
.enforcement-strip span {
  @apply flex items-center gap-2 bg-black/20 px-4 py-2.5 font-mono text-[9px] text-text-muted;
}
.gnc-continuity {
  @apply flex items-start gap-3 border-t border-success/20 bg-success/[0.045] px-4 py-3 text-success;
}
.gnc-continuity p {
  @apply text-xs leading-5;
}
.gnc-continuity strong {
  @apply me-2 font-display font-semibold;
}
.gnc-continuity span {
  @apply text-text-secondary;
}
.gnc-continuity code {
  @apply ms-1 font-mono text-[10px] text-success;
}
.history-section {
  @apply overflow-hidden border border-white/[0.08] bg-white/[0.018];
}
.section-heading {
  @apply flex flex-col gap-4 border-b border-white/[0.07] px-4 py-3 sm:flex-row sm:items-center sm:justify-between;
}
.section-heading h2 {
  @apply mt-0.5 font-display text-sm font-semibold text-text-primary;
}
.section-heading p:last-child {
  @apply mt-1 max-w-3xl text-[11px] leading-5 text-text-muted;
}
.eyebrow {
  @apply font-mono text-[9px] font-semibold tracking-[0.12em] text-text-muted;
}
.secondary-action {
  @apply inline-flex min-h-9 w-fit shrink-0 items-center justify-center gap-2 border border-white/[0.1] px-3 font-display text-xs font-semibold text-text-secondary transition-colors hover:border-accent/40 hover:text-accent focus:outline-none focus:ring-2 focus:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-40;
}
.empty-state {
  @apply flex items-center justify-center gap-2 px-4 py-10 text-sm text-text-muted;
}
.history-list {
  @apply divide-y divide-white/[0.06];
}
.history-row {
  @apply grid items-center gap-3 px-4 py-3 sm:grid-cols-[auto_minmax(0,1fr)_auto_auto_auto];
}
.history-row > code {
  @apply font-mono text-[10px] text-text-muted;
}
.history-status,
.non-release-label {
  @apply w-fit border px-2 py-1 font-mono text-[9px] font-semibold uppercase tracking-wider;
}
.history-status {
  @apply border-white/[0.12] bg-white/[0.025] text-text-muted;
}
.non-release-label {
  @apply border-danger/35 bg-danger/[0.06] text-danger;
}
:global([dir="rtl"]) .eyebrow,
:global([dir="rtl"]) .history-status,
:global([dir="rtl"]) .non-release-label {
  letter-spacing: normal;
  text-transform: none;
}

@media (max-width: 639px) {
  .secondary-action {
    min-height: 44px;
  }
  .history-row {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .history-row > code,
  .history-status,
  .non-release-label {
    grid-column: 2;
  }
}
</style>
