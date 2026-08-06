<script setup lang="ts">
/**
 * GNC Live Lab — Sensitivity Analysis card.
 *
 * J-GNC-LIVE-LAB.SENSITIVITY (2026-06-16) — re-homes the retired
 * standalone Page 4.8 (`stage.simulate.sensitivity`, orphaned: a route
 * with NO nav entry) into the Live Lab as the sibling of the Monte Carlo
 * panel. MC measures the TOTAL dispersion of the current GNC stack;
 * Sensitivity DECOMPOSES it — ranking which σ contributes most to the
 * miss-distance variance (the Tornado chart). They share the same wire
 * payload, so they belong side-by-side.
 *
 * Unlike the retired page (which built its run from a hardcoded preset
 * roster), this card analyzes the ACTUAL live configuration via the
 * shared `buildRequest` closure — the SAME builder the MC panel + the
 * live-comparison watcher use (Rule #23, single SSOT for the wire).
 *
 * @req SR-SIM-SENSITIVITY-001 Rule #14 Rule #23 Rule #36 Rule #94
 */
import { computed, ref } from 'vue'
import { BarChart3, Loader2 } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import type { MCDispersionsRequest, RunRequest } from '@/api/sim'
import {
  runSensitivity,
  dimensionLabel,
  formatSigmaWithUnit,
  type SensitivityReport,
} from '@/api/sensitivity'

const props = defineProps<{
  /**
   * Closure returning the CURRENT live RunRequest (same builder the MC
   * panel + live-comparison store use). Evaluated at click-time so the
   * sweep reflects the operator's latest knobs (no stale mount snapshot).
   */
  buildRequest: () => RunRequest | null
  catalogReferenceLocked?: boolean
}>()

// ── Run configuration (Rule #94 — sensible defaults + clear bounds) ──
const nRunsPerDim = ref<number>(15)
const baseSeed = ref<number>(42)
const maxTotalTrials = ref<number>(500)

// Dispersion sigmas — all zeroed by default; operator opts in by
// checking a row + entering a σ. Mirrors `MCDispersions` Pydantic.
type DispersionName = keyof MCDispersionsRequest

const dispersions = ref<Record<DispersionName, number>>({
  wind_sigma_mps: 0,
  launch_pitch_sigma_deg: 0,
  launch_heading_sigma_deg: 0,
  mass_sigma_pct: 0,
  cg_sigma_m: 0,
  aero_drag_pct: 0,
  inertia_sigma_pct: 0,
  propellant_mass_sigma_pct: 0,
  launch_altitude_sigma_m: 0,
  initial_velocity_sigma_mps: 0,
  thrust_magnitude_sigma_pct: 0,
  isp_sigma_pct: 0,
  burn_duration_sigma_pct: 0,
  surface_temperature_sigma_c: 0,
  surface_pressure_sigma_hpa: 0,
  cg_offset_lateral_sigma_m: 0,
  cg_offset_vertical_sigma_m: 0,
  thrust_misalignment_pitch_sigma_deg: 0,
  thrust_misalignment_yaw_sigma_deg: 0,
  cn_alpha_sigma_pct: 0,
  cm_q_sigma_pct: 0,
  cy_beta_sigma_pct: 0,
  cl_p_sigma_pct: 0,
  cn_r_sigma_pct: 0,
  cn_delta_sigma_pct: 0,
  cm_delta_sigma_pct: 0,
  cp_shift_sigma_m: 0,
  magnus_sigma_pct: 0,
  base_drag_sigma_pct: 0,
  compressibility_sigma_pct: 0,
  fin_effectiveness_sigma_pct: 0,
  wind_direction_sigma_deg: 0,
  wind_vertical_sigma_mps: 0,
  headwind_bias_sigma_mps: 0,
  wind_profile_magnitude_sigma_pct: 0,
  wind_profile_direction_sigma_deg: 0,
  wind_shear_sigma_pct: 0,
  launch_latitude_sigma_deg: 0,
})

const loading = ref<boolean>(false)
const error = ref<string | null>(null)
const report = ref<SensitivityReport | null>(null)

