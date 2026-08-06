<script setup lang="ts">
/**
 * Stage 5.5 — decision-first Verify review.
 *
 * The browser never serialises the signing artifact. It displays, copies and
 * downloads the exact canonical UTF-8 JSON returned by the server preparation
 * endpoint, then commits that preparation id + SHA-256 in one authority flow.
 */
import { computed, onMounted, ref } from 'vue'
import {
  AlertTriangle, Check, ClipboardCheck, Copy, Download, Info, Loader2, Lock,
  Play, RotateCw, ShieldCheck, X,
} from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'
import { ACCEPTANCE_METRIC_ROWS, formatAcceptanceValue } from '@/lib/acceptance'
import { useGncStore } from '@/stores/useGncStore'
import { useVerifyStore } from '@/stores/useVerifyStore'
import type { VerifyAcceptanceCheck, VerifyAcceptanceMetric } from '@/api/verify'
import type { SuiteId } from '@/types/verify'
import { suiteStatusPresentation } from '@/lib/verify-presentation'

const verify = useVerifyStore()
const gnc = useGncStore()

const SUITES: { id: SuiteId; labelKey: string }[] = [
  { id: 'property', labelKey: 'stage5.suite.property' },
  { id: 'differential', labelKey: 'stage5.suite.differential' },
  { id: 'sentinel', labelKey: 'stage5.suite.sentinel' },
  { id: 'sanitizer', labelKey: 'stage5.suite.sanitizer' },
]

const acceptance = computed(() => verify.lastReport?.gnc_acceptance ?? null)
const acceptanceCheckMap = computed(() => new Map(
  (acceptance.value?.checks ?? []).map((check) => [check.metric, check]),
))
const acceptanceComplete = computed(() => {
  const evidence = acceptance.value
  if (
    evidence == null
    || evidence.evaluation_status !== 'evaluated'
    || evidence.metrics == null
    || evidence.thresholds == null
    || !evidence.overall_pass
    || evidence.checks.length !== ACCEPTANCE_METRIC_ROWS.length
  ) return false
  return ACCEPTANCE_METRIC_ROWS.every((row) => acceptanceCheckMap.value.get(row.key as VerifyAcceptanceMetric)?.passed === true)
})

const coherentSuitePass = computed(() => verify.aggregateReportCoherent)
const verifyAlreadySigned = computed(() => verify.draft.lastSignedHash !== null)
const fleetPass = computed(() =>
  verify.draft.fleetAcceptance.jobId !== null
  && verify.draft.fleetAcceptance.status === 'pass',
)
const certificationComplete = computed(() =>
  fleetPass.value && coherentSuitePass.value && acceptanceComplete.value && verifyAlreadySigned.value,
)
const targetsDifferFromReport = computed(() => {
  const thresholds = acceptance.value?.thresholds
  if (!thresholds) return false
  const targets = verify.draft.acceptanceTargets
  return targets.riseTimeMaxS !== thresholds.rise_time_max_s
    || targets.settlingTimeMaxS !== thresholds.settling_time_max_s
    || targets.commandToMotionLagMaxMs !== thresholds.command_to_motion_lag_max_ms
})
const canPrepare = computed(() =>
  fleetPass.value
  && coherentSuitePass.value
  && acceptanceComplete.value
  && !targetsDifferFromReport.value
  && !verifyAlreadySigned.value
  && !verify.signing
  && !verify.preparingSigningPayload,
)
const artifactOpened = ref(false)
const canSign = computed(() =>
  canPrepare.value
  && verify.signingPayload !== null
  && artifactOpened.value
  && verify.signingAcknowledged,
)
const gncReady = computed(() =>
  gnc.serverId !== null && gnc.signedAt !== null && gnc.signedHash !== null,
)

