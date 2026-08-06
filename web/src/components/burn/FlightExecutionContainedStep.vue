<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  ArrowLeft,
  Ban,
  CheckCircle2,
  CircleDashed,
  LoaderCircle,
  LockKeyhole,
  ShieldCheck,
} from "lucide-vue-next";

import {
  getFlightExecutionAuthoringStatus,
  isFlightExecutionV2Contained,
  type FlightExecutionAuthoringStatus,
} from "@/api/flightPackages";
import { useI18n } from "@/i18n/useI18n";

const { page, action } = defineProps<{
  page: "8.1" | "8.3" | "8.4" | "8.5";
  action: "target" | "sign" | "upload" | "certificate";
}>();

const { t, isRtl } = useI18n();
const status = ref<FlightExecutionAuthoringStatus | null>(null);
const loading = ref(true);
const failed = ref(false);

const verified = computed(() => isFlightExecutionV2Contained(status.value));
const statusText = computed(() => {
  if (loading.value) return t("stage8.containmentStep.verifying");
  if (failed.value) return t("stage8.containmentStep.unavailable");
  return verified.value
    ? t("stage8.containmentStep.verified")
    : t("stage8.containmentStep.inconsistent");
});

onMounted(async () => {
  try {
    status.value = await getFlightExecutionAuthoringStatus();
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div
    class="space-y-7"
    :dir="isRtl ? 'rtl' : 'ltr'"
    data-testid="flight-execution-contained-step"
  >
    <header class="space-y-3 border-b border-white/[0.08] pb-5">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page }) }}
      </div>
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div class="max-w-xl">
          <div
            class="font-mono text-3xs uppercase text-warning"
            :class="isRtl ? '' : 'tracking-[0.18em]'"
          >
            {{ t("stage8.containmentStep.kicker") }}
          </div>
          <h2 class="mt-2 font-display text-xl font-light text-text-primary sm:text-2xl">
            {{ t(`stage8.containmentStep.actions.${action}.title`) }}
          </h2>
          <p class="mt-2 text-sm font-light leading-relaxed text-text-secondary">
            {{ t(`stage8.containmentStep.actions.${action}.subtitle`) }}
          </p>
        </div>
        <span
          class="inline-flex items-center gap-2 border border-warning/40 bg-warning/[0.07] px-3 py-2 font-mono text-3xs text-warning"
        >
          <LoaderCircle v-if="loading" :size="13" class="animate-spin" />
          <LockKeyhole v-else :size="13" />
          {{ t("stage8.containmentStep.badge") }}
        </span>
      </div>
    </header>

    <section
      class="border border-danger/35 bg-danger/[0.05]"
      role="alert"
      data-testid="containment-disclosure"
    >
      <div class="grid gap-5 p-5 sm:grid-cols-[auto_1fr]">
        <span class="grid h-11 w-11 place-items-center border border-danger/40 text-danger">
          <Ban :size="20" :stroke-width="1.6" />
        </span>
        <div>
          <div class="font-mono text-3xs uppercase tracking-[0.16em] text-danger">
            flight_execution_v2_contained
          </div>
          <h3 class="mt-2 text-base font-medium text-text-primary">
            {{ t("stage8.containmentStep.title") }}
          </h3>
          <p class="mt-2 max-w-2xl text-xs leading-relaxed text-text-secondary">
            {{ statusText }}
          </p>
        </div>
      </div>

      <div
        class="grid border-t border-danger/20 sm:grid-cols-3"
        :aria-label="t('stage8.containmentStep.flowAria')"
      >
        <div class="flex items-start gap-3 border-b border-danger/20 p-4 sm:border-b-0 sm:border-e">
          <CheckCircle2 :size="15" class="mt-0.5 shrink-0 text-success" />
          <div>
            <div class="text-xs font-medium text-text-primary">
              {{ t("stage8.containmentStep.gncAvailable") }}
            </div>
            <div class="mt-1 text-2xs leading-relaxed text-text-muted">
              {{ t("stage8.containmentStep.gncAvailableHint") }}
            </div>
          </div>
        </div>
        <div class="flex items-start gap-3 border-b border-danger/20 p-4 sm:border-b-0 sm:border-e">
          <CircleDashed :size="15" class="mt-0.5 shrink-0 text-warning" />
          <div>
            <div class="text-xs font-medium text-text-primary">FlightEventPlan</div>
            <div class="mt-1 text-2xs leading-relaxed text-text-muted">
              {{ t("stage8.containmentStep.eventPlanPending") }}
            </div>
          </div>
        </div>
        <div class="flex items-start gap-3 p-4">
          <LockKeyhole :size="15" class="mt-0.5 shrink-0 text-danger" />
          <div>
            <div class="text-xs font-medium text-text-primary">
              {{ t(`stage8.containmentStep.actions.${action}.locked`) }}
            </div>
            <div class="mt-1 text-2xs leading-relaxed text-text-muted">
              {{ t("stage8.containmentStep.noOverride") }}
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="border border-line bg-graphite-surface/20 p-5">
      <div class="flex items-start gap-3">
        <ShieldCheck :size="16" class="mt-0.5 shrink-0 text-accent" />
        <div>
          <h3 class="text-sm font-medium text-text-primary">
            {{ t("stage8.containmentStep.nextTitle") }}
          </h3>
          <p class="mt-1 max-w-2xl text-xs leading-relaxed text-text-secondary">
            {{ t("stage8.containmentStep.nextHint") }}
          </p>
        </div>
      </div>
      <div class="mt-4 flex flex-wrap gap-3">
        <RouterLink
          :to="{ name: 'stage.burn.build' }"
          class="inline-flex items-center gap-2 border border-line px-4 py-2 text-2xs text-text-secondary transition-colors hover:border-accent/50 hover:text-accent"
        >
          <ArrowLeft :size="12" :class="isRtl ? 'rotate-180' : ''" />
          {{ t("stage8.containmentStep.returnBuild") }}
        </RouterLink>
        <RouterLink
          :to="{ name: 'stage.gnc.live-lab' }"
          class="inline-flex items-center gap-2 border border-accent/35 bg-accent/[0.05] px-4 py-2 text-2xs text-accent"
        >
          <ShieldCheck :size="12" />
          {{ t("stage8.containmentStep.openGnc") }}
        </RouterLink>
      </div>
    </section>
  </div>
</template>