const dimNames = computed<DispersionName[]>(
  () => Object.keys(dispersions.value) as DispersionName[],
)
const activeDimCount = computed(
  () => Object.values(dispersions.value).filter((v) => (v ?? 0) > 0).length,
)
const estimatedTrials = computed(
  () => 1 + activeDimCount.value * nRunsPerDim.value,
)
const tooManyTrials = computed(() => estimatedTrials.value > maxTotalTrials.value)
const canRun = computed(
  () =>
    !props.catalogReferenceLocked &&
    !loading.value &&
    activeDimCount.value > 0 &&
    !tooManyTrials.value &&
    props.buildRequest() !== null,
)

// ── Per-dim metadata (defaults + caps) ──────────────────────────────
const DIM_DEFAULTS: Record<DispersionName, number> = {
  wind_sigma_mps: 3.0,
  launch_pitch_sigma_deg: 0.5,
  launch_heading_sigma_deg: 0.5,
  mass_sigma_pct: 3.0,
  cg_sigma_m: 0.05,
  aero_drag_pct: 10.0,
  inertia_sigma_pct: 10.0,
  propellant_mass_sigma_pct: 2.0,
  launch_altitude_sigma_m: 5.0,
  initial_velocity_sigma_mps: 2.0,
  thrust_magnitude_sigma_pct: 3.0,
  isp_sigma_pct: 3.0,
  burn_duration_sigma_pct: 5.0,
  surface_temperature_sigma_c: 5.0,
  surface_pressure_sigma_hpa: 5.0,
  cg_offset_lateral_sigma_m: 0.005,
  cg_offset_vertical_sigma_m: 0.005,
  thrust_misalignment_pitch_sigma_deg: 0.2,
  thrust_misalignment_yaw_sigma_deg: 0.2,
  cn_alpha_sigma_pct: 15.0,
  cm_q_sigma_pct: 15.0,
  cy_beta_sigma_pct: 15.0,
  cl_p_sigma_pct: 15.0,
  cn_r_sigma_pct: 15.0,
  cn_delta_sigma_pct: 15.0,
  cm_delta_sigma_pct: 15.0,
  cp_shift_sigma_m: 0.02,
  magnus_sigma_pct: 15.0,
  base_drag_sigma_pct: 10.0,
  compressibility_sigma_pct: 10.0,
  fin_effectiveness_sigma_pct: 15.0,
  wind_direction_sigma_deg: 10.0,
  wind_vertical_sigma_mps: 1.0,
  headwind_bias_sigma_mps: 2.0,
  wind_profile_magnitude_sigma_pct: 10.0,
  wind_profile_direction_sigma_deg: 10.0,
  wind_shear_sigma_pct: 10.0,
  launch_latitude_sigma_deg: 0.001,
}

// Exact mirror of every Pydantic `MCDispersions` upper bound. A typed,
// exhaustive map makes a newly-added server dimension fail TypeScript until
// its operator envelope is declared here; suffix-based guesses previously
// allowed invalid values such as ISP=50% (server cap 20%).
const DIM_MAXES: Record<DispersionName, number> = {
  wind_sigma_mps: 100,
  launch_pitch_sigma_deg: 30,
  launch_heading_sigma_deg: 30,
  mass_sigma_pct: 50,
  cg_sigma_m: 1,
  aero_drag_pct: 50,
  inertia_sigma_pct: 50,
  propellant_mass_sigma_pct: 20,
  launch_altitude_sigma_m: 500,
  initial_velocity_sigma_mps: 100,
  thrust_magnitude_sigma_pct: 10,
  isp_sigma_pct: 20,
  burn_duration_sigma_pct: 15,
  surface_temperature_sigma_c: 20,
  surface_pressure_sigma_hpa: 50,
  cg_offset_lateral_sigma_m: 0.1,
  cg_offset_vertical_sigma_m: 0.1,
  thrust_misalignment_pitch_sigma_deg: 1,
  thrust_misalignment_yaw_sigma_deg: 1,
  cn_alpha_sigma_pct: 30,
  cm_q_sigma_pct: 30,
  cy_beta_sigma_pct: 50,
  cl_p_sigma_pct: 50,
  cn_r_sigma_pct: 50,
  cn_delta_sigma_pct: 50,
  cm_delta_sigma_pct: 50,
  cp_shift_sigma_m: 0.5,
  magnus_sigma_pct: 50,
  base_drag_sigma_pct: 50,
  compressibility_sigma_pct: 50,
  fin_effectiveness_sigma_pct: 50,
  wind_direction_sigma_deg: 90,
  wind_vertical_sigma_mps: 30,
  headwind_bias_sigma_mps: 30,
  wind_profile_magnitude_sigma_pct: 50,
  wind_profile_direction_sigma_deg: 90,
  wind_shear_sigma_pct: 100,
  launch_latitude_sigma_deg: 5,
}

