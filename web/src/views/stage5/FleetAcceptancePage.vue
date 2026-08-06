<script setup lang="ts">
/**
 * Stage 5 — selected-rocket acceptance dashboard.
 *
 * Drives the ``/api/runs/batch`` endpoint:
 *   1. The signed vehicle lineage selects exactly one catalog rocket.
 *   2. Page POSTs the request → receives a ``job_id``.
 *   3. ``useBatchRunWebSocket`` connects + streams cell events live.
 *   4. ``CepHeatmap`` paints the matrix as cells arrive.
 *   5. Final summary panel shows the selected rocket's radial-miss gate.
 *
 * The batch endpoint remains reusable for engineering fleet campaigns, but
 * certification authority here is intentionally bound to one rocket: the
 * catalog lineage sealed by the current vehicle record.
 */
import { computed, onMounted, ref, watch } from 'vue'
import {
  Loader2,
  Play,
  Square,
  RotateCw,
  Check,
  X,
  Hourglass,
} from 'lucide-vue-next'
import { fetchRockets, type RocketSummary } from '@/api/rockets'
import {
  cancelBatchJob,
  getBatchJob,
  getCatalogReferenceReadiness,
  postBatchRun,
  type BatchCellResult,
  type BatchHarnessReport,
  type CatalogReferenceIssue,
} from '@/api/batch'
import { useBatchRunWebSocket } from '@/composables/useBatchRunWebSocket'
import { resolveLineagePresetId } from '@/composers/lineage'
import { useVerifyStore } from '@/stores/useVerifyStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import CepHeatmap from '@/components/verify/CepHeatmap.vue'
import { t } from '@/i18n/useI18n'

// ---------------------------------------------------------------------------
// Catalog
// ---------------------------------------------------------------------------

const rocketCatalog = ref<RocketSummary[]>([])
const catalogError = ref<string | null>(null)
const catalogLoading = ref(true)
const catalogIssues = ref<CatalogReferenceIssue[]>([])
const catalogReferenceReady = ref(false)
const readinessLoading = ref(false)
const vehicle = useVehicleStore()
const rangeMatrixEnabled = ref(false)
const altitudeMatrixEnabled = ref(false)

const selectedRocketId = computed(() => resolveLineagePresetId(vehicle.draft))
const selectedRocketIds = computed<string[]>(() =>
  selectedRocketId.value ? [selectedRocketId.value] : [],
)
const selectedRocket = computed(() =>
  rocketCatalog.value.find((rocket) => rocket.id === selectedRocketId.value),
)

const issueByRocket = computed(
  () => new Map(catalogIssues.value.map((issue) => [issue.rocket_id, issue])),
)

function rocketIssue(id: string): CatalogReferenceIssue | undefined {
  return issueByRocket.value.get(id)
}

let readinessSequence = 0
async function refreshCatalogReadiness() {
  if (!selectedRocketId.value) {
    catalogIssues.value = []
    catalogReferenceReady.value = false
    return
  }
  const sequence = ++readinessSequence
  readinessLoading.value = true
  catalogError.value = null
  try {
    const readiness = await getCatalogReferenceReadiness(
      [selectedRocketId.value],
      {
        rangeMatrixEnabled: rangeMatrixEnabled.value,
        altitudeMatrixEnabled: altitudeMatrixEnabled.value,
      },
    )
    if (sequence !== readinessSequence) return
    catalogIssues.value = readiness.ineligible
    catalogReferenceReady.value = readiness.eligible_rocket_ids.includes(
      selectedRocketId.value,
    )
  } catch (error) {
    if (sequence !== readinessSequence) return
    catalogReferenceReady.value = false
    catalogError.value = (error as Error).message
  } finally {
    if (sequence === readinessSequence) readinessLoading.value = false
  }
}

onMounted(async () => {
  try {
    rocketCatalog.value = await fetchRockets()
    await refreshCatalogReadiness()
  } catch (e) {
    catalogError.value = (e as Error).message
  } finally {
    catalogLoading.value = false
  }
})

// ---------------------------------------------------------------------------
// Form state
// ---------------------------------------------------------------------------

