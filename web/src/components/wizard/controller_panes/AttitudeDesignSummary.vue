<script setup lang="ts">
/**
 * Attitude-family "design-from-aero" summary (Page 3.4) — J-R7.CH7.16/.17.
 *
 * The attitude-regulator family (LQR / linear-MPC / H∞ / SMC) is designed-from-
 * aero AUTOMATICALLY inside a guided run (the operator never pins the gains).
 * The sibling tuning panes are PREVIEW-ONLY (PreviewOnlyNotice) — their sliders
 * do NOT flow into the run. That left a transparency hole: the operator could
 * not see WHAT gains the run actually uses or WHY. This read-only panel closes
 * it (Rule #16 transparency / Rule #36 provenance): it fetches the SAME
 * `controls_design.design_*` the run calls, so the numbers shown ARE the numbers
 * flown — "LQR Q=2/0.1, moment_max=48 N·m, derived from {rocket}'s aero".
 *
 * Honest about SMC (Rule #36): `intercept_status='partial'` renders an amber
 * caveat — un-saturated by the design but the nonlinear law does not reliably
 * intercept (prefer LQR / linear-MPC / H∞).
 *
 * @req Rule #16 Rule #18 Rule #36
 */
import { ref, watch } from 'vue'
import {
  designAttitudeFromAero,
  type AttitudeController,
  type AttitudeDesignResponse,
} from '@/api/controlsPreview'
import { useI18n } from '@/i18n/useI18n'

const { t } = useI18n()

const props = defineProps<{
  preset: string
  controller: AttitudeController
}>()

const loading = ref(false)
const error = ref<string | null>(null)
const info = ref<AttitudeDesignResponse | null>(null)

async function refresh(): Promise<void> {
  if (!props.preset) {
    info.value = null
    error.value = null
    return
  }
  loading.value = true
  error.value = null
  try {
    info.value = await designAttitudeFromAero({
      preset: props.preset,
      controller: props.controller,
    })
  } catch (e: unknown) {
    // Rule #13 / #36 — surface the failure; never invent a gain. 404 = unknown
    // preset, 422 = non-designable airframe (e.g. missing aero tables → the run
    // falls back to the generic controller, logged server-side).
    const resp = (e as {
      response?: { status?: number; data?: { detail?: { what?: string } } }
    }).response
    const what = resp?.data?.detail?.what
    error.value = what
      ? t('attSummary.errMatched', { what })
      : t('attSummary.errUnavailable', { status: resp?.status ?? '?' })
    info.value = null
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.preset, props.controller] as const,
  () => void refresh(),
  { immediate: true },
)
</script>

<template>
  <section
    class="rounded-md border border-accent/30 bg-accent/[0.04] p-4"
    data-testid="attitude-design-summary"
  >
    <header class="mb-3 flex items-center justify-between gap-3">
      <h3 class="text-sm font-medium tracking-wide text-text-primary">
        {{ t('attSummary.heading') }}
      </h3>
      <span
        v-if="info"
        class="rounded px-2 py-0.5 text-2xs uppercase tracking-wide"
        :class="
          info.intercept_status === 'validated'
            ? 'bg-emerald-600/25 text-emerald-200'
            : 'bg-amber-600/25 text-amber-200'
        "
        data-testid="attitude-design-status"
      >
        {{ info.intercept_status === 'validated' ? t('attSummary.interceptOk') : t('attSummary.partial') }}
      </span>
    </header>

    <p class="mb-3 max-w-md text-2xs leading-relaxed text-text-secondary">
      {{ t('attSummary.introPre') }}
      <span class="font-medium text-text-primary">{{ t('attSummary.introDerived') }}</span>
      {{ t('attSummary.introMid') }}
      <span class="font-medium text-text-primary">{{ t('attSummary.introApplied') }}</span>
      {{ t('attSummary.introPost') }}
    </p>

    <p v-if="loading" class="text-2xs text-text-muted" data-testid="attitude-design-loading">
      {{ t('attSummary.loading') }}
    </p>

    <p
      v-else-if="error"
      class="max-w-md text-2xs leading-relaxed text-amber-400"
      data-testid="attitude-design-error"
    >
      {{ error }}
    </p>

    <div v-else-if="info" class="space-y-3" data-testid="attitude-design-info">
      <!-- Designed gains -->
      <div class="flex flex-wrap gap-x-6 gap-y-2">
        <div v-for="(g, i) in info.gains" :key="i" class="space-y-0.5">
          <div class="text-3xs uppercase tracking-wide text-text-muted">
            {{ g.label }}
          </div>
          <div class="font-display text-base font-light tabular-nums text-text-primary">
            {{ g.value.toFixed(g.unit === 'steps' || g.unit === 'states' ? 0 : 3)
            }}<span v-if="g.unit" class="ml-1 text-2xs text-text-muted">{{ g.unit }}</span>
          </div>
        </div>
      </div>

      <!-- Moment authority (the headline lever — the generic {0.5,5,5} cap
           crippled these controllers; design-from-aero uses the real value) -->
      <div class="border-t border-line/60 pt-2">
        <div class="text-3xs uppercase tracking-wide text-text-muted">
          {{ t('attSummary.momentMax') }}
        </div>
        <div class="font-display text-base font-light tabular-nums text-text-primary">
          {{ info.moment_max.map((m) => m.toFixed(1)).join(' · ') }}
          <span class="ml-1 text-2xs text-text-muted">N·m</span>
        </div>
      </div>

      <!-- Airframe provenance (mirror the three-loop box) -->
      <div class="border-l-2 border-accent/40 pl-3 text-2xs leading-relaxed text-text-muted">
        {{ t('attSummary.derivedAt') }}
        <span class="tabular-nums text-text-secondary">{{ info.airframe.velocity_mps.toFixed(0) }} m/s</span>
        / Mach
        <span class="tabular-nums text-text-secondary">{{ info.airframe.mach.toFixed(2) }}</span>
        ·
        <span class="text-text-secondary">{{ info.airframe.classification }}</span>
        ·
        <span class="text-text-secondary">{{ info.airframe.response_type.replace('_', '-') }}</span>
        · Iyy
        <span class="tabular-nums text-text-secondary">{{ info.airframe.iyy_kgm2.toFixed(3) }} kg·m²</span>
      </div>

      <!-- Honest caveats (SMC partial-coverage) -->
      <div
        v-for="(w, i) in info.warnings"
        :key="`w${i}`"
        class="max-w-md text-2xs leading-relaxed text-amber-400"
        data-testid="attitude-design-warning"
      >
        ⚠ {{ w }}
      </div>
    </div>
  </section>
</template>
