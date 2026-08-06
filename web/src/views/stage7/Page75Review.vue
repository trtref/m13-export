<script setup lang="ts">
/**
 * Stage 7.5 — Validate Report (DESIGN_VISION §9).
 *
 * Phase 14 J-14.2 rewires this to consume the real ``/api/validate/*``
 * orchestrator. Mirrors the Stage 5.5 verify report — single Run-all
 * trigger, aggregate verdict + audit id, per-probe breakdown rendered
 * from the backend ``ProbeReport``.
 */
import { computed, ref } from 'vue'
import {
  AlertTriangle, Check, Copy, Download, Info, Loader2, Play, RotateCw, X,
} from 'lucide-vue-next'
import ApprovalGate from '@/components/ApprovalGate.vue'
import { validateValidateSignOff } from '@/lib/workflowGateValidator'
import { t } from '@/i18n/useI18n'
import { useValidateStore } from '@/stores/useValidateStore'
import { validateDraftToYaml } from '@/lib/validate-yaml'
import type { ProbeId } from '@/types/validate'

const validate = useValidateStore()
const yamlText = computed(() => validateDraftToYaml(validate.draft))

const PROBES: { id: ProbeId; labelKey: string }[] = [
  { id: 'sensor_calibration', labelKey: 'validateReviewBody.probe.sensor_calibration' },
  { id: 'actuator_latency', labelKey: 'validateReviewBody.probe.actuator_latency' },
  { id: 'power_budget', labelKey: 'validateReviewBody.probe.power_budget' },
  { id: 'telemetry_link', labelKey: 'validateReviewBody.probe.telemetry_link' },
]

const copied = ref(false)
async function copyYaml() {
  try {
    await navigator.clipboard.writeText(yamlText.value)
    copied.value = true
    setTimeout(() => (copied.value = false), 1500)
  } catch {
    /* clipboard blocked */
  }
}

