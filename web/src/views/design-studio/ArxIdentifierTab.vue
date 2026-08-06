<script setup lang="ts">
/**
 * ARX SysID tab — Stevens.G9 least-squares system identification.
 *
 * Takes input/output time series + ARX(n_a, n_b, d) orders and asks
 * the server to fit the coefficient vector. Visualises measured y vs
 * a free-run ARX simulation and surfaces R², residual variance, and
 * condition number.
 *
 * Backend: POST /api/design/arx/identify  (design_tools.py)
 *
 * @req SR-DSN-STEV-G6910-001
 */
import Plotly from 'plotly.js-dist-min'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import { defaultArxRequest, type ArxResponse } from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'
import { t } from '@/i18n/useI18n'
import './studio-shared.css'

const store = useDesignStudioStore()
const form = ref(defaultArxRequest())

const job = computed(() => store.lastJobFor('arx'))
const isRunning = computed(() => job.value?.status === 'running')
const result = computed<ArxResponse | null>(
  () => (job.value?.result as ArxResponse | null) ?? null,
)
const errorText = computed(() => job.value?.error ?? null)

const formValid = computed(
  () =>
    form.value.u.length > 0 &&
    form.value.u.length === form.value.y.length &&
    form.value.n_a >= 1 &&
    form.value.n_b >= 1 &&
    form.value.delay >= 0,
)

async function onSubmit(): Promise<void> {
  if (!formValid.value || isRunning.value) return
  await store.submit({ tool: 'arx', params: { ...form.value } })
}

// Plot: measured y vs a free-run ARX simulation. The simulation runs
// client-side from the returned coefficients, feeding its own predictions
// back as the AR history (not the measured y), so we don't need a second
// round-trip. This is a stricter check than one-step-ahead prediction.
const plotRoot = ref<HTMLDivElement | null>(null)

function reconstructTraces(res: ArxResponse): Plotly.Data[] {
  const u = form.value.u
  const y = form.value.y
  const N = y.length
  const aCoef = res.a
  const bCoef = res.b
  const delay = res.spec.delay
  const nA = aCoef.length
  const nB = bCoef.length
  const yHat: number[] = new Array(N).fill(0)
  for (let t = 0; t < N; t++) {
    let acc = 0
    for (let i = 0; i < nA; i++) {
      const ty = t - 1 - i
      if (ty >= 0) acc -= aCoef[i] * yHat[ty]
    }
    for (let j = 0; j < nB; j++) {
      const tu = t - delay - j
      if (tu >= 0 && tu < N) acc += bCoef[j] * u[tu]
    }
    yHat[t] = acc
  }
  const xs = Array.from({ length: N }, (_, i) => i)
  return [
    {
      x: xs,
      y,
      mode: 'lines',
      type: 'scatter',
      name: 'measured y',
      line: { color: '#2563eb', width: 1.5 },
    },
    {
      x: xs,
      y: yHat,
      mode: 'lines',
      type: 'scatter',
      name: 'ARX free-run sim',
      line: { color: '#dc2626', width: 1.5, dash: 'dash' },
    },
  ]
}

const plotLayout: Partial<Plotly.Layout> = {
  paper_bgcolor: 'white',
  plot_bgcolor: '#f9fafb',
  font: { family: 'system-ui, sans-serif', size: 11, color: '#1f2937' },
  margin: { l: 56, r: 16, t: 28, b: 48 },
  xaxis: { title: { text: 'sample' }, gridcolor: '#e5e7eb' },
  yaxis: { title: { text: 'y' }, gridcolor: '#e5e7eb' },
  legend: { orientation: 'h', y: -0.2 },
}

watch(
  result,
  async (res) => {
    if (!res || !plotRoot.value) return
    await Plotly.react(plotRoot.value, reconstructTraces(res), plotLayout, {
      displaylogo: false,
      responsive: true,
    })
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
  a.download = `arx_${job.value.id}.json`
  a.click()
  URL.revokeObjectURL(url)
}
</script>

<template>
  <section class="ds-tab" data-test="arx-tab">
    <form class="ds-tab__form" @submit.prevent="onSubmit">
      <p class="ds-tab__hint">
        {{ t('designStudio.arxHint') }}
      </p>
      <div class="ds-tab__row">
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.arxNa') }}</span>
          <input
            type="number"
            min="1"
            max="20"
            v-model.number="form.n_a"
            data-test="arx-na"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.arxNb') }}</span>
          <input
            type="number"
            min="1"
            max="20"
            v-model.number="form.n_b"
            data-test="arx-nb"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.arxDelay') }}</span>
          <input
            type="number"
            min="0"
            max="20"
            v-model.number="form.delay"
            data-test="arx-delay"
          />
        </label>
        <label class="ds-tab__field">
          <span class="ds-tab__label">{{ t('designStudio.arxSamples') }}</span>
          <input type="number" :value="form.u.length" readonly />
        </label>
      </div>
      <div class="ds-tab__actions">
        <button
          type="submit"
          class="ds-tab__btn"
          :disabled="!formValid || isRunning"
          data-test="arx-submit"
        >
          {{ isRunning ? t('designStudio.arxFitting') : t('designStudio.arxIdentify') }}
        </button>
        <button
          v-if="result"
          type="button"
          class="ds-tab__btn ds-tab__btn--ghost"
          data-test="arx-export"
          @click="onExport"
        >
          {{ t('designStudio.export') }}
        </button>
      </div>
      <div v-if="job" class="ds-tab__progress" data-test="arx-progress">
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

    <section v-if="errorText" class="ds-tab__error" data-test="arx-error">
      <strong>{{ t('designStudio.serverRejected') }}</strong>
      <pre>{{ errorText }}</pre>
    </section>

    <section v-if="result" class="ds-tab__result" data-test="arx-result">
      <div ref="plotRoot" class="ds-tab__plot" data-test="arx-plot"></div>
      <div class="ds-tab__sidebar">
        <dl class="ds-tab__metrics">
          <dt>R²</dt>
          <dd data-test="arx-r2">{{ result.r_squared.toFixed(6) }}</dd>
          <dt>{{ t('designStudio.arxResidualVar') }}</dt>
          <dd>{{ result.residual_variance.toExponential(3) }}</dd>
          <dt>{{ t('designStudio.arxCondition') }}</dt>
          <dd>{{ result.condition.toExponential(2) }}</dd>
          <dt>{{ t('designStudio.arxSamplesUsed') }}</dt>
          <dd>{{ result.samples_used }}</dd>
        </dl>
        <table class="ds-tab__table" data-test="arx-coef-table">
          <thead>
            <tr>
              <th>{{ t('designStudio.arxCoef') }}</th>
              <th>{{ t('designStudio.arxValue') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(v, i) in result.a" :key="`a-${i}`">
              <td>a[{{ i }}]</td>
              <td>{{ v.toFixed(6) }}</td>
            </tr>
            <tr v-for="(v, i) in result.b" :key="`b-${i}`">
              <td>b[{{ i }}]</td>
              <td>{{ v.toFixed(6) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>
