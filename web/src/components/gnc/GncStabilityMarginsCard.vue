<script setup lang="ts">
/**
 * GNC Live Lab — Stability Margins card (J-MARGINS-MIGRATE Phase B).
 *
 * Live vehicle-derived Gain/Phase margin sweep: the VEHICLE'S OWN
 * linearised pitch airframe (catalog aero CSVs, sliced across its Mach
 * axis) closed with the OPERATOR'S controller backend + gains — extracted
 * from the SAME `buildRequest()` wire the run button sends
 * (Rule #100/#101: the margins judge exactly what the run would fly).
 *
 * Jackson §VII floors: GM ≥ 6 dB, PM ≥ 30° (threshold lines on both
 * charts). Provenance (Rule #34): FIXED-ALTITUDE linearised estimate —
 * the 6-DOF run stays authoritative; the card says so.
 *
 * Honesty (Rule #36):
 *  - no catalog lineage → explicit message (a scratch vehicle has no aero
 *    CSVs to linearise), NOT a canonical-airframe silently substituted;
 *  - passthrough → "open-loop, margins undefined";
 *  - dynamic-inversion → the server's 422 naming
 *    MOCK_DEBT::margins-indi-discrete-linearization is shown verbatim;
 *  - no-crossover points render as "∞" markers, never fake numbers.
 *
 * Drill-down (§9.4): clicking a sweep point fetches the single-point
 * Bode via /api/design/frequency-response (vehicle path) and renders
 * magnitude + phase with the crossover margins.
 *
 * @req Rule #14 Rule #23 Rule #34 Rule #36 Rule #94 Rule #99 Rule #100
 */
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import { Gauge, Loader2, RefreshCw, X } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import type { RunRequest } from '@/api/sim'
import {
  fetchVehicleFrequencyResponse,
  sweepPointGmBadge,
  sweepPointPmBadge,
  type MarginBadgeState,
  type StabilitySweepPoint,
  type VehicleFrequencyResponse,
} from '@/api/designStudio'
import {
  sweepInputsFromRun,
  useStabilityMarginsSweep,
} from '@/composables/useStabilityMarginsSweep'
import { resolveLineagePresetId } from '@/composers/lineage'
import { useVehicleStore } from '@/stores/useVehicleStore'

const props = defineProps<{
  /** Closure returning the CURRENT live RunRequest (same builder the run
   * button + MC panel use) — evaluated reactively so gain edits re-sweep. */
  buildRequest: () => RunRequest | null
  catalogReferenceLocked?: boolean
}>()

const vehicle = useVehicleStore()
const { result, points, loading, error, requestSweep, runSweep } =
  useStabilityMarginsSweep()

const presetId = computed(() => resolveLineagePresetId(vehicle.draft))

// Reactive extraction — buildRequest() reads the reactive GNC/mission/
// vehicle stores, so this computed re-evaluates when the operator edits
// any controller knob (same mechanism as the live-comparison watcher).
const extraction = computed(() =>
  sweepInputsFromRun(props.buildRequest(), presetId.value),
)

const blockedReason = computed(() => extraction.value.reason)

watch(
  () => JSON.stringify(extraction.value.inputs),
  () => {
    const inputs = extraction.value.inputs
    if (inputs) requestSweep(inputs)
  },
)

onMounted(() => {
  const inputs = extraction.value.inputs
  if (inputs) requestSweep(inputs, 0)
})

function refresh(): void {
  const inputs = extraction.value.inputs
  if (inputs) void runSweep(inputs)
}

// ── chart geometry (inline SVG — no chart dependency) ──────────────────────
const W = 300
const H = 130
const PAD = { l: 34, r: 8, t: 8, b: 18 }

interface ChartModel {
  poly: string
  pts: {
    x: number
    y: number
    p: StabilitySweepPoint
    badge: MarginBadgeState
  }[]
  infPts: { x: number; p: StabilitySweepPoint }[]
  thresholdY: number
  yTicks: { y: number; label: string }[]
  xTicks: { x: number; label: string }[]
}

