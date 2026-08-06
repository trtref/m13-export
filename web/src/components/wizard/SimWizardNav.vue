<script setup lang="ts">
/**
 * Vertical sub-step rail for the Stage 4 (Simulate) wizard. Thin wrapper
 * over BaseWizardNav.
 *
 * Accessibility and completion both require a completed, trustworthy run.
 * Envelope violations remain visible in the resulting review sidecars but
 * never terminate the run or create a special flight state.
 */
import { SIM_PAGES } from "@/types/sim";
import { useSimStore } from "@/stores/useSimStore";
import BaseWizardNav from "./BaseWizardNav.vue";
import { t } from "@/i18n/useI18n";

const sim = useSimStore();

function isCompleted(slug: string): boolean {
  switch (slug) {
    case "run":
      // Completion = clean pass (Rule #38).
      return sim.hasConfig && sim.hasVerdict;
    case "charts":
      return sim.draft.charts !== null;
    case "map":
      return sim.draft.map !== null;
    case "cinema":
      return sim.draft.cinema !== null;
    case "review":
      return false;
    // J-R7.34.9 — Compare view has no completion state (the operator
    // re-dispatches scenarios on demand). Stays Circle, never Check.
    case "compare":
      return false;
    default:
      return false;
  }
}

function isAccessible(slug: string): boolean {
  if (SIM_PAGES.find((p) => p.slug === slug)?.alwaysAccessible) return true;
  // Review pages require trustworthy terminal telemetry.
  return sim.hasConfig && sim.hasResult;
}
</script>

<template>
  <BaseWizardNav
    :pages="SIM_PAGES"
    :is-completed="isCompleted"
    :is-accessible="isAccessible"
    :label="t('stage4.navAriaLabel')"
    i18n-prefix="stage4.pages"
  />
</template>