function dimDefault(name: DispersionName): number {
  return DIM_DEFAULTS[name]
}

function dimMax(name: DispersionName): number {
  return DIM_MAXES[name]
}

function dimStep(name: DispersionName): number {
  if (name.endsWith('_sigma_m')) return 0.001
  return 0.1
}

function dimUnit(name: DispersionName): string {
  if (name.endsWith('_sigma_pct') || name === 'aero_drag_pct') return '%'
  if (name.endsWith('_sigma_m')) return 'm'
  if (name.endsWith('_sigma_mps')) return 'm/s'
  if (name.endsWith('_sigma_deg')) return '°'
  if (name.endsWith('_sigma_c')) return '°C'
  if (name.endsWith('_sigma_hpa')) return 'hPa'
  return ''
}

// Top contributors = warm colors; lower ranks fade to slate.
function barColor(rank: number): string {
  if (rank === 1) return '#dc2626'
  if (rank === 2) return '#ea580c'
  if (rank === 3) return '#f59e0b'
  if (rank <= 5) return '#3b82f6'
  return '#64748b'
}

function onToggleDim(name: DispersionName, checked: boolean): void {
  if (props.catalogReferenceLocked) return
  dispersions.value[name] = checked ? dimDefault(name) : 0
}

async function runAnalysis(): Promise<void> {
  if (props.catalogReferenceLocked) return
  const run = props.buildRequest()
  if (!run) {
    error.value = t('gncSensitivity.noRequest')
    return
  }
  loading.value = true
  error.value = null
  report.value = null
  try {
    report.value = await runSensitivity({
      run,
      dispersions: { ...dispersions.value },
      n_runs_per_dim: nRunsPerDim.value,
      base_seed: baseSeed.value,
      max_total_trials: maxTotalTrials.value,
    })
  } catch (e: unknown) {
    const err = e as { response?: { status?: number; data?: { detail?: unknown } }; message?: string }
    const detail = err?.response?.data?.detail
    if (err?.response?.status === 422 && detail) {
      if (typeof detail === 'object' && detail !== null && 'message' in detail) {
        const d = detail as { rule?: string; message?: string }
        error.value = `${d.rule ?? 'HTTP 422'}: ${d.message}`
      } else {
        error.value = JSON.stringify(detail)
      }
    } else {
      error.value = err?.message ?? String(e)
    }
  } finally {
    loading.value = false
  }
}

function resetAnalysis(): void {
  if (props.catalogReferenceLocked) return
  report.value = null
  error.value = null
}
</script>

