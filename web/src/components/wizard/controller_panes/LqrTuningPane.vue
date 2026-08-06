<script setup lang="ts">
/**
 * R3.3.9 — LQR tuning pane.
 *
 * Lets the operator drag Q/R weight sliders for the canonical 6-state
 * attitude+rate plant and renders the resulting closed-loop pole map
 * (in the unit-disk z-plane) as a live SVG.
 *
 * Backend-First: ALL math lives in
 * ``py_glue/m13_py/server/controls_preview.py``.  Every slider commit
 * round-trips through ``POST /api/controls/preview/lqr`` which builds
 * the actual ``LqrController`` via pybind11 and returns the gain +
 * eigen-decomposition of (A − B·K).  The component below never solves
 * a Riccati equation in JavaScript.
 *
 * @req SR-UX-CTL-PREVIEW-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useDebounceFn } from '@vueuse/core'

import {
  LQR_DEFAULT_REQUEST,
  previewLqr,
  type LqrPreviewRequest,
  type LqrPreviewResponse,
} from '@/api/controlsPreview'
import PreviewOnlyNotice from './PreviewOnlyNotice.vue'
import { t } from '@/i18n/useI18n'

// ─── State ──────────────────────────────────────────────────────────────

// Two scalar knobs — Q_atti (state weight for attitude error) and
// Q_rate (rate weight), plus a single R scalar.  Wizard stays usable
// with three sliders; advanced full-matrix mode is out of scope for v1.
const qAtti = ref(10)
const qRate = ref(1)
const rScalar = ref(0.1)

const loading = ref(false)
const error = ref<string | null>(null)
const result = ref<LqrPreviewResponse | null>(null)

const requestBody = computed<LqrPreviewRequest>(() => ({
  Q_diag: [qAtti.value, qAtti.value, qAtti.value, qRate.value, qRate.value, qRate.value],
  R_diag: [rScalar.value, rScalar.value, rScalar.value],
  dt: 0.01,
}))

async function refresh(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    result.value = await previewLqr(requestBody.value)
  } catch (e: unknown) {
    error.value =
      (e as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail?.toString?.() ?? (e as Error)?.message ?? 'preview failed'
    result.value = null
  } finally {
    loading.value = false
  }
}

// Debounce 250 ms so dragging the slider doesn't hammer the endpoint.
const refreshDebounced = useDebounceFn(refresh, 250)

watch([qAtti, qRate, rScalar], () => void refreshDebounced())

onMounted(() => {
  qAtti.value = LQR_DEFAULT_REQUEST.Q_diag[0]
  qRate.value = LQR_DEFAULT_REQUEST.Q_diag[3]
  rScalar.value = LQR_DEFAULT_REQUEST.R_diag[0]
  void refresh()
})

// ─── Pole map SVG transform helpers ────────────────────────────────────

const SVG_SIZE = 220
const SVG_PAD = 18

function polesToScreen(re: number, im: number): { x: number; y: number } {
  // z-plane unit disk maps to the SVG box.  Center at (size/2, size/2),
  // radius = (size - 2*pad) / 2.  Im axis is flipped because SVG y grows
  // downward but we want positive imag above center.
  const r = (SVG_SIZE - 2 * SVG_PAD) / 2
  return {
    x: SVG_SIZE / 2 + re * r,
    y: SVG_SIZE / 2 - im * r,
  }
}

const poleMarkers = computed(() => {
  if (!result.value) return []
  const pts: Array<{ x: number; y: number; magnitude: number }> = []
  for (let i = 0; i < result.value.closed_loop_poles_re.length; i += 1) {
    const re = result.value.closed_loop_poles_re[i]
    const im = result.value.closed_loop_poles_im[i]
    const screen = polesToScreen(re, im)
    pts.push({ ...screen, magnitude: Math.hypot(re, im) })
  }
  return pts
})

const summary = computed(() => {
  if (!result.value) return null
  return {
    stable: result.value.stable,
    gainNorm: result.value.gain_norm.toFixed(2),
    costToGoTrace: result.value.cost_to_go_trace.toFixed(1),
    dareIterations: result.value.dare_iterations,
  }
})
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="lqr-tuning-pane"
  >
    <PreviewOnlyNotice />
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('lqrPane.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="
          summary?.stable
            ? 'bg-emerald-600/30 text-emerald-200'
            : 'bg-rose-600/30 text-rose-200'
        "
        data-testid="lqr-stable-flag"
      >
        {{ summary?.stable ? t('lqrPane.stable') : t('lqrPane.unstable') }}
      </span>
    </header>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div class="space-y-3 text-sm">
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('lqrPane.qAtti') }}
            <code class="font-mono text-slate-400">{{ qAtti.toFixed(2) }}</code>
          </span>
          <input
            v-model.number="qAtti"
            type="range"
            min="0"
            max="100"
            step="0.1"
            class="w-full"
            data-testid="lqr-q-atti-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('lqrPane.qRate') }}
            <code class="font-mono text-slate-400">{{ qRate.toFixed(2) }}</code>
          </span>
          <input
            v-model.number="qRate"
            type="range"
            min="0"
            max="20"
            step="0.05"
            class="w-full"
            data-testid="lqr-q-rate-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('lqrPane.rCost') }}
            <code class="font-mono text-slate-400">{{ rScalar.toFixed(3) }}</code>
          </span>
          <input
            v-model.number="rScalar"
            type="range"
            min="0.001"
            max="5"
            step="0.001"
            class="w-full"
            data-testid="lqr-r-slider"
          />
        </label>

        <div
          v-if="summary"
          class="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-400"
        >
          <div>
            <div class="text-slate-500">‖K‖<sub>F</sub></div>
            <div
              class="font-mono text-slate-200"
              data-testid="lqr-gain-norm"
            >
              {{ summary.gainNorm }}
            </div>
          </div>
          <div>
            <div class="text-slate-500">tr(P)</div>
            <div class="font-mono text-slate-200">{{ summary.costToGoTrace }}</div>
          </div>
          <div>
            <div class="text-slate-500">{{ t('lqrPane.dareIter') }}</div>
            <div class="font-mono text-slate-200">
              {{ summary.dareIterations }}
            </div>
          </div>
          <div>
            <div class="text-slate-500">{{ t('lqrPane.poles') }}</div>
            <div class="font-mono text-slate-200">
              {{ result?.closed_loop_poles_re.length ?? 0 }}
            </div>
          </div>
        </div>

        <p v-if="error" class="text-xs text-rose-300">{{ error }}</p>
      </div>

      <div>
        <svg
          :width="SVG_SIZE"
          :height="SVG_SIZE"
          viewBox="0 0 220 220"
          class="mx-auto block"
          role="img"
          :aria-label="t('lqrPane.mapAria')"
          data-testid="lqr-pole-map"
        >
          <!-- Unit disk reference -->
          <circle
            :cx="SVG_SIZE / 2"
            :cy="SVG_SIZE / 2"
            :r="(SVG_SIZE - 2 * SVG_PAD) / 2"
            fill="rgba(15,23,42,0.6)"
            stroke="rgb(148,163,184)"
            stroke-width="1"
            stroke-dasharray="4 3"
          />
          <!-- Axes -->
          <line
            :x1="SVG_PAD"
            :x2="SVG_SIZE - SVG_PAD"
            :y1="SVG_SIZE / 2"
            :y2="SVG_SIZE / 2"
            stroke="rgba(148,163,184,0.3)"
          />
          <line
            :x1="SVG_SIZE / 2"
            :x2="SVG_SIZE / 2"
            :y1="SVG_PAD"
            :y2="SVG_SIZE - SVG_PAD"
            stroke="rgba(148,163,184,0.3)"
          />
          <!-- Axis labels -->
          <text
            :x="SVG_SIZE - SVG_PAD + 2"
            :y="SVG_SIZE / 2 + 4"
            class="fill-slate-500 text-[9px]"
          >
            Re
          </text>
          <text
            :x="SVG_SIZE / 2 + 4"
            :y="SVG_PAD - 4"
            class="fill-slate-500 text-[9px]"
          >
            Im
          </text>
          <!-- Pole markers -->
          <g v-for="(p, i) in poleMarkers" :key="i">
            <circle
              :cx="p.x"
              :cy="p.y"
              r="4"
              :fill="p.magnitude < 1 ? 'rgb(52,211,153)' : 'rgb(244,63,94)'"
              fill-opacity="0.75"
              stroke="white"
              stroke-width="1"
            />
          </g>
        </svg>
        <p class="mt-1 text-center text-[10px] text-slate-500">
          {{ t('lqrPane.legend') }}
        </p>
      </div>
    </div>
  </section>
</template>
