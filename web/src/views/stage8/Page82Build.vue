<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  AlertTriangle,
  Loader2,
  LockKeyhole,
  ShieldCheck,
} from "lucide-vue-next";

import WizardFooter from "@/components/wizard/WizardFooter.vue";
import { useI18n } from "@/i18n/useI18n";
import { BURN_PAGES } from "@/types/burn";
import {
  getFlightExecutionAuthoringStatus,
  isFlightExecutionV2Contained,
  listFlightGncPackages,
  type FlightExecutionAuthoringStatus,
  type FlightGncPackageRecord,
} from "@/api/flightPackages";

const { t, isRtl } = useI18n();

const gncPackages = ref<FlightGncPackageRecord[]>([]);
const selectedGncId = ref("");
const authorityLoading = ref(true);
const packageError = ref<string | null>(null);
const statusError = ref<string | null>(null);
const executionStatus = ref<FlightExecutionAuthoringStatus | null>(null);

const signedGncPackages = computed(() =>
  gncPackages.value.filter((record) => record.status === "signed"),
);

const selectedGnc = computed(
  () =>
    signedGncPackages.value.find(
      (record) => record.package.package_id === selectedGncId.value,
    ) ?? null,
);

const containmentVerified = computed(() => {
  return isFlightExecutionV2Contained(executionStatus.value);
});

const buildBlockMessage = computed(() => {
  if (authorityLoading.value) {
    return t("stage8.page82.containment.verifying");
  }
  if (statusError.value) {
    return t("stage8.page82.containment.statusUnavailable");
  }
  if (!containmentVerified.value) {
    return t("stage8.page82.containment.statusInconsistent");
  }
  return t("stage8.page82.containment.statusVerified");
});

function failureMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

async function loadAuthority(): Promise<void> {
  authorityLoading.value = true;
  packageError.value = null;
  statusError.value = null;
  executionStatus.value = null;

  const [statusResult, gncResult] = await Promise.allSettled([
    getFlightExecutionAuthoringStatus(),
    listFlightGncPackages(),
  ]);

  if (statusResult.status === "fulfilled") {
    executionStatus.value = statusResult.value;
  } else {
    statusError.value = failureMessage(
      statusResult.reason,
      t("stage8.page82.containment.statusUnavailable"),
    );
  }

  if (gncResult.status === "fulfilled") {
    gncPackages.value = gncResult.value;
    selectedGncId.value = signedGncPackages.value[0]?.package.package_id ?? "";
  } else {
    packageError.value = failureMessage(
      gncResult.reason,
      t("stage8.page82.containment.gncLoadFailed"),
    );
  }

  authorityLoading.value = false;
}

onMounted(() => {
  void loadAuthority();
});

