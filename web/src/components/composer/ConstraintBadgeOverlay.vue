<script setup lang="ts">
/**
 * ConstraintBadgeOverlay — six live constraint badges (N3, SR-UX-045).
 *
 * Sits beside or below the 3D canvas in VehicleWizardLayout.
 * Consumes the useDesignFeedback composable + a family-agnostic badge
 * profile. The six warning colors follow authored rocket data; changing
 * Page 1.0's class label must not change this panel.
 *
 * Range derivation (J-R7.7.5.11 honesty fix):
 *   The Range badge uses per-spec derived L/D when available:
 *     `deriveTacticalRangeM(V_burnout, null, derivedTrimLd)`.
 *   If WASM has not produced L/D yet, it falls back to the cached
 *   rocket mission envelope when present. No branch reads vehicle.family.
 *
 * Burn-time derivation (J-R7.7.5.11 semantic fix):
 *   The Burn time badge consumes the **motor burn duration**
 *   (`designSpec.burn_time_s`, passed by VehicleWizardLayout as the
 *   `burnTimeS` prop), NOT `BallisticResult.flight_time_s` which is
 *   the **total flight** duration (boost + coast + apogee + descent).
 *   For an ATGM with a 0.8 s motor burn but 120 s total flight, the
 *   old wiring read 120 s as "burn time" — a tenfold misread.
 */
import { computed } from 'vue'
import ConstraintBadge, { type TruthContext } from './ConstraintBadge.vue'
import EstimateBadge from './EstimateBadge.vue'
import type { DesignFeedback } from '@/lib/wasm/useDesignFeedback'
import type { StaticMarginResult } from '@/lib/wasm/types'
import type { CanonicalFamily } from '@/types/vehicle_taxonomy.generated'
import type { RocketProperties } from '@/api/rockets'
import { useI18n } from '@/i18n/useI18n'
import {
  getRocketDataBadgeProfile,
  deriveTacticalRangeM,
  type BadgeMetric,
  type BadgeSpec,
} from '@/composers/familyDesignProfile'

const props = defineProps<{
  feedback: DesignFeedback
  /** Resolved catalog-aero or live-WASM result shared with Page 1.9/3-D. */
  staticMarginFull?: StaticMarginResult | null
  finenessRatio?: number | null
  /**
   * Deprecated compatibility prop. Intentionally ignored so this panel
   * depends only on authored rocket data.
   */
  family?: CanonicalFamily | null
  /**
   * Motor burn duration (seconds) from the current `DesignSpec`.
   * Drives the Burn-time badge in the fixed rocket-data profile.
   * Distinct from `BallisticResult.flight_time_s` — see component
   * docstring (J-R7.7.5.11).
   */
  burnTimeS?: number | null
  /**
   * F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) — cached
   * mission envelope from `RocketProperties.mission_envelope`. When
   * supplied, the T/W liftoff badge surfaces
   * `mission_envelope.thrust_to_weight` (peak-thrust 6-DoF truth,
   * 8.046 for Qabthah1 vs design-time 6.6 nominal) and the Range
   * badge surfaces `mission_envelope.max_range_m` (optimal-loft
   * 6-DoF truth, 4.5 km vs design-time 2.9 km ATGM @ 5°), both as
   * per-badge `<TruthContext>` so the operator sees both numbers +
   * the scenario gap that explains the difference. Optional —
   * drafts without a `cloneSource` (custom rocket from scratch)
   * keep the pre-F-5 single-estimate UI.
   */
  missionEnvelope?: RocketProperties['mission_envelope'] | null
  /**
   * GAP-26 — when ≥ 2, surfaces a liftoff-motor disclosure so the
   * operator knows T/W / max-g / burn track the booster, not the
   * terminal stage.
   */
  stageCount?: number
}>()

const { t, isRtl } = useI18n()

