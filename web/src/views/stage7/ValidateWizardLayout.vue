<script setup lang="ts">
import { computed, onMounted, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { AlertTriangle, Check, Hourglass, Info, Loader2, X } from 'lucide-vue-next'
import ValidateWizardNav from '@/components/wizard/ValidateWizardNav.vue'
import WizardRouteOutlet from '@/components/wizard/WizardRouteOutlet.vue'
import { STAGE_ICONS } from '@/lib/stage-icons'
import { useDependenciesStore } from '@/stores/useDependenciesStore'
import { useValidateStore } from '@/stores/useValidateStore'
import { VALIDATE_PAGES } from '@/types/validate'
import { t } from '@/i18n/useI18n'

const route = useRoute()
const deps = useDependenciesStore()
const validate = useValidateStore()

watchEffect(() => deps.setActive('validate'))
onMounted(() => validate.ensureCreated())

const currentTitle = computed(() => (route.meta?.title as string | undefined) ?? t('pipeline.stages.validate.title'))
const ValidateIcon = STAGE_ICONS.validate

const hwSuites = VALIDATE_PAGES.filter((p) => p.suiteId !== null)

function badgeFor(suiteId: string | null) {
  if (!suiteId) return { Icon: Hourglass, label: t('stage7.status.idle'), cls: 'text-text-muted' }
  const s = validate.draft.suites[suiteId as keyof typeof validate.draft.suites].status
  switch (s) {
    case 'pass':
      return { Icon: Check, label: t('stage7.status.pass'), cls: 'text-success' }
    case 'fail':
      return { Icon: X, label: t('stage7.status.fail'), cls: 'text-danger' }
    case 'error':
      return { Icon: AlertTriangle, label: t('stage7.status.err'), cls: 'text-danger' }
    case 'skip':
      return { Icon: Info, label: t('stage7.status.skip'), cls: 'text-warning' }
    case 'running':
      return { Icon: Loader2, label: t('stage7.status.run'), cls: 'text-accent animate-spin' }
    default:
      return { Icon: Hourglass, label: t('stage7.status.idle'), cls: 'text-text-muted' }
  }
}
</script>

<template>
  <div class="space-y-10">
    <header class="space-y-6">
      <div class="flex flex-wrap items-center gap-3 text-2xs text-text-muted">
        <span>{{ t('nav.pipelineCounter', { done: 7, total: 8 }) }}</span>
        <span class="opacity-40">·</span>
        <span class="text-warning">{{ t('stage7.testGate') }}</span>
      </div>

      <div class="flex items-center gap-5">
        <span
          class="grid h-14 w-14 place-items-center rounded-2xl bg-graphite-surface text-accent ring-1 ring-white/5"
        >
          <component
            :is="ValidateIcon"
            :size="22"
            :stroke-width="1.5"
          />
        </span>
        <h1
          class="font-display font-light text-text-primary"
          style="font-size: clamp(2rem, 4.5vw, 3rem); line-height: 1; letter-spacing: -0.025em;"
        >
          {{ t('pipeline.stages.validate.title') }}
        </h1>
      </div>

      <p class="max-w-2xl text-sm font-light leading-relaxed text-text-secondary">
        {{ t('stage7.headerSubtitle') }}
      </p>
    </header>

    <div class="h-px bg-line" />

    <div class="grid grid-cols-12 gap-x-6 gap-y-10">
      <aside
        class="col-span-12 lg:col-span-3"
        :aria-label="t('wizardChrome.navAriaLabel', { stageTitle: t('pipeline.stages.validate.title'), pageTitle: currentTitle })"
      >
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 text-2xs text-text-muted">
            {{ t('stage7.hilSuites') }}
          </div>
          <ValidateWizardNav />
        </div>
      </aside>

      <main class="col-span-12 min-h-[60vh] lg:col-span-5">
        <WizardRouteOutlet />
      </main>

      <aside class="col-span-12 lg:col-span-4">
        <div class="lg:sticky lg:top-20">
          <div class="mb-4 flex items-center justify-between">
            <div class="text-2xs text-text-muted">
              {{ t('stage7.suites') }}
            </div>
            <div
              class="text-2xs tabular-nums"
              :class="validate.allPass ? 'text-success' : 'text-text-muted'"
            >
              {{ t('stage7.passSummary', { passed: validate.passedCount, total: hwSuites.length }) }}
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
              v-for="s in hwSuites"
              :key="s.slug"
              class="flex items-baseline justify-between gap-3 border-b border-line/40 pb-2 last:border-b-0 last:pb-0"
            >
              <span class="font-display text-2xs font-medium text-text-secondary">
                {{ s.shortLabel }}
              </span>
              <span
                class="flex items-center gap-1.5 text-2xs"
                :class="badgeFor(s.suiteId).cls"
              >
                <component
                  :is="badgeFor(s.suiteId).Icon"
                  :size="11"
                  :stroke-width="2"
                />
                <span>{{ badgeFor(s.suiteId).label }}</span>
              </span>
            </li>
          </ul>
          <p class="mt-3 text-2xs leading-relaxed text-text-muted">
            {{ t('stage7.orchestratorHint') }}
          </p>
        </div>
      </aside>
    </div>
  </div>
</template>
