<script setup lang="ts">
/**
 * Stage 1.0 — Identity (DESIGN_VISION §3.0 + §3.1).
 *
 * J-R7.31.20 (2026-05-24) — Rule #22 maintainability split. The
 * page was 700 LOC pre-refactor; the audit recommended a 3-section
 * extraction so each operator-facing concern owns its own component +
 * its own test surface. This host is now a thin composition + the
 * continue-gate predicate the wizard footer consumes:
 *
 *   * `<IdentityNameField>`   — input + sanitizer
 *                               (Bug #1 + J-R7.31.16 closure).
 *   * `<IdentityFamilyPicker>` — four broad class cards only
 *                               (Tactical / Interceptor / Cruise / Glide).
 *
 * Continue gate stays here too: `canContinue` reads ONLY the store
 * fields the sub-components write to, so the wizard footer's
 * unlock predicate is independent of any sub-component re-render.
 * J-REMOVE-FAMILY-REFINEMENT-SELECT (2026-07-03) — Page 1.0 keeps the
 * four broad class cards, but no longer exposes the detailed canonical
 * family select.
 *
 * J-REMOVE-IDENTITY-SOURCE-SURFACE (2026-07-03) — source/new/clone
 * entry points live in Rocket Library. Page 1.0 does not render a
 * source banner or source picker.
 */
import { computed, inject, type Ref } from "vue";
import { Lock } from "lucide-vue-next";
import WizardPageHeader from "@/components/wizard/WizardPageHeader.vue";
import WizardFooter from "@/components/wizard/WizardFooter.vue";
import IdentityNameField from "@/views/stage1/identity/IdentityNameField.vue";
import IdentityFamilyPicker from "@/views/stage1/identity/IdentityFamilyPicker.vue";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { WIZARD_PAGES } from "@/types/vehicle";
import { t } from "@/i18n/useI18n";

const vehicle = useVehicleStore();
const isReadOnly = inject<Ref<boolean>>(
  "wizardSigned",
  computed(() => false),
);
const readOnlyCopyPrefix = computed(() =>
  vehicle.signedAt !== null ? "signedReadOnly" : "readOnly",
);

const canContinue = computed(
  () => vehicle.draft.name.trim().length > 0 && vehicle.draft.family !== null,
);
</script>

<template>
  <div class="max-w-5xl space-y-8 pb-8">
    <WizardPageHeader page="1.0" :title="t('stage1.page10.title')">
      {{ t("stage1.page10.subtitle") }}
    </WizardPageHeader>

    <div
      v-if="isReadOnly"
      class="flex items-start gap-2 rounded border border-warning/40 bg-warning/[0.07] px-3 py-2 text-2xs leading-relaxed text-warning"
      data-testid="identity-readonly-notice"
    >
      <Lock :size="13" :stroke-width="1.8" class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <div class="font-medium">
          {{ t(`identity.${readOnlyCopyPrefix}Title`) }}
        </div>
        <p class="mt-0.5 text-warning/85">
          {{ t(`identity.${readOnlyCopyPrefix}Body`) }}
        </p>
      </div>
    </div>

    <section
      class="space-y-6 border-y border-line/70 bg-graphite-surface/30 px-5 py-6 shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] sm:px-6"
      :class="
        isReadOnly
          ? 'rounded-lg bg-warning/[0.015] outline outline-1 outline-offset-4 outline-warning/35'
          : ''
      "
      data-testid="identity-readonly-surface"
    >
      <IdentityNameField />
      <div class="border-t border-line/70 pt-6">
        <IdentityFamilyPicker />
      </div>
    </section>

    <div>
      <WizardFooter :pages="WIZARD_PAGES" :can-continue="canContinue" />
    </div>
  </div>
</template>
