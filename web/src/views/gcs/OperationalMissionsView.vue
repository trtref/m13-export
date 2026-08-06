<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  Archive,
  Ban,
  CheckCircle2,
  CircleDashed,
  Clock3,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
} from "lucide-vue-next";

import {
  getFlightExecutionAuthoringStatus,
  isFlightExecutionV2Contained,
  type FlightExecutionAuthoringStatus,
} from "@/api/flightPackages";
import {
  listOperationalMissions,
  type OperationalMissionRecord,
} from "@/api/operationalMissions";
import { useI18n } from "@/i18n/useI18n";

const { t, isRtl } = useI18n();

const containmentStatus = ref<FlightExecutionAuthoringStatus | null>(null);
const records = ref<OperationalMissionRecord[]>([]);
const loading = ref(true);
const statusFailed = ref(false);
const historyFailed = ref(false);

const containmentVerified = computed(() =>
  isFlightExecutionV2Contained(containmentStatus.value),
);

const containmentMessage = computed(() => {
  if (loading.value) return t("operationalMissionContainment.verifying");
  if (statusFailed.value) return t("operationalMissionContainment.unavailable");
  return containmentVerified.value
    ? t("operationalMissionContainment.verified")
    : t("operationalMissionContainment.inconsistent");
});

function shortHash(value: string): string {
  return value.length > 24
    ? `${value.slice(0, 12)}…${value.slice(-10)}`
    : value;
}

function formatDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(isRtl.value ? "ar" : "en", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

async function loadAuthorityAndHistory(): Promise<void> {
  loading.value = true;
  statusFailed.value = false;
  historyFailed.value = false;

  const [statusResult, historyResult] = await Promise.allSettled([
    getFlightExecutionAuthoringStatus(),
    listOperationalMissions(),
  ]);

  if (statusResult.status === "fulfilled") {
    containmentStatus.value = statusResult.value;
  } else {
    containmentStatus.value = null;
    statusFailed.value = true;
  }

  if (historyResult.status === "fulfilled") {
    records.value = historyResult.value;
  } else {
    records.value = [];
    historyFailed.value = true;
  }

  loading.value = false;
}

onMounted(() => {
  void loadAuthorityAndHistory();
});
</script>

<template>
  <main
    class="min-h-screen bg-graphite pb-20 pt-16 text-text-primary"
    :dir="isRtl ? 'rtl' : 'ltr'"
    data-testid="operational-missions-contained"
  >
    <div class="mx-auto w-full max-w-screen-xl px-4 sm:px-6 lg:px-8">
      <header class="border-b border-white/[0.08] pb-6">
        <div class="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div class="max-w-3xl">
            <div
              class="font-mono text-3xs uppercase text-accent"
              :class="isRtl ? '' : 'tracking-[0.2em]'"
            >
              {{ t("operationalMissionContainment.headerKicker") }}
            </div>
            <h1 class="mt-2 font-display text-xl font-light sm:text-2xl">
              {{ t("operationalMissionContainment.title") }}
            </h1>
            <p class="mt-2 max-w-2xl text-sm font-light leading-relaxed text-text-secondary">
              {{ t("operationalMissionContainment.subtitle") }}
            </p>
          </div>
          <span
            class="inline-flex w-fit items-center gap-2 border border-warning/40 bg-warning/[0.06] px-3 py-2 font-mono text-3xs text-warning"
          >
            <LoaderCircle v-if="loading" :size="13" class="animate-spin" />
            <LockKeyhole v-else :size="13" />
            {{ t("operationalMissionContainment.badge") }}
          </span>
        </div>
      </header>

      <section
        class="mt-6 scroll-mt-24 border border-danger/35 bg-danger/[0.045]"
        role="alert"
        data-testid="operational-containment-disclosure"
      >
        <div class="grid gap-5 p-5 sm:grid-cols-[auto_1fr]">
          <span class="grid h-11 w-11 place-items-center border border-danger/40 text-danger">
            <Ban :size="20" :stroke-width="1.6" />
          </span>
          <div>
            <div class="font-mono text-3xs uppercase tracking-[0.16em] text-danger">
              flight_execution_v2_contained
            </div>
            <h2 class="mt-2 text-base font-medium">
              {{ t("operationalMissionContainment.reasonTitle") }}
            </h2>
            <p class="mt-2 max-w-3xl text-xs leading-relaxed text-text-secondary">
              {{ containmentMessage }}
            </p>
          </div>
        </div>

        <div class="grid border-t border-danger/20 md:grid-cols-3">
          <div class="flex items-start gap-3 border-b border-danger/20 p-4 md:border-b-0 md:border-e">
            <CheckCircle2 :size="15" class="mt-0.5 shrink-0 text-success" />
            <div>
              <div class="text-xs font-medium">{{ t("operationalMissionContainment.gnc") }}</div>
              <p class="mt-1 text-2xs leading-relaxed text-text-muted">
                {{ t("operationalMissionContainment.gncHint") }}
              </p>
            </div>
          </div>
          <div class="flex items-start gap-3 border-b border-danger/20 p-4 md:border-b-0 md:border-e">
            <CircleDashed :size="15" class="mt-0.5 shrink-0 text-warning" />
            <div>
              <div class="text-xs font-medium">FlightEventPlan</div>
              <p class="mt-1 text-2xs leading-relaxed text-text-muted">
                {{ t("operationalMissionContainment.eventPlanHint") }}
              </p>
            </div>
          </div>
          <div class="flex items-start gap-3 p-4">
            <LockKeyhole :size="15" class="mt-0.5 shrink-0 text-danger" />
            <div>
              <div class="text-xs font-medium">
                {{ t("operationalMissionContainment.missionBlocked") }}
              </div>
              <p class="mt-1 text-2xs leading-relaxed text-text-muted">
                {{ t("operationalMissionContainment.missionBlockedHint") }}
              </p>
            </div>
          </div>
        </div>
      </section>

      <section class="mt-6 border border-line bg-graphite-surface/20 p-5">
        <div class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div class="flex items-start gap-3">
            <ShieldCheck :size="16" class="mt-0.5 shrink-0 text-accent" />
            <div>
              <h2 class="text-sm font-medium">{{ t("operationalMissionContainment.nextTitle") }}</h2>
              <p class="mt-1 max-w-2xl text-xs leading-relaxed text-text-secondary">
                {{ t("operationalMissionContainment.nextHint") }}
              </p>
            </div>
          </div>
          <div class="flex shrink-0 flex-wrap gap-2">
            <RouterLink
              :to="{ name: 'stage.execution' }"
              class="border border-line px-3 py-2 text-2xs text-text-secondary hover:border-accent/50 hover:text-accent"
            >
              {{ t("operationalMissionContainment.backExecution") }}
            </RouterLink>
            <RouterLink
              :to="{ name: 'stage.gnc.live-lab' }"
              class="border border-accent/35 bg-accent/[0.05] px-3 py-2 text-2xs text-accent"
            >
              {{ t("operationalMissionContainment.openGnc") }}
            </RouterLink>
          </div>
        </div>
      </section>

      <section class="mt-10" data-testid="operational-history">
        <div class="flex flex-wrap items-end justify-between gap-4 border-b border-white/[0.08] pb-4">
          <div>
            <div class="flex items-center gap-2 font-mono text-3xs uppercase tracking-[0.16em] text-text-muted">
              <Archive :size="13" />
              {{ t("operationalMissionContainment.historyKicker") }}
            </div>
            <h2 class="mt-2 text-base font-medium">
              {{ t("operationalMissionContainment.historyTitle") }}
            </h2>
            <p class="mt-1 max-w-2xl text-xs leading-relaxed text-text-muted">
              {{ t("operationalMissionContainment.historyHint") }}
            </p>
          </div>
          <button
            type="button"
            class="inline-flex items-center gap-2 border border-line px-3 py-2 text-2xs text-text-secondary hover:border-text-muted hover:text-text-primary"
            :disabled="loading"
            @click="loadAuthorityAndHistory"
          >
            <RefreshCw :size="12" :class="loading ? 'animate-spin' : ''" />
            {{ t("operationalMissionContainment.refresh") }}
          </button>
        </div>

        <div
          v-if="historyFailed"
          class="mt-4 border border-danger/30 bg-danger/[0.05] p-4 text-xs text-danger"
          role="alert"
        >
          {{ t("operationalMissionContainment.historyUnavailable") }}
        </div>
        <div v-else-if="loading" class="flex items-center gap-2 py-10 text-xs text-text-muted">
          <LoaderCircle :size="14" class="animate-spin" />
          {{ t("operationalMissionContainment.loading") }}
        </div>
        <div
          v-else-if="records.length === 0"
          class="mt-4 border border-dashed border-line px-5 py-10 text-center text-xs text-text-muted"
        >
          {{ t("operationalMissionContainment.empty") }}
        </div>
        <div v-else class="mt-4 grid gap-3 lg:grid-cols-2">
          <article
            v-for="record in records"
            :key="record.package.operational_mission_id"
            class="border border-warning/25 bg-warning/[0.025] p-4"
            data-testid="historical-operational-record"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="font-mono text-3xs uppercase tracking-[0.14em] text-warning">
                  {{ t("operationalMissionContainment.historyStatus", { status: record.status }) }}
                </div>
                <div class="mt-2 font-mono text-xs text-text-primary">
                  {{ record.package.operational_mission_id }}
                </div>
              </div>
              <span class="border border-danger/30 px-2 py-1 font-mono text-3xs text-danger">
                {{ t("operationalMissionContainment.nonOperational") }}
              </span>
            </div>

            <dl class="mt-4 grid gap-3 border-t border-line/70 pt-4 text-2xs sm:grid-cols-2">
              <div>
                <dt class="text-text-muted">{{ t("operationalMissionContainment.revision") }}</dt>
                <dd class="mt-1 font-mono text-text-secondary">v{{ record.package.revision }}</dd>
              </div>
              <div>
                <dt class="text-text-muted">{{ t("operationalMissionContainment.updatedAt") }}</dt>
                <dd class="mt-1 flex items-center gap-1.5 text-text-secondary">
                  <Clock3 :size="11" />{{ formatDate(record.updated_at) }}
                </dd>
              </div>
              <div>
                <dt class="text-text-muted">{{ t("operationalMissionContainment.releaseReference") }}</dt>
                <dd class="mt-1 break-all font-mono text-text-secondary">
                  {{ shortHash(record.package.flight_release_id) }}
                </dd>
              </div>
              <div>
                <dt class="text-text-muted">{{ t("operationalMissionContainment.executionReference") }}</dt>
                <dd class="mt-1 break-all font-mono text-text-secondary">
                  {{ shortHash(record.package.flight_execution_package_hash) }}
                </dd>
              </div>
              <div class="sm:col-span-2">
                <dt class="text-text-muted">{{ t("operationalMissionContainment.payloadHash") }}</dt>
                <dd class="mt-1 break-all font-mono text-text-secondary">
                  {{ record.payload_sha256 }}
                </dd>
              </div>
            </dl>
          </article>
        </div>
      </section>
    </div>
  </main>
</template>