// ── Profile lookup ────────────────────────────────────────────────
//
// Fixed six-badge profile. The values feeding these badges are rocket
// geometry / mass / propulsion / aero estimates, not family labels.
const profile = computed<readonly BadgeSpec[]>(() =>
  getRocketDataBadgeProfile(),
)

function badgeLabel(metric: BadgeMetric): string {
  return t(`constraintBadge.labels.${metric}`)
}

// ── Metric resolvers ──────────────────────────────────────────────
//
// Each metric is a tiny `computed` that reaches into either the
// design-feedback composable or a prop. The badge overlay then maps
// the BadgeSpec.metric tag onto the right resolver in `valueFor`.
const smValue = computed(
  () =>
    props.staticMarginFull?.static_margin_calibers ??
    props.feedback.staticMarginFull.value?.static_margin_calibers ??
    null,
)
const twValue = computed(() => props.feedback.twRatioLiftoff.value)
const fineness = computed(() => props.finenessRatio ?? null)
const apogee = computed(() => props.feedback.ballistic.value?.apogee_m ?? null)
const maxQ = computed(() => {
  const v = props.feedback.ballistic.value?.max_q_pa
  return v != null ? v / 1000 : null // Pa → kPa
})
const maxG = computed(() => props.feedback.ballistic.value?.max_g ?? null)
const maxMach = computed(() => props.feedback.ballistic.value?.max_mach ?? null)

// Burn time (J-R7.7.5.11): the motor's burn duration, not the
// trajectory's total flight time. Driven by the `burnTimeS` prop
// (sourced from `DesignSpec.burn_time_s` in VehicleWizardLayout).
//
// Before this fix, the badge read `BallisticResult.flight_time_s`,
// which includes boost + coast + apogee + descent. For an ATGM with
// 0.8 s motor burn but 120 s total flight, the badge displayed 120 s
// — a misleading tenfold over-read.
const burnTime = computed(() => props.burnTimeS ?? null)

// Range derivation (J-R7.7.5.11 honesty fix).
//
// Two family-agnostic paths:
//
//   * Primary: energy-conservation upper bound
//     `V_burnout² × (L/D)_derived / (2 × g)`.
//
//   * Fallback: cached rocket mission envelope range when present.
//
// If neither exists, return null so the badge stays loading instead of
// inventing a warning from a classification label.
//
// Returns kilometres. `null` when the underlying inputs (apogee,
// burnout speed) are not yet populated by the WASM compute.
const rangeKm = computed(() => {
  const v = props.feedback.ballistic.value?.burnout_speed_mps
  const derivedLd = props.feedback.trimLd.value
  const energyRangeM = deriveTacticalRangeM(v, null, derivedLd)
  if (energyRangeM != null) return energyRangeM > 0 ? energyRangeM / 1000 : null
  const envelopeRangeM = props.missionEnvelope?.max_range_m
  return typeof envelopeRangeM === 'number' && Number.isFinite(envelopeRangeM)
    ? envelopeRangeM / 1000
    : null
})

/**
 * Map a `BadgeMetric` tag onto the matching reactive resolver. The
 * lookup is deliberately exhaustive over `BadgeMetric` so adding a
 * new metric forces a TypeScript error here.
 */
function valueFor(metric: BadgeMetric): number | null {
  switch (metric) {
    case 'static_margin':
      return smValue.value
    case 'tw_liftoff':
      return twValue.value
    case 'fineness':
      return fineness.value
    case 'apogee':
      return apogee.value
    case 'range':
      return rangeKm.value
    case 'max_q':
      return maxQ.value
    case 'max_g':
      return maxG.value
    case 'max_mach':
      return maxMach.value
    case 'burn_time':
      return burnTime.value
  }
}

function localizedUnit(unit: string | undefined): string | undefined {
  switch (unit) {
    case 'm':
      return t('common.units.meters')
    case 'km':
      return t('common.units.kilometers')
    case 's':
      return t('common.units.seconds')
    case 'cal':
      return t('common.units.calibers')
    default:
      return unit
  }
}

