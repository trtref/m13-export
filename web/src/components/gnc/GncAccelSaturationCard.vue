<script setup lang="ts">
/**
 * GNC Live Lab — Acceleration Saturation card (J-MARGINS-MIGRATE Phase F.2).
 *
 * Zarchan Ch.5 covariance saturation analysis with the VEHICLE'S OWN
 * n_available: aero-table derivatives + fin servo cap + mission g gate
 * (backend `/api/design/vehicle-acceleration-saturation` — the request
 * never carries a hand-typed capability, Rule #37). N′ + target maneuver
 * are seeded from the SAME `buildRequest()` wire the run button sends
 * (Rule #100/#101) and stay operator-editable (they are engagement
 * tunables, not domain facts — Rule #103 taxonomy).
 *
 * Badge thresholds: `saturationBadge()` (Ch.5 "32 % at 1-σ capability"
 * anchor — Rule #19/#23, no invented thresholds).
 *
 * Honesty (Rule #36): every derived engagement fallback (τ, V_c, t_F)
 * shows its provenance label; blocked states name the reason; the card
 * is ADVISORY (Rule #34) — the 6-DOF run stays authoritative.
 *
 * @req Rule #14 Rule #23 Rule #34 Rule #36 Rule #94 Rule #99 Rule #100
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { Activity, Loader2, RefreshCw } from 'lucide-vue-next'

import { t } from '@/i18n/useI18n'
import type { RunRequest } from '@/api/sim'
import {
  analyzeVehicleSaturation,
  saturationBadge,
  type SaturationBadgeState,
  type VehicleSaturationResponse,
} from '@/api/designStudio'
import { resolveLineagePresetId } from '@/composers/lineage'
import { useVehicleStore } from '@/stores/useVehicleStore'
// §F.canvas — publish the vehicle authority so the Flight Canvas guidance
// chart can draw the |a_cmd|(t) vs n_available band (Rule #23 shared state).
import { useSaturationAuthority } from '@/composables/useSaturationAuthority'

const props = defineProps<{
  /** Closure returning the CURRENT live RunRequest (same builder the run
   * button uses) — N′ + target maneuver are seeded from it. */
  buildRequest: () => RunRequest | null
  catalogReferenceLocked?: boolean
}>()

const G0_SI = 9.80665

const vehicle = useVehicleStore()
const saturationAuthority = useSaturationAuthority()
const presetId = computed(() => resolveLineagePresetId(vehicle.draft))

// ── engagement seeds from the run wire (Rule #100/#101) ────────────────────
function targetManeuverGFromRun(req: RunRequest | null): number {
  const acc =
    req?.target_pose?.acceleration_ned ??
    req?.target_geodetic?.acceleration_ned ??
    null
  if (!acc) return 0
  const mag = Math.hypot(acc[0], acc[1], acc[2])
  return Number.isFinite(mag) ? mag / G0_SI : 0
}

const seeds = computed(() => {
  const req = props.buildRequest()
  return {
    navRatio: req?.guidance_params?.pn_gain ?? 3,
    targetManeuverG: targetManeuverGFromRun(req),
    altitudeM: req?.launch_altitude_m ?? 5000,
  }
})

// operator-editable engagement tunables (seeded once from the wire)
const machInput = ref(0.8)
const navRatioInput = ref(seeds.value.navRatio)
const targetGInput = ref(seeds.value.targetManeuverG)

// re-seed when the operator edits guidance / target upstream
watch(
  () => [seeds.value.navRatio, seeds.value.targetManeuverG],
  ([n, g]) => {
    navRatioInput.value = n
    targetGInput.value = g
  },
)

// ── backend call (debounced, stale-dropped) ────────────────────────────────
const result = shallowRef<VehicleSaturationResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let fetchSeq = 0
let debounceTimer: ReturnType<typeof setTimeout> | null = null

const blockedReason = computed(() => {
  if (!presetId.value) return 'no-catalog-lineage' as const
  return null
})

async function runAnalysis(): Promise<void> {
  const pid = presetId.value
  if (!pid) return
  const seq = ++fetchSeq
  loading.value = true
  error.value = null
  try {
    const r = await analyzeVehicleSaturation({
      preset_id: pid,
      mach: machInput.value,
      altitude_m: seeds.value.altitudeM,
      nav_ratio: navRatioInput.value,
      target_maneuver_g: targetGInput.value,
    })
    if (seq === fetchSeq) {
      result.value = r
      // §F.canvas — share the aero-derived authority with the Flight Canvas
      saturationAuthority.set(r.authority.n_available_g, machInput.value)
    }
  } catch (e: unknown) {
    if (seq !== fetchSeq) return
    const err = e as {
      response?: { data?: { detail?: unknown } }
      message?: string
    }
    const detail = err?.response?.data?.detail
    error.value =
      typeof detail === 'string' ? detail : (err?.message ?? String(e))
    result.value = null
  } finally {
    if (seq === fetchSeq) loading.value = false
  }
}