const AVAILABLE_MODES = ['CATALOG_REFERENCE'] as const
const selectedModes = ref<string[]>(['CATALOG_REFERENCE'])
// SR-VER-011 signing authority is fixed, not an operator-tunable threshold.
// The generic batch API may still author engineering campaign gates, but
// Page 5.0 always emits the selected-rocket certification contract.
const SR_SELECTED_ROCKET_SEEDS_PER_RANGE = 50
const SR_SELECTED_ROCKET_P90_LIMIT_M = 15.0
const SR_SELECTED_ROCKET_SUCCESS_RATE_MIN = 0.95
// When selected, range expansion uses fractions of each launch-altitude
// slice's independently measured reach, never hard-coded distances or one
// limit copied across sites. The single-cell default retains only 90%.
const SR_SELECTED_ROCKET_RANGE_FRACTIONS = [0.25, 0.5, 0.75, 0.9] as const
const SR_SELECTED_ROCKET_SINGLE_RANGE_FRACTIONS = [0.9] as const

watch([rangeMatrixEnabled, altitudeMatrixEnabled], () => {
  void refreshCatalogReadiness()
})

// ---------------------------------------------------------------------------
// WebSocket runner
// ---------------------------------------------------------------------------

const ws = useBatchRunWebSocket()
const verify = useVerifyStore()
const submitting = ref(false)
const cancelling = ref(false)
const submitError = ref<string | null>(null)
// Zarchan Ch.4: non-blocking advisory when seeds < 20 (per-cell CEP noisy).
const samplingAdvisory = ref<string | null>(null)

const isRunning = computed(
  () =>
    submitting.value ||
    ws.status.value === 'queued' ||
    ws.status.value === 'running',
)
const isDone = computed(() => ws.status.value === 'done')
const persistedFleetFailure = computed(
  () =>
    ws.jobId.value === null &&
    (verify.draft.fleetAcceptance.status === 'fail' ||
      verify.draft.fleetAcceptance.status === 'error'),
)
const isFailed = computed(
  () =>
    ws.status.value === 'failed' ||
    ws.status.value === 'cancelled' ||
    (ws.status.value === 'disconnected' && ws.jobId.value !== null) ||
    persistedFleetFailure.value,
)

const canSubmit = computed(() => {
  if (isRunning.value) return false
  if (catalogLoading.value || readinessLoading.value) return false
  return (
    selectedRocketId.value !== null &&
    catalogReferenceReady.value &&
    selectedModes.value.length > 0
  )
})

function reportMatchesSelectedRocket(report: BatchHarnessReport): boolean {
  if (!selectedRocketId.value || report.n_rockets !== 1) return false
  const rocketIds = new Set(report.cells.map((cell) => cell.rocket_id))
  const launchAltitudes =
    report.launch_altitudes_by_rocket?.[selectedRocketId.value] ?? []
  const expectedFractions = report.range_matrix_enabled
    ? SR_SELECTED_ROCKET_RANGE_FRACTIONS
    : SR_SELECTED_ROCKET_SINGLE_RANGE_FRACTIONS
  const expectedIdentities = launchAltitudes.flatMap((launchAltitude) =>
    expectedFractions.map(
      (fraction) => `${launchAltitude}::${fraction}`,
    ),
  )
  const actualIdentities = report.cells.map(
    (cell) => `${cell.launch_altitude_m}::${cell.range_fraction}`,
  )
  return (
    rocketIds.size === 1 &&
    rocketIds.has(selectedRocketId.value) &&
    report.seeds === SR_SELECTED_ROCKET_SEEDS_PER_RANGE &&
    report.n_modes === 1 &&
    report.gate.cep_max_m === SR_SELECTED_ROCKET_P90_LIMIT_M &&
    report.gate.fleet_median_cep_max_m === SR_SELECTED_ROCKET_P90_LIMIT_M &&
    report.gate.fleet_worst_cep_max_m === SR_SELECTED_ROCKET_P90_LIMIT_M &&
    report.gate.success_rate_min === SR_SELECTED_ROCKET_SUCCESS_RATE_MIN &&
    report.evidence_version >= 5 &&
    typeof report.range_matrix_enabled === 'boolean' &&
    typeof report.altitude_matrix_enabled === 'boolean' &&
    JSON.stringify(report.launch_altitudes_m ?? []) ===
      JSON.stringify(launchAltitudes) &&
    launchAltitudes.length === (report.altitude_matrix_enabled ? 2 : 1) &&
    launchAltitudes.every(
      (altitude, index) =>
        Number.isFinite(altitude) &&
        (index === 0 || altitude > launchAltitudes[index - 1]),
    ) &&
    report.n_launch_altitude_scenarios === launchAltitudes.length &&
    report.n_range_scenarios === expectedFractions.length &&
    report.cells.length ===
      launchAltitudes.length * expectedFractions.length &&
    /^[0-9a-f]{64}$/.test(report.altitude_envelope_sha256 ?? '') &&
    report.cells.every(
      (cell) =>
        cell.mode === 'CATALOG_REFERENCE' &&
        cell.n_runs === SR_SELECTED_ROCKET_SEEDS_PER_RANGE &&
        cell.target_range_m !== undefined &&
        cell.target_range_m !== null &&
        cell.envelope_max_range_m !== undefined &&
        cell.envelope_max_range_m !== null &&
        cell.range_fraction !== undefined &&
        cell.range_fraction !== null &&
        cell.launch_altitude_m !== undefined &&
        cell.launch_altitude_m !== null &&
        (cell.launch_altitude_kind === 'ground_site_msl' ||
          cell.launch_altitude_kind === 'air_release_agl') &&
        cell.launch_latitude_deg !== undefined &&
        cell.launch_latitude_deg !== null &&
        cell.launch_longitude_deg !== undefined &&
        cell.launch_longitude_deg !== null &&
        Boolean(cell.atmosphere_profile_id) &&
        Boolean(cell.launch_site_id) &&
        cell.altitude_envelope_sha256 ===
          report.altitude_envelope_sha256 &&
        cell.target_range_m <= cell.envelope_max_range_m &&
        Math.abs(
          cell.target_range_m - cell.range_fraction * cell.envelope_max_range_m,
        ) <= 1e-6,
    ) &&
    actualIdentities.every(
      (identity, index) => identity === expectedIdentities[index],
    )
  )
}