function buildChart(
  kind: 'gm' | 'pm',
  sweep: StabilitySweepPoint[],
  required: number,
): ChartModel | null {
  if (!sweep.length) return null
  const machs = sweep.map((p) => p.mach)
  const x0 = Math.min(...machs)
  const x1 = Math.max(...machs)
  const xr = x1 - x0 || 1
  const found = sweep.filter((p) => (kind === 'gm' ? p.gm_found : p.pm_found))
  const vals = found.map((p) => (kind === 'gm' ? p.gm_db : p.pm_deg))
  const lo = Math.min(required - (kind === 'gm' ? 3 : 15), ...vals)
  const hi = Math.max(required + (kind === 'gm' ? 6 : 30), ...vals)
  const yr = hi - lo || 1
  const sx = (m: number) => PAD.l + ((m - x0) / xr) * (W - PAD.l - PAD.r)
  const sy = (v: number) => H - PAD.b - ((v - lo) / yr) * (H - PAD.t - PAD.b)
  const pts = found.map((p) => ({
    x: sx(p.mach),
    y: sy(kind === 'gm' ? p.gm_db : p.pm_deg),
    p,
    badge:
      kind === 'gm'
        ? sweepPointGmBadge(p, required)
        : sweepPointPmBadge(p, required),
  }))
  const infPts = sweep
    .filter((p) => !(kind === 'gm' ? p.gm_found : p.pm_found))
    .map((p) => ({ x: sx(p.mach), p }))
  const yTicks = [lo, required, hi].map((v) => ({
    y: sy(v),
    label: v.toFixed(0),
  }))
  const xTicks = [x0, (x0 + x1) / 2, x1].map((m) => ({
    x: sx(m),
    label: `M${m.toFixed(1)}`,
  }))
  return {
    poly: pts.map((q) => `${q.x.toFixed(1)},${q.y.toFixed(1)}`).join(' '),
    pts,
    infPts,
    thresholdY: sy(required),
    yTicks,
    xTicks,
  }
}

const gmChart = computed(() =>
  result.value
    ? buildChart('gm', points.value, result.value.required_gm_db)
    : null,
)
const pmChart = computed(() =>
  result.value
    ? buildChart('pm', points.value, result.value.required_pm_deg)
    : null,
)

function badgeColor(state: MarginBadgeState, value: number, warnHi: number): string {
  if (state === 'no_crossover') return '#64748b'
  if (state === 'fail') return '#dc2626'
  return value < warnHi ? '#f59e0b' : '#22c55e'
}

// ── §9.4 drill-down ─────────────────────────────────────────────────────────
const drill = shallowRef<VehicleFrequencyResponse | null>(null)
const drillLoading = ref(false)
const drillError = ref<string | null>(null)
const drillMach = ref<number | null>(null)

async function openDrilldown(p: StabilitySweepPoint): Promise<void> {
  const inputs = extraction.value.inputs
  if (!inputs) return
  drillMach.value = p.mach
  drillLoading.value = true
  drillError.value = null
  drill.value = null
  try {
    drill.value = await fetchVehicleFrequencyResponse({
      preset_id: inputs.presetId,
      control_backend: inputs.controlBackend,
      control_params: inputs.controlParams,
      mach: p.mach,
      altitude_m: p.altitude_m,
    })
  } catch (e: unknown) {
    const err = e as {
      response?: { data?: { detail?: unknown } }
      message?: string
    }
    const detail = err?.response?.data?.detail
    drillError.value =
      typeof detail === 'string' ? detail : (err?.message ?? String(e))
  } finally {
    drillLoading.value = false
  }
}

function closeDrilldown(): void {
  drill.value = null
  drillError.value = null
  drillMach.value = null
}