const totalRuntime = computed(() =>
  SUITES.reduce((acc, suite) => acc + verify.draft.suites[suite.id].durationSec, 0).toFixed(1),
)
const anyRunning = computed(() =>
  SUITES.some((suite) => verify.draft.suites[suite.id].status === 'running'),
)
const AGGREGATE_STATUS_ICONS = {
  check: Check,
  x: X,
  loader: Loader2,
  info: Info,
  alert: AlertTriangle,
  hourglass: Info,
}
const AGGREGATE_STATUS_TONES = {
  success: 'text-success',
  danger: 'text-danger',
  accent: 'text-accent',
  warning: 'text-warning',
  muted: 'text-text-muted',
}
const aggregateStatus = computed(() => {
  const status = anyRunning.value
    ? 'running'
    : (verify.draft.lastOverallStatus ?? 'idle')
  const presentation = suiteStatusPresentation(status)
  return {
    ...presentation,
    Icon: AGGREGATE_STATUS_ICONS[presentation.icon],
    cls: `${AGGREGATE_STATUS_TONES[presentation.tone]}${presentation.spinning ? ' animate-spin' : ''}`,
  }
})
const runDisabled = computed(() =>
  verify.runInFlight
  || anyRunning.value
  || !fleetPass.value
  || !gncReady.value
  || !verify.acceptanceTargetsValid,
)

async function runAll(): Promise<void> {
  await verify.runAllSuites()
}

async function prepareSigningPayload(): Promise<void> {
  await verify.prepareSigningPayload()
  artifactOpened.value = false
}

function markArtifactOpened(event: Event): void {
  if ((event.currentTarget as HTMLDetailsElement).open) artifactOpened.value = true
}

function reviewStatus(id: SuiteId) {
  const suite = verify.draft.suites[id]
  if (
    suite.status === 'pass'
    && suite.jobId !== verify.draft.lastAggregateJobId
  ) return suiteStatusPresentation('error')
  return suiteStatusPresentation(suite.status)
}

async function signReport(): Promise<void> {
  await verify.signReport()
}