function downloadYaml() {
  const blob = new Blob([yamlText.value], { type: 'text/yaml' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  // J-R7.FINDING10 — content is YAML (validateDraftToYaml), MIME is
  // text/yaml; pre-fix `.json` extension would confuse the operator's
  // JSON parser. Rule #15 sibling fix alongside Page45Review.
  a.download = 'validate.yaml'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const totalRuntime = computed(() =>
  PROBES.reduce((acc, s) => acc + validate.draft.suites[s.id].durationSec, 0).toFixed(1),
)

const anyRunning = computed(() =>
  PROBES.some((s) => validate.draft.suites[s.id].status === 'running'),
)

async function runAll() {
  await validate.runAllProbes()
}

function shortJob(id: string | null): string {
  if (!id) return '—'
  return `${id.slice(0, 8)}…`
}
</script>

<template>
  <div class="space-y-12">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">{{ t('wizardChrome.pageLabel', { page: '7.5' }) }}</div>
      <h2
        class="font-display font-light text-text-primary"
        style="font-size: clamp(1.6rem, 3vw, 2.25rem); line-height: 1.1; letter-spacing: -0.025em;"
      >
        {{ t('stage7.page75.title') }}
      </h2>
      <p class="max-w-md text-sm font-light leading-relaxed text-text-secondary">
        {{ t('stage7.page75.subtitle') }}
      </p>
    </header>

    <!-- J-VALIDATE-HONESTY (2026-06-17) — prominent operator-facing disclosure
         that the probes are SYNTHETIC (derived from signed records), not real
         hardware-in-the-loop. validate.py documents this in code only; this
         banner surfaces it so a synthetic pass + the ApprovalGate below cannot
         be misread as a hardware certification. Remove when the HW Bridge
         daemon (J-14.5) wires live bench readings. -->
    <div
      class="flex items-start gap-3 rounded-lg border border-amber-500/45 bg-amber-500/[0.06] px-4 py-3"
      role="status"
      data-testid="validate-synthetic-banner"
    >
      <AlertTriangle :size="16" :stroke-width="1.9" class="mt-0.5 shrink-0 text-amber-400" aria-hidden="true" />
      <div class="space-y-1">
        <p class="font-display text-2xs font-semibold uppercase tracking-wide text-amber-400">
          {{ t('validateReviewBody.syntheticBannerTitle') }}
        </p>
        <p class="max-w-2xl text-2xs leading-relaxed text-text-secondary">
          {{ t('validateReviewBody.syntheticBanner') }}
        </p>
      </div>
    </div>

    <!-- ── Run-all trigger + aggregate metadata ─────────── -->
    <section class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-4">
      <div class="flex items-center justify-between">
        <div>
          <div class="text-2xs text-text-muted">{{ t('validateReviewBody.aggregateRun') }}</div>
          <div class="mt-1 flex items-baseline gap-3">
            <span
              v-if="validate.draft.lastOverallStatus === 'pass'"
              class="flex items-center gap-2 text-2xs text-success"
            >
              <Check :size="12" :stroke-width="2" /> {{ t('stage7.status.pass') }}
            </span>
            <span
              v-else-if="validate.draft.lastOverallStatus === 'fail' || validate.draft.lastOverallStatus === 'error'"
              class="flex items-center gap-2 text-2xs text-danger"
            >
              <X :size="12" :stroke-width="2" /> {{ t('stage7.status.fail') }}
            </span>
            <span
              v-else-if="validate.draft.lastOverallStatus === 'skip'"
              class="flex items-center gap-2 text-2xs text-warning"
            >
              <Info :size="12" :stroke-width="2" /> {{ t('stage7.status.skip') }}
            </span>
            <span v-else class="text-2xs text-text-muted">{{ t('validateReviewBody.notRun') }}</span>
            <span v-if="validate.draft.lastAggregateJobId" class="font-mono text-3xs text-text-muted">
              {{ t('validateReviewBody.job') }} {{ shortJob(validate.draft.lastAggregateJobId) }}
            </span>
            <span v-if="validate.draft.lastAuditId" class="font-mono text-3xs text-text-muted">
              {{ t('validateReviewBody.audit') }} {{ validate.draft.lastAuditId }}
            </span>
          </div>
        </div>
        <button
          class="group inline-flex items-center gap-2.5 rounded-full bg-accent px-6 py-2.5 text-sm font-medium tracking-tight text-graphite-deeper shadow-[0_4px_18px_rgba(79,184,214,0.18)] transition-shadow duration-300 ease-aerospace hover:shadow-[0_8px_28px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none"
          :disabled="anyRunning"
          data-testid="run-all-probes-button"
          @click="runAll"
        >
          <Loader2 v-if="anyRunning" :size="14" :stroke-width="1.8" class="animate-spin" />
          <RotateCw v-else-if="validate.draft.lastOverallStatus" :size="14" :stroke-width="1.8" />
          <Play v-else :size="14" :stroke-width="1.8" />
          <span>{{
            anyRunning
              ? t('validateReviewBody.running')
              : validate.draft.lastOverallStatus
              ? t('validateReviewBody.rerunAll')
              : t('validateReviewBody.runAllProbes')
          }}</span>
        </button>
      </div>
      <p
        v-if="validate.lastError"
        class="rounded-md border border-danger/30 bg-danger/[0.06] p-2 font-mono text-3xs text-danger"
      >
        {{ validate.lastError }}
      </p>
    </section>

    <!-- ── Probe breakdown ────────────────────────────────────── -->
    <section class="space-y-3">
      <ul class="space-y-2">
        <li
          v-for="s in PROBES"
          :key="s.id"
          class="flex items-center gap-4 rounded-md border border-line bg-graphite-surface/30 px-4 py-3"
        >
          <div class="flex shrink-0 items-center gap-2">
            <Check
              v-if="validate.draft.suites[s.id].status === 'pass'"
              :size="14"
              :stroke-width="2"
              class="text-success"
            />
            <X
              v-else-if="validate.draft.suites[s.id].status === 'fail' || validate.draft.suites[s.id].status === 'error'"
              :size="14"
              :stroke-width="2"
              class="text-danger"
            />
            <Info
              v-else-if="validate.draft.suites[s.id].status === 'skip'"
              :size="13"
              :stroke-width="1.6"
              class="text-warning"
            />
            <AlertTriangle v-else :size="13" :stroke-width="1.6" class="text-warning" />
          </div>
          <div class="flex-1 font-display text-sm font-medium text-text-primary">
            {{ t(s.labelKey) }}
          </div>
          <div class="font-mono text-2xs tabular-nums text-text-secondary">
            <template v-if="validate.draft.suites[s.id].status === 'pass'">
              {{ t('validateReviewBody.breakdownMeas', { passed: validate.draft.suites[s.id].passed, total: validate.draft.suites[s.id].total, dur: validate.draft.suites[s.id].durationSec }) }}
            </template>
            <template v-else-if="validate.draft.suites[s.id].status === 'fail'">
              <span class="text-danger">{{ t('validateReviewBody.failedCaps') }}</span>
            </template>
            <template v-else-if="validate.draft.suites[s.id].status === 'error'">
              <span class="text-danger">{{ t('validateReviewBody.errorCaps') }}</span>
            </template>
            <template v-else-if="validate.draft.suites[s.id].status === 'skip'">
              <span class="text-warning">{{ t('validateReviewBody.skipCaps') }}</span>
            </template>
            <template v-else-if="validate.draft.suites[s.id].status === 'running'">
              {{ t('validateReviewBody.runningLower') }}
            </template>
            <template v-else>
              <span class="text-warning">{{ t('validateReviewBody.notRunLower') }}</span>
            </template>
          </div>
        </li>
      </ul>

      <div class="flex items-baseline justify-between border-t border-line pt-4">
        <div>
          <div class="text-2xs text-text-muted">{{ t('validateReviewBody.probesPassed') }}</div>
          <div
            class="mt-1 font-display text-2xl font-light tabular-nums"
            :class="validate.allPass ? 'text-success' : 'text-warning'"
          >
            {{ validate.passedCount }}<span class="text-text-muted">/4</span>
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">{{ t('validateReviewBody.totalRuntime') }}</div>
          <div class="mt-1 font-display text-2xl font-light tabular-nums text-text-primary">
            {{ totalRuntime }}<span class="text-sm text-text-muted">s</span>
          </div>
        </div>
      </div>

      <p
        v-if="!validate.allPass"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
      >
        {{ t('validateReviewBody.burnLocked') }}
      </p>
    </section>

    <!-- ── YAML preview ──────────────────────────────────────── -->
    <section class="space-y-3">
      <div class="flex items-center justify-between">
        <div class="text-2xs text-text-muted">validate.json · {{ t('validateReviewBody.previewSuffix') }}</div>
        <div class="flex items-center gap-1">
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="copyYaml"
          >
            <Copy v-if="!copied" :size="11" :stroke-width="1.6" />
            <Check v-else :size="11" :stroke-width="2" class="text-success" />
            <span>{{ copied ? t('validateReviewBody.copied') : t('validateReviewBody.copy') }}</span>
          </button>
          <button
            class="inline-flex items-center gap-1.5 rounded-md border border-line bg-graphite-surface/40 px-2.5 py-1.5 text-2xs text-text-secondary transition-colors hover:border-text-muted hover:text-text-primary"
            @click="downloadYaml"
          >
            <Download :size="11" :stroke-width="1.6" />
            <span>{{ t('validateReviewBody.download') }}</span>
          </button>
        </div>
      </div>
      <pre
        class="overflow-x-auto rounded-lg border border-line bg-graphite-deeper p-5 font-mono text-2xs leading-relaxed text-text-secondary"
        style="max-height: 22rem;"
      ><code>{{ yamlText }}</code></pre>
    </section>

    <ApprovalGate
      stage-id="validate"
      :payload="validate.draft"
      page-number="7.5"
      :summary="t('validateReviewBody.gateSummary', { n: validate.passedCount })"
      :validator="validateValidateSignOff"
    />
  </div>
</template>