const bodePolys = computed(() => {
  const d = drill.value
  if (!d) return null
  const omega = d.bode.omega
  const mag = d.bode.magnitude_db
  const phase = d.bode.phase_rad.map((v) => (v * 180) / Math.PI)
  const lx0 = Math.log10(omega[0])
  const lx1 = Math.log10(omega[omega.length - 1])
  const sx = (w: number) =>
    PAD.l + ((Math.log10(w) - lx0) / (lx1 - lx0)) * (W - PAD.l - PAD.r)
  const mLo = Math.min(...mag)
  const mHi = Math.max(...mag)
  const pLo = Math.min(...phase)
  const pHi = Math.max(...phase)
  const syM = (v: number) =>
    H - PAD.b - ((v - mLo) / (mHi - mLo || 1)) * (H - PAD.t - PAD.b)
  const syP = (v: number) =>
    H - PAD.b - ((v - pLo) / (pHi - pLo || 1)) * (H - PAD.t - PAD.b)
  return {
    mag: omega
      .map((w, i) => `${sx(w).toFixed(1)},${syM(mag[i]).toFixed(1)}`)
      .join(' '),
    phase: omega
      .map((w, i) => `${sx(w).toFixed(1)},${syP(phase[i]).toFixed(1)}`)
      .join(' '),
    zeroDbY: mLo <= 0 && mHi >= 0 ? syM(0) : null,
  }
})

const fmt = (v: number, digits = 1) => v.toFixed(digits)
</script>