<template>
  <section
    class="sensitivity-panel"
    data-rule94-surface="gnc-sensitivity-card"
    data-testid="gnc-sensitivity-card"
  >
    <header class="sensitivity-header">
      <div class="sensitivity-header__icon">
        <BarChart3 :size="14" :stroke-width="1.8" aria-hidden="true" />
      </div>
      <div class="sensitivity-header__copy">
        <span class="sensitivity-eyebrow">{{ t('stage4.sensitivity.title') }}</span>
        <p>{{ t('stage4.sensitivity.lead') }}</p>
      </div>
      <div class="sensitivity-stats" aria-hidden="true">
        <span>{{ activeDimCount }} dim</span>
        <span>{{ estimatedTrials }} trials</span>
      </div>
    </header>

    <!-- ── Run configuration ──────────────────────────────────────── -->
    <div class="sensitivity-runbar">
      <label class="sensitivity-field">
        <span class="text-text-muted">{{ t('stage4.sensitivity.controls.nRunsPerDim') }}</span>
        <input
          v-model.number="nRunsPerDim"
          type="number"
          min="5"
          max="100"
          :disabled="loading || props.catalogReferenceLocked"
          data-testid="sensitivity-n-runs"
          class="sensitivity-number-input"
        >
      </label>
      <label class="sensitivity-field">
        <span class="text-text-muted">{{ t('stage4.sensitivity.controls.baseSeed') }}</span>
        <input
          v-model.number="baseSeed"
          type="number"
          min="0"
          :disabled="loading || props.catalogReferenceLocked"
          data-testid="sensitivity-base-seed"
          class="sensitivity-number-input"
        >
      </label>
      <label class="sensitivity-field">
        <span class="text-text-muted">{{ t('stage4.sensitivity.controls.maxTrials') }}</span>
        <input
          v-model.number="maxTotalTrials"
          type="number"
          min="10"
          max="10000"
          :disabled="loading || props.catalogReferenceLocked"
          data-testid="sensitivity-max-trials"
          class="sensitivity-number-input"
        >
      </label>
    </div>

    <!-- ── Dispersions to rank ────────────────────────────────────── -->
    <div class="sensitivity-dim-panel">
      <div class="sensitivity-dim-panel__head">
        <span>{{ t('stage4.sensitivity.dispersions.title') }}</span>
        <span class="sensitivity-counter">{{ activeDimCount }} / {{ dimNames.length }}</span>
      </div>
      <p class="sensitivity-hint">
        {{ t('stage4.sensitivity.dispersions.hint') }}
      </p>

      <div class="sensitivity-dim-list">
        <div
          v-for="name in dimNames"
          :key="name"
          class="sensitivity-dim-row"
          :data-dim="name"
        >
          <label class="sensitivity-dim-label">
            <input
              type="checkbox"
              :checked="(dispersions[name] ?? 0) > 0"
              :disabled="loading || props.catalogReferenceLocked"
              :data-testid="`sensitivity-toggle-${name}`"
              @change="onToggleDim(name, ($event.target as HTMLInputElement).checked)"
            >
            <span>{{ dimensionLabel(name) }}</span>
          </label>
          <input
            v-model.number="dispersions[name]"
            type="number"
            :min="0"
            :max="dimMax(name)"
            :step="dimStep(name)"
            :disabled="loading || props.catalogReferenceLocked"
            :placeholder="String(dimDefault(name))"
            :data-testid="`sensitivity-input-${name}`"
            class="sensitivity-sigma-input"
          >
          <span class="sensitivity-unit">{{ dimUnit(name) }}</span>
        </div>
      </div>
    </div>

    <!-- ── Actions ────────────────────────────────────────────────── -->
    <div class="sensitivity-actions">
      <button
        type="button"
        class="sensitivity-run-button"
        :disabled="!canRun"
        data-testid="sensitivity-run"
        @click="runAnalysis"
      >
        <Loader2
          v-if="loading"
          :size="12"
          class="sensitivity-spinner"
          aria-hidden="true"
        />
        <BarChart3
          v-else
          :size="12"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <span v-if="loading">{{ t('stage4.sensitivity.actions.running', { trials: estimatedTrials }) }}</span>
        <span v-else>{{ t('stage4.sensitivity.actions.run', { trials: estimatedTrials }) }}</span>
      </button>
      <button
        v-if="report"
        type="button"
        class="sensitivity-reset-button"
        :disabled="loading || props.catalogReferenceLocked"
        data-testid="sensitivity-reset"
        @click="resetAnalysis"
      >
        {{ t('stage4.sensitivity.actions.reset') }}
      </button>
    </div>

    <p
      v-if="activeDimCount === 0"
      class="sensitivity-state-note"
    >
      {{ t('stage4.sensitivity.controls.noActive') }}
    </p>
    <p
      v-if="tooManyTrials"
      class="sensitivity-state-note sensitivity-state-note--danger"
    >
      {{ t('stage4.sensitivity.controls.tooManyTrials', { actual: estimatedTrials, cap: maxTotalTrials }) }}
    </p>

    <!-- ── Error ──────────────────────────────────────────────────── -->
    <div
      v-if="error"
      class="sensitivity-error"
      data-testid="sensitivity-error"
    >
      <span class="font-medium">{{ t('stage4.sensitivity.error.title') }}</span>
      <pre class="mt-1 whitespace-pre-wrap break-words font-mono">{{ error }}</pre>
    </div>

    <!-- ── Results: Tornado chart + table ─────────────────────────── -->
    <div
      v-if="report"
      class="sensitivity-results"
      data-testid="sensitivity-results"
    >
      <div class="sensitivity-kpis">
        <div class="sensitivity-kpi">
          <div>
            {{ t('stage4.sensitivity.results.baseline') }}
          </div>
          <strong>
            {{ report.baseline_miss_m !== null ? `${report.baseline_miss_m.toFixed(2)} m` : '—' }}
          </strong>
        </div>
        <div class="sensitivity-kpi">
          <div>
            {{ t('stage4.sensitivity.results.dimsTestered') }}
          </div>
          <strong>
            {{ report.n_dims_tested }}
          </strong>
        </div>
        <div class="sensitivity-kpi">
          <div>
            {{ t('stage4.sensitivity.results.totalTrials') }}
          </div>
          <strong>
            {{ report.total_trials }}
          </strong>
        </div>
        <div class="sensitivity-kpi">
          <div>
            {{ t('stage4.sensitivity.results.baseSeed') }}
          </div>
          <strong>
            {{ report.base_seed }}
          </strong>
        </div>
      </div>

      <div
        v-if="report.note"
        class="sensitivity-advisory"
      >
        <strong class="text-warning">{{ t('stage4.sensitivity.results.advisoryLabel') }}</strong>
        {{ report.note }}
      </div>

      <div
        v-if="report.dimensions.length > 0"
        class="sensitivity-tornado"
      >
        <div class="sensitivity-section-title">
          {{ t('stage4.sensitivity.tornado.title') }}
        </div>
        <p class="sensitivity-hint">
          {{ t('stage4.sensitivity.tornado.hint') }}
        </p>

        <div
          class="sensitivity-bars"
          role="img"
          :aria-label="t('stage4.sensitivity.tornado.title')"
        >
          <div
            v-for="entry in report.dimensions"
            :key="entry.dimension_name"
            class="sensitivity-bar-row"
            :data-tornado-dim="entry.dimension_name"
          >
            <div class="sensitivity-bar-label">
              <span>#{{ entry.rank }}</span>
              <span>{{ dimensionLabel(entry.dimension_name) }}</span>
            </div>
            <div class="sensitivity-bar-meter">
              <div>
                <div
                  :style="{
                    width: `${Math.max(entry.contribution_pct, 0.5)}%`,
                    backgroundColor: barColor(entry.rank),
                  }"
                />
              </div>
              <span>{{ entry.contribution_pct.toFixed(1) }}%</span>
            </div>
          </div>
        </div>

        <details class="sensitivity-details">
          <summary>
            {{ t('stage4.sensitivity.tornado.detailsSummary') }}
          </summary>
          <table>
            <thead>
              <tr class="text-text-muted">
                <th class="px-1 py-0.5 text-start">
                  #
                </th>
                <th class="px-1 py-0.5 text-start">
                  {{ t('stage4.sensitivity.table.dim') }}
                </th>
                <th class="px-1 py-0.5 text-end">
                  {{ t('stage4.sensitivity.table.sigma') }}
                </th>
                <th class="px-1 py-0.5 text-end">
                  {{ t('stage4.sensitivity.table.cepIsolated') }}
                </th>
                <th class="px-1 py-0.5 text-end">
                  {{ t('stage4.sensitivity.table.cepDelta') }}
                </th>
                <th class="px-1 py-0.5 text-end">
                  {{ t('stage4.sensitivity.table.contribution') }}
                </th>
                <th class="px-1 py-0.5 text-end">
                  {{ t('stage4.sensitivity.table.nValid') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="entry in report.dimensions"
                :key="entry.dimension_name"
                class="border-t border-line/40"
              >
                <td class="px-1 py-0.5 text-text-muted">
                  {{ entry.rank }}
                </td>
                <td class="px-1 py-0.5 text-text-secondary">
                  {{ dimensionLabel(entry.dimension_name) }}
                </td>
                <td class="px-1 py-0.5 text-end text-text-secondary">
                  {{ formatSigmaWithUnit(entry.dimension_name, entry.sigma_value) }}
                </td>
                <td class="px-1 py-0.5 text-end text-text-secondary">
                  {{ entry.cep_isolated_m !== null ? `${entry.cep_isolated_m.toFixed(2)} m` : '—' }}
                </td>
                <td class="px-1 py-0.5 text-end text-text-secondary">
                  {{ entry.cep_delta_m !== null ? `${entry.cep_delta_m.toFixed(2)} m` : '—' }}
                </td>
                <td class="px-1 py-0.5 text-end text-text-primary">
                  {{ entry.contribution_pct.toFixed(2) }}%
                </td>
                <td class="px-1 py-0.5 text-end text-text-muted">
                  {{ entry.n_valid }}/{{ report.n_runs_per_dim }}
                </td>
              </tr>
            </tbody>
          </table>
        </details>
      </div>
    </div>
  </section>
</template>

<style scoped>
.sensitivity-panel {
  container-type: inline-size;
  display: grid;
  width: min(100%, 45rem);
  margin-inline: auto;
  gap: 0.72rem;
  color: rgb(204 214 225);
}

:global([data-section="sensitivity"] [data-testid="gnc-inspector-readonly-notice"]) {
  margin-bottom: 0.72rem !important;
  border-color: rgb(245 199 69 / 0.42) !important;
  border-left: 2px solid rgb(245 199 69) !important;
  border-radius: 0 7px 7px 0 !important;
  background: rgb(245 199 69 / 0.075) !important;
  padding: 0.58rem 0.72rem !important;
  box-shadow: none !important;
}

:global([data-section="sensitivity"] [data-testid="gnc-inspector-readonly-notice"] svg) {
  width: 0.8rem;
  height: 0.8rem;
}

:global([data-section="sensitivity"] [data-testid="gnc-inspector-readonly-notice"] p) {
  margin-top: 0.15rem !important;
  line-height: 1.4 !important;
}

.sensitivity-header {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 0.7rem;
  align-items: center;
  padding: 0.75rem 0.8rem;
  border: 1px solid rgb(255 255 255 / 0.075);
  border-radius: 7px;
  background:
    linear-gradient(90deg, rgb(71 207 238 / 0.07), transparent 62%),
    rgb(255 255 255 / 0.022);
}

.sensitivity-header__icon {
  display: grid;
  width: 1.8rem;
  height: 1.8rem;
  place-items: center;
  border: 1px solid rgb(71 207 238 / 0.32);
  border-radius: 7px;
  color: rgb(103 221 244);
  background: rgb(71 207 238 / 0.09);
}

.sensitivity-header__copy {
  min-width: 0;
}

.sensitivity-eyebrow,
.sensitivity-section-title,
.sensitivity-dim-panel__head > span:first-child {
  color: rgb(235 242 247);
  font-size: 0.75rem;
  font-weight: 650;
  letter-spacing: 0;
}

.sensitivity-header__copy p,
.sensitivity-hint {
  margin: 0.18rem 0 0;
  color: rgb(153 165 179);
  font-size: 0.69rem;
  line-height: 1.48;
  letter-spacing: 0;
}

.sensitivity-stats {
  display: flex;
  gap: 0.35rem;
}

.sensitivity-stats span,
.sensitivity-counter {
  display: inline-flex;
  align-items: center;
  min-height: 1.45rem;
  padding: 0 0.48rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 999px;
  color: rgb(196 205 216);
  background: rgb(255 255 255 / 0.035);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.66rem;
  letter-spacing: 0;
  white-space: nowrap;
}

.sensitivity-runbar {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.58rem;
}

.sensitivity-field {
  display: grid;
  min-width: 0;
  gap: 0.25rem;
  color: rgb(148 160 174);
  font-size: 0.66rem;
  letter-spacing: 0;
}

.sensitivity-number-input,
.sensitivity-sigma-input {
  width: 100%;
  min-width: 0;
  height: 1.78rem;
  border: 1px solid rgb(255 255 255 / 0.1);
  border-radius: 6px;
  background: rgb(3 5 7 / 0.75);
  color: rgb(242 247 250);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.72rem;
  letter-spacing: 0;
  text-align: right;
}

.sensitivity-number-input {
  padding-inline: 0.55rem;
}

.sensitivity-sigma-input {
  padding-inline: 0.45rem;
}

.sensitivity-number-input:focus,
.sensitivity-sigma-input:focus {
  outline: none;
  border-color: rgb(71 207 238 / 0.72);
  box-shadow: 0 0 0 1px rgb(71 207 238 / 0.18);
}

.sensitivity-dim-panel {
  overflow: hidden;
  border: 1px solid rgb(255 255 255 / 0.085);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.024);
}

.sensitivity-dim-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.62rem 0.72rem;
  border-bottom: 1px solid rgb(255 255 255 / 0.065);
  background: rgb(255 255 255 / 0.02);
}