const copied = ref(false)
async function copyCanonicalJson(): Promise<void> {
  const canonical = verify.signingPayload?.canonical_json
  if (canonical == null) return
  try {
    await navigator.clipboard.writeText(canonical)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch {
    copied.value = false
  }
}

function downloadCanonicalJson(): void {
  const canonical = verify.signingPayload?.canonical_json
  if (canonical == null) return
  const blob = new Blob([canonical], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'verify.canonical.json'
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function acceptanceCheck(metric: VerifyAcceptanceMetric): VerifyAcceptanceCheck | null {
  return acceptanceCheckMap.value.get(metric) ?? null
}

function formatMetric(check: VerifyAcceptanceCheck | null, digits: number): string {
  return check == null ? '—' : formatAcceptanceValue(check.measured, digits)
}

function formatLimit(check: VerifyAcceptanceCheck | null, digits: number): string {
  return check == null ? '—' : `${check.comparator} ${formatAcceptanceValue(check.limit, digits)}`
}

function formatHeadroom(check: VerifyAcceptanceCheck | null, digits: number): string {
  if (check == null) return t('verifyReviewBody.missing')
  const headroom = check.comparator === '<='
    ? check.limit - check.measured
    : check.measured - check.limit
  const prefix = headroom >= 0 ? '+' : ''
  return `${prefix}${headroom.toFixed(digits)}`
}

function formatEpoch(epoch: number | null | undefined): string {
  if (epoch == null) return '—'
  return new Date(epoch * 1000).toISOString().replace('T', ' ').slice(0, 19) + ' UTC'
}

function shortHash(hash: string | null | undefined): string {
  if (!hash) return '—'
  return hash.length <= 20 ? hash : `${hash.slice(0, 12)}…${hash.slice(-8)}`
}

function shortJob(id: string | null | undefined): string {
  return id ? `${id.slice(0, 8)}…` : '—'
}

onMounted(() => {
  void verify.hydrateFromServer()
})
</script>

<template>
  <div class="min-w-0 space-y-8">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t('wizardChrome.pageLabel', { page: '5.5' }) }}
      </div>
      <h2 class="font-display text-3xl font-light tracking-tight text-text-primary">
        {{ t('stage5.page55.title') }}
      </h2>
      <p class="max-w-2xl text-sm font-light leading-relaxed text-text-secondary">
        {{ t('verifyReviewBody.authoritySubtitle') }}
      </p>
    </header>

    <section
      class="min-w-0 rounded-lg border border-line bg-graphite-surface/30 p-5"
      data-testid="verify-readiness-summary"
    >
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 class="text-sm font-medium text-text-primary">{{ t('verifyReviewBody.readinessTitle') }}</h3>
          <p class="mt-1 max-w-xl text-2xs leading-relaxed text-text-muted">{{ t('verifyReviewBody.readinessHint') }}</p>
        </div>
        <span class="text-2xs" :class="certificationComplete ? 'text-success' : 'text-danger'">
          {{ certificationComplete ? t('verifyReviewBody.ready') : t('verifyReviewBody.blocked') }}
        </span>
      </div>
      <dl class="mt-4 grid min-w-0 gap-2 sm:grid-cols-2" data-testid="verify-readiness-gates">
        <div v-for="gate in [
          { label: t('verifyReviewBody.fleetGate'), ready: fleetPass },
          { label: t('verifyReviewBody.suiteGate'), ready: coherentSuitePass },
          { label: t('verifyReviewBody.gncGate'), ready: acceptanceComplete },
          { label: t('verifyReviewBody.signatureGate'), ready: verifyAlreadySigned },
        ]" :key="gate.label" class="flex min-w-0 items-center justify-between gap-3 rounded-md border border-line/70 bg-graphite-deeper/60 px-3 py-2">
          <dt class="min-w-0 text-2xs text-text-secondary">{{ gate.label }}</dt>
          <dd class="shrink-0 text-2xs" :class="gate.ready ? 'text-success' : 'text-warning'">
            {{ gate.ready ? t('verifyReviewBody.ready') : t('verifyReviewBody.pending') }}
          </dd>
        </div>
      </dl>
    </section>

    <section
      class="space-y-5 rounded-lg border border-line bg-graphite-surface/30 p-5"
      data-testid="verify-run-setup"
    >
      <div class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('verifyReviewBody.aggregateRun') }}
          </div>
          <div class="mt-1 flex flex-wrap items-center gap-3">
            <span
              class="inline-flex items-center gap-1.5 text-2xs"
              :class="aggregateStatus.cls"
              data-testid="verify-aggregate-status"
            >
              <component :is="aggregateStatus.Icon" :size="12" />
              {{ aggregateStatus.label }}
            </span>
            <code
              v-if="verify.draft.lastAggregateJobId"
              class="text-3xs text-text-muted"
            >{{ t('verifyReviewBody.job') }} {{ shortJob(verify.draft.lastAggregateJobId) }}</code>
          </div>
        </div>
        <button
          class="inline-flex items-center gap-2 rounded-md border border-accent/60 bg-accent/[0.08] px-4 py-2 text-2xs font-medium text-accent outline-none transition-colors hover:bg-accent/[0.16] focus-visible:ring-2 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="runDisabled"
          data-testid="run-all-suites-button"
          @click="runAll"
        >
          <Loader2
            v-if="anyRunning"
            :size="13"
            class="animate-spin"
          />
          <RotateCw
            v-else-if="verify.draft.lastOverallStatus"
            :size="13"
          />
          <Play
            v-else
            :size="13"
          />
          {{ anyRunning ? t('verifyReviewBody.running') : verify.draft.lastOverallStatus ? t('verifyReviewBody.rerunAll') : t('verifyReviewBody.runAllSuites') }}
        </button>
      </div>

      <div
        class="grid gap-4 border-t border-line/70 pt-4 md:grid-cols-3"
        data-testid="verify-acceptance-targets"
      >
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span>{{ t('verifyReviewBody.riseTarget') }}</span>
          <input
            v-model.number="verify.draft.acceptanceTargets.riseTimeMaxS"
            type="number"
            min="0.001"
            max="600"
            step="0.001"
            required
            class="w-full rounded-md border-line bg-graphite-deeper font-mono text-xs text-text-primary focus:border-accent focus:ring-accent"
            data-testid="rise-time-target"
            @input="verify.clearSigningPreparation()"
          >
        </label>
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span>{{ t('verifyReviewBody.settlingTarget') }}</span>
          <input
            v-model.number="verify.draft.acceptanceTargets.settlingTimeMaxS"
            type="number"
            min="0.001"
            max="3600"
            step="0.001"
            required
            class="w-full rounded-md border-line bg-graphite-deeper font-mono text-xs text-text-primary focus:border-accent focus:ring-accent"
            data-testid="settling-time-target"
            @input="verify.clearSigningPreparation()"
          >
        </label>
        <label class="space-y-1.5 text-2xs text-text-secondary">
          <span>{{ t('verifyReviewBody.lagTarget') }}</span>
          <input
            v-model.number="verify.draft.acceptanceTargets.commandToMotionLagMaxMs"
            type="number"
            min="0.001"
            max="60000"
            step="0.1"
            required
            class="w-full rounded-md border-line bg-graphite-deeper font-mono text-xs text-text-primary focus:border-accent focus:ring-accent"
            data-testid="command-lag-target"
            @input="verify.clearSigningPreparation()"
          >
        </label>
      </div>
      <div class="flex flex-wrap gap-x-5 gap-y-2 font-mono text-3xs">
        <span :class="gncReady ? 'text-success' : 'text-danger'">
          GNC {{ gncReady ? `${shortJob(gnc.serverId)} · ${shortHash(gnc.signedHash)}` : t('verifyReviewBody.gncRequired') }}
        </span>
        <span :class="verify.acceptanceTargetsValid ? 'text-success' : 'text-warning'">
          {{ verify.acceptanceTargetsValid ? t('verifyReviewBody.targetsReady') : t('verifyReviewBody.targetsRequired') }}
        </span>
      </div>
      <p
        v-if="!fleetPass"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
        data-testid="verify-fleet-required"
      >
        {{ t('verifyReviewBody.fleetRequired') }}
      </p>
      <p
        v-if="verify.lastError"
        class="min-w-0 rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-3xs text-danger"
        role="alert"
        aria-live="assertive"
      >
        <span>{{ t('stage5.serverError') }}</span>
        <code class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono text-text-secondary" dir="auto">{{ verify.lastError }}</code>
      </p>
    </section>

    <section
      class="space-y-3"
      data-testid="verify-suite-evidence"
    >
      <div class="flex items-center justify-between text-2xs text-text-muted">
        <span>{{ t('verifyReviewBody.suitesPassed') }} · {{ verify.passedCount }}/4</span>
        <span>{{ t('verifyReviewBody.totalRuntime') }} · {{ totalRuntime }}s</span>
      </div>
      <ul class="grid gap-2 sm:grid-cols-2">
        <li
          v-for="suite in SUITES"
          :key="suite.id"
          class="flex min-w-0 items-center gap-3 rounded-md border border-line bg-graphite-surface/30 px-4 py-3"
        >
          <AlertTriangle v-if="reviewStatus(suite.id).tone === 'danger'" :size="13" class="shrink-0 text-danger" />
          <Info v-else-if="reviewStatus(suite.id).tone === 'warning'" :size="13" class="shrink-0 text-warning" />
          <Loader2 v-else-if="reviewStatus(suite.id).tone === 'accent'" :size="13" class="shrink-0 animate-spin text-accent" />
          <Check v-else-if="reviewStatus(suite.id).tone === 'success'" :size="13" class="shrink-0 text-success" />
          <Info v-else :size="13" class="shrink-0 text-text-muted" />
          <span class="min-w-0 flex-1 truncate text-xs text-text-primary">{{ t(suite.labelKey) }}</span>
          <span class="text-3xs" :class="reviewStatus(suite.id).tone === 'danger' ? 'text-danger' : reviewStatus(suite.id).tone === 'warning' ? 'text-warning' : 'text-text-muted'">{{ reviewStatus(suite.id).label }}</span>
        </li>
      </ul>
    </section>

    <details
      class="min-w-0 space-y-4 rounded-lg border p-5"
      :class="acceptanceComplete ? 'border-success/35 bg-success/[0.025]' : 'border-danger/35 bg-danger/[0.025]'"
      data-testid="gnc-acceptance-evidence"
    >
      <summary class="cursor-pointer text-sm font-medium text-text-primary" data-testid="gnc-acceptance-disclosure">
        {{ t('verifyReviewBody.acceptanceDetails') }} · {{ acceptance?.checks.filter((check) => check.passed).length ?? 0 }}/8
      </summary>
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div class="flex items-center gap-2">
            <ShieldCheck
              :size="14"
              :class="acceptanceComplete ? 'text-success' : 'text-danger'"
            />
            <h3 class="text-sm font-medium text-text-primary">
              {{ t('verifyReviewBody.acceptanceTitle') }}
            </h3>
          </div>
          <dl
            class="mt-2 grid gap-x-6 gap-y-2 text-3xs sm:grid-cols-2"
            data-testid="acceptance-evidence-provenance"
          >
            <div class="min-w-0">
              <dt class="text-text-muted">
                {{ t('verifyReviewBody.commandKind') }}
              </dt>
              <dd
                class="mt-0.5 break-words font-mono text-text-secondary"
                data-testid="acceptance-command-kind"
              >
                {{ acceptance?.metrics?.command_kind ?? 'not_evaluable' }}
              </dd>
            </div>
            <div class="min-w-0">
              <dt class="text-text-muted">
                {{ t('verifyReviewBody.metricSource') }}
              </dt>
              <dd
                class="mt-0.5 break-words font-mono text-text-secondary"
                data-testid="acceptance-metric-source"
              >
                {{ acceptance?.metric_source ?? t('verifyReviewBody.noEvidence') }}
              </dd>
            </div>
            <div class="min-w-0 sm:col-span-2">
              <dt class="sr-only">
                {{ t('verifyReviewBody.controlBackend') }}
              </dt>
              <dd class="break-words font-mono text-text-muted">
                {{ acceptance?.control_backend ?? '—' }}
              </dd>
            </div>
          </dl>
        </div>
        <span
          class="font-mono text-2xs"
          :class="acceptanceComplete ? 'text-success' : 'text-danger'"
        >
          {{ acceptanceComplete ? `8 / 8 ${t('stage5.status.pass')}` : `${acceptance?.checks.filter((check) => check.passed).length ?? 0} / 8 ${t('verifyReviewBody.blocked')}` }}
        </span>
      </div>

      <div
        class="grid min-w-0 gap-2 lg:grid-cols-2"
        data-testid="acceptance-metrics-table"
      >
        <article
          v-for="row in ACCEPTANCE_METRIC_ROWS"
          :key="row.key"
          class="min-w-0 rounded-md border border-line/80 bg-graphite-deeper/70 p-3"
          :class="acceptanceCheck(row.key as VerifyAcceptanceMetric)?.passed ? 'border-success/20' : 'border-danger/35'"
          :data-metric="row.key"
        >
          <header class="flex min-w-0 items-start justify-between gap-3 border-b border-line/60 pb-2">
            <h4 class="min-w-0 break-words text-2xs font-medium leading-relaxed text-text-secondary">
              {{ t(row.i18nKey) }}
            </h4>
            <span
              class="shrink-0 rounded border px-1.5 py-0.5 font-mono text-3xs"
              :class="acceptanceCheck(row.key as VerifyAcceptanceMetric)?.passed
                ? 'border-success/30 bg-success/[0.06] text-success'
                : 'border-danger/30 bg-danger/[0.06] text-danger'"
            >
              {{ acceptanceCheck(row.key as VerifyAcceptanceMetric)?.passed ? t('stage5.status.pass') : t('verifyReviewBody.blocked') }}
            </span>
          </header>
          <dl class="mt-3 grid min-w-0 grid-cols-3 gap-x-2 gap-y-1 text-3xs">
            <div class="min-w-0">
              <dt class="text-text-muted">
                {{ t('verifyReviewBody.measured') }}
              </dt>
              <dd class="mt-1 break-words font-mono text-xs text-text-primary">
                {{ formatMetric(acceptanceCheck(row.key as VerifyAcceptanceMetric), row.digits) }}
              </dd>
            </div>
            <div class="min-w-0 border-s border-line/70 ps-2">
              <dt class="text-text-muted">
                {{ t('verifyReviewBody.limit') }}
              </dt>
              <dd class="mt-1 break-words font-mono text-xs text-text-secondary">
                {{ formatLimit(acceptanceCheck(row.key as VerifyAcceptanceMetric), row.digits) }}
              </dd>
            </div>
            <div class="min-w-0 border-s border-line/70 ps-2">
              <dt class="text-text-muted">
                {{ t('verifyReviewBody.headroom') }}
              </dt>
              <dd
                class="mt-1 break-words font-mono text-xs"
                :class="acceptanceCheck(row.key as VerifyAcceptanceMetric)?.passed ? 'text-success' : 'text-danger'"
              >
                {{ formatHeadroom(acceptanceCheck(row.key as VerifyAcceptanceMetric), row.digits) }}
              </dd>
            </div>
          </dl>
        </article>
      </div>

      <div class="grid gap-2 font-mono text-3xs text-text-muted sm:grid-cols-2">
        <span>{{ t('verifyReviewBody.gncId') }} · {{ shortJob(acceptance?.gnc_id) }}</span>
        <span>{{ t('verifyReviewBody.gncHash') }} · {{ shortHash(acceptance?.gnc_signed_hash) }}</span>
        <span class="sm:col-span-2">{{ acceptance?.configuration_basis ?? '—' }}</span>
      </div>
      <ul
        v-if="acceptance?.blockers.length"
        class="space-y-1 rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
        role="alert"
      >
        <li class="text-text-secondary">{{ t('stage5.technicalDetail') }}</li>
        <li
          v-for="blocker in acceptance.blockers"
          :key="blocker"
        >
          <code class="whitespace-pre-wrap break-words font-mono" dir="auto">· {{ blocker }}</code>
        </li>
      </ul>
      <p
        v-if="targetsDifferFromReport"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
        role="alert"
      >
        {{ t('verifyReviewBody.targetsChanged') }}
      </p>
    </details>

    <section
      class="min-w-0 space-y-4 rounded-lg border border-line bg-graphite-surface/30 p-5"
      data-testid="verify-sign-section"
    >
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <Lock
            :size="14"
            class="text-accent"
          />
          <h3 class="text-sm font-medium text-text-primary">
            {{ t('verifyReviewBody.exactArtifactTitle') }}
          </h3>
          <span class="text-3xs text-text-muted">Rule #50 · Rule #75</span>
        </div>
        <span
          v-if="verifyAlreadySigned"
          class="inline-flex items-center gap-1.5 rounded-md border border-success/30 bg-success/[0.08] px-2 py-1 text-2xs text-success"
          data-testid="verify-signed-badge"
        >
          <ShieldCheck :size="11" /> {{ t('verifyReviewBody.signedBadge') }}
        </span>
      </div>

      <p
        v-if="!fleetPass"
        class="rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
        data-testid="verify-sign-fleet-blocked"
      >
        {{ t('verifyReviewBody.fleetRequired') }}
      </p>
      <p
        v-else-if="!verify.draft.lastAggregateJobId"
        class="rounded-md border border-warning/30 bg-warning/[0.06] p-3 text-2xs text-warning"
        data-testid="verify-sign-no-run"
      >
        {{ t('verifyReviewBody.signNoRun') }}
      </p>
      <p
        v-else-if="!coherentSuitePass && !verifyAlreadySigned"
        class="rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
        data-testid="verify-sign-not-passed"
      >
        {{ t('verifyReviewBody.signEvidenceBlocked') }}
      </p>
      <p
        v-else-if="!acceptanceComplete && !verifyAlreadySigned"
        class="rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-2xs text-danger"
        data-testid="verify-sign-acceptance-blocked"
      >
        {{ t('verifyReviewBody.signAcceptanceBlocked') }}
      </p>

      <button
        v-if="!verifyAlreadySigned"
        class="inline-flex items-center gap-2 rounded-md border border-accent/60 bg-accent/[0.08] px-3 py-2 text-2xs text-accent outline-none hover:bg-accent/[0.16] focus-visible:ring-2 focus-visible:ring-accent disabled:cursor-not-allowed disabled:opacity-40"
        :disabled="!canPrepare"
        data-testid="prepare-signing-payload-button"
        @click="prepareSigningPayload"
      >
        <Loader2
          v-if="verify.preparingSigningPayload"
          :size="12"
          class="animate-spin"
        />
        <ClipboardCheck
          v-else
          :size="12"
        />
        {{ verify.preparingSigningPayload ? t('verifyReviewBody.preparing') : verify.signingPayload ? t('verifyReviewBody.prepareAgain') : t('verifyReviewBody.preparePayload') }}
      </button>

      <template v-if="verify.signingPayload">
        <dl
          class="grid gap-3 rounded-md border border-line bg-graphite-deeper p-3 text-3xs sm:grid-cols-2"
          data-testid="canonical-payload-metadata"
        >
          <div>
            <dt class="text-text-muted">
              SHA-256
            </dt><dd
              class="mt-1 break-all font-mono text-text-primary"
              data-testid="canonical-payload-hash"
            >
              {{ verify.signingPayload.payload_sha256 }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t('verifyReviewBody.byteLength') }}
            </dt><dd class="mt-1 font-mono text-text-primary">
              {{ verify.signingPayload.byte_length }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t('verifyReviewBody.preparedBy') }}
            </dt><dd class="mt-1 font-mono text-text-primary">
              {{ verify.signingPayload.prepared_by }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t('verifyReviewBody.preparedAt') }}
            </dt><dd class="mt-1 font-mono text-text-primary">
              {{ formatEpoch(verify.signingPayload.prepared_at) }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t('verifyReviewBody.algorithmVersion') }}
            </dt><dd class="mt-1 font-mono text-text-primary">
              v{{ verify.signingPayload.signed_hash_algorithm_version }}
            </dd>
          </div>
          <div>
            <dt class="text-text-muted">
              {{ t('verifyReviewBody.preparationId') }}
            </dt><dd class="mt-1 break-all font-mono text-text-primary">
              {{ verify.signingPayload.preparation_id }}
            </dd>
          </div>
        </dl>

        <details
          class="min-w-0 rounded-md border border-line bg-graphite-deeper/40 p-3"
          data-testid="canonical-artifact-disclosure"
          @toggle="markArtifactOpened"
        >
          <summary class="cursor-pointer text-2xs font-medium text-accent">
            {{ t('verifyReviewBody.canonicalDisclosure') }}
          </summary>
        <div class="mt-4 flex flex-wrap items-center justify-between gap-2">
          <p class="text-2xs text-text-secondary">
            {{ t('verifyReviewBody.exactBytesHint') }}
          </p>
          <div class="flex items-center gap-2">
            <button
              class="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-2xs text-text-secondary outline-none hover:border-accent hover:text-accent focus-visible:ring-2 focus-visible:ring-accent"
              data-testid="copy-canonical-json"
              @click="copyCanonicalJson"
            >
              <Check
                v-if="copied"
                :size="11"
                class="text-success"
              /><Copy
                v-else
                :size="11"
              /> {{ copied ? t('verifyReviewBody.copied') : t('verifyReviewBody.copy') }}
            </button>
            <button
              class="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-2xs text-text-secondary outline-none hover:border-accent hover:text-accent focus-visible:ring-2 focus-visible:ring-accent"
              data-testid="download-canonical-json"
              @click="downloadCanonicalJson"
            >
              <Download :size="11" /> {{ t('verifyReviewBody.download') }}
            </button>
          </div>
        </div>
        <pre
          class="max-h-96 max-w-full overflow-auto rounded-md border border-line bg-[#030405] p-4 text-left font-mono text-[11px] leading-relaxed text-text-secondary"
          dir="ltr"
          data-testid="canonical-json-bytes"
        ><code>{{ verify.signingPayload.canonical_json }}</code></pre>

        <label class="flex cursor-pointer items-start gap-3 rounded-md border border-accent/30 bg-accent/[0.04] p-3 text-2xs text-text-secondary">
          <input
            :checked="verify.signingAcknowledged"
            type="checkbox"
            class="mt-0.5 rounded border-line bg-graphite-deeper text-accent focus:ring-accent"
            data-testid="signing-payload-acknowledgement"
            @change="verify.setSigningAcknowledged(($event.target as HTMLInputElement).checked)"
          >
          <span>{{ t('verifyReviewBody.ackExactBytes') }}</span>
        </label>
        </details>
      </template>

      <div
        v-if="!verifyAlreadySigned"
        class="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4"
      >
        <p class="max-w-lg text-3xs text-text-muted">
          {{ t('verifyReviewBody.singleAuthorityHint') }}
        </p>
        <button
          class="inline-flex items-center gap-2 rounded-md border border-success/50 bg-success/[0.08] px-4 py-2 text-2xs font-medium text-success outline-none hover:bg-success/[0.14] focus-visible:ring-2 focus-visible:ring-success disabled:cursor-not-allowed disabled:opacity-35"
          :disabled="!canSign"
          data-testid="verify-sign-button"
          @click="signReport"
        >
          <Loader2
            v-if="verify.signing"
            :size="12"
            class="animate-spin"
          /><Lock
            v-else
            :size="12"
          />
          {{ verify.signing ? t('verifyReviewBody.signing') : t('verifyReviewBody.signTitle') }}
        </button>
      </div>

      <div
        v-else
        class="space-y-2 rounded-md border border-success/30 bg-success/[0.04] p-3 text-2xs"
        data-testid="verify-sign-signed"
      >
        <div class="flex items-center gap-2 text-success">
          <ShieldCheck :size="13" /> {{ t('verifyReviewBody.signedAt', { when: formatEpoch(verify.draft.lastSignedAt) }) }}
        </div>
        <div class="grid gap-2 font-mono text-3xs text-text-secondary sm:grid-cols-2">
          <span data-testid="verify-signed-by">{{ t('verifyReviewBody.signedBy') }} · {{ verify.draft.lastSignedBy ?? '—' }}</span>
          <span data-testid="verify-signed-hash">{{ t('verifyReviewBody.signedHash') }} · {{ shortHash(verify.draft.lastSignedHash) }}</span>
        </div>
      </div>

      <p
        v-if="verify.signError"
        class="min-w-0 rounded-md border border-danger/30 bg-danger/[0.06] p-3 text-3xs text-danger"
        role="alert"
        aria-live="assertive"
        data-testid="verify-sign-error"
      >
        <span>{{ t('stage5.serverError') }}</span>
        <code class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono text-text-secondary" dir="auto">{{ verify.signError }}</code>
      </p>
    </section>
  </div>
</template>
