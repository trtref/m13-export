<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { X, Play, RotateCcw, FlaskConical } from "lucide-vue-next";

import * as simApi from "@/api/sim";
import {
  applyGncDesignCase,
  designCaseHasPhysicalOverrides,
  generateGncCampaignCases,
  type GncDesignCaseDraft,
} from "@/composers/gncDesignCase";
import { deepClone } from "@/lib/deepClone";
import { t } from "@/i18n/useI18n";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";

const props = defineProps<{
  open: boolean;
  buildCurrentRequest: () => simApi.RunRequest;
}>();
const emit = defineEmits<{ close: []; applied: [] }>();
const lab = useGncLiveComparison();
const local = ref<GncDesignCaseDraft>(deepClone(lab.designCase));
const error = ref("");
const runningCampaign = ref(false);
const pitchMin = ref(30);
const pitchMax = ref(40);
const pitchStep = ref(2);
const altitudeMin = ref(0);
const altitudeMax = ref(0);
const altitudeStep = ref(100);

interface CampaignResult {
  design: GncDesignCaseDraft;
  missM: number | null;
  status: "complete" | "failed";
  message: string;
  response: simApi.RunResponse | null;
  accuracyHit: boolean | null;
  metric: string;
}
const campaignResults = ref<CampaignResult[]>([]);

watch(
  () => props.open,
  (open) => {
    if (open) {
      local.value = deepClone(lab.designCase);
      error.value = "";
    }
  },
);

const campaignCount = computed(() => {
  if (pitchStep.value <= 0 || altitudeStep.value <= 0) return 0;
  const p = Math.floor((pitchMax.value - pitchMin.value) / pitchStep.value) + 1;
  const h =
    Math.floor((altitudeMax.value - altitudeMin.value) / altitudeStep.value) +
    1;
  return Math.max(0, p) * Math.max(0, h);
});

function markPhysicalEdit(): void {
  local.value.enabled = true;
}

function apply(): void {
  try {
    error.value = "";
    if (!designCaseHasPhysicalOverrides(local.value)) {
      throw new Error(t("gncLiveLab.designEnvelope.error.overrideRequired"));
    }
    // Editing a physical field is sufficient intent. Never require a second,
    // easy-to-miss checkbox before the Apply action can have an effect.
    local.value.enabled = true;
    lab.setDesignCase(deepClone(local.value));
    emit("applied");
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  }
}

function disableCase(): void {
  local.value.enabled = false;
  lab.setDesignCase(deepClone(local.value));
  emit("applied");
}

function reset(): void {
  lab.resetDesignCase();
  local.value = deepClone(lab.designCase);
  campaignResults.value = [];
  error.value = "";
}