.sensitivity-dim-panel > .sensitivity-hint {
  padding: 0.55rem 0.72rem 0;
}

.sensitivity-dim-list {
  display: grid;
  max-height: 16.5rem;
  overflow-y: auto;
  padding: 0.56rem 0.5rem 0.62rem;
  gap: 0.2rem;
  scrollbar-width: thin;
  scrollbar-color: rgb(80 190 220 / 0.55) rgb(255 255 255 / 0.06);
}

.sensitivity-dim-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 4.6rem 2.35rem;
  align-items: center;
  gap: 0.52rem;
  min-height: 2rem;
  padding: 0.2rem 0.3rem;
  border-radius: 6px;
}

.sensitivity-dim-row:hover {
  background: rgb(255 255 255 / 0.026);
}

.sensitivity-dim-label {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 0.5rem;
  color: rgb(198 208 219);
  font-size: 0.7rem;
  line-height: 1.25;
  letter-spacing: 0;
}

.sensitivity-dim-label input {
  width: 0.78rem;
  height: 0.78rem;
  accent-color: rgb(71 207 238);
}

.sensitivity-dim-label span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sensitivity-unit {
  overflow: hidden;
  color: rgb(140 152 166);
  font-size: 0.66rem;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sensitivity-actions {
  display: flex;
  align-items: center;
  gap: 0.55rem;
}

.sensitivity-run-button,
.sensitivity-reset-button {
  display: inline-flex;
  align-items: center;
  min-height: 2rem;
  gap: 0.42rem;
  border-radius: 7px;
  padding: 0 0.72rem;
  font-size: 0.72rem;
  font-weight: 650;
  letter-spacing: 0;
  transition: border-color 140ms ease, background 140ms ease, color 140ms ease;
}

.sensitivity-run-button {
  border: 1px solid rgb(71 207 238 / 0.45);
  background: rgb(71 207 238 / 0.12);
  color: rgb(143 234 250);
}

.sensitivity-run-button:hover {
  border-color: rgb(71 207 238 / 0.7);
  background: rgb(71 207 238 / 0.18);
}

.sensitivity-run-button:disabled,
.sensitivity-reset-button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}

