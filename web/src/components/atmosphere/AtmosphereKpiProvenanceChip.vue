<script setup lang="ts">
/**
 * AtmosphereKpiProvenanceChip — J-ENV-MSIS Phase 5C (Stage 4.5 Simulate Review).
 *
 * Appends the KPI bar with an inline provenance chip naming WHICH atmosphere
 * produced the numbers ("Atmosphere: MSIS mid-latitude, F10.7=140, Ap=15", or
 * "US Standard 1976 (ISA)" on a legacy run), plus a `Why?` expander beside the
 * apogee + max-Q KPIs that explains — in plain physics — HOW the atmosphere
 * shaped each figure (Rule #94 operator decision-support). The chip is driven
 * by the LIVE `RunResponse.atmosphere_provenance` echoed by the server, never a
 * re-derived guess (Rule #36 / #88). It self-hides nothing: on a legacy ISA run
 * (`provenance == null`) it still states "US Standard 1976 (ISA)" so the
 * operator always knows the density regime.
 *
 * @req SR-ENV-ATM-MSIS-001 Rule #36 Rule #88 Rule #94
 */
import { computed, ref } from 'vue'
import { HelpCircle, Wind } from 'lucide-vue-next'
import { t } from '@/i18n/useI18n'
import type { AtmosphereProvenanceReport } from '@/api/sim'
import {
  ATMOSPHERE_PROFILE_META,
  atmosphereProfileUsesExactLegacyEvaluator,
  type AtmosphereProfileId,
} from '@/lib/atmosphere/defaults'
import AtmosphereProvenanceRow from './AtmosphereProvenanceRow.vue'

const props = withDefaults(
  defineProps<{
    /** Live provenance echoed by the server; null ⇒ legacy ISA run. */
    provenance?: AtmosphereProvenanceReport | null
    /** Hide the per-KPI `Why?` expanders (chip-only placements). */
    hideWhy?: boolean
  }>(),
  { provenance: null, hideWhy: false },
)

// null provenance ⇒ the run used the legacy 7-point ISA table (bit-exact).
const isIsa = computed(() => {
  const p = props.provenance
  if (p == null) return true
  // The server tags ISA runs with model 'us_std_1976' / validation 'standard_isa'.
  return (
    p.model === 'us_std_1976' ||
    p.physical_validation_level === 'standard_isa' ||
    p.profile_id === 'isa_standard'
  )
})

const isRajLegacy = computed(() => {
  const id = props.provenance?.profile_id as AtmosphereProfileId | undefined
  return id ? atmosphereProfileUsesExactLegacyEvaluator(id) : false
})

// The latitude band label (mirrors ATMOSPHERE_PROFILE_META). Falls back to the
// raw profile id when the server returns an id we have no static meta for.
const bandLabel = computed(() => {
  const id = props.provenance?.profile_id as AtmosphereProfileId | undefined
  const meta = id ? ATMOSPHERE_PROFILE_META[id] : undefined
  if (!meta) return props.provenance?.profile_id ?? ''
  switch (meta.latBand) {
    case 'tropical':
      return t('environmentAtmosphere.bandTropical')
    case 'midlat':
      return t('environmentAtmosphere.bandMidlat')
    case 'polar':
      return t('environmentAtmosphere.bandPolar')
    case 'reference':
      return t('environmentAtmosphere.bandReference')
    default:
      return t('environmentAtmosphere.bandStandard')
  }
})

function fmtNum(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? String(v) : '—'
}

const chipText = computed(() => {
  if (isIsa.value) return t('environmentAtmosphere.kpiChipIsa')
  if (isRajLegacy.value) return t('environmentAtmosphere.kpiChipRajLegacy')
  const p = props.provenance
  return t('environmentAtmosphere.kpiChipMsis', {
    band: bandLabel.value,
    f107: fmtNum(p?.f107),
    ap: fmtNum(p?.ap),
  })
})

// The model phrase spliced into the Why? explanation ("this run used …").
const modelPhrase = computed(() =>
  isIsa.value
    ? t('environmentAtmosphere.whyModelIsa')
    : isRajLegacy.value
      ? t('environmentAtmosphere.whyModelRajLegacy')
      : t('environmentAtmosphere.whyModelMsis'),
)

