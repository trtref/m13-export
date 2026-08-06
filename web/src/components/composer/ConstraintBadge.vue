<script setup lang="ts">
/**
 * ConstraintBadge — single live-feedback badge (N3, SR-UX-045).
 *
 * Renders a compact readout with:
 *   • label (mono)
 *   • numeric value + unit
 *   • status icon (✓ / ⚠ / ✗)
 *   • color zone (green / amber / red border + bg tint)
 *
 * Color is derived from `range`: if value ∈ ok → green, ∈ warn → amber, else red.
 */
import { computed } from 'vue'
import { Check, AlertTriangle, X } from 'lucide-vue-next'
import { useI18n } from '@/i18n/useI18n'

const { t, isRtl } = useI18n()

export interface ConstraintRange {
  // `readonly` so callers can pass tuples that originate from
  // `as const` literals (e.g. the family-aware `BadgeRange` in
  // `composers/familyDesignProfile.ts`). The component never
  // mutates either bound — it only reads them.
  ok: readonly [number, number]
  warn?: readonly [number, number]
}

/**
 * F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) — per-metric
 * truth-source context.
 *
 * When the caller has a cached higher-fidelity number for this metric
 * (typically `mission_envelope.thrust_to_weight` for T/W liftoff or
 * `mission_envelope.max_range_m / 1000` for Range), it passes it here
 * so the badge's tooltip can show BOTH the design-time estimate
 * (rendered as the big number on the card) AND the envelope truth +
 * its scenario label. Pre-F-5 the operator saw two different numbers
 * across two surfaces (wizard 6.6 vs catalog 8.046 for Qabthah1 T/W)
 * with no in-UI link explaining the gap.
 *
 * All fields except `value` + `scenario` are optional. `scenario` is
 * MANDATORY because the disclosure is meaningless without saying WHY
 * the truth differs (peak vs nominal, optimal-loft vs flat-shot).
 */
export interface TruthContext {
  /** The cached higher-fidelity number (e.g. 8.046 for Qabthah1 T/W). */
  value: number
  /**
   * Short noun explaining the truth-source assumption — e.g.
   * `"peak at liftoff"`, `"optimal-loft 55°"`. Operator hovers the
   * badge and reads "envelope (peak at liftoff) ≈ 8.05".
   */
  scenario: string
  /**
   * Display unit override (defaults to the badge's `unit` prop so
   * the truth value renders in the same unit as the estimate).
   */
  unit?: string
  /**
   * Decimal places for the truth value (defaults to the badge's
   * `decimals` prop).
   */
  decimals?: number
  /**
   * Short noun describing what the estimate's scenario is, so the
   * tooltip can render the gap symmetrically — e.g. `"nominal
   * thrust"`, `"ATGM @ 5°"`. When omitted, the tooltip just says
   * "design-time estimate".
   */
  estimateScenario?: string
  /**
   * Short label naming the truth source (defaults to `"6-DoF
   * mission envelope"`). Used in the tooltip + aria-label.
   */
  sourceLabel?: string
}

const props = withDefaults(
  defineProps<{
    label: string
    value: number | null
    unit?: string
    decimals?: number
    range: ConstraintRange
    formulaSr?: string
    /**
     * F-5 — optional per-metric truth context (see `TruthContext`).
     * Renders inside the badge's hover tooltip so the operator sees
     * the higher-fidelity envelope value side-by-side with the
     * design-time estimate.
     */
    truthContext?: TruthContext | null
  }>(),
  { decimals: 2, truthContext: null },
)

type Status = 'ok' | 'warn' | 'error' | 'loading'

const status = computed<Status>(() => {
  if (props.value === null) return 'loading'
  const v = props.value
  const [okMin, okMax] = props.range.ok
  if (v >= okMin && v <= okMax) return 'ok'
  if (props.range.warn) {
    const [wMin, wMax] = props.range.warn
    if (v >= wMin && v <= wMax) return 'warn'
  }
  return 'error'
})

const icon = computed(() => {
  switch (status.value) {
    case 'ok':
      return Check
    case 'warn':
      return AlertTriangle
    case 'error':
      return X
    default:
      return null
  }
})

