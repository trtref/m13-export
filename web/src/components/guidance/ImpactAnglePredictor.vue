<script setup lang="ts">
/**
 * R3.4.8 — Impact-Angle-Control predictor.
 *
 * Two angular gauges (current γ + predicted impact γ) overlaid on a
 * single dial so the operator sees how close the guidance is to hitting
 * the desired terminal flight-path angle.
 *
 * @req SR-UX-GUI-DASHBOARD-001
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useDebounceFn } from '@vueuse/core'

import {
  IMPACT_ANGLE_DEFAULT_REQUEST,
  previewImpactAngle,
  type ImpactAnglePreviewRequest,
  type ImpactAnglePreviewResponse,
} from '@/api/controlsPreview'
import { t } from '@/i18n/useI18n'

const N1 = ref(6)
const N2 = ref(4)
const gammaDesired = ref(-1.4)
const gammaCurrent = ref(-0.5)
const rangeM = ref(2000)
const closingVelocityMps = ref(400)
const losRateRadS = ref(0.02)

const result = ref<ImpactAnglePreviewResponse | null>(null)
const error = ref<string | null>(null)

const requestBody = computed<ImpactAnglePreviewRequest>(() => ({
  N1: N1.value,
  N2: N2.value,
  gamma_desired_rad: gammaDesired.value,
  gamma_current_rad: gammaCurrent.value,
  range_m: rangeM.value,
  closing_velocity_mps: closingVelocityMps.value,
  los_rate_rad_s: losRateRadS.value,
  accel_cmd_max_mps2: 150,
}))

async function refresh(): Promise<void> {
  error.value = null
  try {
    result.value = await previewImpactAngle(requestBody.value)
  } catch (e: unknown) {
    error.value =
      (e as { response?: { data?: { detail?: unknown } } })?.response?.data
        ?.detail?.toString?.() ?? (e as Error)?.message ?? 'preview failed'
    result.value = null
  }
}

const refreshDebounced = useDebounceFn(refresh, 200)
watch(
  [N1, N2, gammaDesired, gammaCurrent, rangeM, closingVelocityMps, losRateRadS],
  () => void refreshDebounced(),
)

onMounted(() => {
  N1.value = IMPACT_ANGLE_DEFAULT_REQUEST.N1
  N2.value = IMPACT_ANGLE_DEFAULT_REQUEST.N2
  gammaDesired.value = IMPACT_ANGLE_DEFAULT_REQUEST.gamma_desired_rad
  gammaCurrent.value = IMPACT_ANGLE_DEFAULT_REQUEST.gamma_current_rad
  rangeM.value = IMPACT_ANGLE_DEFAULT_REQUEST.range_m
  closingVelocityMps.value = IMPACT_ANGLE_DEFAULT_REQUEST.closing_velocity_mps
  losRateRadS.value = IMPACT_ANGLE_DEFAULT_REQUEST.los_rate_rad_s
  void refresh()
})

// Dial geometry: 220×220 SVG.  γ = 0 points right (east) on the
// trigonometric circle; we rotate so γ = 0 points up so it reads like a
// flight-path-angle gauge (above = climbing, below = diving).
const DIAL = 220
const CENTER = DIAL / 2
const RADIUS = 86

function gammaToPoint(gamma: number): { x: number; y: number } {
  // SVG y grows downward → use -sin to put positive γ above center.
  return {
    x: CENTER + RADIUS * Math.cos(gamma),
    y: CENTER - RADIUS * Math.sin(gamma),
  }
}

const desiredArrow = computed(() => gammaToPoint(gammaDesired.value))
const currentArrow = computed(() => gammaToPoint(gammaCurrent.value))
const predictedArrow = computed(() => {
  if (!result.value) return null
  return gammaToPoint(result.value.predicted_impact_gamma_rad)
})

const onTargetBadge = computed(() => {
  if (!result.value) return { text: t('impactAngle.badgeNone'), cls: 'bg-slate-700/40 text-slate-300' }
  return result.value.on_target_envelope
    ? { text: t('impactAngle.onTarget'), cls: 'bg-emerald-600/30 text-emerald-200' }
    : { text: t('impactAngle.offTarget'), cls: 'bg-rose-600/30 text-rose-200' }
})
</script>

<template>
  <section
    class="rounded-md border border-slate-700 bg-slate-900/40 p-4"
    data-testid="impact-angle-predictor"
  >
    <header class="mb-3 flex items-center justify-between">
      <h3 class="text-sm font-semibold tracking-wide text-slate-200">
        {{ t('impactAngle.title') }}
      </h3>
      <span
        class="rounded px-2 py-0.5 text-xs"
        :class="onTargetBadge.cls"
        data-testid="impact-angle-on-target-flag"
      >
        {{ onTargetBadge.text }}
      </span>
    </header>

    <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div class="space-y-3 text-sm">
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('impactAngle.desiredGamma') }}
            <code class="font-mono text-slate-400">
              {{ ((gammaDesired * 180) / Math.PI).toFixed(1) }}°
            </code>
          </span>
          <input
            v-model.number="gammaDesired"
            type="range"
            :min="-Math.PI / 2"
            :max="Math.PI / 2"
            step="0.01"
            class="w-full"
            data-testid="impact-gamma-desired-slider"
          />
        </label>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('impactAngle.currentGamma') }}
            <code class="font-mono text-slate-400">
              {{ ((gammaCurrent * 180) / Math.PI).toFixed(1) }}°
            </code>
          </span>
          <input
            v-model.number="gammaCurrent"
            type="range"
            :min="-Math.PI / 2"
            :max="Math.PI / 2"
            step="0.01"
            class="w-full"
          />
        </label>
        <div class="grid grid-cols-2 gap-2">
          <label class="block">
            <span class="mb-1 flex items-center justify-between text-slate-300">
              N₁
              <code class="font-mono text-slate-400">{{ N1.toFixed(1) }}</code>
            </span>
            <input
              v-model.number="N1"
              type="range"
              min="1"
              max="20"
              step="0.1"
              class="w-full"
            />
          </label>
          <label class="block">
            <span class="mb-1 flex items-center justify-between text-slate-300">
              N₂
              <code class="font-mono text-slate-400">{{ N2.toFixed(1) }}</code>
            </span>
            <input
              v-model.number="N2"
              type="range"
              min="0"
              max="20"
              step="0.1"
              class="w-full"
            />
          </label>
        </div>
        <label class="block">
          <span class="mb-1 flex items-center justify-between text-slate-300">
            {{ t('impactAngle.range') }}
            <code class="font-mono text-slate-400">{{ rangeM.toFixed(0) }}</code>
          </span>
          <input
            v-model.number="rangeM"
            type="range"
            min="100"
            max="50000"
            step="100"
            class="w-full"
          />
        </label>
        <p v-if="error" class="text-xs text-rose-300">{{ error }}</p>
      </div>

      <div>
        <svg
          :width="DIAL"
          :height="DIAL"
          viewBox="0 0 220 220"
          class="mx-auto block"
          role="img"
          :aria-label="t('impactAngle.dialAria')"
          data-testid="impact-angle-dial"
        >
          <circle
            :cx="CENTER"
            :cy="CENTER"
            :r="RADIUS"
            fill="rgba(15,23,42,0.6)"
            stroke="rgba(148,163,184,0.4)"
            stroke-width="1"
          />
          <!-- Cardinal markers at 0° / ±45° / ±90° -->
          <g v-for="g in [-Math.PI / 2, -Math.PI / 4, 0, Math.PI / 4, Math.PI / 2]" :key="g">
            <line
              :x1="CENTER + (RADIUS - 6) * Math.cos(g)"
              :y1="CENTER - (RADIUS - 6) * Math.sin(g)"
              :x2="CENTER + RADIUS * Math.cos(g)"
              :y2="CENTER - RADIUS * Math.sin(g)"
              stroke="rgba(148,163,184,0.5)"
              stroke-width="1"
            />
          </g>
          <!-- Desired γ arrow (white) -->
          <line
            :x1="CENTER"
            :y1="CENTER"
            :x2="desiredArrow.x"
            :y2="desiredArrow.y"
            stroke="rgb(226,232,240)"
            stroke-width="2.5"
            stroke-dasharray="5 3"
          />
          <!-- Current γ arrow (sky) -->
          <line
            :x1="CENTER"
            :y1="CENTER"
            :x2="currentArrow.x"
            :y2="currentArrow.y"
            stroke="rgb(56,189,248)"
            stroke-width="2.5"
          />
          <!-- Predicted impact γ (rose if off-target, green if on) -->
          <line
            v-if="predictedArrow"
            :x1="CENTER"
            :y1="CENTER"
            :x2="predictedArrow.x"
            :y2="predictedArrow.y"
            :stroke="
              result?.on_target_envelope
                ? 'rgb(74,222,128)'
                : 'rgb(244,63,94)'
            "
            stroke-width="3"
          />
        </svg>
        <div class="mt-2 grid grid-cols-3 gap-1 text-[10px] text-slate-400">
          <span>{{ t('impactAngle.legendDesired') }}</span>
          <span class="text-sky-400">{{ t('impactAngle.legendCurrent') }}</span>
          <span
            :class="
              result?.on_target_envelope ? 'text-emerald-400' : 'text-rose-400'
            "
          >
            {{ t('impactAngle.legendPredicted') }}
          </span>
        </div>
        <div v-if="result" class="mt-2 text-xs text-slate-300">
          {{ t('impactAngle.gammaErrorPrefix') }}: {{ ((result.gamma_error_rad * 180) / Math.PI).toFixed(2) }}° ·
          {{ t('impactAngle.accelPrefix') }}: {{ result.accel_cmd_mps2.toFixed(1) }} m/s² · t<sub>go</sub>:
          {{ result.time_to_go_s.toFixed(1) }} s
        </div>
      </div>
    </div>
  </section>
</template>