.sensitivity-reset-button {
  border: 1px solid rgb(255 255 255 / 0.1);
  background: rgb(255 255 255 / 0.025);
  color: rgb(184 196 208);
}

.sensitivity-spinner {
  animation: sensitivity-spin 1s linear infinite;
}

.sensitivity-state-note,
.sensitivity-error,
.sensitivity-advisory {
  margin: 0;
  border-radius: 7px;
  padding: 0.58rem 0.68rem;
  font-size: 0.69rem;
  line-height: 1.45;
  letter-spacing: 0;
}

.sensitivity-state-note {
  border: 1px solid rgb(245 199 69 / 0.28);
  color: rgb(241 211 112);
  background: rgb(245 199 69 / 0.06);
}

.sensitivity-state-note--danger,
.sensitivity-error {
  border-color: rgb(255 110 110 / 0.35);
  color: rgb(255 144 144);
  background: rgb(255 110 110 / 0.08);
}

.sensitivity-error pre {
  margin: 0.32rem 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
}

.sensitivity-results {
  display: grid;
  gap: 0.72rem;
}

.sensitivity-kpis {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.55rem;
}

.sensitivity-kpi {
  min-width: 0;
  border: 1px solid rgb(255 255 255 / 0.085);
  border-radius: 7px;
  background: rgb(255 255 255 / 0.025);
  padding: 0.62rem 0.68rem;
}