const sealPrefix = computed(() => {
  const s = props.provenance?.bundle_sha256 ?? props.provenance?.sha256
  return s ? s.slice(0, 8) : null
})

// Which Why? panel is open ('' = none). Only one at a time.
const openWhy = ref<'' | 'apogee' | 'maxq'>('')
function toggleWhy(which: 'apogee' | 'maxq'): void {
  openWhy.value = openWhy.value === which ? '' : which
}
</script>

<template>
  <div class="space-y-2" data-testid="atmosphere-kpi-provenance">
    <!-- Inline chip on the KPI bar. -->
    <div
      class="inline-flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-line/70 bg-graphite-surface/40 px-2.5 py-1"
      :title="t('environmentAtmosphere.kpiChipTitle')"
      data-testid="atmosphere-kpi-chip"
      :data-is-isa="isIsa ? 'true' : 'false'"
    >
      <Wind :size="12" class="shrink-0 text-text-muted" aria-hidden="true" />
      <span class="text-2xs text-text-muted">{{
        t('environmentAtmosphere.kpiChipLabel')
      }}</span>
      <span
        class="font-mono text-2xs text-text-secondary"
        data-testid="atmosphere-kpi-chip-text"
        >{{ chipText }}</span
      >
    </div>

    <!-- Sealed provenance (Rule #88) — reuses the shared row, compact. Only
         meaningful on an MSIS run (ISA has no space weather / seal). -->
    <AtmosphereProvenanceRow
      v-if="!isIsa && provenance"
      compact
      :profile-id="(provenance.profile_id as AtmosphereProfileId)"
      :f107="provenance.f107 ?? null"
      :ap="provenance.ap ?? null"
      :ceiling-m="provenance.alt_max_m ?? null"
      :seal-prefix="sealPrefix"
      :surface-anchor-altitude-m="provenance.surface_anchor_altitude_m ?? null"
      :surface-anchor-temperature-k="provenance.surface_anchor_temperature_K ?? null"
    />

    <!-- Per-KPI Why? affordances (Rule #94). -->
    <div v-if="!hideWhy" class="flex flex-wrap items-center gap-2">
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded border border-line/70 px-1.5 py-0.5 text-3xs text-text-tertiary transition-colors hover:border-accent/50 hover:text-text-secondary"
        data-testid="atmosphere-why-apogee"
        :aria-expanded="openWhy === 'apogee'"
        @click="toggleWhy('apogee')"
      >
        <HelpCircle :size="11" aria-hidden="true" />
        <span>{{ t('environmentAtmosphere.whyLabel') }} · apogee</span>
      </button>
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded border border-line/70 px-1.5 py-0.5 text-3xs text-text-tertiary transition-colors hover:border-accent/50 hover:text-text-secondary"
        data-testid="atmosphere-why-maxq"
        :aria-expanded="openWhy === 'maxq'"
        @click="toggleWhy('maxq')"
      >
        <HelpCircle :size="11" aria-hidden="true" />
        <span>{{ t('environmentAtmosphere.whyLabel') }} · max-Q</span>
      </button>
    </div>

    <!-- Why? explanation panels. -->
    <div
      v-if="!hideWhy && openWhy === 'apogee'"
      class="rounded-md border border-line/70 bg-graphite-surface/30 px-3 py-2 text-2xs leading-relaxed text-text-secondary"
      data-testid="atmosphere-why-apogee-panel"
    >
      <div class="mb-0.5 font-medium text-text-primary">
        {{ t('environmentAtmosphere.whyApogeeTitle') }}
      </div>
      <p>
        {{
          t('environmentAtmosphere.whyApogeeBody', { model: modelPhrase })
        }}
      </p>
    </div>
    <div
      v-if="!hideWhy && openWhy === 'maxq'"
      class="rounded-md border border-line/70 bg-graphite-surface/30 px-3 py-2 text-2xs leading-relaxed text-text-secondary"
      data-testid="atmosphere-why-maxq-panel"
    >
      <div class="mb-0.5 font-medium text-text-primary">
        {{ t('environmentAtmosphere.whyMaxQTitle') }}
      </div>
      <p>
        {{ t('environmentAtmosphere.whyMaxQBody', { model: modelPhrase }) }}
      </p>
    </div>
  </div>
</template>