// Per-status surface treatment. Each card now layers (1) a subtle
// vertical gradient surface, (2) a 1px inset top highlight so the top
// edge catches "light", and (3) a soft outer elevation + a faint
// status-tinted glow so the chips read as raised, premium telemetry
// tiles instead of flat single-tone rectangles (operator feedback
// 2026-06-08: colours felt flat / lacking depth). Status semantics
// (ok / warn / error / loading colour family) are unchanged.
const borderClass = computed(() => {
  switch (status.value) {
    case 'ok':
      return 'border-success/30 bg-gradient-to-b from-success/[0.10] to-success/[0.02] shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_2px_10px_rgba(0,0,0,0.35),0_0_14px_rgba(39,166,68,0.10)]'
    case 'warn':
      return 'border-warning/35 bg-gradient-to-b from-warning/[0.10] to-warning/[0.02] shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_2px_10px_rgba(0,0,0,0.35),0_0_14px_rgba(240,191,0,0.10)]'
    case 'error':
      return 'border-red-500/35 bg-gradient-to-b from-red-500/[0.10] to-red-500/[0.02] shadow-[inset_0_1px_0_rgba(255,255,255,0.06),0_2px_10px_rgba(0,0,0,0.35),0_0_14px_rgba(235,87,87,0.10)]'
    default:
      return 'border-line bg-gradient-to-b from-graphite-elevated/70 to-graphite-surface/30 shadow-[inset_0_1px_0_rgba(255,255,255,0.05),0_2px_10px_rgba(0,0,0,0.30)]'
  }
})

const iconClass = computed(() => {
  switch (status.value) {
    case 'ok':
      return 'text-success'
    case 'warn':
      return 'text-warning'
    case 'error':
      return 'text-red-400'
    default:
      return 'text-text-muted'
  }
})

const formatted = computed(() => {
  if (props.value === null) return '—'
  return props.value.toFixed(props.decimals)
})

// ────────────────────────── F-5 disclosure helpers ──────────────────────────

const truthFormatted = computed<string | null>(() => {
  const tc = props.truthContext
  if (tc == null) return null
  const decimals = tc.decimals ?? props.decimals
  const unit = (tc.unit ?? props.unit ?? '').trim()
  const numStr = tc.value.toFixed(decimals)
  return unit ? `${numStr} ${unit}` : numStr
})

/**
 * Compose the badge's hover title. Three cases:
 *
 *   1. truthContext present + value present → "Design-time {label}
 *      ({estimateScenario}) ≈ X {unit}. {sourceLabel} ({scenario}) ≈
 *      Y {unit}. Both correct under their own assumptions; the
 *      envelope is authoritative for flight clearance."
 *   2. truthContext present + value missing → "Design-time {label}.
 *      {sourceLabel} ({scenario}) ≈ Y {unit} is authoritative." (the
 *      operator sees the truth even when the WASM estimate is still
 *      loading).
 *   3. truthContext absent → legacy "SR: {formulaSr}" tooltip OR
 *      undefined when no SR provided. Byte-identical to pre-F-5.
 */
const titleText = computed<string | undefined>(() => {
  const tc = props.truthContext
  if (tc == null) {
    // Legacy SR tooltip — `SR:` is a technical acronym (Rule #35), the
    // value is a backend SR id; kept literal so the byte-identical
    // `SR: SR-UX-045` contract holds.
    return props.formulaSr ? `SR: ${props.formulaSr}` : undefined
  }
  const source = (tc.sourceLabel ?? t('constraintBadge.envelopeSource')).trim()
  const truthStr = truthFormatted.value as string
  const truthScn = tc.scenario ? ` (${tc.scenario})` : ''
  if (props.value == null) {
    return t('constraintBadge.tooltipTruthOnly', {
      label: props.label,
      source,
      truthScn,
      truthStr,
    })
  }
  const estScn = tc.estimateScenario ? ` (${tc.estimateScenario})` : ''
  const estUnit = (props.unit ?? '').trim()
  const estStr = estUnit ? `${formatted.value} ${estUnit}` : formatted.value
  const srSuffix = props.formulaSr ? ` SR: ${props.formulaSr}.` : ''
  return t('constraintBadge.tooltipBoth', {
    label: props.label,
    estScn,
    estStr,
    source,
    truthScn,
    truthStr,
    srSuffix,
  })
})
</script>

