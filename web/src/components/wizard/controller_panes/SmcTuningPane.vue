<script setup lang="ts">
/**
 * R3.3.9 — SMC tuning pane.
 *
 * Renders the sliding surface s = Λ·δθ + ω for the user-selected body
 * axis, with the boundary layer φ shaded.  The chattering-risk badge
 * mirrors the server's classification (low / medium / high).
 *
 * Backend-First: the grid sampling and risk classification both happen
 * in ``py_glue/m13_py/server/controls_preview.py``.  We just render the
 * dots and stripe.
 *
 * @req SR-UX-CTL-PREVIEW-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useDebounceFn } from '@vueuse/core'

import {
  SMC_DEFAULT_REQUEST,
  previewSmc,
  type SmcAxis,
  type SmcPreviewRequest,
  type SmcPreviewResponse,
} from '@/api/controlsPreview'
import PreviewOnlyNotice from './PreviewOnlyNotice.vue'
import { t } from '@/i18n/useI18n'

// ─── State ──────────────────────────────────────────────────────────────

const lambdaVal = ref(3)
const kVal = ref(10)
const phiVal = ref(0.1)
const axis = ref<SmcAxis>('pitch')

const loading = ref(false)
const error = ref<string | null>(null)
const result = ref<SmcPreviewResponse | null>(null)

const requestBody = computed<SmcPreviewRequest>(() => ({
  Lambda_diag: [lambdaVal.value, lambdaVal.value, lambdaVal.value],
  K_diag: [kVal.value, kVal.value, kVal.value],
  Phi_diag: [phiVal.value, phiVal.value, phiVal.value],
  eta: 1,
  moment_max: [5, 5, 5],
  axis: axis.value,
  theta_range_rad: 0.5,
  omega_range_rad_s: 2,
  grid_n: 21,
}))

async function refresh(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    result.value = await previewSmc(requestBody.value)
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
watch([lambdaVal, kVal, phiVal, axis], () => void refreshDebounced())

onMounted(() => {
  lambdaVal.value = SMC_DEFAULT_REQUEST.Lambda_diag[0]
  kVal.value = SMC_DEFAULT_REQUEST.K_diag[0]
  phiVal.value = SMC_DEFAULT_REQUEST.Phi_diag[0]
  axis.value = SMC_DEFAULT_REQUEST.axis
  void refresh()
})

// ─── Chart helpers ──────────────────────────────────────────────────────

const W = 320
const H = 220
const PAD_X = 36
const PAD_Y = 14

const THETA_RANGE = 0.5
const OMEGA_RANGE = 2

function thetaToX(theta: number): number {
  return PAD_X + ((theta + THETA_RANGE) / (2 * THETA_RANGE)) * (W - 2 * PAD_X)
}
function omegaToY(omega: number): number {
  return H - PAD_Y - ((omega + OMEGA_RANGE) / (2 * OMEGA_RANGE)) * (H - 2 * PAD_Y)
}

const dots = computed(() => {
  if (!result.value) return []
  return result.value.surface_samples.map((s) => ({
    x: thetaToX(s.theta),
    y: omegaToY(s.omega),
    inLayer: s.in_boundary_layer,
  }))
})

const riskBadge = computed(() => {
  if (!result.value) return { text: t('smcPane.riskNone'), cls: 'bg-slate-700/40 text-slate-300' }
  const r = result.value.chattering_risk
  if (r === 'high') return { text: t('smcPane.riskHigh'), cls: 'bg-rose-600/30 text-rose-200' }
  if (r === 'medium')
    return { text: t('smcPane.riskMedium'), cls: 'bg-amber-600/30 text-amber-200' }
  return { text: t('smcPane.riskLow'), cls: 'bg-emerald-600/30 text-emerald-200' }
})
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="smc-tuning-pane"
  >
    <PreviewOnlyNotice />
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('smcPane.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="riskBadge.cls"
        data-testid="smc-risk-badge"
      >
        {{ riskBadge.text }}
      </span>
    </header>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div class="space-y-3 text-sm">
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('smcPane.lambda') }}
            <code class="font-mono text-slate-400">{{ lambdaVal.toFixed(2) }}</code>
          </span>
          <input
            v-model.number="lambdaVal"
            type="range"
            min="0.1"
            max="10"
            step="0.05"
            class="w-full"
            data-testid="smc-lambda-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('smcPane.k') }}
            <code class="font-mono text-slate-400">{{ kVal.toFixed(2) }}</code>
          </span>
          <input
            v-model.number="kVal"
            type="range"
            min="0.1"
            max="200"
            step="0.5"
            class="w-full"
            data-testid="smc-k-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('smcPane.phi') }}
            <code class="font-mono text-slate-400">{{ phiVal.toFixed(3) }}</code>
          </span>
          <input
            v-model.number="phiVal"
            type="range"
            min="0.001"
            max="1"
            step="0.005"
            class="w-full"
            data-testid="smc-phi-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 block text-slate-300">{{ t('smcPane.axis') }}</span>
          <div class="flex gap-2" data-testid="smc-axis-selector">
            <button
              v-for="a in (['roll', 'pitch', 'yaw'] as SmcAxis[])"
              :key="a"
              type="button"
              class="rounded px-3 py-1 text-xs"
              :class="
                axis === a
                  ? 'bg-sky-600 text-white'
                  : 'bg-slate-700 text-slate-300 hover:bg-slate-600'
              "
              @click="axis = a"
            >
              {{ a }}
            </button>
          </div>
        </label>

        <div v-if="result" class="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-400">
          <div>
            <div class="text-slate-500">{{ t('smcPane.lambdaAxis') }}</div>
            <div class="font-mono text-slate-200">
              {{ result.Lambda_axis.toFixed(2) }}
            </div>
          </div>
          <div>
            <div class="text-slate-500">{{ t('smcPane.tau') }}</div>
            <div class="font-mono text-slate-200">
              {{ (1 / result.Lambda_axis).toFixed(2) }} s
            </div>
          </div>
        </div>

        <p v-if="error" class="text-xs text-rose-300">{{ error }}</p>
      </div>

      <div>
        <svg
          :width="W"
          :height="H"
          viewBox="0 0 320 220"
          class="mx-auto block"
          role="img"
          :aria-label="t('smcPane.svgAria')"
          data-testid="smc-surface-svg"
        >
          <rect
            :x="PAD_X"
            :y="PAD_Y"
            :width="W - 2 * PAD_X"
            :height="H - 2 * PAD_Y"
            fill="rgba(15,23,42,0.5)"
            stroke="rgba(148,163,184,0.3)"
          />
          <!-- s = 0 line drawn at omega = -Lambda · theta : a straight line -->
          <line
            v-if="result"
            :x1="thetaToX(-THETA_RANGE)"
            :y1="omegaToY(result.Lambda_axis * THETA_RANGE)"
            :x2="thetaToX(THETA_RANGE)"
            :y2="omegaToY(-result.Lambda_axis * THETA_RANGE)"
            stroke="rgb(244,114,182)"
            stroke-width="1.5"
            stroke-dasharray="4 3"
          />
          <!-- Samples -->
          <circle
            v-for="(d, i) in dots"
            :key="i"
            :cx="d.x"
            :cy="d.y"
            r="2"
            :fill="d.inLayer ? 'rgb(74,222,128)' : 'rgb(96,165,250)'"
            fill-opacity="0.7"
          />
          <text :x="PAD_X - 2" :y="PAD_Y - 4" class="fill-slate-500 text-[9px]">
            ω (rad/s)
          </text>
          <text
            :x="W - PAD_X - 16"
            :y="H - 2"
            class="fill-slate-500 text-[9px]"
          >
            δθ (rad)
          </text>
        </svg>
        <p class="mt-1 text-center text-[10px] text-slate-500">
          {{ t('smcPane.legend') }}
        </p>
      </div>
    </div>
  </section>
</template>