onMounted(async () => {
  const durableJobId = verify.draft.fleetAcceptance.jobId
  if (!durableJobId) return
  try {
    const snapshot = await getBatchJob(durableJobId)
    ws.restoreJob(snapshot)
    if (snapshot.status === 'queued' || snapshot.status === 'running') {
      ws.connect(durableJobId)
    }
  } catch (error) {
    submitError.value = `Failed to restore selected-rocket acceptance job ${durableJobId}: ${(error as Error).message}`
  }
})

async function submit() {
  if (!canSubmit.value) return
  submitError.value = null
  samplingAdvisory.value = null
  verify.update({
    fleetAcceptance: {
      jobId: null,
      status: 'running',
      failedCells: 0,
      error: null,
    },
  })
  submitting.value = true
  try {
    const created = await postBatchRun({
      rocket_ids: [...selectedRocketIds.value],
      modes: [...selectedModes.value],
      seeds: SR_SELECTED_ROCKET_SEEDS_PER_RANGE,
      workers: 4,
      range_matrix_enabled: rangeMatrixEnabled.value,
      altitude_matrix_enabled: altitudeMatrixEnabled.value,
      range_fractions: rangeMatrixEnabled.value
        ? [...SR_SELECTED_ROCKET_RANGE_FRACTIONS]
        : undefined,
      gate: {
        cep_max_m: SR_SELECTED_ROCKET_P90_LIMIT_M,
        success_rate_min: SR_SELECTED_ROCKET_SUCCESS_RATE_MIN,
        // A one-rocket certification run has no independent fleet median or
        // fleet worst statistic. Pin both compatibility fields to the same
        // selected-rocket limit so neither silently tightens the decision.
        fleet_median_cep_max_m: SR_SELECTED_ROCKET_P90_LIMIT_M,
        fleet_worst_cep_max_m: SR_SELECTED_ROCKET_P90_LIMIT_M,
      },
    })
    samplingAdvisory.value = created.sampling_advisory ?? null
    verify.update({
      fleetAcceptance: {
        jobId: created.job_id,
        status: 'queued',
        failedCells: 0,
        error: null,
      },
    })
    ws.connect(created.job_id)
  } catch (e) {
    const err = e as {
      response?: { data?: { detail?: unknown } }
      message?: string
    }
    const detail = err.response?.data?.detail
    submitError.value =
      typeof detail === 'string'
        ? detail
        : detail !== undefined
          ? JSON.stringify(detail, null, 2)
          : (err.message ?? 'submit failed')
    verify.update({
      fleetAcceptance: {
        jobId: null,
        status: 'error',
        failedCells: 0,
        error: submitError.value,
      },
    })
  } finally {
    submitting.value = false
  }
}

