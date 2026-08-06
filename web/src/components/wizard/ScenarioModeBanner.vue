<script setup lang="ts">
/**
 * Backend-stamped scenario mode disclosure.
 *
 * Catalog-reference mode is intentionally read-only: the backend owns the
 * scenario provenance, lock flag, and completeness gaps. Known server gap
 * shapes are localized, while the raw technical path stays visible so missing
 * catalog inputs are not softened into wizard defaults.
 */
import { computed } from "vue";
import {
  AlertTriangle,
  BookOpen,
  ChevronDown,
  ShieldCheck,
} from "lucide-vue-next";

import { t } from "@/i18n/useI18n";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

const props = withDefaults(defineProps<{ inline?: boolean }>(), {
  inline: false,
});

const scenario = useScenarioStore();
const vehicle = useVehicleStore();

const meta = computed(() => scenario.currentScenarioMeta);
const isVehicleSigned = computed(() => vehicle.signedAt !== null);
const modeLabel = computed(() => {
  if (isVehicleSigned.value) return t("scenarioMode.kind.signedVehicle");
  switch (scenario.currentScenarioMode) {
    case "catalog-reference":
      return t("scenarioMode.kind.catalogReference");
    case "catalog-customized":
      return t("scenarioMode.kind.catalogCustomized");
    case "template":
      return t("scenarioMode.kind.template");
    case "user-saved":
      return t("scenarioMode.kind.userSaved");
    default:
      return null;
  }
});
const hasBanner = computed(
  () => isVehicleSigned.value || Boolean(meta.value && modeLabel.value),
);
const ModeIcon = computed(() =>
  isVehicleSigned.value ? ShieldCheck : BookOpen,
);
const gaps = computed(() =>
  isVehicleSigned.value ? [] : (meta.value?.catalogCompleteness?.gaps ?? []),
);
const gapDetails = computed(() => gaps.value.map(describeCatalogGap));
const rootClass = computed(() =>
  props.inline
    ? "inline-flex w-fit min-w-[8rem] max-w-[14rem] shrink-0 rounded border border-line bg-graphite-panel/70 px-2 py-1 text-xs text-text-secondary"
    : "rounded border border-line bg-graphite-panel/70 px-3 py-2 text-2xs text-text-secondary",
);
const showScenarioIdentity = computed(
  () => !props.inline && (meta.value !== null || isVehicleSigned.value),
);
const identityName = computed(
  () => meta.value?.name || vehicle.draft.name || null,
);
const sourceRocketId = computed(() =>
  isVehicleSigned.value ? null : (meta.value?.sourceRocketId ?? null),
);
const sourceVehicleId = computed(
  () =>
    (isVehicleSigned.value ? vehicle.serverId : meta.value?.sourceVehicleId) ??
    null,
);
const isLocked = computed(
  () =>
    isVehicleSigned.value ||
    scenario.currentScenarioMode === "catalog-reference" ||
    meta.value?.locked === true,
);

function fieldLabel(path: string): string {
  const key = `scenarioMode.fields.${path.replaceAll(".", "_")}`;
  const hit = t(key);
  return hit === key ? path : hit;
}

function fixTarget(path: string): string {
  const normalized = path.replaceAll(".", "_");
  const key = `scenarioMode.fixTargets.${normalized}`;
  const hit = t(key, { path });
  return hit === key ? t("scenarioMode.fixTargets.catalogYaml", { path }) : hit;
}

function describeCatalogGap(gap: string): {
  problem: string;
  where: string;
  action: string;
  raw: string;
} {
  const missing = gap.match(/^missing-catalog-input:\s*(.+)$/);
  if (missing) {
    const path = missing[1]?.trim() ?? "";
    return {
      problem: t("scenarioMode.gapProblems.missingCatalogInput", {
        field: fieldLabel(path),
        path,
      }),
      where: fixTarget(path),
      action: t("scenarioMode.gapActions.missingCatalogInput"),
      raw: gap,
    };
  }

  const partial = gap.match(/^(.+?)\s+is\s+partial$/);
  if (partial) {
    const path = partial[1]?.trim() ?? "";
    return {
      problem: t("scenarioMode.gapProblems.partialCatalogInput", {
        field: fieldLabel(path),
        path,
      }),
      where: fixTarget(path),
      action: t("scenarioMode.gapActions.partialCatalogInput"),
      raw: gap,
    };
  }

  return {
    problem: t("scenarioMode.gapProblems.raw", { gap }),
    where: t("scenarioMode.fixTargets.raw"),
    action: t("scenarioMode.gapActions.raw"),
    raw: gap,
  };
}
</script>

