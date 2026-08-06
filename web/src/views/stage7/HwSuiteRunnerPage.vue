<script setup lang="ts">
/**
 * Generic HW probe-runner page reused by Stage 7.1-7.4.
 *
 * Phase 14 J-14.2: drives ``POST /api/validate/run`` (single probe per
 * page) and renders the backend ``ProbeReport`` — measurements with
 * thresholds, issues, and metrics — instead of the legacy mock counter
 * UI.
 */
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import {
  AlertTriangle, Check, Hourglass, Info, Loader2, Play, RotateCw, X,
} from 'lucide-vue-next'
import WizardFooter from '@/components/wizard/WizardFooter.vue'
import ValidateBulletGauge from '@/components/validate/ValidateBulletGauge.vue'
import { t } from '@/i18n/useI18n'
import { useValidateStore } from '@/stores/useValidateStore'
import { VALIDATE_PAGE_BY_SLUG, VALIDATE_PAGES } from '@/types/validate'

const route = useRoute()
const validate = useValidateStore()

const slug = computed(() => (route.meta?.wizardSlug as string | undefined) ?? '')

const meta = computed(() => {
  return slug.value ? VALIDATE_PAGE_BY_SLUG[slug.value] : null
})

// Translated page title/hint keyed by slug (stage7.pages.<slug>).
const pageTitle = computed(() =>
  meta.value ? t(`stage7.pages.${slug.value}.title`) : '',
)
const pageHint = computed(() =>
  meta.value ? t(`stage7.pages.${slug.value}.hint`) : '',
)
const suite = computed(() => {
  if (!meta.value || !meta.value.suiteId) return null
  return validate.draft.suites[meta.value.suiteId]
})

const isRunning = computed(() => suite.value?.status === 'running')
const hasPass = computed(() => suite.value?.status === 'pass')
const hasFail = computed(
  () => suite.value?.status === 'fail' || suite.value?.status === 'error',
)
const hasSkip = computed(() => suite.value?.status === 'skip')

