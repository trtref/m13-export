<script setup lang="ts">
/**
 * AtmosphereProvenanceRow — J-ENV-MSIS (Rule #88 disclosure proximity).
 *
 * Renders the sealed provenance of the empirical-atmosphere profile a run /
 * KPI used, RIGHT NEXT TO the value it explains (never a detached "provenance"
 * panel elsewhere). Shows: model (US-Std vs NRLMSISE-00), space weather
 * (F10.7 / Ap), operative wind source + ESTIMATE flag, table ceiling, and the SHA-256
 * seal prefix (Rule #67/#68 — the operator sees the artifact is sealed).
 *
 * Pure presentational: it takes the STABLE facts (from ATMOSPHERE_PROFILE_META
 * + the numeric space-weather defaults) plus optional live provenance echoed by
 * the server (RunResponse.atmosphere_provenance). Used by 5A (picker), 5C
 * (Simulate KPIs), 5D (Cinema HUD), 5F (envelope).
 */
import { computed } from 'vue'
import { t } from '@/i18n/useI18n'
import {
  ATMOSPHERE_PROFILE_META,
  atmosphereProfileUsesExactLegacyEvaluator,
  atmosphereProfileUsesSpaceWeather,
  type AtmosphereProfileId,
} from '@/lib/atmosphere/defaults'

const props = withDefaults(
  defineProps<{
    profileId: AtmosphereProfileId
    /** F10.7 solar flux (sfu) — omitted for ISA (no space weather). */
    f107?: number | null
    /** Ap geomagnetic index — omitted for ISA. */
    ap?: number | null
    /** Table ceiling (m) — the MSIS profiles reach 400 km. */
    ceilingM?: number | null
    /** First 8 hex of the CSV SHA-256 seal (Rule #67). */
    sealPrefix?: string | null
    /** Non-zero means operator-authored wind layers override profile wind. */
    manualWindLayerCount?: number
    /** Runtime launch anchor used by the exact Raj-v4 evaluator. */
    surfaceAnchorAltitudeM?: number | null
    /** Sealed temperature applied at the runtime launch anchor. */
    surfaceAnchorTemperatureK?: number | null
    /** Compact single-line variant for tight HUD placements. */
    compact?: boolean
  }>(),
  {
    f107: null,
    ap: null,
    ceilingM: null,
    sealPrefix: null,
    manualWindLayerCount: 0,
    surfaceAnchorAltitudeM: null,
    surfaceAnchorTemperatureK: null,
    compact: false,
  },
)

const meta = computed(() => ATMOSPHERE_PROFILE_META[props.profileId])
const isIsa = computed(() => meta.value.model === 'us_std_1976')
const usesSpaceWeather = computed(() =>
  atmosphereProfileUsesSpaceWeather(props.profileId),
)

const modelLabel = computed(() => {
  if (isIsa.value) return t('environmentAtmosphere.provModelIsa')
  if (atmosphereProfileUsesExactLegacyEvaluator(props.profileId)) {
    return t('environmentAtmosphere.provModelRajLegacy')
  }
  return t('environmentAtmosphere.provModelMsis')
})

const solarText = computed(() => {
  if (!usesSpaceWeather.value) return null
  const f = props.f107
  const a = props.ap
  if (typeof f === 'number' && typeof a === 'number') {
    return `F10.7=${f}, Ap=${a}`
  }
  return null
})

const windText = computed(() => {
  if (props.manualWindLayerCount > 0) {
    return t('environmentAtmosphere.provWindManual', {
      n: props.manualWindLayerCount,
    })
  }
  return t(
    `environmentAtmosphere.wind${meta.value.windModel.charAt(0).toUpperCase()}${meta.value.windModel.slice(1)}`,
  )
})

const ceilingText = computed(() => {
  const c = props.ceilingM
  if (typeof c !== 'number' || !Number.isFinite(c)) return null
  return `${(c / 1000).toFixed(0)} km`
})

const anchorText = computed(() => {
  const altitude = props.surfaceAnchorAltitudeM
  const temperature = props.surfaceAnchorTemperatureK
  if (
    typeof altitude !== 'number' ||
    !Number.isFinite(altitude) ||
    typeof temperature !== 'number' ||
    !Number.isFinite(temperature)
  )
    return null
  return `launch ${altitude.toFixed(3)} m MSL @ ${temperature.toFixed(2)} K`
})
</script>

<template>
  <div
    class="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-3xs text-text-tertiary"
    :class="
      compact
        ? ''
        : 'rounded-md border border-line/70 bg-graphite-surface/30 px-3 py-2'
    "
    data-testid="atmosphere-provenance-row"
    :data-profile-id="profileId"
  >
    <span class="inline-flex items-center gap-1">
      <span class="text-text-muted"
        >{{ t('environmentAtmosphere.provModelLabel') }}:</span
      >
      <span class="text-text-secondary" data-testid="atm-prov-model">{{
        modelLabel
      }}</span>
    </span>
    <span v-if="solarText" class="inline-flex items-center gap-1">
      <span class="text-text-muted"
        >{{ t('environmentAtmosphere.provSolarLabel') }}:</span
      >
      <span class="text-text-secondary" data-testid="atm-prov-solar">{{
        solarText
      }}</span>
    </span>
    <span class="inline-flex items-center gap-1">
      <span class="text-text-muted"
        >{{ t('environmentAtmosphere.provWindLabel') }}:</span
      >
      <span class="text-text-secondary" data-testid="atm-prov-wind">{{
        windText
      }}</span>
      <span
        v-if="meta.windIsEstimate && manualWindLayerCount === 0"
        class="rounded border border-warning/40 px-1 text-warning"
        data-testid="atm-prov-wind-estimate"
        :title="t('environmentAtmosphere.estimateWindWarning')"
        >EST</span
      >
    </span>
    <span v-if="ceilingText" class="inline-flex items-center gap-1">
      <span class="text-text-muted"
        >{{ t('environmentAtmosphere.provCeilingLabel') }}:</span
      >
      <span class="text-text-secondary">{{ ceilingText }}</span>
    </span>
    <span v-if="sealPrefix" class="inline-flex items-center gap-1">
      <span class="text-text-muted"
        >{{ t('environmentAtmosphere.provSealLabel') }}:</span
      >
      <span class="text-text-secondary" data-testid="atm-prov-seal">{{
        sealPrefix
      }}</span>
    </span>
    <span v-if="anchorText" class="inline-flex items-center gap-1">
      <span class="text-text-muted">anchor:</span>
      <span class="text-text-secondary" data-testid="atm-prov-anchor">{{
        anchorText
      }}</span>
    </span>
  </div>
</template>
