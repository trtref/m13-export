<script setup lang="ts">
/**
 * Stage 5 — Verify wizard shell.
 *
 * A sticky horizontal gate timeline keeps all seven Verify pages visible.
 * Below it, the current page and live PASS/FAIL suite summary use an 8+4 grid.
 */
import { computed, onMounted, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { AlertTriangle, Check, Info, Loader2, X, Hourglass } from 'lucide-vue-next'
import VerifyWizardNav from '@/components/wizard/VerifyWizardNav.vue'
import WizardRouteOutlet from '@/components/wizard/WizardRouteOutlet.vue'
import { STAGE_ICONS } from '@/lib/stage-icons'
import { useDependenciesStore } from '@/stores/useDependenciesStore'
import { useVerifyStore } from '@/stores/useVerifyStore'
import type { SuiteId } from '@/types/verify'
import { t } from '@/i18n/useI18n'
import { suiteStatusPresentation } from '@/lib/verify-presentation'

const route = useRoute()
const deps = useDependenciesStore()
const verify = useVerifyStore()

watchEffect(() => {
  deps.setActive('verify')
})

onMounted(async () => {
  verify.ensureCreated()
  await verify.hydrateFromServer()
})

const currentTitle = computed(() => (route.meta?.title as string | undefined) ?? t('pipeline.stages.verify.title'))
const VerifyIcon = STAGE_ICONS.verify

const SUITES = computed<{ id: SuiteId; label: string }[]>(() => [
  { id: 'property', label: t('stage5.suite.property') },
  { id: 'differential', label: t('stage5.suite.differential') },
  { id: 'sentinel', label: t('stage5.suite.sentinel') },
  { id: 'sanitizer', label: t('stage5.suite.sanitizer') },
])

function statusBadge(id: SuiteId) {
  const presentation = suiteStatusPresentation(verify.draft.suites[id].status)
  const icons = { check: Check, x: X, loader: Loader2, info: Info, alert: AlertTriangle, hourglass: Hourglass }
  const tones = { success: 'text-success', danger: 'text-danger', accent: 'text-accent', warning: 'text-warning', muted: 'text-text-muted' }
  return {
    Icon: icons[presentation.icon],
    label: presentation.label,
    cls: `${tones[presentation.tone]}${presentation.spinning ? ' animate-spin' : ''}`,
  }
}
</script>

<template>
  <div class="min-w-0 space-y-10">
    <header class="space-y-6">
      <div class="flex flex-wrap items-center gap-3 text-2xs text-text-muted">
        <span>{{ t('nav.pipelineCounter', { done: 5, total: 8 }) }}</span>
        <span class="opacity-40">·</span>
        <span class="text-warning">{{ t('stage5.testGate') }}</span>
      </div>

      <div class="flex items-center gap-5">
        <span
          class="grid h-14 w-14 place-items-center rounded-2xl bg-graphite-surface text-accent ring-1 ring-white/5"
        >
          <component :is="VerifyIcon" :size="22" :stroke-width="1.5" />
        </span>
        <h1
          class="font-display font-light text-text-primary"
          style="font-size: clamp(2rem, 4.5vw, 3rem); line-height: 1; letter-spacing: -0.025em;"
        >
          {{ t('pipeline.stages.verify.title') }}
        </h1>
      </div>

      <p class="max-w-2xl text-sm font-light leading-relaxed text-text-secondary">
        {{ t('stage5.headerSubtitle') }}
      </p>
    </header>

    <div class="h-px bg-line" />

    <nav
      class="sticky top-16 z-20 -mx-4 min-w-0 max-w-[calc(100%+2rem)] !mt-2 border-b border-line bg-graphite-deeper/95 px-4 py-2 backdrop-blur supports-[backdrop-filter]:bg-graphite-deeper/80"
      :aria-label="
        t('wizardChrome.navAriaLabel', {
          stageTitle: t('pipeline.stages.verify.title'),
          pageTitle: currentTitle,
        })
      "
    >
      <VerifyWizardNav orientation="horizontal" />
    </nav>

    <div class="grid min-w-0 max-w-full grid-cols-12 gap-x-6 gap-y-10 !mt-2">
      <main class="col-span-12 min-h-[60vh] min-w-0 max-w-full lg:col-span-8">
        <WizardRouteOutlet />
      </main>

      <aside class="col-span-12 min-w-0 max-w-full lg:col-span-4">
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 flex items-center justify-between">
            <div class="text-2xs text-text-muted">{{ t('stage5.suites') }}</div>
            <div
              class="text-2xs tabular-nums"
              :class="verify.allPass ? 'text-success' : 'text-text-muted'"
            >
              {{ t('stage5.passSummary', { passed: verify.passedCount, total: 4 }) }}
            </div>
          </div>

          <ul
            class="space-y-2 rounded-xl border border-line bg-graphite-deeper p-4"
            style="
              background:
                radial-gradient(ellipse 60% 60% at 50% 35%, rgba(79, 184, 214, 0.06), transparent 70%),
                #060708;
            "
          >
            <li
              v-for="s in SUITES"
              :key="s.id"
              class="flex items-baseline justify-between gap-3 border-b border-line/40 pb-2 last:border-b-0 last:pb-0"
            >
              <span class="font-display text-2xs font-medium text-text-secondary">
                {{ s.label }}
              </span>
              <span
                class="flex items-center gap-1.5 text-2xs"
                :class="statusBadge(s.id).cls"
              >
                <component :is="statusBadge(s.id).Icon" :size="11" :stroke-width="2" />
                <span>{{ statusBadge(s.id).label }}</span>
                <span
                  v-if="verify.draft.suites[s.id].status === 'pass'"
                  class="text-text-muted"
                >
                  · {{ verify.draft.suites[s.id].passed }}/{{ verify.draft.suites[s.id].total }}
                </span>
              </span>
            </li>
          </ul>
          <p class="mt-3 text-2xs leading-relaxed text-text-muted">
            {{ t('stage5.orchestratorHint') }}
          </p>
        </div>
      </aside>
    </div>
  </div>
</template>
