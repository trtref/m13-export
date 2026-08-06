<script setup lang="ts">
/**
 * Vertical sub-step rail for the Stage 1 (Vehicle) wizard.
 *
 * Thin wrapper over BaseWizardNav: supplies the vehicle page list +
 * the per-page completion predicate + the BASICS-first accessibility
 * policy. Shared chrome (icons, layout, routing) lives in the base.
 */
import { WIZARD_PAGES } from "@/types/vehicle";
import { useVehicleStore } from "@/stores/useVehicleStore";
import BaseWizardNav from "./BaseWizardNav.vue";
import { t } from "@/i18n/useI18n";

const vehicle = useVehicleStore();

/**
 * Layout orientation pass-through to the shared base. Default `vertical`
 * preserves every existing caller; `VehicleWizardLayout` opts into
 * `horizontal` so the wizard's left rail flips to a top strip and the
 * form + 3D preview reclaim the freed width.
 *
 * @see BaseWizardNav.vue prop docstring
 */
withDefaults(
  defineProps<{
    orientation?: "vertical" | "horizontal";
  }>(),
  { orientation: "vertical" },
);

/**
 * A page is "completed" when its slice of the draft has data. The 4 basics
 * (1.0–1.3) gate everything else; once they're in, the user can jump to any
 * later page freely (their order doesn't depend on each other in the same way).
 */
function isCompleted(slug: string): boolean {
  switch (slug) {
    case "entry":
      return vehicle.hasIdentity;
    case "mission-class":
      return vehicle.hasMissionClass;
    case "frame":
      return vehicle.hasFrame;
    case "stages":
      // J-R7.11.0 — Per-stage authoring requirement for multi-stage.
      // For single-stage drafts this is identical to `hasStages`; for
      // two-stage / multi-stage drafts it additionally requires that
      // every stage carries authored propulsion (no DEFAULT sentinel).
      return vehicle.hasAuthoredStages;
    case "components":
      return vehicle.draft.components !== null;
    // J-ARCH-PYRO-MOVE — 'pyrotechnics' slug removed from WIZARD_PAGES.
    // Pyro hardware lives in Stage 6.5; staging events in Page 1.3.
    case "seeker":
      // J-R7.10.5 — Sidebar checkmark for Stage 1.5b. Pre-fix this
      // slug fell through to `default` (always `false`) so the
      // checkmark never lit even when `seekerConfig` was authored.
      return vehicle.draft.seekerConfig !== null;
    case "mass":
      // J-R7.11.4 Phase E — per-stage authoring completeness.
      // Single-stage rockets stay bit-exact (legacy "rocket-level
      // blob exists" check); multi-stage rockets require every stage
      // to carry a non-degenerate massProperties blob.
      return vehicle.hasAuthoredMassPerStage;
    case "aerodynamics":
      return vehicle.draft.aerodynamics !== null;
    case "thermal":
      return vehicle.draft.thermal !== null;
    case "review":
      return false; // review is the gate itself
    default:
      return false;
  }
}

const BASICS = ["entry", "mission-class", "frame", "stages"] as const;

function isAccessible(slug: string): boolean {
  const idx = WIZARD_PAGES.findIndex((p) => p.slug === slug);
  if (idx >= 0 && WIZARD_PAGES[idx].alwaysAccessible) return true;

  // For the 4 basics, enforce strict ordering.
  if ((BASICS as readonly string[]).includes(slug)) {
    for (let i = 0; i < idx; i++) {
      if (!isCompleted(WIZARD_PAGES[i].slug)) return false;
    }
    return true;
  }

  // Once the basics are done, every later page is freely reachable.
  return BASICS.every((b) => isCompleted(b));
}
</script>

<template>
  <BaseWizardNav
    :pages="WIZARD_PAGES"
    :is-completed="isCompleted"
    :is-accessible="isAccessible"
    :label="t('stage1.navAriaLabel')"
    i18n-prefix="stage1.pages"
    :orientation="orientation"
  />
</template>