const verdictTone = computed(() => {
  switch (suite.value?.status) {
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
})

const canRun = computed(() => !isRunning.value && !!meta.value?.suiteId)

async function run() {
  if (!meta.value?.suiteId || !canRun.value) return
  await validate.runProbe(meta.value.suiteId)
}

function formatNumber(v: number): string {
  if (!Number.isFinite(v)) return String(v)
  if (Math.abs(v) >= 1e4 || (v !== 0 && Math.abs(v) < 1e-3)) {
    return v.toExponential(3)
  }
  return Number.isInteger(v) ? String(v) : v.toFixed(4)
}

function formatMetric(v: unknown): string {
  if (typeof v === 'number') return formatNumber(v)
  if (typeof v === 'boolean' || typeof v === 'string') return String(v)
  if (v === null || v === undefined) return '—'
  try {
    const s = JSON.stringify(v)
    return s.length > 80 ? `${s.slice(0, 77)}…` : s
  } catch {
    return String(v)
  }
}

const metricEntries = computed(() => {
  const m = suite.value?.metrics ?? {}
  return Object.entries(m).map(([k, v]) => ({ key: k, value: formatMetric(v) }))
})

const canContinue = computed(
  () => hasPass.value || hasFail.value || hasSkip.value,
)
</script>

<template>
  <div
    v-if="meta && suite"
    class="space-y-12"
  >
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t('wizardChrome.pageLabel', { page: meta.number }) }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="font-size: clamp(1.6rem, 3vw, 2.25rem); line-height: 1; letter-spacing: -0.025em;"
      >
        {{ pageTitle }}.
      </h2>
      <p class="max-w-md text-sm font-light leading-relaxed text-text-secondary">
        {{ pageHint }}
      </p>
    </header>

    <!-- ── Verdict ───────────────────────────────────────────── -->
    <section class="rounded-lg border border-line bg-graphite-surface/30 p-5">
      <div class="flex items-baseline justify-between">
        <span class="text-2xs text-text-muted">{{ t('suiteRunnerBody.result') }}</span>
        <span
          class="flex items-center gap-2 text-2xs"
          :class="verdictTone.cls"
        >
          <component
            :is="verdictTone.Icon"
            :size="12"
            :stroke-width="2"
          />
          <span>{{ verdictTone.label }}</span>
        </span>
      </div>
      <div
        v-if="hasPass || hasFail"
        class="mt-5 grid grid-cols-3 gap-x-6 gap-y-3"
      >
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('probeRunnerBody.measurements') }}
          </div>
          <div class="mt-1 font-display text-xl font-light tabular-nums text-text-primary">
            {{ suite.passed }}<span class="text-text-muted">/{{ suite.total }}</span>
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('probeRunnerBody.outOfTolerance') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="suite.failed > 0 ? 'text-danger' : 'text-text-primary'"
          >
            {{ suite.failed }}
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('suiteRunnerBody.duration') }}
          </div>
          <div class="mt-1 font-display text-xl font-light tabular-nums text-text-primary">
            {{ suite.durationSec }}<span class="text-sm text-text-muted">s</span>
          </div>
        </div>
        <p
          v-if="suite.note"
          class="col-span-3 text-2xs leading-relaxed text-text-secondary"
        >
          {{ suite.note }}
        </p>
      </div>
      <p
        v-else-if="hasSkip"
        class="mt-4 text-2xs leading-relaxed text-warning"
      >
        {{ suite.note ?? t('probeRunnerBody.probeSkipped') }}
      </p>
    </section>

    <!-- ── Measurements ──────────────────────────────────────── -->
    <section
      v-if="(suite.measurements?.length ?? 0) > 0"
      class="space-y-3"
      data-testid="probe-measurements"
    >
      <div class="text-2xs text-text-muted">
        {{ t('probeRunnerBody.measurementsCount', { n: suite.measurements.length }) }}
      </div>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <ValidateBulletGauge
          v-for="m in suite.measurements"
          :key="m.name"
          :measurement="m"
        />
      </div>
      <p class="flex items-start gap-2 rounded-md border border-warning/25 bg-warning/[0.04] px-3 py-2 text-3xs leading-relaxed text-warning">
        <Info
          :size="12"
          :stroke-width="1.8"
          class="mt-0.5 shrink-0"
        />
        <span>{{ t('probeGauge.syntheticDisclosure') }}</span>
      </p>
    </section>

    <!-- ── Issues ────────────────────────────────────────────── -->
    <section
      v-if="(suite.issues?.length ?? 0) > 0"
      class="space-y-3"
      data-testid="probe-issues"
    >
      <div class="text-2xs text-text-muted">
        {{ t('probeRunnerBody.findingsCount', { n: suite.issues.length }) }}
      </div>
      <ul class="space-y-1.5">
        <li
          v-for="(issue, i) in suite.issues"
          :key="i"
          class="rounded-md border px-3 py-2 text-2xs leading-relaxed"
          :class="
            issue.severity === 'error'
              ? 'border-danger/30 bg-danger/[0.06] text-danger'
              : issue.severity === 'warning'
                ? 'border-warning/30 bg-warning/[0.06] text-warning'
                : 'border-line bg-graphite-surface/30 text-text-secondary'
          "
        >
          <div class="flex items-baseline gap-2 font-mono">
            <span class="text-2xs">{{ issue.severity }}</span>
            <span class="text-3xs text-text-muted">{{ issue.code }}</span>
            <span
              v-if="issue.artifact"
              class="ml-auto truncate text-3xs text-text-muted"
            >
              {{ issue.artifact }}
            </span>
          </div>
          <p class="mt-1">
            {{ issue.message }}
          </p>
        </li>
      </ul>
    </section>

    <!-- ── Metrics (free-form, post-run) ─────────────────────── -->
    <section
      v-if="metricEntries.length > 0"
      class="space-y-3"
      data-testid="probe-metrics"
    >
      <div class="text-2xs text-text-muted">
        {{ t('probeRunnerBody.metrics') }}
      </div>
      <dl class="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        <div
          v-for="m in metricEntries"
          :key="m.key"
          class="flex items-baseline justify-between gap-3 rounded-md border border-line bg-graphite-surface/30 px-3 py-2 font-mono text-2xs"
        >
          <dt class="truncate text-text-muted">
            {{ m.key }}
          </dt>
          <dd class="tabular-nums text-text-secondary">
            {{ m.value }}
          </dd>
        </div>
      </dl>
    </section>

    <!-- ── Run trigger ───────────────────────────────────────── -->
    <section class="border-t border-line pt-6">
      <button
        class="group inline-flex items-center gap-2.5 rounded-full bg-accent px-7 py-3 text-sm font-medium text-graphite-deeper shadow-[0_4px_18px_rgba(79,184,214,0.18)] hover:shadow-[0_8px_28px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none"
        :disabled="!canRun"
        data-testid="run-probe-button"
        @click="run"
      >
        <Loader2
          v-if="isRunning"
          :size="14"
          :stroke-width="1.8"
          class="animate-spin"
        />
        <RotateCw
          v-else-if="hasPass || hasFail || hasSkip"
          :size="14"
          :stroke-width="1.8"
        />
        <Play
          v-else
          :size="14"
          :stroke-width="1.8"
        />
        <span>{{ isRunning ? t('suiteRunnerBody.running') : hasPass || hasFail || hasSkip ? t('probeRunnerBody.rerun') : t('probeRunnerBody.runProbe') }}</span>
      </button>
      <p class="mt-3 text-2xs leading-relaxed text-text-muted">
        {{ t('probeRunnerBody.orchestratorNote') }}
      </p>
    </section>

    <WizardFooter
      :pages="VALIDATE_PAGES"
      :can-continue="canContinue"
    />
  </div>
</template>
