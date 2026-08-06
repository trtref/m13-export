<script setup lang="ts">
/**
 * H∞ Weights tab — Stevens.G3 mixed-sensitivity weight synthesis.
 *
 * Builds a first-order weight W(s) = (s/M + ω_c) / (s + ω_c·A) with the
 * three classical tuning knobs (DC gain `K_dc`, high-frequency gain
 * `K_inf`, crossover frequency `ω_c`), then asks the server to compute
 * its H∞ norm on a log-spaced grid. The Bode-magnitude plot below the
 * form lets the operator confirm the shaping is what they expect.
 *
 * Backend: POST /api/design/hinf/synthesize  (design_tools.py)
 *
 * @req SR-DSN-STEV-G234-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import {
  defaultHinfRequest,
  type HinfRequest,
  type HinfResponse,
} from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()

const form = ref<HinfRequest>(defaultHinfRequest())

const job = computed(() => store.lastJobFor('hinf'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<HinfResponse | null>(
  () => (job.value?.result as HinfResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

const formValid = computed<boolean>(() => {
  return (
    Number.isFinite(form.value.K_dc) &&
    Number.isFinite(form.value.K_inf) &&
    form.value.omega_c > 0 &&
    form.value.omega_grid_min > 0 &&
    form.value.omega_grid_max > form.value.omega_grid_min &&
    form.value.omega_grid_n >= 2
  )
})

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({ tool: 'hinf', params: { ...form.value } })
}

// ── Plotly Bode plot ────────────────────────────────────────────────
const plotRoot = ref<HTMLDivElement | null>(null)

function bodeTraces(res: HinfResponse): Plotly.Data[] {
  // Sample the synthesised weight magnitude on the same grid the server
  // used (logspace from omega_grid_min → max). The state-space matrices
  // are returned but the operator wants a Bode magnitude curve, so we
  // sweep |W(jω)| analytically from K_dc + K_inf + omega_c which the
  // server already validated.
  const N = form.value.omega_grid_n
  const omegaMin = form.value.omega_grid_min
  const omegaMax = form.value.omega_grid_max
  const logMin = Math.log10(omegaMin)
  const logMax = Math.log10(omegaMax)
  const xs: number[] = []
  const ys: number[] = []
  const K_dc = form.value.K_dc
  const K_inf = form.value.K_inf
  const wc = form.value.omega_c
  for (let i = 0; i < N; i++) {
    const w = Math.pow(10, logMin + (i / (N - 1)) * (logMax - logMin))
    // |W(jω)| for a first-order low-pass weight (closed-form):
    //   |W| = sqrt((K_dc^2 + (w/wc)^2 * K_inf^2) / (1 + (w/wc)^2))
    const r = w / wc
    const mag = Math.sqrt((K_dc * K_dc + r * r * K_inf * K_inf) / (1 + r * r))
    xs.push(w)
    ys.push(20 * Math.log10(mag))
  }
  const peakOmega = res.peak_omega
  return [
    {
      x: xs,
      y: ys,
      mode: 'lines',
      type: 'scatter',
      name: '|W(jω)| dB',
      line: { color: '#2563eb', width: 2 },
    },
    {
      x: [peakOmega],
      y: [20 * Math.log10(res.h_inf_norm)],
      mode: 'markers',
      type: 'scatter',
      name: 'peak (||W||_∞)',
      marker: { color: '#dc2626', size: 10, symbol: 'x' },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 48 },
  xaxis: {
    title: { text: 'ω (rad/s)' },
    type: 'log',
    gridcolor: '#e5e7eb',
    zerolinecolor: '#d1d5db',
  },
  yaxis: {
    title: { text: '|W(jω)| (dB)' },
    gridcolor: '#e5e7eb',
    zerolinecolor: '#d1d5db',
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
    await Plotly.react(plotRoot.value, bodeTraces(res), plotLayout, plotConfig)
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
  a.download = `hinf_weights_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <section class="ds-tab" data-test="hinf-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfDcGain') }}</span>
          <input
            type="number"
            step="0.1"
            min="0"
            v-model.number="form.K_dc"
            data-test="hinf-k-dc"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfHfGain') }}</span>
          <input
            type="number"
            step="0.01"
            min="0"
            v-model.number="form.K_inf"
            data-test="hinf-k-inf"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfCrossover') }}</span>
          <input
            type="range"
            min="0.1"
            max="100"
            step="0.1"
            v-model.number="form.omega_c"
            data-test="hinf-omega-c-slider"
          />
          <output class="ds-tab__output">{{ form.omega_c.toFixed(1) }}</output>
        </label>
      </div>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfGridOmegaMin') }}</span>
          <input
            type="number"
            step="0.001"
            min="0.001"
            v-model.number="form.omega_grid_min"
            data-test="hinf-omega-min"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfGridOmegaMax') }}</span>
          <input
            type="number"
            step="1"
            min="1"
            v-model.number="form.omega_grid_max"
            data-test="hinf-omega-max"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfGridN') }}</span>
          <input
            type="number"
            step="1"
            min="2"
            max="2000"
            v-model.number="form.omega_grid_n"
            data-test="hinf-omega-n"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.hinfWeightShape') }}</span>
          <select v-model="form.weight_type" data-test="hinf-weight-type">
            <option value="low_pass">{{ t('designStudio.hinfLowPass') }}</option>
            <option value="high_pass">{{ t('designStudio.hinfHighPass') }}</option>
          </select>
        </label>
      </div>
      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="hinf-submit"
        >
          {{ isRunning ? t('designStudio.hinfSynthesising') : t('designStudio.hinfSynthesize') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="hinf-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>
      <div
        v-if="job"
        class="ds-tab__progress"
        data-test="hinf-progress"
      >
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
      data-test="hinf-error"
    >
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="hinf-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="hinf-plot"></div>
      <dl class="ds-tab__metrics">
        <dt>{{ t('designStudio.hinfPeakGain') }}</dt>
        <dd data-test="hinf-norm">{{ result.h_inf_norm.toExponential(4) }}</dd>
        <dt>{{ t('designStudio.hinfPeakOmega') }}</dt>
        <dd data-test="hinf-peak-omega">{{ result.peak_omega.toFixed(4) }} rad/s</dd>
        <dt>{{ t('designStudio.hinfStateDim') }}</dt>
        <dd>{{ result.state_space.A.length }}</dd>
        <dt>{{ t('designStudio.hinfWeightType') }}</dt>
        <dd>{{ result.weight_type }}</dd>
      </dl>
    </section>
  </section>
</template>

