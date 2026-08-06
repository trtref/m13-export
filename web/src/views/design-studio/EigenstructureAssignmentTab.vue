<script setup lang="ts">
/**
 * Eigenstructure Assignment tab — Stevens.G4 output-feedback assignment.
 *
 * Asks the operator for the desired closed-loop eigenvalues + eigenvector
 * shapes, then has the C++ binding solve for an output-feedback gain K
 * that places the spectrum as closely as the achievable subspace allows.
 * The `projection_quality` vector tells the operator which modes the
 * subspace could honour vs. which had to be projected away.
 *
 * Backend: POST /api/design/eig/assign  (design_tools.py)
 *
 * @req SR-DSN-STEV-G234-001 SR-DSN-STEV-UI-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import {
  defaultEigRequest,
  type EigRequest,
  type EigResponse,
} from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()

// We keep the matrices read-only via the canonical Stevens 2-state
// example baked in. The operator can only tweak the desired
// eigenvalues + tolerances on this tab so the form stays narrow; the
// raw JSON export covers any deeper edit need.
const form = ref<EigRequest>(defaultEigRequest())

const eigCount = computed(() => form.value.desired_eigenvalues_real.length)

const job = computed(() => store.lastJobFor('eig'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<EigResponse | null>(
  () => (job.value?.result as EigResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

const formValid = computed<boolean>(() => {
  if (eigCount.value < 1) return false
  if (eigCount.value !== form.value.desired_eigenvalues_imag.length) return false
  if (form.value.imag_tolerance <= 0) return false
  if (
    form.value.projection_warning_threshold <= 0 ||
    form.value.projection_warning_threshold > 1
  )
    return false
  return form.value.desired_eigenvalues_real.every(Number.isFinite)
})

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({ tool: 'eig', params: { ...form.value } })
}

function updateEigReal(idx: number, value: number): void {
  if (!Number.isFinite(value)) return
  const next = [...form.value.desired_eigenvalues_real]
  next[idx] = value
  form.value.desired_eigenvalues_real = next
}

function updateEigImag(idx: number, value: number): void {
  if (!Number.isFinite(value)) return
  const next = [...form.value.desired_eigenvalues_imag]
  next[idx] = value
  form.value.desired_eigenvalues_imag = next
}

// ── Plotly projection-quality bar chart ─────────────────────────────
const plotRoot = ref<HTMLDivElement | null>(null)

function qualityTraces(res: EigResponse): Plotly.Data[] {
  const xs = res.projection_quality.map((_, i) => `λ${i + 1}`)
  const threshold = form.value.projection_warning_threshold
  const colors = res.projection_quality.map((q) =>
    q >= threshold ? '#16a34a' : '#dc2626',
  )
  return [
    {
      x: xs,
      y: res.projection_quality,
      type: 'bar',
      name: 'projection q',
      marker: { color: colors },
    },
    {
      x: xs,
      y: xs.map(() => threshold),
      type: 'scatter',
      mode: 'lines',
      name: `threshold (${threshold.toFixed(2)})`,
      line: { color: '#94a3b8', dash: 'dash', width: 1 },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 48 },
  xaxis: { title: { text: 'mode' }, gridcolor: '#e5e7eb' },
  yaxis: {
    title: { text: 'projection quality ∈ [0, 1]' },
    range: [0, 1.05],
    gridcolor: '#e5e7eb',
  },
  showlegend: true,
  legend: { orientation: 'h', y: -0.2 },
}

const plotConfig: Partial<Plotly.Config> = {
  displaylogo: false,
  responsive: true,
  modeBarButtonsToRemove: ['lasso2d', 'select2d'],
}

watch(
  result,
  async (res) => {
    if (!res || !plotRoot.value) return
    await Plotly.react(plotRoot.value, qualityTraces(res), plotLayout, plotConfig)
  },
  { flush: 'post' },
)

onBeforeUnmount(() => {
  if (plotRoot.value) Plotly.purge(plotRoot.value)
})

function onExport(): void {
  if (!job.value) return
  const blob = store.exportResult(job.value.id)
  if (!blob) return
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `eig_assign_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}

function formatComplex(re: number, im: number): string {
  const reStr = re.toFixed(4)
  if (Math.abs(im) < 1e-9) return reStr
  const sign = im >= 0 ? '+' : '−'
  return `${reStr} ${sign} ${Math.abs(im).toFixed(4)}j`
}
</script>

<template>
  <section class="ds-tab" data-test="eig-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <p class="ds-tab__hint">
        {{ t('designStudio.eigHint') }}
      </p>

      <table class="ds-tab__table" data-test="eig-spectrum-table">
        <thead>
          <tr>
            <th>i</th>
            <th>Re(λ)</th>
            <th>Im(λ)</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(re, i) in form.desired_eigenvalues_real"
            :key="`eig-${i}`"
          >
            <td>{{ i + 1 }}</td>
            <td>
              <input
                type="number"
                step="0.1"
                :value="re"
                :data-test="`eig-re-${i}`"
                @input="updateEigReal(i, ($event.target as HTMLInputElement).valueAsNumber)"
              />
            </td>
            <td>
              <input
                type="number"
                step="0.1"
                :value="form.desired_eigenvalues_imag[i]"
                :data-test="`eig-im-${i}`"
                @input="updateEigImag(i, ($event.target as HTMLInputElement).valueAsNumber)"
              />
            </td>
          </tr>
        </tbody>
      </table>

      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.eigImagTol') }}</span>
          <input
            type="number"
            step="1e-7"
            min="1e-12"
            v-model.number="form.imag_tolerance"
            data-test="eig-imag-tol"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.eigProjThreshold') }}</span>
          <input
            type="number"
            step="0.01"
            min="0"
            max="1"
            v-model.number="form.projection_warning_threshold"
            data-test="eig-proj-threshold"
          />
        </label>
      </div>

      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="eig-submit"
        >
          {{ isRunning ? t('designStudio.eigAssigning') : t('designStudio.eigAssign') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="eig-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>

      <div v-if="job" class="ds-tab__progress" data-test="eig-progress">
        <div
          class="ds-tab__progress-bar"
          :style="{ width: `${job.progress}%` }"
          :class="{
            'ds-tab__progress-bar--done': job.status === 'completed',
            'ds-tab__progress-bar--err': job.status === 'failed',
          }"
        ></div>
      </div>
    </form>

    <section
      v-if="errorText"
      class="ds-tab__error"
      data-test="eig-error"
    >
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="eig-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="eig-plot"></div>
      <div class="ds-tab__sidebar">
        <dl class="ds-tab__metrics">
          <dt>{{ t('designStudio.eigFeasible') }}</dt>
          <dd data-test="eig-feasible">
            {{ result.feasible ? t('designStudio.dsYes') : t('designStudio.dsNo') }}
          </dd>
          <dt>{{ t('designStudio.eigStates') }}</dt>
          <dd>{{ result.K[0]?.length ?? 0 }}</dd>
          <dt>{{ t('designStudio.eigInputs') }}</dt>
          <dd>{{ result.K.length }}</dd>
        </dl>

        <table class="ds-tab__table" data-test="eig-achieved-table">
          <thead>
            <tr>
              <th>i</th>
              <th>λ_desired</th>
              <th>λ_achieved</th>
              <th>q</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(ach, i) in result.achieved_eigenvalues"
              :key="`ach-${i}`"
            >
              <td>{{ i + 1 }}</td>
              <td>
                {{
                  formatComplex(
                    form.desired_eigenvalues_real[i] ?? 0,
                    form.desired_eigenvalues_imag[i] ?? 0,
                  )
                }}
              </td>
              <td>{{ formatComplex(ach.real, ach.imag) }}</td>
              <td>
                {{ (result.projection_quality[i] ?? 0).toFixed(3) }}
              </td>
            </tr>
          </tbody>
        </table>

        <details class="ds-tab__details">
          <summary>{{ t('designStudio.eigGainK') }}</summary>
          <pre class="ds-tab__matrix" data-test="eig-k-matrix">{{
            result.K.map((row) => row.map((x) => x.toFixed(4)).join('  ')).join('\n')
          }}</pre>
        </details>
      </div>
    </section>
  </section>
</template>
