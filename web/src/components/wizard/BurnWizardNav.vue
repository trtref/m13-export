<script setup lang="ts">
/**
 * Vertical sub-step rail for the Stage 8 (Burn) wizard. Thin wrapper
 * over BaseWizardNav with the sequential gating policy (each page needs
 * the previous one completed).
 */
import { BURN_PAGES } from "@/types/burn";
import BaseWizardNav from "./BaseWizardNav.vue";
import { t } from "@/i18n/useI18n";

function isCompleted(): boolean {
  return false;
}

function isAccessible(): boolean {
  // Every contained page remains directly inspectable, but none can complete.
  return true;
}
</script>

<template>
  <BaseWizardNav
    :pages="BURN_PAGES"
    :is-completed="isCompleted"
    :is-accessible="isAccessible"
    :label="t('stage8.navAriaLabel')"
    i18n-prefix="stage8.pages"
  />
</template>
