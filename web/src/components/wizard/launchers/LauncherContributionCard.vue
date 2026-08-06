<script setup lang="ts">
/**
 * LauncherContributionCard.vue — J-MOC Phase 4.
 *
 * Stage 2.10 review surface for the launcher_release_metrics 4-tuple
 * that the simulator was already computing pre-J-MOC but nothing showed
 * (gap #3 from `MOCK_DEBT::launcher-release-metrics-observe-only`).
 *
 * Two modes:
 *   1. POST-RUN: useSimStore().draft.verdict.launcher is populated →
 *      render the 4 realized metrics + per-archetype ±20% reference
 *      envelope + derivation-status badge.
 *   2. PRE-RUN: no run yet, but the mission draft has a launcher pick →
 *      render the textbook reference envelope only (operator sees what
 *      the physics WILL contribute when they run).
 *
 * Free-body / no-launcher → renders a one-line "no contribution" note
 * (Rule #36 graceful degrade, not a hidden card).
 *
 * @req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #36
 */
import { computed } from 'vue'
import { CheckCircle2, AlertCircle, Info } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import { useSimStore } from '@/stores/useSimStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import {
  releaseEventReferenceFor,
  type ReleaseEventDerivationStatus,
  type ReleaseEventReferenceEnvelope,
} from '@/composers/launcherDerivationReference'

type EnvelopeKey = 'exitVelocityMps' | 'tipOffOmegaRadS' | 'initialDispersionCepM' | 'releaseTimeS'
type MetricKey = 'exit_velocity_mps' | 'tip_off_omega_rad_s' | 'initial_dispersion_cep_m' | 'release_time_s'

interface MetricRowSpec {
  envelopeKey: EnvelopeKey
  metricKey: MetricKey
  labelKey: string
  unit: string
  precision: number
}

const ROWS: ReadonlyArray<MetricRowSpec> = [
  { envelopeKey: 'exitVelocityMps',      metricKey: 'exit_velocity_mps',      labelKey: 'launcherContribCard.exitVelocity', unit: 'm/s',   precision: 1 },
  { envelopeKey: 'tipOffOmegaRadS',      metricKey: 'tip_off_omega_rad_s',    labelKey: 'launcherContribCard.tipOffOmega',  unit: 'rad/s', precision: 3 },
  { envelopeKey: 'initialDispersionCepM',metricKey: 'initial_dispersion_cep_m', labelKey: 'launcherContribCard.cep',        unit: 'm',     precision: 1 },
  { envelopeKey: 'releaseTimeS',         metricKey: 'release_time_s',         labelKey: 'launcherContribCard.releaseTime',  unit: 's',    precision: 2 },
]

const sim = useSimStore()
const mission = useSimulationScenarioStore()

const archetype = computed<string | null>(
  () => mission.draft.launchMode?.launcher_type ?? null,
)
const reference = computed(() => releaseEventReferenceFor(archetype.value))
const metrics = computed(() => sim.draft.verdict?.launcher ?? null)

const statusBadge = computed(() => statusBadgeFor(reference.value.status))

function statusBadgeFor(status: ReleaseEventDerivationStatus): {
  label: string
  cls: string
  icon: typeof CheckCircle2 | typeof AlertCircle | typeof Info
} {
  switch (status) {
    case 'identity':
      return { label: t('launcherContribCard.statusIdentity'), cls: 'bg-slate-700 text-slate-200', icon: Info }
    case 'derived':
      return { label: t('launcherContribCard.statusDerived'), cls: 'bg-emerald-700 text-emerald-100', icon: CheckCircle2 }
    case 'pending':
      return { label: t('launcherContribCard.statusPending'), cls: 'bg-amber-700 text-amber-100', icon: AlertCircle }
    case 'unknown':
      return { label: t('launcherContribCard.statusUnknown'), cls: 'bg-rose-700 text-rose-100', icon: AlertCircle }
  }
}