// Phase 0B containment: historical build success is audit evidence only and
// can never unlock Sign. The router ordering guard mirrors this fail-closed
// rule for direct /stage/burn/sign navigation.
const canContinue = false;
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "8.2" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage8.page82.title") }}
      </h2>
      <p
        class="max-w-xl text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage8.page82.containment.subtitle") }}
      </p>
    </header>

    <section
      class="border border-warning/45 bg-warning/[0.045]"
      data-testid="page82-containment-panel"
      aria-labelledby="page82-containment-title"
    >
      <div
        class="flex flex-col gap-4 border-b border-warning/25 p-4 sm:flex-row sm:items-start sm:justify-between"
      >
        <div class="flex items-start gap-3">
          <span
            class="flex h-9 w-9 shrink-0 items-center justify-center border border-warning/40 bg-warning/[0.08] text-warning"
          >
            <LockKeyhole
              :size="17"
              aria-hidden="true"
            />
          </span>
          <div>
            <p
              class="text-[9px] font-semibold text-warning"
              :class="isRtl ? 'font-display' : 'font-mono tracking-[0.12em]'"
            >
              {{ t("stage8.page82.containment.kicker") }}
            </p>
            <h3
              id="page82-containment-title"
              class="mt-1 font-display text-base font-semibold text-text-primary"
            >
              {{ t("stage8.page82.containment.title") }}
            </h3>
            <p class="mt-1 max-w-3xl text-xs leading-5 text-text-secondary">
              {{ t("stage8.page82.containment.cause") }}
            </p>
          </div>
        </div>
        <code
          class="w-fit shrink-0 border border-warning/30 bg-black/20 px-2 py-1 font-mono text-[9px] text-warning"
        >
          flight_execution_v2_contained
        </code>
      </div>

      <div
        class="flex items-start gap-2 px-4 py-3 text-xs leading-5"
        :class="
          statusError || (!authorityLoading && !containmentVerified)
            ? 'bg-danger/[0.07] text-danger'
            : 'text-text-secondary'
        "
        :role="
          statusError || (!authorityLoading && !containmentVerified)
            ? 'alert'
            : 'status'
        "
        data-testid="page82-containment-message"
      >
        <Loader2
          v-if="authorityLoading"
          :size="15"
          class="mt-0.5 shrink-0 animate-spin text-accent"
          aria-hidden="true"
        />
        <AlertTriangle
          v-else-if="statusError || !containmentVerified"
          :size="15"
          class="mt-0.5 shrink-0"
          aria-hidden="true"
        />
        <ShieldCheck
          v-else
          :size="15"
          class="mt-0.5 shrink-0 text-warning"
          aria-hidden="true"
        />
        <span>{{ buildBlockMessage }}</span>
      </div>
    </section>

    <section class="space-y-4 border border-line bg-graphite-surface/30 p-5">
      <div>
        <div class="text-xs text-text-primary">
          {{ t("stage8.page82.containment.upstreamTitle") }}
        </div>
        <p class="mt-1 text-2xs leading-5 text-text-muted">
          {{ t("stage8.page82.containment.upstreamHint") }}
        </p>
      </div>
      <p
        v-if="authorityLoading"
        class="text-2xs text-text-muted"
      >
        {{ t("stage8.page82.containment.loadingGnc") }}
      </p>
      <label
        v-else
        class="block space-y-1 text-2xs text-text-muted"
      >
        <span>{{ t("stage8.page82.containment.signedGncHistory") }}</span>
        <select
          v-model="selectedGncId"
          class="w-full rounded border border-line bg-graphite-deeper px-3 py-2 font-mono text-2xs text-text-primary"
        >
          <option
            value=""
            disabled
          >{{ t("stage8.page82.containment.selectGnc") }}</option>
          <option
            v-for="record in signedGncPackages"
            :key="record.package.package_id"
            :value="record.package.package_id"
          >
            {{ record.package.package_id }} ·
            {{ record.payload_sha256.slice(0, 12) }}
          </option>
        </select>
      </label>
      <p
        v-if="packageError"
        class="text-2xs text-danger"
        role="alert"
      >
        {{ packageError }}
      </p>
      <div class="grid gap-px bg-white/[0.07]">
        <div class="bg-graphite-deeper p-3">
          <span class="text-3xs text-text-muted">
            {{ t("stage8.page82.containment.gncAuthority") }}
          </span>
          <strong
            class="mt-1 block font-mono text-2xs"
            :class="selectedGnc ? 'text-success' : 'text-text-muted'"
          >
            {{
              selectedGnc
                ? t("stage8.page82.containment.signedAvailable")
                : t("stage8.page82.containment.noSignedSelected")
            }}
          </strong>
        </div>
      </div>
    </section>

    <section class="border-t border-line pt-6">
      <div
        class="inline-flex items-center gap-2.5 rounded-full border border-warning/35 bg-warning/[0.06] px-7 py-3 text-sm font-medium text-warning"
        data-testid="contained-build-action"
        role="status"
      >
        <LockKeyhole
          :size="14"
          aria-hidden="true"
        />
        <span>{{ t("stage8.page82.containment.buildBlocked") }}</span>
      </div>
      <p class="mt-3 max-w-2xl text-2xs leading-relaxed text-text-muted">
        {{ t("stage8.page82.containment.buildHint") }}
      </p>
    </section>

    <WizardFooter
      :pages="BURN_PAGES"
      :can-continue="canContinue"
    />
  </div>
</template>