<template>
  <section
    v-if="hasBanner"
    data-testid="wizard-scenario-mode-banner"
    :data-layout="inline ? 'inline-bounded' : 'full'"
    :class="rootClass"
  >
    <div
      :class="[
        'flex min-w-0 max-w-full items-center gap-x-2 gap-y-1.5',
        inline ? 'flex-nowrap' : 'flex-wrap',
      ]"
    >
      <span
        class="inline-flex min-w-0 max-w-full items-center gap-1.5 rounded border px-2 py-0.5"
        :class="[
          inline ? 'font-sans' : 'font-mono uppercase',
          inline && isVehicleSigned
            ? 'border-transparent bg-transparent px-0.5 text-text-muted'
            : 'border-accent/30 bg-accent/10 text-accent',
        ]"
        data-testid="wizard-scenario-mode-kind"
        :title="modeLabel ?? undefined"
        :aria-label="modeLabel ?? undefined"
      >
        <component
          :is="ModeIcon"
          class="shrink-0"
          :size="12"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <span class="truncate">
          {{ modeLabel }}
          <template v-if="inline && isVehicleSigned">
            · {{ t("scenarioMode.locked") }}
          </template>
        </span>
      </span>
      <span
        v-if="showScenarioIdentity && identityName"
        class="max-w-[18rem] truncate"
        data-testid="wizard-scenario-mode-name"
      >
        {{ identityName }}
      </span>
      <span
        v-if="showScenarioIdentity && sourceVehicleId"
        class="font-mono text-text-muted"
        data-testid="wizard-scenario-mode-vehicle"
      >
        {{ sourceVehicleId }}
      </span>
      <span
        v-if="showScenarioIdentity && sourceRocketId"
        class="font-mono text-text-muted"
        data-testid="wizard-scenario-mode-rocket"
      >
        {{ sourceRocketId }}
      </span>
      <span
        v-if="isLocked && !(inline && isVehicleSigned)"
        class="rounded border border-line/80 px-1.5 py-0.5 text-text-muted"
        data-testid="wizard-scenario-mode-locked"
      >
        {{ t("scenarioMode.locked") }}
      </span>
      <details
        v-if="gaps.length > 0"
        class="group relative"
        data-testid="wizard-scenario-mode-gap-list"
      >
        <summary
          class="inline-flex cursor-pointer list-none items-center gap-1.5 rounded border border-warning/35 bg-warning/10 px-2 py-0.5 font-medium text-warning transition-colors hover:bg-warning/15 focus:outline-none focus-visible:ring-1 focus-visible:ring-warning/70 [&::-webkit-details-marker]:hidden"
          data-testid="wizard-scenario-mode-gaps"
          :title="t('scenarioMode.catalogGapsSummaryHint')"
        >
          <AlertTriangle
            :size="12"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          <span>
            {{
              t(
                gaps.length === 1
                  ? "scenarioMode.catalogGapSingular"
                  : "scenarioMode.catalogGapPlural",
                { n: gaps.length },
              )
            }}
          </span>
          <ChevronDown
            :size="12"
            :stroke-width="1.8"
            class="transition-transform group-open:rotate-180"
            aria-hidden="true"
          />
        </summary>
        <div
          class="absolute right-0 top-full z-30 mt-2 w-[min(32rem,calc(100vw-3rem))] rounded border border-line bg-graphite-elevated p-3 shadow-elevated"
        >
          <div class="flex items-start gap-2">
            <AlertTriangle
              :size="14"
              :stroke-width="1.8"
              class="mt-0.5 shrink-0 text-warning"
              aria-hidden="true"
            />
            <div class="min-w-0">
              <div class="text-3xs font-medium uppercase text-text-muted">
                {{ t("scenarioMode.catalogGapsTitle") }}
              </div>
              <p
                class="mt-1 max-w-[28rem] text-2xs leading-relaxed text-text-secondary"
                data-testid="wizard-scenario-mode-gaps-intro"
              >
                {{ t("scenarioMode.catalogGapsIntro") }}
              </p>
            </div>
          </div>
          <ul class="mt-3 space-y-2">
            <li
              v-for="(gap, idx) in gapDetails"
              :key="`${idx}:${gap.raw}`"
              class="rounded-md border border-warning/20 bg-warning/[0.035] p-2.5 text-2xs leading-relaxed text-text-secondary"
              :data-testid="`wizard-scenario-mode-gap-${idx}`"
            >
              <dl class="space-y-2">
                <div>
                  <dt class="font-mono text-3xs uppercase text-warning/90">
                    {{ t("scenarioMode.problemLabel") }}
                  </dt>
                  <dd :data-testid="`wizard-scenario-mode-gap-${idx}-problem`">
                    {{ gap.problem }}
                  </dd>
                </div>
                <div>
                  <dt class="font-mono text-3xs uppercase text-text-muted">
                    {{ t("scenarioMode.whereLabel") }}
                  </dt>
                  <dd :data-testid="`wizard-scenario-mode-gap-${idx}-where`">
                    {{ gap.where }}
                  </dd>
                </div>
                <div>
                  <dt class="font-mono text-3xs uppercase text-text-muted">
                    {{ t("scenarioMode.nextActionLabel") }}
                  </dt>
                  <dd :data-testid="`wizard-scenario-mode-gap-${idx}-action`">
                    {{ gap.action }}
                  </dd>
                </div>
              </dl>
              <div
                class="mt-2 rounded border border-line/70 bg-graphite-deeper/50 px-2 py-1 font-mono text-3xs text-text-muted"
                :data-testid="`wizard-scenario-mode-gap-${idx}-raw`"
              >
                <span class="uppercase">{{
                  t("scenarioMode.rawGapLabel")
                }}</span>
                <span class="mx-1 text-text-tertiary">·</span>
                <span class="break-all">{{ gap.raw }}</span>
              </div>
            </li>
          </ul>
        </div>
      </details>
    </div>
  </section>
</template>
