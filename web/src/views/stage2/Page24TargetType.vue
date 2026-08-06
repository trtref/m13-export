<script setup lang="ts">
/**
 * Stage 2.4 — Target type (DESIGN_VISION §4).
 */
import { computed, inject, onMounted, watch, type Ref } from "vue";
import { CircleSlash2, Lock, MapPin, Plane, Square } from "lucide-vue-next";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import EnumPickerCard from "@/components/wizard/EnumPickerCard.vue";
import PageDiffPanel from "@/components/wizard/PageDiffPanel.vue";
import TargetTypeVisualizer from "@/components/mission/TargetTypeVisualizer.vue";
import { t } from "@/i18n/useI18n";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import {
  SIMULATION_SCENARIO_PAGES,
  isTargetTypeCompatible,
  reconcileTargetType,
  targetTypeChangePatch,
} from "@/types/simulationScenario";
import type { TargetType } from "@/types/simulationScenario";

const mission = useSimulationScenarioStore();

const types = computed<
  { value: TargetType; title: string; summary: string; Icon: unknown }[]
>(() => [
  {
    value: "stationary",
    title: t("targetTypeBody.stationaryTitle"),
    summary: t("targetTypeBody.stationarySummary"),
    Icon: MapPin,
  },
  {
    value: "moving",
    title: t("targetTypeBody.movingTitle"),
    summary: t("targetTypeBody.movingSummary"),
    Icon: Plane,
  },
  {
    value: "area",
    title: t("targetTypeBody.areaTitle"),
    summary: t("targetTypeBody.areaSummary"),
    Icon: Square,
  },
  {
    value: "none",
    title: t("targetTypeBody.noneTitle"),
    summary: t("targetTypeBody.noneSummary"),
    Icon: CircleSlash2,
  },
]);

// J-R7.51 (GAP D) — the Stage 2.1 regime constrains which target types are
// admissible (data-collection→none, intercept→moving, ballistic/glide→
// stationary|area, cruise→stationary|moving|area). Incompatible types are
// disabled with a reason so the operator sees WHY (Rule #18 disabled+tooltip
// pattern), and a stale/forced selection is reconciled on entry + whenever the
// regime changes.
const missionType = computed(() => mission.draft.missionType);

// J-R7.54 (GAP G) — signed missions are frozen (GAP F store guard); disable the
// radios so a signed draft is visibly + accessibly read-only (Rule #23 mirror).
// J-CAT-LIVE §3.5 — honour the central wizard lock (catalog-reference
// mode locks every page); fall back to the legacy signed-draft guard when
// no provider is present. Keeps the `isSigned` name the template binds to.
const injectedWizardLocked = inject<Ref<boolean> | null>("wizardLocked", null);
const isSigned = computed(
  () => injectedWizardLocked?.value ?? mission.signedAt !== null,
);
const isCatalogReferenceReadOnly = computed(
  () => isSigned.value && mission.signedAt === null,
);

function isAllowed(tt: TargetType): boolean {
  return isTargetTypeCompatible(missionType.value, tt);
}

function isSelectable(tt: TargetType): boolean {
  return isAllowed(tt) && !isSigned.value;
}

function disabledReason(tt: TargetType): string {
  if (isAllowed(tt)) {
    return isCatalogReferenceReadOnly.value
      ? t("targetTypeBody.readOnlyTooltip")
      : "";
  }
  const regime = missionType.value;
  return regime ? t("targetTypeBody.notAvailable", { regime }) : "";
}

function reconcile() {
  const next = reconcileTargetType(missionType.value, mission.draft.targetType);
  if (next !== mission.draft.targetType) {
    // Clear a now-mismatched target too, else the persist-wire PATCH 422s on
    // the server's _target_matches_target_type validator (Rule #31 L3b).
    mission.update(targetTypeChangePatch(next, mission.draft.target));
  }
}

onMounted(reconcile);
watch(missionType, reconcile);

function pick(tt: TargetType) {
  if (!isSelectable(tt)) return;
  // Switching type invalidates a stale target of a different shape; clearing it
  // keeps the draft consistent across the persist boundary (Rule #31 L3b) and
  // lets Page 2.5 re-bootstrap the right shape on entry.
  mission.update(targetTypeChangePatch(tt, mission.draft.target));
}