async function cancel() {
  if (!ws.jobId.value || cancelling.value) return
  cancelling.value = true
  submitError.value = null
  try {
    await cancelBatchJob(ws.jobId.value)
  } catch (e) {
    const err = e as Error
    submitError.value = err.message
  } finally {
    cancelling.value = false
  }
}

// ---------------------------------------------------------------------------
// Fleet aggregates (derived from cells as they stream)
// ---------------------------------------------------------------------------

const passedCells = computed(() =>
  ws.cells.value.filter((c: BatchCellResult) => c.passed),
)
const failedCells = computed(() =>
  ws.cells.value.filter((c: BatchCellResult) => !c.passed),
)
const displayedLaunchAltitudes = computed(() => {
  const selected = selectedRocketId.value
  const reportAltitudes = selected
    ? ws.report.value?.launch_altitudes_by_rocket?.[selected]
    : undefined
  if (reportAltitudes?.length) return reportAltitudes
  const observed = ws.cells.value
    .map((cell) => cell.launch_altitude_m)
    .filter((value): value is number => value !== null && value !== undefined)
  return [...new Set(observed)].sort((a, b) => a - b)
})
const displayedRangeFractions = computed(() => {
  const observed = ws.cells.value
    .map((cell) => cell.range_fraction)
    .filter((value): value is number => value !== null && value !== undefined)
  if (observed.length) return [...new Set(observed)].sort((a, b) => a - b)
  return rangeMatrixEnabled.value
    ? [...SR_SELECTED_ROCKET_RANGE_FRACTIONS]
    : [...SR_SELECTED_ROCKET_SINGLE_RANGE_FRACTIONS]
})

watch(
  () => ws.status.value,
  (status) => {
    if (status === 'done' && ws.report.value) {
      const report = ws.report.value
      rangeMatrixEnabled.value = report.range_matrix_enabled === true
      altitudeMatrixEnabled.value = report.altitude_matrix_enabled === true
      const identityMatches = reportMatchesSelectedRocket(report)
      verify.update({
        fleetAcceptance: {
          jobId: ws.jobId.value,
          status: report.overall_pass && identityMatches ? 'pass' : 'fail',
          failedCells: report.n_fail,
          error: identityMatches
            ? report.failure_reasons.length
              ? report.failure_reasons.join('; ')
              : null
            : t('fleetBody.evidenceIdentityMismatch', {
                expected: selectedRocketId.value ?? '—',
              }),
        },
      })
    } else if (status === 'queued' || status === 'running') {
      verify.update({
        fleetAcceptance: {
          jobId: ws.jobId.value,
          status,
          failedCells: 0,
          error: null,
        },
      })
    } else if (
      status === 'failed' ||
      status === 'cancelled' ||
      status === 'disconnected'
    ) {
      verify.update({
        fleetAcceptance: {
          jobId: ws.jobId.value,
          status: 'error',
          failedCells: 0,
          error:
            ws.error.value ??
            `Selected-rocket acceptance job ended with status ${status}`,
        },
      })
    }
  },
)

// Once complete, every displayed value and effective threshold comes from the
// durable backend report. The min() preserves honest display for any restored
// legacy one-rocket evidence that carried the old fleet-median constraint.
const selectedRocketCells = computed(() => {
  const report = ws.report.value
  if (!report || !reportMatchesSelectedRocket(report)) return []
  return report.cells
})
const selectedRocketP90 = computed(() => {
  const values = selectedRocketCells.value
    .map((cell) => cell.radial_miss_p90_m ?? cell.cep_90_m)
    .filter((value): value is number => value !== null)
  return values.length === selectedRocketCells.value.length && values.length > 0
    ? Math.max(...values)
    : null
})
const selectedRocketEffectiveP90Limit = computed(() => {
  const gate = ws.report.value?.gate
  if (!gate) return SR_SELECTED_ROCKET_P90_LIMIT_M
  return Math.min(
    gate.cep_max_m,
    gate.fleet_median_cep_max_m,
    gate.fleet_worst_cep_max_m,
  )
})
const selectedRocketP90Passes = computed(
  () =>
    isDone.value &&
    selectedRocketP90.value !== null &&
    selectedRocketP90.value <= selectedRocketEffectiveP90Limit.value,
)
const selectedRocketSuccessRate = computed(() =>
  selectedRocketCells.value.length > 0
    ? Math.min(...selectedRocketCells.value.map((cell) => cell.success_rate))
    : null,
)
const selectedRocketSuccessRateLimit = computed(
  () =>
    ws.report.value?.gate.success_rate_min ??
    SR_SELECTED_ROCKET_SUCCESS_RATE_MIN,
)
const selectedRocketSuccessRatePasses = computed(
  () =>
    isDone.value &&
    selectedRocketSuccessRate.value !== null &&
    selectedRocketSuccessRate.value >= selectedRocketSuccessRateLimit.value,
)