function formatValue(v: number | null | undefined, precision: number): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(precision)
}

function formatEnvelope(
  bounds: [number, number] | null,
  precision: number,
): string | null {
  if (!bounds) return null
  return `[${bounds[0].toFixed(precision)}, ${bounds[1].toFixed(precision)}]`
}

function envelopeFor(
  ref: ReleaseEventReferenceEnvelope,
  key: EnvelopeKey,
): [number, number] | null {
  return ref[key]
}

const hasLauncherPick = computed(() => archetype.value != null && archetype.value !== 'free_body')
</script>

<template>
  <!-- Free-body / no-pick → operator sees the explicit "no contribution"
       line rather than a hidden card; Rule #36 honest "unavailable". -->
  <section
    v-if="!hasLauncherPick"
    class="space-y-1.5 rounded-lg border border-graphite-line/40 bg-graphite-surface/30 p-4"
    data-testid="launcher-contribution-card-empty"
  >
    <div class="text-2xs text-text-muted">
      {{ t('launcherContribCard.title') }}
    </div>
    <p class="text-2xs text-text-secondary">
      {{ t('launcherContribCard.noLauncherPicked') }}
    </p>
  </section>

  <section
    v-else
    class="space-y-3 rounded-lg border border-graphite-line/60 bg-graphite-surface/50 p-4"
    data-testid="launcher-contribution-card"
  >
    <header class="flex flex-wrap items-center justify-between gap-2">
      <div class="space-y-0.5">
        <div class="text-2xs text-text-muted">
          {{ t('launcherContribCard.title') }}
        </div>
        <div class="font-display text-base text-text-primary">
          {{ archetype }}
        </div>
        <div class="text-2xs text-text-secondary" data-testid="launcher-contribution-citation">
          {{ reference.citation }}
        </div>
      </div>
      <span
        class="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium"
        :class="statusBadge.cls"
        data-testid="launcher-contribution-status"
      >
        <component :is="statusBadge.icon" :size="13" :stroke-width="2" />
        {{ statusBadge.label }}
      </span>
    </header>

    <!-- Metrics table — 4 fixed rows; null metric (pre-run or pending
         archetype) renders the `—` sentinel per [[deferred-half-live-sentinel-pattern]]
         so the operator sees the deferred state, not absence. -->
    <table class="w-full text-2xs">
      <thead>
        <tr class="text-text-muted">
          <th class="text-left font-normal pb-1">{{ t('launcherContribCard.colMetric') }}</th>
          <th class="text-right font-normal pb-1">{{ t('launcherContribCard.colDelta') }}</th>
          <th class="text-right font-normal pb-1">{{ t('launcherContribCard.colRefEnvelope') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in ROWS"
          :key="row.envelopeKey"
          :data-testid="`launcher-contribution-row-${row.envelopeKey}`"
          class="border-t border-graphite-line/30"
        >
          <td class="py-1 text-text-secondary">{{ t(row.labelKey) }}</td>
          <td class="py-1 text-right font-mono tabular-nums text-text-primary">
            {{ formatValue(metrics?.[row.metricKey], row.precision) }}
            <span class="text-text-muted">{{ row.unit }}</span>
          </td>
          <td
            class="py-1 text-right font-mono tabular-nums text-text-muted"
            :data-testid="`launcher-contribution-envelope-${row.envelopeKey}`"
          >
            {{ formatEnvelope(envelopeFor(reference.envelope, row.envelopeKey), row.precision) ?? '—' }}
          </td>
        </tr>
      </tbody>
    </table>

    <p class="text-2xs text-text-secondary leading-relaxed" data-testid="launcher-contribution-rationale">
      {{ reference.rationale }}
    </p>

    <p
      v-if="!metrics"
      class="text-2xs italic text-text-muted"
      data-testid="launcher-contribution-prerun-note"
    >
      {{ t('launcherContribCard.preRunNote') }}
    </p>
  </section>
</template>