<template>
  <div
    :data-sr="formulaSr"
    :data-status="status"
    :data-has-truth-context="truthContext != null ? 'true' : 'false'"
    class="rounded-lg border px-3 py-2.5 backdrop-blur-[1px] transition-all duration-200"
    :class="borderClass"
    :title="titleText"
  >
    <div
      class="text-[10px] text-text-secondary"
      :class="isRtl ? 'font-display tracking-normal' : 'font-mono uppercase tracking-[0.14em]'"
    >
      {{ label }}
    </div>
 <div class="mt-1.5 flex items-baseline gap-1.5">
 <span class="font-display text-base font-medium tabular-nums text-text-primary [text-shadow:0_1px_3px_rgba(0,0,0,0.5)]">
 {{ formatted }}
 </span>
 <!--
 Unit lift (J-FIX-WIZARD-CONSTRAINT-READABILITY, 2026-06-08).
 10px → 11px to match the truth-line bump below so the badge
 carries a single, consistent secondary-text scale (Rule #22
 maintainability — one cohesive type rhythm beats two
 near-identical micro-sizes). Colour stays `text-muted`
 because the unit appears RIGHT NEXT to a high-contrast 16px
 value, so the operator's gaze never lands on it alone and
 the WCAG floor applies to the pair, not the suffix.
 -->
 <span v-if="unit" class="text-[11px] text-text-tertiary">{{ unit }}</span>
 <component
 :is="icon"
 v-if="icon"
 :size="11"
 :stroke-width="2.5"
 class="ml-auto shrink-0"
 :class="iconClass"
 />
 </div>
 <!--
 F-5: per-metric truth disclosure. Renders below the estimate
 value as a small "≈ envelope X · scenario" line so the
 operator sees BOTH numbers WITHOUT requiring a hover (the
 tooltip stays as the long-form explanation). Only mounts
 when `truthContext` is non-null; pre-F-5 callers keep their
 original 2-line layout.

 Readability bump (J-FIX-WIZARD-CONSTRAINT-READABILITY, 2026-06-08,
 Rule #94 condition #2 + WCAG AA + Rule #88 disclosure proximity):
 - text-[9px] → text-[11px] — 9px was below the readable floor
 on a standard 1080p screen; operator-reported visual eval
 (2026-06-08) flagged "+ envelope 0.49 — peak at liftoff" as
 unreadable without zoom. 11px is still visually subordinate
 to the 16px primary value but legible without leaning in.
 - text-text-muted (#62666d, ~2.9:1 over the card gradient —
 below the AA 4.5:1 floor) → text-text-secondary (#c2c9d8,
 comfortably above AA). Mirrors the same lift already applied
 to the Page 1.1 mission-class summary copy
 (see `Page11MissionClass.vue:581-585`). The actual
 envelope NUMBER + the bullet stay at `text-text-secondary`
 so they retain primary-data prominence on the line.
 - leading-tight (1.25) → leading-snug (1.375) — small text
 reads better with a touch more line-height; matches the
 leading we use for the badge description / hint copy
 elsewhere.
 - mt-0.5 (2 px) → mt-1 (4 px) — adds a hair of breathing
 room so the line reads as a SECOND fact, not a tail on the
 first.
 -->
 <div
 v-if="truthContext != null"
 class="mt-1 text-[11px] leading-snug text-text-secondary"
 :class="isRtl ? 'font-display' : 'font-mono'"
 data-testid="constraint-badge-truth-line"
 >
 <span aria-hidden="true">≈</span> {{ t('constraintBadge.envelopeWord') }}
 <span class="tabular-nums text-text-secondary">{{ truthFormatted }}</span>
 <template v-if="truthContext.scenario">
 · {{ truthContext.scenario }}
 </template>
 </div>
  </div>
</template>