function requestAnalysis(debounceMs = 350): void {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => void runAnalysis(), debounceMs)
}

watch([machInput, navRatioInput, targetGInput, presetId], () =>
  requestAnalysis(),
)

onMounted(() => {
  if (presetId.value) requestAnalysis(0)
})

onBeforeUnmount(() => {
  if (debounceTimer) clearTimeout(debounceTimer)
})

// ── verdict + derived readouts ──────────────────────────────────────────────
const badge = computed<SaturationBadgeState | null>(() =>
  result.value ? saturationBadge(result.value.saturation.p_saturate) : null,
)

const marginG = computed(() => {
  const r = result.value
  if (!r) return null
  return r.authority.n_available_g - r.saturation.peak_sigma_nl_g
})

const badgeColor = computed(() => {
  if (badge.value === 'fail') return '#dc2626'
  if (badge.value === 'warn') return '#f59e0b'
  return '#22c55e'
})

// ── σ_nL(t) growth chart (inline SVG — no chart dependency) ────────────────
const W = 300
const H = 130
const PAD = { l: 34, r: 8, t: 8, b: 18 }

const chart = computed(() => {
  const r = result.value
  if (!r) return null
  const ts = r.saturation.time_s
  const sig = r.saturation.sigma_nl_g
  if (ts.length < 2 || sig.length !== ts.length) return null
  const nAvail = r.authority.n_available_g
  const x0 = ts[0]
  const x1 = ts[ts.length - 1]
  const xr = x1 - x0 || 1
  const hi = Math.max(nAvail * 1.15, ...sig)
  const sx = (v: number) => PAD.l + ((v - x0) / xr) * (W - PAD.l - PAD.r)
  const sy = (v: number) => H - PAD.b - (v / (hi || 1)) * (H - PAD.t - PAD.b)
  return {
    poly: ts.map((v, i) => `${sx(v).toFixed(1)},${sy(sig[i]).toFixed(1)}`).join(' '),
    availY: sy(nAvail),
    xTicks: [x0, (x0 + x1) / 2, x1].map((v) => ({
      x: sx(v),
      label: `${v.toFixed(0)}s`,
    })),
    yTicks: [0, nAvail, hi].map((v) => ({ y: sy(v), label: v.toFixed(1) })),
  }
})

const fmt = (v: number, digits = 1) => v.toFixed(digits)
const fmtPct = (v: number) => `${(v * 100).toFixed(1)}%`
</script>

