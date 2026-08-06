<script setup lang="ts">
import { computed, watchEffect } from "vue";
import { useRoute } from 'vue-router'
import { Cpu, LockKeyhole } from "lucide-vue-next";
import BurnWizardNav from '@/components/wizard/BurnWizardNav.vue'
import WizardRouteOutlet from '@/components/wizard/WizardRouteOutlet.vue'
import { STAGE_ICONS } from '@/lib/stage-icons'
import { useDependenciesStore } from '@/stores/useDependenciesStore'
import { t } from '@/i18n/useI18n'

const route = useRoute()
const deps = useDependenciesStore()

watchEffect(() => deps.setActive('burn'))

const currentTitle = computed(() => (route.meta?.title as string | undefined) ?? t('pipeline.stages.burn.title'))
const BurnIcon = STAGE_ICONS.burn
</script>

<template>
  <div class="space-y-10">
    <header class="space-y-6">
      <div class="flex flex-wrap items-center gap-3 text-2xs text-text-muted">
        <span class="text-danger">{{ t('stage8.finalTwoPersonRule') }}</span>
      </div>

      <div class="flex items-center gap-5">
        <span
          class="grid h-14 w-14 place-items-center rounded-2xl bg-graphite-surface text-accent ring-1 ring-white/5"
        >
          <component :is="BurnIcon" :size="22" :stroke-width="1.5" />
        </span>
        <h1
          class="font-display font-light text-text-primary"
          style="font-size: clamp(2rem, 4.5vw, 3rem); line-height: 1; letter-spacing: -0.025em;"
        >
          {{ t('pipeline.stages.burn.title') }}
        </h1>
      </div>

      <p class="max-w-2xl text-sm font-light leading-relaxed text-text-secondary">
        {{ t('stage8.headerSubtitle') }}
      </p>
    </header>

    <div class="h-px bg-line" />

    <div class="grid grid-cols-12 gap-x-6 gap-y-10">
      <aside class="col-span-12 lg:col-span-3" :aria-label="t('wizardChrome.navAriaLabel', { stageTitle: t('pipeline.stages.burn.title'), pageTitle: currentTitle })">
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 text-2xs text-text-muted">{{ t('stage8.burnFlow') }}</div>
          <BurnWizardNav />
        </div>
      </aside>

      <main class="col-span-12 min-h-[60vh] lg:col-span-5">
        <WizardRouteOutlet />
      </main>

      <aside class="col-span-12 lg:col-span-4">
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 flex items-center justify-between">
            <div class="text-2xs text-text-muted">{{ t('stage8.burnStatus') }}</div>
            <div class="text-2xs tabular-nums text-warning">
              {{ t('stage8.contained') }}
            </div>
          </div>

          <div
            class="space-y-4 rounded-xl border border-line bg-graphite-deeper p-5"
            style="
              background:
                radial-gradient(ellipse 60% 60% at 50% 35%, rgba(79, 184, 214, 0.06), transparent 70%),
                #060708;
            "
          >
            <div class="flex items-center gap-3">
              <Cpu :size="14" :stroke-width="1.5" class="text-accent" />
              <span class="text-2xs text-text-muted">{{ t('stage8.pipeline') }}</span>
            </div>
            <ul class="space-y-1.5 font-mono text-2xs">
              <li class="flex items-baseline justify-between border-b border-line/40 pb-1.5">
                <span class="text-text-muted">{{ t('stage8.targetLabel') }}</span>
                <span class="text-warning">{{ t('stage8.blocked') }}</span>
              </li>
              <li class="flex items-baseline justify-between border-b border-line/40 pb-1.5">
                <span class="text-text-muted">{{ t('stage8.buildLabel') }}</span>
                <span class="text-warning">
                  {{ t('stage8.blocked') }}
                </span>
              </li>
              <li class="flex items-baseline justify-between border-b border-line/40 pb-1.5">
                <span class="text-text-muted">{{ t('stage8.signatures') }}</span>
                <span class="text-warning">
                  <LockKeyhole :size="11" :stroke-width="1.6" class="-mt-px inline" />
                  {{ t('stage8.blocked') }}
                </span>
              </li>
              <li class="flex items-baseline justify-between">
                <span class="text-text-muted">{{ t('stage8.uploadLabel') }}</span>
                <span class="text-warning">
                  {{ t('stage8.blocked') }}
                </span>
              </li>
            </ul>
          </div>
          <p class="mt-3 text-2xs leading-relaxed text-text-muted">
            <span class="font-mono text-warning">flight_execution_v2_contained</span>
            · {{ t('stage8.containmentHint') }}
          </p>
        </div>
      </aside>
    </div>
  </div>
</template>
