<script setup lang="ts">
/**
 * Vertical sub-step rail for the Stage 2 (Mission) wizard. Thin wrapper
 * over BaseWizardNav with the same ordering policy used by the router guard.
 * Keeping both doors on one resolver prevents a disabled pill from being
 * bypassed with a direct URL.
 */
import { SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";
import {
  policyForStage,
  resolveStageRedirect,
} from "@/router/wizardOrderingGuard";
import BaseWizardNav from "./BaseWizardNav.vue";
import { t } from "@/i18n/useI18n";

function requireMissionOrderingPolicy() {
  const policy = policyForStage("mission");
  if (policy === null) {
    throw new Error("Mission wizard ordering policy is not registered.");
  }
  return policy;
}
const orderingPolicy = requireMissionOrderingPolicy();

/**
 * Layout orientation pass-through to the shared base. Default `vertical`
 * preserves the legacy left-rail behaviour; `MissionWizardLayout` opts
 * into `horizontal` (J-WIZARD-HORIZONTAL-NAV, 2026-06-07) so the
 * wizard's left rail flips to a top strip and the form + per-page
 * right rail (globe / launcher3d) reclaim the freed width.
 *
 * @see BaseWizardNav.vue prop docstring
 */
withDefaults(
  defineProps<{
    orientation?: "vertical" | "horizontal";
  }>(),
  { orientation: "vertical" },
);

function isCompleted(slug: string): boolean {
  return orderingPolicy.isCompleted(slug);
}

function isAccessible(slug: string): boolean {
  return resolveStageRedirect(orderingPolicy, slug) === true;
}
</script>

<template>
  <BaseWizardNav
    :pages="SIMULATION_SCENARIO_PAGES"
    :is-completed="isCompleted"
    :is-accessible="isAccessible"
    :label="t('stage2.navAriaLabel')"
    i18n-prefix="stage2.pages"
    :orientation="orientation"
  />
</template>