function formatMetric(value: number | null, digits: number): string {
  return value === null ? '—' : value.toFixed(digits)
}

function formatCellP90(cell: BatchCellResult): string {
  const value = cell.radial_miss_p90_m ?? cell.cep_90_m
  return value === null
    ? t('fleetBody.metricUnavailable')
    : t('fleetBody.cellCep', { v: value.toFixed(1) })
}
const fleetGatePasses = computed(
  () =>
    isDone.value &&
    ws.report.value?.overall_pass === true &&
    reportMatchesSelectedRocket(ws.report.value),
)

const verdictTone = computed(() => {
  if (isFailed.value)
    return {
      Icon: X,
      label: t('verifyReviewBody.failedCaps'),
      cls: 'text-danger',
    }
  if (isRunning.value) {
    return {
      Icon: Loader2,
      label: t('stage5.status.run'),
      cls: 'text-accent animate-spin',
    }
  }
  if (isDone.value) {
    return fleetGatePasses.value
      ? { Icon: Check, label: t('stage5.status.pass'), cls: 'text-success' }
      : { Icon: X, label: t('stage5.status.fail'), cls: 'text-danger' }
  }
  return {
    Icon: Hourglass,
    label: t('stage5.status.idle'),
    cls: 'text-text-muted',
  }
})

const progressPct = computed(() => {
  if (ws.nCellsTotal.value === 0) return 0
  return Math.round((ws.cells.value.length / ws.nCellsTotal.value) * 100)
})
</script>

