<script setup lang="ts">
/** Stage 2.8 — success criteria and recovery planning. */
import { computed, inject, watchEffect, type Ref } from "vue";
import { Lock } from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import ModifiedBadge from "@/components/wizard/ModifiedBadge.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { t } from "@/i18n/useI18n";
import { SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";

interface SuccessConfig {
  success: {
    miss_distance_m: number;
    time_of_flight_s: number;
    min_terminal_velocity_mps: number;
    minFuelRemainingPct: number;
    requireAllSensorsHealthy: boolean;
  };
  recoveryZone: { lat_deg: number; lon_deg: number; radius_m: number };
}

const DEFAULTS: SuccessConfig = {
  success: {
    miss_distance_m: 10,
    time_of_flight_s: 200,
    min_terminal_velocity_mps: 50,
    minFuelRemainingPct: 0,
    requireAllSensorsHealthy: true,
  },
  recoveryZone: { lat_deg: 0, lon_deg: 0, radius_m: 100 },
};

const mission = useSimulationScenarioStore();
const isSigned = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

watchEffect(() => {
  if (isSigned.value) return;
  if (mission.draft.success === null) {
    mission.update({
      success: structuredClone(DEFAULTS) as unknown as Record<string, unknown>,
    });
  }
});

const cfg = computed<SuccessConfig | null>(() => {
  const raw = mission.draft.success as Partial<SuccessConfig> | null;
  if (raw === null) return null;
  return {
    success: { ...DEFAULTS.success, ...(raw.success ?? {}) },
    recoveryZone: { ...DEFAULTS.recoveryZone, ...(raw.recoveryZone ?? {}) },
  };
});

const clamp = (raw: string, min: number, max: number): number =>
  Math.max(min, Math.min(max, Number.parseFloat(raw) || 0));

function patchSuccess(patch: Partial<SuccessConfig["success"]>): void {
  if (isSigned.value || cfg.value === null) return;
  mission.update({
    success: {
      ...cfg.value,
      success: { ...cfg.value.success, ...patch },
    } as unknown as Record<string, unknown>,
  });
}

function patchRecovery(patch: Partial<SuccessConfig["recoveryZone"]>): void {
  if (isSigned.value || cfg.value === null) return;
  mission.update({
    success: {
      ...cfg.value,
      recoveryZone: { ...cfg.value.recoveryZone, ...patch },
    } as unknown as Record<string, unknown>,
  });
}

const canContinue = computed(() => cfg.value !== null || isSigned.value);
const inputClass =
  "w-full border-0 bg-transparent px-0 py-0 font-display text-lg font-light tabular-nums text-text-primary focus:outline-none disabled:cursor-not-allowed";
const shellClass = computed(() =>
  isSigned.value
    ? "border-line bg-graphite-panel/25 opacity-60"
    : "border-line bg-graphite-panel/70 focus-within:border-accent/80",
);
</script>

<template>
  <div v-if="cfg" class="space-y-12" data-testid="success-readonly-surface">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.8" }) }}
      </div>
      <h2 class="font-display text-3xl font-light text-text-primary">
        {{ t("stage2.page29.title") }}
      </h2>
      <p class="max-w-xl text-sm text-text-secondary">
        {{ t("stage2.page29.subtitle") }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary"
      role="status"
    >
      <Lock :size="16" class="mt-0.5 shrink-0 text-warning" />
      <span>{{ t("successBody.readOnlyBody") }}</span>
    </div>

    <section class="space-y-4">
      <div class="text-2xs uppercase tracking-wide text-text-muted">
        {{ t("successBody.criteria") }}
      </div>
      <p class="max-w-xl text-2xs leading-relaxed text-text-muted">
        {{ t("successBody.criteriaHint") }}
      </p>
      <div class="grid grid-cols-1 gap-5 md:grid-cols-3">
        <label class="space-y-1.5 text-2xs text-text-muted">
          {{ t("successBody.missDistance") }}
          <ModifiedBadge
            field-path="success.success.miss_distance_m"
            :label="t('successBody.missDistance')"
          >
            <div
              class="flex items-baseline gap-2 rounded-lg border px-4 py-3"
              :class="shellClass"
            >
              <input
                :value="cfg.success.miss_distance_m"
                type="number"
                min="0"
                max="1000000"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchSuccess({
                    miss_distance_m: clamp(
                      ($event.target as HTMLInputElement).value,
                      0,
                      1_000_000,
                    ),
                  })
                "
              />
              <span>m</span>
            </div>
          </ModifiedBadge>
        </label>
        <label class="space-y-1.5 text-2xs text-text-muted">
          {{ t("successBody.timeOfFlight") }}
          <ModifiedBadge
            field-path="success.success.time_of_flight_s"
            :label="t('successBody.timeOfFlight')"
          >
            <div
              class="flex items-baseline gap-2 rounded-lg border px-4 py-3"
              :class="shellClass"
            >
              <input
                :value="cfg.success.time_of_flight_s"
                type="number"
                min="0"
                max="100000"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchSuccess({
                    time_of_flight_s: clamp(
                      ($event.target as HTMLInputElement).value,
                      0,
                      100_000,
                    ),
                  })
                "
              />
              <span>s</span>
            </div>
          </ModifiedBadge>
        </label>
        <label class="space-y-1.5 text-2xs text-text-muted">
          {{ t("successBody.terminalVelocity") }}
          <ModifiedBadge
            field-path="success.success.min_terminal_velocity_mps"
            :label="t('successBody.terminalVelocity')"
          >
            <div
              class="flex items-baseline gap-2 rounded-lg border px-4 py-3"
              :class="shellClass"
            >
              <input
                :value="cfg.success.min_terminal_velocity_mps"
                type="number"
                min="0"
                max="10000"
                :disabled="isSigned"
                :class="inputClass"
                @input="
                  patchSuccess({
                    min_terminal_velocity_mps: clamp(
                      ($event.target as HTMLInputElement).value,
                      0,
                      10_000,
                    ),
                  })
                "
              />
              <span>m/s</span>
            </div>
          </ModifiedBadge>
        </label>
      </div>
      <div class="grid grid-cols-1 gap-5 md:grid-cols-2">
        <label class="space-y-1.5 text-2xs text-text-muted">
          {{ t("successBody.fuelRemaining") }}
          <div
            class="flex max-w-xs items-baseline gap-2 rounded-lg border px-4 py-3"
            :class="shellClass"
          >
            <input
              :value="cfg.success.minFuelRemainingPct"
              type="number"
              min="0"
              max="100"
              :disabled="isSigned"
              :class="inputClass"
              @input="
                patchSuccess({
                  minFuelRemainingPct: clamp(
                    ($event.target as HTMLInputElement).value,
                    0,
                    100,
                  ),
                })
              "
            />
            <span>%</span>
          </div>
        </label>
        <label
          class="flex items-center gap-3 self-end rounded-lg border px-4 py-4 text-sm text-text-secondary"
          :class="shellClass"
        >
          <input
            :checked="cfg.success.requireAllSensorsHealthy"
            type="checkbox"
            :disabled="isSigned"
            @change="
              patchSuccess({
                requireAllSensorsHealthy: ($event.target as HTMLInputElement)
                  .checked,
              })
            "
          />
          {{ t("successBody.requireSensors") }}
        </label>
      </div>
    </section>

    <section class="space-y-4 border-t border-line pt-6">
      <div class="text-2xs uppercase tracking-wide text-text-muted">
        {{ t("successBody.recoveryZone") }}
      </div>
      <p class="max-w-xl text-2xs leading-relaxed text-text-muted">
        {{ t("successBody.recoveryHint") }}
      </p>
      <div class="grid grid-cols-1 gap-5 md:grid-cols-3">
        <label
          v-for="field in ['lat_deg', 'lon_deg', 'radius_m'] as const"
          :key="field"
          class="space-y-1.5 text-2xs text-text-muted"
        >
          {{ t(`successBody.${field}`) }}
          <div
            class="flex items-baseline gap-2 rounded-lg border px-4 py-3"
            :class="shellClass"
          >
            <input
              :value="cfg.recoveryZone[field]"
              type="number"
              :min="field === 'lat_deg' ? -90 : field === 'lon_deg' ? -180 : 0"
              :max="
                field === 'lat_deg' ? 90 : field === 'lon_deg' ? 180 : 1000000
              "
              :disabled="isSigned"
              :class="inputClass"
              @input="
                patchRecovery({
                  [field]: clamp(
                    ($event.target as HTMLInputElement).value,
                    field === 'lat_deg' ? -90 : field === 'lon_deg' ? -180 : 0,
                    field === 'lat_deg'
                      ? 90
                      : field === 'lon_deg'
                        ? 180
                        : 1_000_000,
                  ),
                })
              "
            />
            <span v-if="field === 'radius_m'">m</span>
          </div>
        </label>
      </div>
    </section>

    <PageDiffPanel page-prefix="success" />
    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>

  <div v-else-if="isSigned" class="space-y-12">
    <p
      class="rounded border border-line bg-surface/40 p-6 text-sm text-text-secondary"
    >
      {{ t("successBody.signedEmpty") }}
    </p>
    <WizardFooter :pages="SIMULATION_SCENARIO_PAGES" :can-continue="canContinue" />
  </div>
</template>