<template>
  <section
    class="satur-panel"
    data-rule94-surface="gnc-accel-saturation-card"
    data-testid="gnc-accel-saturation-card"
  >
    <header class="satur-header">
      <div class="satur-header__icon">
        <Activity :size="14" :stroke-width="1.8" aria-hidden="true" />
      </div>
      <div class="satur-header__copy">
        <span class="satur-eyebrow">{{ t('gncSaturation.title') }}</span>
        <p>{{ t('gncSaturation.lead') }}</p>
      </div>
      <button
        type="button"
        class="satur-refresh"
        :disabled="loading || !presetId"
        data-testid="gnc-satur-refresh"
        :title="t('gncSaturation.refresh')"
        @click="requestAnalysis(0)"
      >
        <Loader2 v-if="loading" :size="12" class="satur-spinner" aria-hidden="true" />
        <RefreshCw v-else :size="12" aria-hidden="true" />
      </button>
    </header>

    <!-- Rule #34 provenance — linear covariance model, run is truth -->
    <p class="satur-advisory" data-testid="gnc-satur-advisory">
      {{ t('gncSaturation.advisory') }}
    </p>

    <!-- blocked state (Rule #36 honest absence) -->
    <div
      v-if="blockedReason"
      class="satur-blocked"
      data-testid="gnc-satur-blocked"
    >
      {{ t('gncSaturation.noLineage') }}
    </div>

    <template v-else>
      <!-- engagement tunables (operator commands — Rule #103) -->
      <div class="satur-inputs">
        <label>
          <span>Mach</span>
          <input
            v-model.number="machInput"
            type="number" step="0.1" min="0.1" max="6"
            data-testid="gnc-satur-mach"
          />
        </label>
        <label>
          <span>N′</span>
          <input
            v-model.number="navRatioInput"
            type="number" step="0.5" min="2" max="6"
            data-testid="gnc-satur-nav-ratio"
          />
        </label>
        <label>
          <span>{{ t('gncSaturation.targetG') }}</span>
          <input
            v-model.number="targetGInput"
            type="number" step="0.5" min="0" max="12"
            data-testid="gnc-satur-target-g"
          />
        </label>
      </div>

      <div v-if="error" class="satur-error" data-testid="gnc-satur-error">
        {{ error }}
      </div>

      <template v-else-if="result">
        <!-- verdict -->
        <div
          class="satur-verdict"
          :style="{ borderColor: badgeColor }"
          data-testid="gnc-satur-verdict"
        >
          <span
            class="satur-verdict__badge"
            :style="{ background: badgeColor }"
            data-testid="gnc-satur-badge"
          >{{ badge }}</span>
          <span class="satur-verdict__p">
            P(saturate) = <strong>{{ fmtPct(result.saturation.p_saturate) }}</strong>
          </span>
        </div>

        <!-- readouts -->
        <dl class="satur-readouts">
          <div data-testid="gnc-satur-navail">
            <dt>{{ t('gncSaturation.nAvailable') }}</dt>
            <dd>
              {{ fmt(result.authority.n_available_g) }} g
              <em>({{ result.authority.binding_constraint }})</em>
            </dd>
          </div>
          <div data-testid="gnc-satur-peak">
            <dt>{{ t('gncSaturation.sigmaPeak') }}</dt>
            <dd>{{ fmt(result.saturation.peak_sigma_nl_g) }} g</dd>
          </div>
          <div data-testid="gnc-satur-margin">
            <dt>{{ t('gncSaturation.margin') }}</dt>
            <dd :class="{ 'satur-neg': (marginG ?? 0) < 0 }">
              {{ marginG === null ? '—' : `${fmt(marginG)} g` }}
            </dd>
          </div>
          <div data-testid="gnc-satur-miss">
            <dt>σ_miss</dt>
            <dd>{{ fmt(result.saturation.sigma_miss) }} m</dd>
          </div>
        </dl>

        <!-- authority breakdown (vehicle-derived, Rule #37) -->
        <ul class="satur-authority" data-testid="gnc-satur-authority">
          <li>aero: {{ fmt(result.authority.n_aero_g) }} g</li>
          <li>
            actuator: {{ fmt(result.authority.n_actuator_g) }} g
            (δ_trim {{ fmt(result.authority.trim_deflection_deg) }}° /
            ±{{ fmt(result.authority.delta_max_deg, 0) }}°)
          </li>
          <li v-if="result.authority.mission_g_gate !== null">
            {{ t('gncSaturation.missionGate') }}:
            {{ fmt(result.authority.mission_g_gate) }} g
          </li>
        </ul>

        <!-- σ_nL(t) growth curve vs n_available -->
        <figure v-if="chart" class="satur-chart">
          <figcaption>{{ t('gncSaturation.chartTitle') }}</figcaption>
          <svg :viewBox="`0 0 ${W} ${H}`" role="img" data-testid="gnc-satur-chart">
            <line
              :x1="PAD.l" :x2="W - PAD.r"
              :y1="chart.availY" :y2="chart.availY"
              class="satur-threshold"
            />
            <text :x="W - PAD.r" :y="chart.availY - 3" class="satur-threshold-label" text-anchor="end">
              n_avail
            </text>
            <polyline :points="chart.poly" class="satur-line" />
            <text
              v-for="(tk, i) in chart.xTicks"
              :key="`sx-${i}`"
              :x="tk.x" :y="H - 4" class="satur-tick" text-anchor="middle"
            >{{ tk.label }}</text>
            <text
              v-for="(tk, i) in chart.yTicks"
              :key="`sy-${i}`"
              :x="PAD.l - 4" :y="tk.y + 3" class="satur-tick" text-anchor="end"
            >{{ tk.label }}</text>
          </svg>
        </figure>

        <!-- suggestions at fail (plan §10.5) -->
        <div
          v-if="badge === 'fail'"
          class="satur-suggest"
          data-testid="gnc-satur-suggest"
        >
          <p>{{ t('gncSaturation.failBanner') }}</p>
          <ul>
            <li>{{ t('gncSaturation.suggestNavRatio') }}</li>
            <li>{{ t('gncSaturation.suggestVehicle') }}</li>
            <li>{{ t('gncSaturation.suggestTarget') }}</li>
          </ul>
        </div>

        <!-- derived provenance (Rule #36) -->
        <ul class="satur-derived" data-testid="gnc-satur-derived">
          <li>
            τ = {{ fmt(result.derived.tau_s.value, 2) }} s
            <em>[{{ result.derived.tau_s.source }}]</em>
          </li>
          <li>
            V_c = {{ fmt(result.derived.closing_velocity_mps.value, 0) }} m/s
            <em>[{{ result.derived.closing_velocity_mps.source }}]</em>
          </li>
          <li>
            t_F = {{ fmt(result.derived.flight_time_s.value, 0) }} s
            <em>[{{ result.derived.flight_time_s.source }}]</em>
          </li>
        </ul>

        <p class="satur-source">{{ result.source }}</p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.satur-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 11px;
  color: var(--text-secondary, #94a3b8);
}
.satur-header {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.satur-header__icon {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: color-mix(in srgb, var(--accent, #38bdf8) 14%, transparent);
  color: var(--accent, #38bdf8);
  flex: none;
}
.satur-eyebrow {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--text-primary, #e2e8f0);
}
.satur-header__copy p {
  margin: 2px 0 0;
  font-size: 10.5px;
  line-height: 1.45;
}
.satur-refresh {
  margin-inline-start: auto;
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  border: 1px solid var(--border, #1e293b);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.satur-refresh:disabled {
  opacity: 0.5;
  cursor: default;
}
.satur-spinner {
  animation: satur-spin 0.9s linear infinite;
}
@keyframes satur-spin {
  to { transform: rotate(360deg); }
}
.satur-advisory {
  margin: 0;
  font-size: 10px;
  font-style: italic;
  opacity: 0.8;
}
.satur-blocked,
.satur-error {
  padding: 8px;
  border-radius: 6px;
  border: 1px dashed var(--border, #1e293b);
  font-size: 10.5px;
}
.satur-error {
  border-color: #dc2626;
  color: #fca5a5;
}
.satur-inputs {
  display: flex;
  gap: 8px;
}
.satur-inputs label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 10px;
}
.satur-inputs input {
  width: 64px;
  padding: 2px 4px;
  border-radius: 4px;
  border: 1px solid var(--border, #1e293b);
  background: transparent;
  color: inherit;
  font-size: 11px;
}
.satur-verdict {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid;
}
.satur-verdict__badge {
  padding: 1px 8px;
  border-radius: 999px;
  color: #0b1220;
  font-weight: 700;
  font-size: 10px;
  text-transform: uppercase;
}
.satur-readouts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px 12px;
  margin: 0;
}
.satur-readouts dt {
  font-size: 9.5px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  opacity: 0.7;
}
.satur-readouts dd {
  margin: 0;
  font-weight: 600;
  color: var(--text-primary, #e2e8f0);
}
.satur-neg {
  color: #f87171;
}
.satur-authority,
.satur-derived {
  margin: 0;
  padding-inline-start: 16px;
  font-size: 10px;
  line-height: 1.5;
}
.satur-derived em {
  opacity: 0.65;
  font-style: normal;
}
.satur-chart {
  margin: 0;
}
.satur-chart figcaption {
  font-size: 10px;
  margin-bottom: 2px;
}
.satur-chart svg {
  width: 100%;
  height: auto;
  background: color-mix(in srgb, var(--border, #1e293b) 30%, transparent);
  border-radius: 6px;
}
.satur-line {
  fill: none;
  stroke: var(--accent, #38bdf8);
  stroke-width: 1.5;
}
.satur-threshold {
  stroke: #dc2626;
  stroke-width: 1;
  stroke-dasharray: 4 3;
}
.satur-threshold-label {
  font-size: 8px;
  fill: #dc2626;
}
.satur-tick {
  font-size: 8px;
  fill: currentColor;
  opacity: 0.7;
}
.satur-suggest {
  padding: 8px;
  border-radius: 6px;
  border: 1px solid #dc2626;
  background: color-mix(in srgb, #dc2626 8%, transparent);
}
.satur-suggest p {
  margin: 0 0 4px;
  font-weight: 600;
  color: #fca5a5;
}
.satur-suggest ul {
  margin: 0;
  padding-inline-start: 16px;
}
.satur-source {
  margin: 0;
  font-size: 9.5px;
  opacity: 0.6;
}
</style>