// ───────────────────────── F-5 truth context resolvers ─────────────────────
//
// For T/W and Range we have a cached 6-DoF mission envelope value
// alongside the design-time WASM estimate. The two numbers use
// different ASSUMPTIONS — both are correct under their own scenario,
// neither is "wrong". The disclosure makes the gap explicit so the
// operator sees both numbers + the scenario label that explains the
// difference (instead of seeing only the estimate in the wizard and
// only the truth in the catalog, never side-by-side).
//
// Other metrics (static_margin, fineness, apogee, max_q, max_g,
// max_mach, burn_time) currently don't have a cached envelope value
// on the rocket record, so they return null and `<ConstraintBadge>`
// falls back to its pre-F-5 tooltip (SR text or undefined).

const twTruthContext = computed<TruthContext | null>(() => {
  const env = props.missionEnvelope
  const truth = env?.thrust_to_weight
  if (truth == null) return null
  return {
    value: truth,
    scenario: t('constraintBadge.peakAtLiftoff'),
    unit: '',
    decimals: 2,
    estimateScenario: t('constraintBadge.nominalThrust'),
    sourceLabel: t('constraintBadge.envelopeSource'),
  }
})

const rangeTruthContext = computed<TruthContext | null>(() => {
  const env = props.missionEnvelope
  const truthM = env?.max_range_m
  if (truthM == null) return null
  // The envelope's optimal-loft angle is published when known, so the
  // tooltip can say "optimal-loft 55°" instead of a generic
  // "envelope value". Falls back to "optimal loft" when the field is
  // absent on legacy mission envelopes.
  //
  // `optimal_range_loft_deg` was added in J-AIR.6 but lives outside
  // the `RocketProperties.mission_envelope` TS shape today (Rule #14
  // boundary covers only the wire fields the wizard's air-launch
  // filter needs). The deg suffix is therefore conditional — we
  // surface it only when the optional field is present.
  const angleDeg = (env as { optimal_range_loft_deg?: number | null } | null)
    ?.optimal_range_loft_deg
  const truthScenario =
    angleDeg != null && Number.isFinite(angleDeg)
      ? t('constraintBadge.optimalLoftAngle', { angle: angleDeg.toFixed(0) })
      : t('constraintBadge.optimalLoft')
  const estimateScenario =
    props.feedback.trimLd.value != null && props.feedback.trimLd.value > 0
      ? t('constraintBadge.geometryDerivedLd')
      : t('constraintBadge.rocketMissionEnvelope')
  return {
    value: truthM / 1000, // metres → km (matches the badge unit)
    scenario: truthScenario,
    unit: localizedUnit('km'),
    decimals: 1,
    estimateScenario,
    sourceLabel: t('constraintBadge.envelopeSource'),
  }
})

function truthContextFor(metric: BadgeMetric): TruthContext | null {
  switch (metric) {
    case 'tw_liftoff':
      return twTruthContext.value
    case 'range':
      return rangeTruthContext.value
    // No cached envelope truth for the other metrics yet — Rule #38
    // honest verdict, return null + the badge stays on its pre-F-5
    // tooltip. New truth sources can be plugged in here as they land
    // in the catalog (Rule #34 promotion path).
    case 'static_margin':
    case 'fineness':
    case 'apogee':
    case 'max_q':
    case 'max_g':
    case 'max_mach':
    case 'burn_time':
      return null
  }
}