async function runCampaign(): Promise<void> {
  if (runningCampaign.value) return;
  runningCampaign.value = true;
  error.value = "";
  campaignResults.value = [];
  try {
    const cases = generateGncCampaignCases(
      { ...deepClone(local.value), enabled: true, campaignId: "gnc-envelope" },
      { min: pitchMin.value, max: pitchMax.value, step: pitchStep.value },
      {
        min: altitudeMin.value,
        max: altitudeMax.value,
        step: altitudeStep.value,
      },
      64,
    );
    const baseCurrent = props.buildCurrentRequest();
    for (const design of cases) {
      try {
        const currentRequest = applyGncDesignCase(
          baseCurrent,
          design,
          "gnc_campaign",
        );
        const current = await simApi.runSim(currentRequest);
        const currentHash = current.run_snapshot?.design_case_hash;
        if (!currentHash) {
          throw new Error(
            t("gncLiveLab.designEnvelope.error.identityMismatch"),
          );
        }
        campaignResults.value.push({
          design,
          // A run that reaches ground impact without a closing→receding sign
          // change has no analytic CPA, but still has an observed min range.
          // Show the same achieved-distance precedence the backend evaluator
          // uses; never turn a valid accuracy pass into a blank UI cell.
          missM:
            current.miss?.miss_distance_m ?? current.miss?.min_range_m ?? null,
          status: "complete",
          message: "",
          response: current,
          accuracyHit: current.miss?.hit ?? null,
          metric: current.miss?.metric_kind ?? "unavailable",
        });
      } catch (cause) {
        campaignResults.value.push({
          design,
          missM: null,
          status: "failed",
          message: cause instanceof Error ? cause.message : String(cause),
          response: null,
          accuracyHit: null,
          metric: "failed",
        });
      }
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : String(cause);
  } finally {
    runningCampaign.value = false;
  }
}

function selectResult(result: CampaignResult): void {
  local.value = deepClone(result.design);
  lab.setDesignCase(deepClone(result.design));
  emit("applied");
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-[90] flex justify-end bg-black/55"
    data-testid="gnc-design-envelope"
  >
    <button
      class="absolute inset-0"
      :aria-label="t('gncLiveLab.designEnvelope.close')"
      @click="emit('close')"
    />
    <aside
      class="relative h-full w-full max-w-2xl overflow-y-auto border-s border-line bg-graphite p-5 shadow-2xl"
    >
      <header class="mb-5 flex items-start justify-between gap-4">
        <div>
          <div
            class="flex items-center gap-2 text-sm font-semibold text-text-primary"
          >
            <FlaskConical :size="16" class="text-accent" />
            {{ t("gncLiveLab.designEnvelope.title") }}
          </div>
          <p class="mt-1 text-xs leading-5 text-text-muted">
            {{ t("gncLiveLab.designEnvelope.description") }}
          </p>
        </div>
        <button
          class="rounded p-1 text-text-muted hover:bg-line/40"
          @click="emit('close')"
        >
          <X :size="17" />
        </button>
      </header>

      <section class="rounded border border-line bg-graphite-deeper p-4">
        <div
          class="flex items-center justify-between gap-3 text-xs font-medium text-text-primary"
        >
          <span>{{ t("gncLiveLab.designEnvelope.activationNote") }}</span>
          <span
            class="rounded border px-2 py-1 text-3xs"
            :class="
              local.enabled
                ? 'border-accent/50 bg-accent/10 text-accent'
                : 'border-line text-text-muted'
            "
            >{{
              local.enabled
                ? t("gncLiveLab.designEnvelope.active")
                : t("gncLiveLab.designEnvelope.inactive")
            }}</span
          >
        </div>
        <div class="mt-4 grid grid-cols-2 gap-3">
          <label class="text-3xs text-text-muted"
            >{{ t("gncLiveLab.designEnvelope.caseId")
            }}<input
              v-model="local.caseId"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
          /></label>
          <label class="text-3xs text-text-muted"
            >{{ t("gncLiveLab.designEnvelope.label")
            }}<input
              v-model="local.label"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
          /></label>
          <label class="text-3xs text-text-muted"
            >{{ t("gncLiveLab.designEnvelope.launchPitch")
            }}<input
              v-model.number="local.launchPitchDeg"
              type="number"
              min="1"
              max="90"
              step="0.1"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
              @input="markPhysicalEdit"
          /></label>
          <label class="text-3xs text-text-muted"
            >{{ t("gncLiveLab.designEnvelope.heading")
            }}<input
              v-model.number="local.launchHeadingDeg"
              type="number"
              min="-360"
              max="360"
              step="0.1"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
              @input="markPhysicalEdit"
          /></label>
          <label class="text-3xs text-text-muted"
            >{{ t("gncLiveLab.designEnvelope.launchAltitude")
            }}<input
              v-model.number="local.launchAltitudeM"
              type="number"
              min="-500"
              max="10000"
              step="1"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
              @input="markPhysicalEdit"
          /></label>
        </div>
        <div
          class="mt-4 text-3xs font-medium uppercase tracking-wider text-text-muted"
        >
          {{ t("gncLiveLab.designEnvelope.targetPosition") }}
        </div>
        <div class="mt-2 grid grid-cols-3 gap-2">
          <input
            v-for="(_, i) in local.targetPositionNed"
            :key="`target-${i}`"
            v-model.number="local.targetPositionNed[i]"
            type="number"
            :placeholder="
              [
                t('gncLiveLab.designEnvelope.axisNorth'),
                t('gncLiveLab.designEnvelope.axisEast'),
                t('gncLiveLab.designEnvelope.axisDown'),
              ][i]
            "
            class="rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
            @input="markPhysicalEdit"
          />
        </div>
        <div
          class="mt-4 text-3xs font-medium uppercase tracking-wider text-text-muted"
        >
          {{ t("gncLiveLab.designEnvelope.wind") }}
        </div>
        <div class="mt-2 grid grid-cols-3 gap-2">
          <input
            v-for="(_, i) in local.windNed"
            :key="`wind-${i}`"
            v-model.number="local.windNed[i]"
            type="number"
            :placeholder="
              [
                t('gncLiveLab.designEnvelope.axisNorth'),
                t('gncLiveLab.designEnvelope.axisEast'),
                t('gncLiveLab.designEnvelope.axisDown'),
              ][i]
            "
            class="rounded border border-line bg-graphite px-2 py-1.5 text-xs text-text-primary"
            @input="markPhysicalEdit"
          />
        </div>
      </section>

      <section class="mt-4 rounded border border-line bg-graphite-deeper p-4">
        <div class="text-xs font-semibold text-text-primary">
          {{ t("gncLiveLab.designEnvelope.campaignTitle") }}
        </div>
        <p class="mt-1 text-3xs text-text-muted">
          {{ t("gncLiveLab.designEnvelope.campaignDescription") }}
        </p>
        <div class="mt-3 grid grid-cols-3 gap-2 text-3xs text-text-muted">
          <label
            >{{ t("gncLiveLab.designEnvelope.pitchMin")
            }}<input
              v-model.number="pitchMin"
              type="number"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
          <label
            >{{ t("gncLiveLab.designEnvelope.pitchMax")
            }}<input
              v-model.number="pitchMax"
              type="number"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
          <label
            >{{ t("gncLiveLab.designEnvelope.pitchStep")
            }}<input
              v-model.number="pitchStep"
              type="number"
              min="0.1"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
          <label
            >{{ t("gncLiveLab.designEnvelope.altitudeMin")
            }}<input
              v-model.number="altitudeMin"
              type="number"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
          <label
            >{{ t("gncLiveLab.designEnvelope.altitudeMax")
            }}<input
              v-model.number="altitudeMax"
              type="number"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
          <label
            >{{ t("gncLiveLab.designEnvelope.altitudeStep")
            }}<input
              v-model.number="altitudeStep"
              type="number"
              min="1"
              class="mt-1 w-full rounded border border-line bg-graphite px-2 py-1.5"
          /></label>
        </div>
        <button
          class="mt-3 inline-flex items-center gap-1.5 rounded border border-accent/50 bg-accent/10 px-3 py-1.5 text-xs text-accent disabled:opacity-40"
          :disabled="runningCampaign || campaignCount < 1 || campaignCount > 64"
          @click="runCampaign"
        >
          <Play :size="12" />
          {{
            runningCampaign
              ? t("gncLiveLab.designEnvelope.runningCampaign")
              : t("gncLiveLab.designEnvelope.runCases", {
                  count: campaignCount,
                })
          }}
        </button>
        <div
          v-if="campaignResults.length"
          class="mt-3 max-h-56 overflow-auto rounded border border-line"
        >
          <button
            v-for="result in campaignResults"
            :key="result.design.caseId"
            class="grid w-full grid-cols-[1fr_auto_auto_auto] gap-3 border-b border-line/70 px-3 py-2 text-start text-3xs hover:bg-line/20"
            @click="selectResult(result)"
          >
            <span class="text-text-secondary">{{ result.design.label }}</span>
            <span class="max-w-48 truncate text-text-muted">{{
              result.metric
            }}</span>
            <span
              :class="
                result.accuracyHit === true
                  ? 'text-success'
                  : result.accuracyHit === false
                    ? 'text-danger'
                    : 'text-text-muted'
              "
              >{{
                result.accuracyHit == null
                  ? t(`gncLiveLab.designEnvelope.status.${result.status}`)
                  : result.accuracyHit
                    ? t("gncLiveLab.designEnvelope.accuracyPass")
                    : t("gncLiveLab.designEnvelope.accuracyFail")
              }}</span
            >
            <span class="tabular-nums text-text-primary">{{
              result.missM == null ? "—" : `${result.missM.toFixed(3)} m`
            }}</span>
          </button>
        </div>
      </section>

      <p
        v-if="error"
        class="mt-3 rounded border border-danger/40 bg-danger/10 p-2 text-xs text-danger"
      >
        {{ error }}
      </p>
      <footer class="mt-5 flex justify-end gap-2">
        <button
          class="inline-flex items-center gap-1 rounded border border-line px-3 py-1.5 text-xs text-text-secondary"
          @click="reset"
        >
          <RotateCcw :size="12" /> {{ t("gncLiveLab.designEnvelope.reset") }}
        </button>
        <button
          v-if="lab.designCaseActive"
          class="rounded border border-warning/50 px-3 py-1.5 text-xs text-warning"
          @click="disableCase"
        >
          {{ t("gncLiveLab.designEnvelope.disable") }}
        </button>
        <button
          class="rounded bg-accent px-4 py-1.5 text-xs font-semibold text-black"
          data-testid="gnc-design-envelope-apply"
          @click="apply"
        >
          {{ t("gncLiveLab.designEnvelope.apply") }}
        </button>
      </footer>
    </aside>
  </div>
</template>
