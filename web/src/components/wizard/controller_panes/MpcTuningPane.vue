<script setup lang="ts">
/**
 * R3.3.9 — MPC tuning pane.
 *
 * Slider for the prediction horizon ``N`` (1-60 stages) and the per-axis
 * actuator saturation envelope.  Renders the predicted state trajectory
 * vs. time along with the saturation band so the operator sees how the
 * horizon shapes the closed-loop response.
 *
 * Backend-First: rollout is computed server-side by
 * ``POST /api/controls/preview/mpc``.  This component never integrates
 * the dynamics in JavaScript.
 *
 * @req SR-UX-CTL-PREVIEW-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useDebounceFn } from '@vueuse/core'

import {
  MPC_DEFAULT_REQUEST,
  previewMpc,
  type MpcPreviewRequest,
  type MpcPreviewResponse,
} from '@/api/controlsPreview'
import PreviewOnlyNotice from './PreviewOnlyNotice.vue'
import { t } from '@/i18n/useI18n'

// ─── State ──────────────────────────────────────────────────────────────

const horizon = ref(15)
const momentMax = ref(5)
const qAtti = ref(10)
const rScalar = ref(0.1)

const loading = ref(false)
const error = ref<string | null>(null)
const result = ref<MpcPreviewResponse | null>(null)

const requestBody = computed<MpcPreviewRequest>(() => ({
  Q_diag: [qAtti.value, qAtti.value, qAtti.value, 1, 1, 1],
  R_diag: [rScalar.value, rScalar.value, rScalar.value],
  horizon: horizon.value,
  moment_max: [momentMax.value, momentMax.value, momentMax.value],
  dt: 0.01,
  initial_state: [0.3, 0, 0, 0, 0, 0],
}))

async function refresh(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    result.value = await previewMpc(requestBody.value)
  } catch (e: unknown) {
    error.value =
      (e as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail?.toString?.() ?? (e as Error)?.message ?? 'preview failed'
    result.value = null
  } finally {
    loading.value = false
  }
}

const refreshDebounced = useDebounceFn(refresh, 250)
watch([horizon, momentMax, qAtti, rScalar], () => void refreshDebounced())

onMounted(() => {
  horizon.value = MPC_DEFAULT_REQUEST.horizon
  momentMax.value = MPC_DEFAULT_REQUEST.moment_max[0]
  qAtti.value = MPC_DEFAULT_REQUEST.Q_diag[0]
  rScalar.value = MPC_DEFAULT_REQUEST.R_diag[0]
  void refresh()
})

// ─── Chart helpers ──────────────────────────────────────────────────────

const W = 320
const H = 180
const PAD_X = 32
const PAD_Y = 16

const pitchTraj = computed(() => {
  if (!result.value) return ''
  const rows = result.value.predicted_state_trajectory
  const n = rows.length - 1 // number of segments
  if (n <= 0) return ''
  const maxAbs = Math.max(0.2, ...rows.map((r) => Math.abs(r[0])))
  const points = rows.map((r, k) => {
    const x = PAD_X + ((W - 2 * PAD_X) * k) / n
    const y =
      H / 2 - (r[0] / maxAbs) * ((H - 2 * PAD_Y) / 2)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })
  return `M ${points[0]} L ${points.slice(1).join(' L ')}`
})

const summary = computed(() => {
  if (!result.value) return null
  return {
    horizon: result.value.horizon,
    saturationHit: result.value.saturation_hit,
    hessianCond: result.value.hessian_condition_number.toFixed(1),
    hessianHealth:
      result.value.hessian_condition_number < 1e3
        ? 'well-conditioned'
        : 'ill-conditioned',
  }
})
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="mpc-tuning-pane"
  >
    <PreviewOnlyNotice />
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('mpcPane.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="
          summary?.saturationHit
            ? 'bg-amber-600/30 text-amber-200'
            : 'bg-emerald-600/30 text-emerald-200'
        "
        data-testid="mpc-saturation-flag"
      >
        {{ summary?.saturationHit ? t('mpcPane.saturating') : t('mpcPane.withinEnvelope') }}
      </span>
    </header>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div class="space-y-3 text-sm">
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('mpcPane.horizon') }}
            <code class="font-mono text-slate-400">{{ horizon }}</code>
          </span>
          <input
            v-model.number="horizon"
            type="range"
            min="1"
            max="60"
            step="1"
            class="w-full"
            data-testid="mpc-horizon-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('mpcPane.actuatorSat') }}
            <code class="font-mono text-slate-400">±{{ momentMax.toFixed(2) }} N·m</code>
          </span>
          <input
            v-model.number="momentMax"
            type="range"
            min="0.1"
            max="20"
            step="0.05"
            class="w-full"
            data-testid="mpc-momax-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('mpcPane.qWeight') }}
            <code class="font-mono text-slate-400">{{ qAtti.toFixed(1) }}</code>
          </span>
          <input
            v-model.number="qAtti"
            type="range"
            min="0"
            max="100"
            step="0.1"
            class="w-full"
            data-testid="mpc-q-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('mpcPane.rCost') }}
            <code class="font-mono text-slate-400">{{ rScalar.toFixed(3) }}</code>
          </span>
          <input
            v-model.number="rScalar"
            type="range"
            min="0.001"
            max="5"
            step="0.001"
            class="w-full"
            data-testid="mpc-r-slider"
          />
        </label>

        <div v-if="summary" class="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-400">
          <div>
            <div class="text-slate-500">{{ t('mpcPane.horizonShort') }}</div>
            <div class="font-mono text-slate-200">{{ summary.horizon }}</div>
          </div>
          <div>
            <div class="text-slate-500">{{ t('mpcPane.hessianCond') }}</div>
            <div
              class="font-mono"
              :class="
                summary.hessianHealth === 'well-conditioned'
                  ? 'text-slate-200'
                  : 'text-amber-300'
              "
            >
              {{ summary.hessianCond }}
            </div>
          </div>
        </div>

        <p v-if="error" class="text-xs text-rose-300">{{ error }}</p>
      </div>

      <div>
        <svg
          :width="W"
          :height="H"
          viewBox="0 0 320 180"
          class="mx-auto block"
          role="img"
          :aria-label="t('mpcPane.svgAria')"
          data-testid="mpc-envelope-svg"
        >
          <!-- Background + axes -->
          <rect
            :x="PAD_X"
            :y="PAD_Y"
            :width="W - 2 * PAD_X"
            :height="H - 2 * PAD_Y"
            fill="rgba(15,23,42,0.5)"
            stroke="rgba(148,163,184,0.3)"
          />
          <line
            :x1="PAD_X"
            :x2="W - PAD_X"
            :y1="H / 2"
            :y2="H / 2"
            stroke="rgba(148,163,184,0.4)"
            stroke-dasharray="3 3"
          />
          <!-- Predicted trajectory -->
          <path
            :d="pitchTraj"
            fill="none"
            stroke="rgb(96,165,250)"
            stroke-width="2"
          />
          <!-- Labels -->
          <text
            :x="PAD_X - 2"
            :y="PAD_Y - 4"
            class="fill-slate-500 text-[9px]"
          >
            {{ t('mpcPane.pitchAxis') }}
          </text>
          <text
            :x="W - PAD_X - 14"
            :y="H - 2"
            class="fill-slate-500 text-[9px]"
          >
            {{ t('mpcPane.stepAxis') }}
          </text>
        </svg>
        <p class="mt-1 text-center text-[10px] text-slate-500">
          {{ t('mpcPane.legend') }}
        </p>
      </div>
    </div>
  </section>
</template>