<template>
  <div class="min-w-0 space-y-12" data-testid="fleet-acceptance-page">
    <header class="space-y-3">
      <div class="text-2xs text-text-muted">
        {{ t('fleetBody.headerLabel') }}
      </div>
      <h2
        class="font-display font-light text-text-primary"
        style="
          font-size: clamp(1.6rem, 3vw, 2.25rem);
          line-height: 1.1;
          letter-spacing: -0.025em;
        "
      >
        {{ t('fleetBody.title') }}
      </h2>
      <p
        class="max-w-md text-sm font-light leading-relaxed text-text-secondary"
      >
        {{
          t('fleetBody.subtitle', {
            worst: SR_SELECTED_ROCKET_P90_LIMIT_M,
          })
        }}
      </p>
    </header>

    <!-- ── Verdict ───────────────────────────────────────────── -->
    <section class="rounded-lg border border-line bg-graphite-surface/30 p-5">
      <div class="flex items-baseline justify-between">
        <span class="text-2xs text-text-muted">{{
          t('fleetBody.releaseGate')
        }}</span>
        <span class="flex items-center gap-2 text-2xs" :class="verdictTone.cls">
          <component :is="verdictTone.Icon" :size="12" :stroke-width="2" />
          <span>{{ verdictTone.label }}</span>
        </span>
      </div>

      <div class="mt-5 grid grid-cols-2 sm:grid-cols-4 gap-x-6 gap-y-3">
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.cells') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums text-text-primary"
          >
            {{ ws.cells.value.length
            }}<span class="text-text-muted">/{{ ws.nCellsTotal.value }}</span>
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.passed') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums text-success"
          >
            {{ passedCells.length }}
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.failed') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="
              failedCells.length > 0 ? 'text-danger' : 'text-text-primary'
            "
          >
            {{ failedCells.length }}
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.progress') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums text-text-primary"
          >
            {{ progressPct }}<span class="text-sm text-text-muted">%</span>
          </div>
        </div>
      </div>

      <div
        v-if="isDone"
        class="mt-5 grid grid-cols-2 gap-x-6 gap-y-3 border-t border-line pt-4"
      >
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.selectedRocketP90') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="selectedRocketP90Passes ? 'text-success' : 'text-danger'"
          >
            {{ formatMetric(selectedRocketP90, 2)
            }}<span
              v-if="selectedRocketP90 !== null"
              class="text-sm text-text-muted"
              >m</span
            >
            <span class="ml-2 font-mono text-3xs text-text-muted">
              {{
                t('fleetBody.leLimit', {
                  n: selectedRocketEffectiveP90Limit,
                })
              }}
            </span>
          </div>
        </div>
        <div>
          <div class="text-2xs text-text-muted">
            {{ t('fleetBody.selectedRocketSuccessRate') }}
          </div>
          <div
            class="mt-1 font-display text-xl font-light tabular-nums"
            :class="
              selectedRocketSuccessRatePasses ? 'text-success' : 'text-danger'
            "
          >
            {{
              selectedRocketSuccessRate === null
                ? '—'
                : `${(selectedRocketSuccessRate * 100).toFixed(1)}%`
            }}
            <span class="ml-2 font-mono text-3xs text-text-muted">
              {{
                t('fleetBody.gePercent', {
                  n: (selectedRocketSuccessRateLimit * 100).toFixed(0),
                })
              }}
            </span>
          </div>
        </div>
      </div>

      <p
        v-if="ws.error.value"
        class="mt-4 min-w-0 text-2xs leading-relaxed text-danger"
        data-testid="fleet-acceptance-error"
      >
        <span>{{ t('stage5.serverError') }}</span>
        <code
          class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono text-text-secondary"
          dir="auto"
          >{{ ws.error.value }}</code
        >
      </p>
      <p
        v-if="submitError"
        class="mt-4 min-w-0 text-2xs leading-relaxed text-danger"
        data-testid="fleet-acceptance-submit-error"
      >
        <span>{{ t('stage5.serverError') }}</span>
        <code
          class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono text-text-secondary"
          dir="auto"
          >{{ submitError }}</code
        >
      </p>
      <p
        v-if="samplingAdvisory"
        class="mt-4 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-2xs leading-relaxed text-amber-800 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
        role="status"
        data-testid="fleet-acceptance-sampling-advisory"
      >
        <span class="font-medium">{{ t('fleetBody.samplingAdvisory') }}</span>
        <code
          class="mt-1 block whitespace-pre-wrap break-words font-mono"
          dir="auto"
          >{{ samplingAdvisory }}</code
        >
      </p>
      <ul
        v-if="isDone && ws.report.value?.failure_reasons.length"
        class="mt-4 space-y-1 font-mono text-2xs text-danger"
        data-testid="fleet-acceptance-verdict-reasons"
      >
        <li class="text-text-secondary">
          {{ t('stage5.technicalDetail') }}
        </li>
        <li
          v-for="reason in ws.report.value.failure_reasons"
          :key="reason"
          class="break-words"
          dir="auto"
        >
          · {{ reason }}
        </li>
      </ul>
    </section>

    <!-- ── Configuration ────────────────────────────────────── -->
    <section
      class="rounded-lg border border-line bg-graphite-surface/30 p-5 space-y-5"
    >
      <div class="flex items-baseline justify-between">
        <span class="text-2xs text-text-muted">
          {{ t('fleetBody.configuration') }}
        </span>
        <span class="font-mono text-3xs text-text-muted">
          POST /api/runs/batch
        </span>
      </div>

      <!-- Selected rocket identity — derived from the signed vehicle lineage. -->
      <div class="space-y-2">
        <label class="text-2xs text-text-muted">
          {{ t('fleetBody.selectedRocket') }}
        </label>
        <div v-if="catalogLoading" class="font-mono text-2xs text-text-muted">
          {{ t('fleetBody.loadingCatalog') }}
        </div>
        <div v-else-if="catalogError" class="min-w-0 text-2xs text-danger">
          {{ t('fleetBody.loadFailed', { err: '' }) }}
          <code
            class="mt-1 block max-w-full overflow-auto whitespace-pre-wrap break-words font-mono"
            dir="auto"
            >{{ catalogError }}</code
          >
        </div>
        <div
          v-else-if="!selectedRocketId"
          class="rounded border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-2xs leading-relaxed text-amber-300"
          data-testid="selected-rocket-lineage-missing"
        >
          {{ t('fleetBody.lineageRequired') }}
        </div>
        <div v-else class="space-y-2">
          <div
            class="flex items-center justify-between rounded border border-line/40 bg-graphite-surface/40 px-3 py-2"
            data-testid="selected-rocket-identity"
          >
            <span class="text-xs text-text-primary">
              {{ selectedRocket?.display_name ?? selectedRocketId }}
            </span>
            <code
              class="font-mono text-2xs text-text-secondary"
              data-testid="selected-rocket-id"
              >{{ selectedRocketId }}</code
            >
          </div>
          <p
            v-if="!catalogReferenceReady"
            class="rounded border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-2xs leading-relaxed text-amber-300"
            data-testid="fleet-catalog-readiness-warning"
          >
            {{ t('fleetBody.selectedNotReady') }}
            <span
              v-for="gap in rocketIssue(selectedRocketId)?.gaps ?? []"
              :key="gap"
              class="mt-1 block font-mono text-3xs text-text-secondary"
              dir="auto"
              >· {{ gap }}</span
            >
          </p>
        </div>
      </div>

      <!-- Modes -->
      <div class="space-y-2">
        <label class="text-2xs text-text-muted">
          {{ t('fleetBody.guidanceModes') }}
        </label>
        <div class="flex flex-wrap gap-2">
          <label
            v-for="mode in AVAILABLE_MODES"
            :key="mode"
            class="flex items-center gap-2 cursor-pointer rounded border border-line/40 bg-graphite-surface/40 px-3 py-1.5 hover:border-accent/40 transition-colors"
            :class="{ 'opacity-50 cursor-not-allowed': isRunning }"
          >
            <input
              type="checkbox"
              :checked="selectedModes.includes(mode)"
              :disabled="isRunning"
              class="accent-accent"
              @change="
                selectedModes.includes(mode)
                  ? selectedModes.splice(selectedModes.indexOf(mode), 1)
                  : selectedModes.push(mode)
              "
            />
            <span class="font-mono text-2xs text-text-secondary">{{
              mode
            }}</span>
          </label>
        </div>
      </div>

      <!-- Optional deterministic coverage expansions. -->
      <div class="space-y-3" data-testid="fleet-coverage-options">
        <label class="text-2xs text-text-muted">
          {{ t('fleetBody.coverageOptions') }}
        </label>
        <label
          class="flex items-start gap-3 rounded border border-line/40 bg-graphite-surface/40 px-3 py-2"
          :class="{ 'opacity-50 cursor-not-allowed': isRunning || readinessLoading }"
        >
          <input
            v-model="rangeMatrixEnabled"
            type="checkbox"
            class="mt-0.5 accent-accent"
            :disabled="isRunning || readinessLoading"
            data-testid="fleet-range-matrix-toggle"
          />
          <span class="space-y-0.5">
            <span class="block text-xs text-text-primary">{{
              t('fleetBody.rangeMatrixOption')
            }}</span>
            <span class="block text-2xs leading-relaxed text-text-muted">{{
              t('fleetBody.rangeMatrixHint')
            }}</span>
          </span>
        </label>
        <label
          class="flex items-start gap-3 rounded border border-line/40 bg-graphite-surface/40 px-3 py-2"
          :class="{ 'opacity-50 cursor-not-allowed': isRunning || readinessLoading }"
        >
          <input
            v-model="altitudeMatrixEnabled"
            type="checkbox"
            class="mt-0.5 accent-accent"
            :disabled="isRunning || readinessLoading"
            data-testid="fleet-altitude-matrix-toggle"
          />
          <span class="space-y-0.5">
            <span class="block text-xs text-text-primary">{{
              t('fleetBody.altitudeMatrixOption')
            }}</span>
            <span class="block text-2xs leading-relaxed text-text-muted">{{
              t('fleetBody.altitudeMatrixHint')
            }}</span>
          </span>
        </label>
      </div>

      <!-- Numeric params -->
      <div class="grid grid-cols-2 gap-4">
        <label class="space-y-1">
          <span class="text-2xs text-text-muted">{{
            t('fleetBody.seedsPerCell')
          }}</span>
          <div
            class="w-full rounded border border-line/40 bg-graphite-surface/40 px-2 py-1.5 font-mono text-xs text-text-primary"
            data-testid="selected-rocket-fixed-seeds"
          >
            {{ SR_SELECTED_ROCKET_SEEDS_PER_RANGE }}
          </div>
        </label>
        <div class="space-y-1">
          <span class="text-2xs text-text-muted">{{
            t('fleetBody.cepMax')
          }}</span>
          <div
            class="w-full rounded border border-line/40 bg-graphite-surface/40 px-2 py-1.5 font-mono text-xs text-text-primary"
            data-testid="selected-rocket-fixed-p90-limit"
          >
            {{ SR_SELECTED_ROCKET_P90_LIMIT_M }} m
          </div>
        </div>
      </div>
      <p
        class="rounded border border-line/40 bg-graphite-surface/30 px-3 py-2 text-2xs leading-relaxed text-text-secondary"
        data-testid="selected-rocket-range-gate"
      >
        {{
          t('fleetBody.rangeGate', {
            altitudes: altitudeMatrixEnabled ? 2 : 1,
            ranges: rangeMatrixEnabled ? 4 : 1,
            cells:
              (altitudeMatrixEnabled ? 2 : 1) *
              (rangeMatrixEnabled ? 4 : 1),
          })
        }}
      </p>
    </section>

    <!-- ── Heatmap ──────────────────────────────────────────── -->
    <section
      v-if="ws.cells.value.length > 0"
      class="rounded-lg border border-line bg-graphite-surface/30 p-5"
    >
      <CepHeatmap
        :rocket-ids="selectedRocketIds"
        :modes="selectedModes"
        :launch-altitudes="displayedLaunchAltitudes"
        :range-fractions="displayedRangeFractions"
        :cells="ws.cells.value"
        :cep-max-m="SR_SELECTED_ROCKET_P90_LIMIT_M"
      />
    </section>

    <!-- ── Failure detail ──────────────────────────────────── -->
    <section
      v-if="isDone && failedCells.length > 0"
      class="rounded-lg border border-danger/40 bg-danger/5 p-5 space-y-3"
    >
      <span class="text-2xs text-danger">
        {{ t('fleetBody.failedCells') }}
      </span>
      <ul class="space-y-2 font-mono text-2xs">
        <li
          v-for="cell in failedCells"
          :key="`${cell.rocket_id}-${cell.mode}-${cell.launch_altitude_m}-${cell.range_fraction}`"
          class="text-text-secondary"
        >
          <span class="text-danger">{{ cell.rocket_id }}</span> ·
          {{ cell.mode }} ·
          {{
            cell.launch_altitude_m == null
              ? '—'
              : `${cell.launch_site_id ?? 'site'} · ${cell.launch_altitude_m.toFixed(0)} ${
                  cell.launch_altitude_kind === 'air_release_agl'
                    ? 'm AGL release'
                    : 'm MSL'
                }`
          }}
          ·
          {{
            cell.target_range_m == null
              ? '—'
              : `${cell.target_range_m.toFixed(0)} m`
          }}
          ·
          {{ formatCellP90(cell) }}
          <ul class="ml-4 mt-0.5 text-text-muted text-3xs">
            <li v-for="reason in cell.failure_reasons" :key="reason">
              · {{ reason }}
            </li>
          </ul>
        </li>
      </ul>
    </section>

    <!-- ── Trigger ─────────────────────────────────────────── -->
    <section class="border-t border-line pt-6 flex items-center gap-4">
      <button
        class="group inline-flex items-center gap-2.5 rounded-full bg-accent px-7 py-3 text-sm font-medium tracking-tight text-graphite-deeper shadow-[0_4px_18px_rgba(79,184,214,0.18)] transition-shadow duration-300 ease-aerospace hover:shadow-[0_8px_28px_rgba(79,184,214,0.30)] disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none"
        :disabled="!canSubmit"
        data-testid="fleet-acceptance-submit"
        @click="submit"
      >
        <Loader2
          v-if="isRunning"
          :size="14"
          :stroke-width="1.8"
          class="animate-spin"
        />
        <RotateCw
          v-else-if="isDone || isFailed"
          :size="14"
          :stroke-width="1.8"
        />
        <Play v-else :size="14" :stroke-width="1.8" />
        <span>{{
          isRunning
            ? t('fleetBody.running')
            : isDone || isFailed
              ? t('fleetBody.rerunMatrix')
              : t('fleetBody.runMatrix')
        }}</span>
      </button>
      <button
        v-if="isRunning"
        class="inline-flex items-center gap-2 rounded-full border border-line px-5 py-3 text-2xs font-mono text-text-secondary hover:border-danger/60 hover:text-danger transition-colors"
        data-testid="fleet-acceptance-cancel"
        @click="cancel"
      >
        <Square :size="12" :stroke-width="2" />
        <span>{{
          cancelling ? t('fleetBody.cancelling') : t('fleetBody.cancelRun')
        }}</span>
      </button>
      <p
        v-if="ws.jobId.value"
        class="ml-auto min-w-0 max-w-full overflow-hidden text-ellipsis whitespace-nowrap font-mono text-3xs text-text-muted"
      >
        {{ t('fleetBody.jobLabel') }} {{ ws.jobId.value }}
      </p>
    </section>
  </div>
</template>