<template>
  <section
    class="margins-panel"
    data-rule94-surface="gnc-stability-margins-card"
    data-testid="gnc-stability-margins-card"
  >
    <header class="margins-header">
      <div class="margins-header__icon">
        <Gauge :size="14" :stroke-width="1.8" aria-hidden="true" />
      </div>
      <div class="margins-header__copy">
        <span class="margins-eyebrow">{{ t('gncMargins.title') }}</span>
        <p>{{ t('gncMargins.lead') }}</p>
      </div>
      <button
        type="button"
        class="margins-refresh"
        :disabled="loading || !extraction.inputs"
        data-testid="gnc-margins-refresh"
        :title="t('gncMargins.refresh')"
        @click="refresh"
      >
        <Loader2 v-if="loading" :size="12" class="margins-spinner" aria-hidden="true" />
        <RefreshCw v-else :size="12" aria-hidden="true" />
      </button>
    </header>

    <!-- Rule #34 provenance — fixed-altitude estimate, run is truth -->
    <p class="margins-advisory" data-testid="gnc-margins-advisory">
      {{ t('gncMargins.advisory') }}
    </p>

    <!-- blocked states (Rule #36 honest absence) -->
    <div
      v-if="blockedReason"
      class="margins-blocked"
      data-testid="gnc-margins-blocked"
    >
      <template v-if="blockedReason === 'no-catalog-lineage'">
        {{ t('gncMargins.noLineage') }}
      </template>
      <template v-else-if="blockedReason === 'passthrough'">
        {{ t('gncMargins.passthrough') }}
      </template>
      <template v-else>
        {{ t('gncMargins.noRequest') }}
      </template>
    </div>

    <div v-else-if="error" class="margins-error" data-testid="gnc-margins-error">
      {{ error }}
    </div>

    <template v-else-if="result">
      <!-- verdict banner -->
      <div
        class="margins-verdict"
        :class="result.meets_jackson ? 'margins-verdict--pass' : 'margins-verdict--fail'"
        data-testid="gnc-margins-verdict"
      >
        <span>{{
          result.meets_jackson
            ? t('gncMargins.meetsJackson')
            : t('gncMargins.failsJackson')
        }}</span>
        <span class="margins-verdict__req">GM ≥ {{ result.required_gm_db }} dB · PM ≥ {{ result.required_pm_deg }}°</span>
      </div>

      <!-- worst-point readouts -->
      <div class="margins-worst">
        <div class="margins-worst__item" data-testid="gnc-margins-worst-gm">
          <span class="margins-worst__label">{{ t('gncMargins.worstGm') }}</span>
          <span v-if="result.worst_gm" class="margins-worst__value">
            {{ fmt(result.worst_gm.gm_db) }} dB
            <em>@ M{{ fmt(result.worst_gm.mach) }}</em>
          </span>
          <span v-else class="margins-worst__value margins-worst__value--inf">∞</span>
        </div>
        <div class="margins-worst__item" data-testid="gnc-margins-worst-pm">
          <span class="margins-worst__label">{{ t('gncMargins.worstPm') }}</span>
          <span v-if="result.worst_pm" class="margins-worst__value">
            {{ fmt(result.worst_pm.pm_deg) }}°
            <em>@ M{{ fmt(result.worst_pm.mach) }}</em>
          </span>
          <span v-else class="margins-worst__value margins-worst__value--inf">—</span>
        </div>
      </div>

      <!-- honesty notes (approximate linearisation / missing servo lag) -->
      <ul v-if="result.notes.length" class="margins-notes" data-testid="gnc-margins-notes">
        <li v-for="(n, i) in result.notes" :key="i">{{ n }}</li>
      </ul>

      <!-- GM chart -->
      <figure v-if="gmChart" class="margins-chart">
        <figcaption>{{ t('gncMargins.gmChart') }}</figcaption>
        <svg :viewBox="`0 0 ${W} ${H}`" role="img" data-testid="gnc-margins-gm-chart">
          <line
            :x1="PAD.l" :x2="W - PAD.r"
            :y1="gmChart.thresholdY" :y2="gmChart.thresholdY"
            class="margins-threshold"
          />
          <text :x="W - PAD.r" :y="gmChart.thresholdY - 3" class="margins-threshold-label" text-anchor="end">6 dB</text>
          <polyline :points="gmChart.poly" class="margins-line" />
          <circle
            v-for="(q, i) in gmChart.pts"
            :key="`gm-${i}`"
            :cx="q.x" :cy="q.y" r="3.5"
            :fill="badgeColor(q.badge, q.p.gm_db, 8)"
            class="margins-point"
            :data-testid="`gnc-margins-gm-point-${q.p.mach}`"
            @click="openDrilldown(q.p)"
          />
          <text
            v-for="(q, i) in gmChart.infPts"
            :key="`gminf-${i}`"
            :x="q.x" :y="PAD.t + 8"
            class="margins-inf" text-anchor="middle"
            @click="openDrilldown(q.p)"
          >∞</text>
          <text
            v-for="(tk, i) in gmChart.xTicks"
            :key="`gmx-${i}`"
            :x="tk.x" :y="H - 4" class="margins-tick" text-anchor="middle"
          >{{ tk.label }}</text>
          <text
            v-for="(tk, i) in gmChart.yTicks"
            :key="`gmy-${i}`"
            :x="PAD.l - 4" :y="tk.y + 3" class="margins-tick" text-anchor="end"
          >{{ tk.label }}</text>
        </svg>
      </figure>

      <!-- PM chart -->
      <figure v-if="pmChart" class="margins-chart">
        <figcaption>{{ t('gncMargins.pmChart') }}</figcaption>
        <svg :viewBox="`0 0 ${W} ${H}`" role="img" data-testid="gnc-margins-pm-chart">
          <line
            :x1="PAD.l" :x2="W - PAD.r"
            :y1="pmChart.thresholdY" :y2="pmChart.thresholdY"
            class="margins-threshold"
          />
          <text :x="W - PAD.r" :y="pmChart.thresholdY - 3" class="margins-threshold-label" text-anchor="end">30°</text>
          <polyline :points="pmChart.poly" class="margins-line" />
          <circle
            v-for="(q, i) in pmChart.pts"
            :key="`pm-${i}`"
            :cx="q.x" :cy="q.y" r="3.5"
            :fill="badgeColor(q.badge, q.p.pm_deg, 35)"
            class="margins-point"
            :data-testid="`gnc-margins-pm-point-${q.p.mach}`"
            @click="openDrilldown(q.p)"
          />
          <text
            v-for="(q, i) in pmChart.infPts"
            :key="`pminf-${i}`"
            :x="q.x" :y="PAD.t + 8"
            class="margins-inf" text-anchor="middle"
            @click="openDrilldown(q.p)"
          >?</text>
          <text
            v-for="(tk, i) in pmChart.xTicks"
            :key="`pmx-${i}`"
            :x="tk.x" :y="H - 4" class="margins-tick" text-anchor="middle"
          >{{ tk.label }}</text>
          <text
            v-for="(tk, i) in pmChart.yTicks"
            :key="`pmy-${i}`"
            :x="PAD.l - 4" :y="tk.y + 3" class="margins-tick" text-anchor="end"
          >{{ tk.label }}</text>
        </svg>
      </figure>

      <p class="margins-hint">{{ t('gncMargins.drilldownHint') }}</p>

      <!-- §9.4 drill-down Bode -->
      <div
        v-if="drillMach !== null"
        class="margins-drill"
        data-testid="gnc-margins-drilldown"
      >
        <header class="margins-drill__head">
          <span>{{ t('gncMargins.drilldownTitle') }} — M{{ fmt(drillMach) }}</span>
          <button
            type="button"
            class="margins-drill__close"
            data-testid="gnc-margins-drilldown-close"
            @click="closeDrilldown"
          >
            <X :size="12" aria-hidden="true" />
          </button>
        </header>
        <div v-if="drillLoading" class="margins-drill__loading">
          <Loader2 :size="14" class="margins-spinner" aria-hidden="true" />
        </div>
        <div v-else-if="drillError" class="margins-error">{{ drillError }}</div>
        <template v-else-if="drill && bodePolys">
          <div class="margins-drill__readout">
            <span>
              GM:
              <strong v-if="drill.gain_margin_found">{{ fmt(drill.gain_margin_db) }} dB</strong>
              <strong v-else>∞</strong>
            </span>
            <span>
              PM:
              <strong v-if="drill.phase_margin_found">{{ fmt(drill.phase_margin_deg) }}°</strong>
              <strong v-else>—</strong>
            </span>
            <span>q̄ {{ fmt(drill.vehicle.q_bar_pa / 1000, 2) }} kPa</span>
          </div>
          <figure class="margins-chart">
            <figcaption>|L(jω)| dB</figcaption>
            <svg :viewBox="`0 0 ${W} ${H}`" role="img" data-testid="gnc-margins-bode-mag">
              <line
                v-if="bodePolys.zeroDbY !== null"
                :x1="PAD.l" :x2="W - PAD.r"
                :y1="bodePolys.zeroDbY" :y2="bodePolys.zeroDbY"
                class="margins-threshold"
              />
              <polyline :points="bodePolys.mag" class="margins-line" />
            </svg>
          </figure>
          <figure class="margins-chart">
            <figcaption>∠L(jω) deg</figcaption>
            <svg :viewBox="`0 0 ${W} ${H}`" role="img" data-testid="gnc-margins-bode-phase">
              <polyline :points="bodePolys.phase" class="margins-line margins-line--phase" />
            </svg>
          </figure>
        </template>
      </div>
    </template>

    <div v-else-if="loading" class="margins-loading">
      <Loader2 :size="16" class="margins-spinner" aria-hidden="true" />
      <span>{{ t('gncMargins.loading') }}</span>
    </div>
  </section>
</template>

<style scoped>
.margins-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 11px;
  color: var(--color-text-secondary, #cbd5e1);
}
.margins-header {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.margins-header__icon {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: rgba(59, 130, 246, 0.12);
  color: #60a5fa;
  flex: none;
}
.margins-header__copy p {
  margin: 2px 0 0;
  font-size: 10px;
  color: var(--color-text-tertiary, #94a3b8);
}
.margins-eyebrow {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.margins-refresh {
  margin-inline-start: auto;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.margins-refresh:disabled {
  opacity: 0.45;
  cursor: default;
}
.margins-advisory {
  margin: 0;
  font-size: 9.5px;
  color: #94a3b8;
  font-style: italic;
}
.margins-blocked,
.margins-error {
  border: 1px solid rgba(245, 158, 11, 0.4);
  background: rgba(245, 158, 11, 0.08);
  color: #fbbf24;
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 10.5px;
  line-height: 1.5;
}
.margins-error {
  border-color: rgba(220, 38, 38, 0.4);
  background: rgba(220, 38, 38, 0.08);
  color: #f87171;
  overflow-wrap: anywhere;
}
.margins-verdict {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  border-radius: 6px;
  padding: 6px 10px;
  font-weight: 600;
}
.margins-verdict--pass {
  background: rgba(34, 197, 94, 0.1);
  color: #4ade80;
  border: 1px solid rgba(34, 197, 94, 0.35);
}
.margins-verdict--fail {
  background: rgba(245, 158, 11, 0.1);
  color: #fbbf24;
  border: 1px solid rgba(245, 158, 11, 0.35);
}
.margins-verdict__req {
  font-weight: 400;
  font-size: 9.5px;
  opacity: 0.8;
}
.margins-worst {
  display: flex;
  gap: 12px;
}
.margins-worst__item {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  border-radius: 6px;
  padding: 6px 8px;
}
.margins-worst__label {
  font-size: 9px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #94a3b8;
}
.margins-worst__value {
  font-size: 13px;
  font-weight: 600;
  color: #e2e8f0;
}
.margins-worst__value em {
  font-size: 9.5px;
  font-style: normal;
  color: #94a3b8;
}
.margins-worst__value--inf {
  color: #64748b;
}
.margins-notes {
  margin: 0;
  padding: 0 0 0 14px;
  font-size: 9.5px;
  color: #fbbf24;
  line-height: 1.5;
}
.margins-chart {
  margin: 0;
}
.margins-chart figcaption {
  font-size: 9.5px;
  color: #94a3b8;
  margin-bottom: 2px;
}
.margins-chart svg {
  width: 100%;
  height: auto;
  background: rgba(15, 23, 42, 0.45);
  border-radius: 6px;
  border: 1px solid rgba(148, 163, 184, 0.12);
}
.margins-line {
  fill: none;
  stroke: #60a5fa;
  stroke-width: 1.5;
}
.margins-line--phase {
  stroke: #c084fc;
}
.margins-threshold {
  stroke: #f59e0b;
  stroke-width: 1;
  stroke-dasharray: 4 3;
}
.margins-threshold-label {
  font-size: 8px;
  fill: #f59e0b;
}
.margins-tick {
  font-size: 8px;
  fill: #64748b;
}
.margins-inf {
  font-size: 10px;
  fill: #64748b;
  cursor: pointer;
}
.margins-point {
  cursor: pointer;
  stroke: rgba(15, 23, 42, 0.8);
  stroke-width: 1;
}
.margins-hint {
  margin: 0;
  font-size: 9px;
  color: #64748b;
}
.margins-drill {
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 8px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.margins-drill__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  font-size: 10.5px;
}
.margins-drill__close {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 5px;
  border: 1px solid rgba(148, 163, 184, 0.25);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.margins-drill__readout {
  display: flex;
  gap: 14px;
  font-size: 10.5px;
}
.margins-drill__loading,
.margins-loading {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #94a3b8;
  padding: 6px 0;
}
.margins-spinner {
  animation: margins-spin 0.9s linear infinite;
}
@keyframes margins-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
