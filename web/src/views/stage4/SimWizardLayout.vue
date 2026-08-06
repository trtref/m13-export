<script setup lang="ts">
/**
 * Stage 4 — Simulate wizard shell.
 *
 * Stage 4 is currently a single Cinema surface. The layout owns only the
 * stage header, optional multi-page nav, and cross-page warnings; Cinema owns
 * its own run status and replay HUD so KPI cards are not repeated around it.
 */
import { computed, onMounted, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import SimWizardNav from '@/components/wizard/SimWizardNav.vue'
import WizardRouteOutlet from '@/components/wizard/WizardRouteOutlet.vue'
import RunWarningsBanner from '@/components/verify/RunWarningsBanner.vue'
import { STAGE_ICONS } from '@/lib/stage-icons'
import { useDependenciesStore } from '@/stores/useDependenciesStore'
import { useSimStore } from '@/stores/useSimStore'
import { SIM_PAGES } from '@/types/sim'
import { t } from '@/i18n/useI18n'

const route = useRoute()
const deps = useDependenciesStore()
const sim = useSimStore()

watchEffect(() => {
  deps.setActive('simulate')
})

onMounted(() => {
  sim.ensureCreated()
})

const currentTitle = computed(() => (route.meta?.title as string | undefined) ?? t('pipeline.stages.simulate.title'))
const SimulateIcon = STAGE_ICONS.simulate
const hasStageNav = computed(() => SIM_PAGES.length > 1)
</script>

<template>
  <div class="space-y-4">
    <!--
      Header — single-line compact layout (J-WIZARD-COMPACT-HEADER
      2026-06-08, mirrors VehicleWizardLayout + MissionWizardLayout).
      Pre-fix ~225px vertical chrome → ~50px post-fix. Description
      stays in the icon `:title` tooltip + sr-only span for a11y.
    -->
    <header
      v-if="hasStageNav"
      class="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line pb-3"
      data-testid="simulate-stage-header"
    >
      <div class="flex items-center gap-2 text-2xs text-text-muted">
        <span>{{ t('nav.pipelineCounter', { done: 4, total: 8 }) }}</span>
        <span class="opacity-40">·</span>
        <span class="text-accent">{{ t('pipeline.stages.simulate.title') }}</span>
      </div>
      <span
        class="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-graphite-surface text-accent ring-1 ring-white/5"
        :title="t('stage4.headerSubtitle')"
        aria-hidden="true"
      >
        <component :is="SimulateIcon" :size="18" :stroke-width="1.5" />
      </span>
      <h1
        class="min-w-0 truncate font-display text-xl font-light leading-tight text-text-primary"
      >
        {{ t('pipeline.stages.simulate.title') }}
      </h1>
      <span class="sr-only">{{ t('stage4.headerSubtitle') }}</span>
    </header>
    <h1 v-else class="sr-only">
      {{ t('pipeline.stages.simulate.title') }}
    </h1>

    <div
      v-if="sim.lastRunWarnings.length > 0"
      class="relative z-[60] flex justify-end"
      data-testid="sim-layout-warnings-mount"
    >
      <RunWarningsBanner :warnings="sim.lastRunWarnings" icon-popover />
    </div>

    <div class="grid grid-cols-12 gap-x-6 gap-y-10">
      <aside
        v-if="hasStageNav"
        class="col-span-12 lg:col-span-3"
        :aria-label="t('wizardChrome.navAriaLabel', { stageTitle: t('pipeline.stages.simulate.title'), pageTitle: currentTitle })"
      >
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 text-2xs text-text-muted">{{ t('wizardChrome.wizardPages') }}</div>
          <SimWizardNav />
        </div>
      </aside>

      <main
        class="col-span-12 min-h-[60vh]"
        :class="hasStageNav ? 'lg:col-span-9' : 'lg:col-span-12'"
      >
        <WizardRouteOutlet />
      </main>
    </div>
  </div>
</template>
