<script setup lang="ts">
import { watchEffect } from "vue";
import WizardRouteOutlet from "@/components/wizard/WizardRouteOutlet.vue";
import { STAGE_ICONS } from "@/lib/stage-icons";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { t } from "@/i18n/useI18n";

const deps = useDependenciesStore();

watchEffect(() => {
  deps.setActive("hardware");
});

const HardwareIcon = STAGE_ICONS.hardware;
</script>

<template>
  <div
    class="w-full min-w-0 space-y-4"
    data-testid="hardware-workspace-layout"
  >
    <header
      class="flex flex-col gap-3 border-b border-white/[0.06] pb-4 sm:flex-row sm:items-center sm:justify-between"
      data-testid="hardware-stage-masthead"
    >
      <div class="flex min-w-0 items-center gap-3">
        <span
          class="grid h-9 w-9 shrink-0 place-items-center rounded-xl border border-white/[0.07] bg-[linear-gradient(145deg,rgba(255,255,255,0.06),rgba(255,255,255,0.015))] text-accent shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]"
        >
          <component
            :is="HardwareIcon"
            :size="17"
            :stroke-width="1.5"
          />
        </span>
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <span class="font-mono text-[0.67rem] uppercase tracking-[0.12em] text-accent">
              {{ t("nav.pipelineCounter", { done: 6, total: 8 }) }}
            </span>
            <span class="text-white/20" aria-hidden="true">/</span>
            <span class="font-display font-medium text-text-primary">
              {{ t("pipeline.stages.hardware.title") }}
            </span>
          </div>
        </div>
      </div>
      <span class="hidden font-mono text-[0.62rem] uppercase tracking-[0.14em] text-text-muted md:block">
        HardwareConfigurationV2
      </span>
    </header>

    <!--
      The Configurator owns its canvas, catalog/editor, validation rail, and
      internal modes. The Stage shell gives that one workspace the full width
      and must not create local authoring state merely because a URL opened.
    -->
    <main
      class="min-h-[60vh] min-w-0"
      data-testid="hardware-workspace-main"
    >
      <WizardRouteOutlet />
    </main>
  </div>
</template>