// Surface a panel-level summary in the section header `EstimateBadge`
// when AT LEAST one per-metric truth context is available. The
// tooltip then nudges the operator to hover individual badges. When
// no envelope is wired (custom rocket, no cloneSource), the badge
// keeps its legacy generic copy.
const hasAnyTruthContext = computed<boolean>(
  () => twTruthContext.value != null || rangeTruthContext.value != null,
)
const panelEstimateCopy = computed(() => {
  const source = t('constraintBadge.envelopeSource')
  if (!hasAnyTruthContext.value) {
    return t('constraintBadge.panelAdvisory', { source })
  }
  return t('constraintBadge.panelAdvisoryWithHint', {
    source,
    hint: t('constraintBadge.hoverForEnvelopeNumber'),
  })
})
const isMultistage = computed(() => (props.stageCount ?? 1) >= 2)
</script>

<template>
  <div>
    <!--
      Rule #34 (Finding 2 closure) — every badge below paints a red/green/amber
      verdict (ConstraintBadge status band) from a DESIGN-TIME estimate: static
      margin via `static_margin_barrowman` (±15%) and T/W · range · max-Q via
      `ballistic_estimator_3dof` (±5%), both `advisory_only` in
      APPROXIMATION_REGISTRY.yaml. The panel-level EstimateBadge marks the whole
      readout so a green badge is never read as a flight clearance — the 6-DoF
      run is authoritative. The label + badge live here (the registered consumer
      file) so the verdict surface and its estimate marker travel together
      (Rule #23) and the scheduled `check_estimate_labeling.py` gate finds them.
    -->
    <!--
      Density re-balance (J-FIX-WIZARD-DENSITY-BALANCE, 2026-06-08,
      Rule #94 condition #4). The 6 telemetry tiles read as a compressed
      block beside the looser left form column. Lifting the header→grid
      gap (mb-2 → mb-3) + the inter-tile gap (gap-2 → gap-2.5) gives the
      panel internal breathing room that matches the left column's rhythm
      WITHOUT thinning the information density of each tile (Rule #38 —
      the tiles stay compact; only the whitespace between them grows).
    -->
    <div class="mb-3 flex items-center justify-between gap-2">
      <span
        class="text-[10px] text-text-secondary"
        :class="isRtl ? 'font-display tracking-normal' : 'font-mono uppercase tracking-[0.14em]'"
      >
        {{ t('constraintBadge.heading') }}
      </span>
      <!-- F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE): when at least one
           cached envelope value is wired (T/W or Range), the panel
           EstimateBadge gets a richer aria-label / tooltip that points
           the operator at the per-badge tooltips for the truth
           numbers. Pre-F-5 callers (no missionEnvelope prop, no
           cloneSource) keep the generic "the 6-DoF run is
           authoritative" copy byte-for-byte. -->
      <EstimateBadge
        v-if="hasAnyTruthContext"
        :label="t('constraintBadge.designTime')"
        :truth-source="t('constraintBadge.envelopeSource')"
        :truth-scenario="t('constraintBadge.hoverForEnvelopeNumber')"
        :localized-title="panelEstimateCopy"
        :localized-aria-label="panelEstimateCopy"
      />
      <EstimateBadge
        v-else
        :label="t('constraintBadge.designTime')"
        :truth-source="t('constraintBadge.envelopeSource')"
        :localized-title="panelEstimateCopy"
        :localized-aria-label="panelEstimateCopy"
      />
    </div>
    <p
      v-if="isMultistage"
      class="mb-2 font-mono text-[9px] leading-snug text-amber-600/90"
      data-testid="constraint-badge-multistage-hint"
    >
      {{ t('constraintBadge.multistageLiftoffHint') }}
    </p>
    <div class="grid grid-cols-3 gap-2.5" data-testid="constraint-badge-overlay">
      <ConstraintBadge
        v-for="badge in profile"
        :key="badge.metric"
        :label="badgeLabel(badge.metric)"
        :value="valueFor(badge.metric)"
        :unit="localizedUnit(badge.unit)"
        :decimals="badge.decimals"
        :range="badge.range"
        :formula-sr="badge.formulaSr"
        :truth-context="truthContextFor(badge.metric)"
        :data-metric="badge.metric"
      />
    </div>
  </div>
</template>