.sensitivity-kpi div {
  overflow: hidden;
  color: rgb(143 155 169);
  font-size: 0.65rem;
  letter-spacing: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sensitivity-kpi strong {
  display: block;
  margin-top: 0.25rem;
  color: rgb(240 246 250);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.88rem;
  font-weight: 650;
  letter-spacing: 0;
}

.sensitivity-advisory {
  border: 1px solid rgb(245 199 69 / 0.28);
  color: rgb(196 205 216);
  background: rgb(245 199 69 / 0.06);
}

.sensitivity-tornado {
  display: grid;
  gap: 0.45rem;
}

.sensitivity-bars {
  display: grid;
  gap: 0.42rem;
  margin-top: 0.2rem;
}

.sensitivity-bar-row {
  display: grid;
  grid-template-columns: minmax(9rem, 0.9fr) minmax(12rem, 1.4fr);
  align-items: center;
  gap: 0.65rem;
}

.sensitivity-bar-label {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 0.45rem;
}

.sensitivity-bar-label span:first-child {
  color: rgb(137 149 164);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.68rem;
}

.sensitivity-bar-label span:last-child {
  min-width: 0;
  overflow: hidden;
  color: rgb(198 208 219);
  font-size: 0.7rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sensitivity-bar-meter {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 3.45rem;
  align-items: center;
  gap: 0.55rem;
}

.sensitivity-bar-meter > div {
  height: 0.58rem;
  overflow: hidden;
  border-radius: 999px;
  background: rgb(255 255 255 / 0.055);
}

.sensitivity-bar-meter > div > div {
  height: 100%;
  border-radius: inherit;
}

.sensitivity-bar-meter span {
  color: rgb(238 244 248);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.69rem;
  text-align: right;
}

.sensitivity-details {
  margin-top: 0.2rem;
  border: 1px solid rgb(255 255 255 / 0.08);
  border-radius: 7px;
  padding: 0.5rem 0.58rem;
  background: rgb(255 255 255 / 0.02);
}

.sensitivity-details summary {
  cursor: pointer;
  color: rgb(146 158 172);
  font-size: 0.68rem;
  letter-spacing: 0;
}

.sensitivity-details table {
  width: 100%;
  margin-top: 0.55rem;
  border-collapse: collapse;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 0.66rem;
}

.sensitivity-details th,
.sensitivity-details td {
  padding: 0.28rem 0.24rem;
  border-top: 1px solid rgb(255 255 255 / 0.055);
}

.sensitivity-details th {
  color: rgb(143 155 169);
  font-weight: 500;
}

.sensitivity-details td {
  color: rgb(193 203 215);
}

@container (max-width: 38rem) {
  .sensitivity-header {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .sensitivity-stats {
    grid-column: 1 / -1;
    padding-left: 2.5rem;
  }

  .sensitivity-runbar,
  .sensitivity-kpis {
    grid-template-columns: 1fr;
  }

  .sensitivity-bar-row {
    grid-template-columns: 1fr;
    gap: 0.28rem;
  }
}

@container (max-width: 28rem) {
  .sensitivity-header {
    padding-inline: 0.68rem;
  }

  .sensitivity-dim-row {
    grid-template-columns: minmax(0, 1fr) 4.75rem 2.2rem;
  }

  .sensitivity-actions {
    align-items: stretch;
    flex-direction: column;
  }

  .sensitivity-run-button,
  .sensitivity-reset-button {
    justify-content: center;
    width: 100%;
  }
}

@keyframes sensitivity-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