const canContinue = computed(() => mission.draft.targetType !== null);
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t("wizardChrome.pageLabel", { page: "2.4" }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t("stage2.page24.title") }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{ t("stage2.page24.subtitle") }}
      </p>
      <p
        v-if="missionType"
        class="max-w-md text-2xs font-light leading-relaxed text-text-muted"
        data-testid="regime-target-hint"
      >
        {{ t("targetTypeBody.regimeHint", { regime: missionType }) }}
      </p>
    </header>

    <div
      v-if="isCatalogReferenceReadOnly"
      data-testid="target-type-readonly-notice"
      class="flex max-w-3xl items-start gap-3 rounded-md border border-warning/35 bg-warning/[0.035] px-4 py-3 text-sm text-text-secondary shadow-[0_0_0_1px_rgba(255,255,255,0.02)]"
      role="status"
      aria-live="polite"
    >
      <Lock
        :size="16"
        :stroke-width="1.8"
        class="mt-0.5 shrink-0 text-warning"
        aria-hidden="true"
      />
      <div class="space-y-1">
        <div class="font-medium text-warning">
          {{ t("targetTypeBody.readOnlyTitle") }}
        </div>
        <p class="leading-relaxed">
          {{ t("targetTypeBody.readOnlyBody") }}
        </p>
      </div>
    </div>

    <!-- J-MIS.RESIDUAL.STAGE2-ENUM (2026-06-02) — the recommended_mission
         carries `regime` which the converter reconciles via reconcileTargetType
         onto `draft.targetType` (Rule #23). Diverging from the recommended
         target type triggers the same per-field diff UI the numeric pages use.

         J-MIS-PAGE21-PAGE24-DEDUP (Finding #6 closure, 2026-06-04 night):
         the ~92 lines of duplicated `<button>` template (v-if wrapped in
         <ModifiedBadge> + v-else plain, both branches carrying the inner
         warning `<div>` for the disabledReason) collapsed into a single
         <EnumPickerCard> instantiation. The card encapsulates the
         radiogroup-cell visual contract + the field-path-keyed badge
         conditional + the optional inside-card warning text (which Page 2.4
         uses to disclose "Not available for a glide mission" for incompatible
         target types). Sibling of the Page 2.1 mission-type picker that
         landed the same component first; both pages now share one source of
         truth for the radiogroup-card visual + interaction contract
         (Rule #23 — one component, two callers).
    -->
    <div class="space-y-5">
      <ul
        class="grid grid-cols-1 gap-3 sm:grid-cols-2"
        :class="
          isCatalogReferenceReadOnly
            ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
            : ''
        "
        role="radiogroup"
        :aria-label="t('targetTypeBody.ariaLabel')"
        data-testid="target-type-section"
      >
        <li
          v-for="tt in types"
          :key="tt.value"
        >
          <EnumPickerCard
            :selected="mission.draft.targetType === tt.value"
            :disabled="!isSelectable(tt.value)"
            :disabled-tooltip="disabledReason(tt.value) || undefined"
            :disabled-reason="
              !isAllowed(tt.value) ? disabledReason(tt.value) : undefined
            "
            :read-only-disabled="
              isCatalogReferenceReadOnly && isAllowed(tt.value)
            "
            :title="tt.title"
            :summary="tt.summary"
            :icon="tt.Icon as never"
            field-path="targetType"
            visual-emphasis
            :badge-label="t('targetTypeBody.badgeLabel')"
            :testid="`target-type-${tt.value}`"
            @select="pick(tt.value)"
          />
        </li>
      </ul>

      <TargetTypeVisualizer
        :target-type="mission.draft.targetType"
        :target="mission.draft.target"
      />
    </div>

    <!-- Per-page diff panel — collapses when no divergence from the rocket's
         verified recommended_mission target type (Rule #23 sibling of the
         panels on Pages 2.2/2.3/2.5/2.6/2.8/2.9). -->
    <PageDiffPanel page-prefix="targetType" />

    <WizardFooter
      :pages="SIMULATION_SCENARIO_PAGES"
      :can-continue="canContinue"
    />
  </div>
</template>
