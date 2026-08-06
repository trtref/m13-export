<script setup lang="ts">
/**
 * EstimateBadge — Rule #34 (Approximation Fidelity Contract) UI primitive.
 *
 * Any surface that renders a number / verdict sourced from an
 * `advisory_only` approximation (see `docs/system/APPROXIMATION_REGISTRY.yaml`)
 * must carry this badge so the operator reads the value as a design-time
 * estimate, not an authoritative result. Rule #34 forbids an advisory
 * estimate driving a decision surface (red/green verdict, reject/allow)
 * without rendering it "as estimate advisory only".
 *
 * Founded by the F-2 audit closure: the Max-Q envelope verdict on Page 1.9
 * presented a Safe / Marginal / DANGER decision surface driven by
 * `estimate_ballistic_3dof` (±5%, advisory_only, parity_test: null) with no
 * estimate label. This badge is the canonical, greppable marker the pending
 * CI gate `tools/check_estimate_labeling.py` (J-R7.36.3) targets via
 * `data-testid="estimate-badge"`.
 *
 * ─────────────────────────────────────────────────────────────────────
 * F-5 closure (J-F5.ESTIMATE-VS-ENVELOPE, 2026-06-05) — truth-vs-estimate
 * disclosure
 * ─────────────────────────────────────────────────────────────────────
 *
 * The original badge said "design-time estimate; 6-DoF run is authoritative"
 * but never showed the operator the actual higher-fidelity number. For
 * Qabthah1: the wizard rendered T/W = 6.6 (nominal-thrust, design-time)
 * while the cached `mission_envelope.thrust_to_weight = 8.046` (peak-thrust,
 * 6-DoF truth) sat one folder away with NO link between them. The operator
 * saw the estimate, opened the catalog later, saw a different number, and
 * had to derive the assumption gap themselves.
 *
 * The F-5 fix makes the badge OPTIONALLY carry the cached envelope number
 * + its scenario label + the design-time scenario label, so the tooltip
 * reads:
 *
 *   "Design-time estimate (nominal thrust at liftoff) ≈ 6.6 — 6-DoF
 *    envelope (peak at liftoff) ≈ 8.05. Both correct under their own
 *    assumptions; the envelope is authoritative for flight clearance."
 *
 * All new props are OPTIONAL — existing call sites keep their current
 * tooltip (`"Design-time estimate (±5%) — the 6-DoF simulation run is
 * authoritative."`) byte-for-byte. The disclosure only fires when the
 * caller has a matching cached envelope value AND chooses to surface it.
 *
 * Pattern Reference: `ConstraintBadge` extends the same idea per-metric
 * (each of the 6 design-constraint badges carries its own
 * `truthContext` so the tooltip is metric-specific — see
 * `web/src/components/composer/ConstraintBadge.vue` post-F-5 fix).
 */
import { useI18n } from "@/i18n/useI18n";

const { isRtl } = useI18n();

withDefaults(
  defineProps<{
    /** Short noun shown in the pill (e.g. "estimate", "preview"). */
    label?: string;
    /** Declared error budget (%) from the registry — e.g. 5 renders "±5%". */
    budgetPct?: number | null;
    /** Higher-fidelity source that overrides this estimate at run time. */
    truthSource?: string;
    /** Optional fully-localized tooltip supplied by an i18n-aware caller. */
    localizedTitle?: string;
    /** Optional fully-localized accessible name supplied by the caller. */
    localizedAriaLabel?: string;

    // ────────────────────── F-5 disclosure props ──────────────────────
    // All optional + backward-compatible: when `truthValue` is null/omitted
    // the tooltip falls through to the legacy template.

    /**
     * Cached truth-source value (e.g. `mission_envelope.thrust_to_weight`
     * = 8.046 for Qabthah1). When present, the tooltip surfaces it
     * alongside the design-time estimate so the operator sees both
     * numbers + the scenario gap that explains the difference. Pass
     * `null` to explicitly say "we tried to look it up but the catalog
     * doesn't carry it" — the tooltip then falls back to the generic
     * advisory text rather than fabricating a value.
     */
    truthValue?: number | null;
    /** Display unit for `truthValue` (e.g. `"km"`, `""` for ratios). */
    truthUnit?: string;
    /** Decimal places for `truthValue`. */
    truthDecimals?: number;
    /**
     * Short noun describing the truth-source scenario, e.g.
     * `"peak at liftoff"`, `"optimal-loft 55°"`. Tells the operator WHY
     * the truth value differs from the estimate.
     */
    truthScenario?: string;

    /**
     * Optional design-time estimate value rendered in the tooltip
     * (e.g. `6.6` for Qabthah1 T/W). When set together with
     * `truthValue`, the tooltip shows BOTH numbers side-by-side.
     */
    estimateValue?: number | null;
    /** Display unit for `estimateValue`. */
    estimateUnit?: string;
    /** Decimal places for `estimateValue`. */
    estimateDecimals?: number;
    /**
     * Short noun describing the design-time scenario, e.g.
     * `"nominal thrust"`, `"ATGM @ 5°"`. Pairs with `truthScenario`.
     */
    estimateScenario?: string;
  }>(),
  {
    label: "estimate",
    budgetPct: null,
    truthSource: "6-DoF simulation",
    localizedTitle: "",
    localizedAriaLabel: "",
    truthValue: null,
    truthUnit: "",
    truthDecimals: 1,
    truthScenario: "",
    estimateValue: null,
    estimateUnit: "",
    estimateDecimals: 1,
    estimateScenario: "",
  },
);
</script>

<script lang="ts">
// ─────────────────────────────────────────────────────────────────────
// Tooltip builders — exported so tests + callers can mirror the exact
// strings without re-reading the template. Pure functions (Rule #20
// determinism + Rule #23 reusability).
// ─────────────────────────────────────────────────────────────────────

export interface EstimateBadgeTooltipArgs {
  label: string;
  budgetPct: number | null;
  truthSource: string;
  truthValue: number | null;
  truthUnit: string;
  truthDecimals: number;
  truthScenario: string;
  estimateValue: number | null;
  estimateUnit: string;
  estimateDecimals: number;
  estimateScenario: string;
}

/**
 * Format one number-with-unit chunk for the tooltip text. Returns just
 * the number string (e.g. `"8.05"`) when `unit` is empty (ratios like
 * T/W are dimensionless), else `"8.05 unit"`.
 */
function _formatValueUnit(
  value: number,
  unit: string,
  decimals: number,
): string {
  const fixed = value.toFixed(decimals);
  return unit ? `${fixed} ${unit}` : fixed;
}

export function buildEstimateBadgeTitle(
  args: EstimateBadgeTooltipArgs,
): string {
  const budget = args.budgetPct != null ? ` (±${args.budgetPct}%)` : "";
  // Legacy template when we have no truth value to disclose.
  // When a caller supplies `truthScenario` WITHOUT a numeric
  // `truthValue` (e.g. the panel-level ConstraintBadgeOverlay badge
  // nudging the operator to per-badge tooltips), we surface that
  // scenario string as a trailing nudge clause rather than dropping
  // it silently — the disclosure is still useful even when the
  // panel itself doesn't own a scalar.
  if (args.truthValue == null) {
    const base = `Design-time ${args.label}${budget} — the ${args.truthSource} run is authoritative.`;
    if (args.truthScenario) {
      return `${base} (${args.truthScenario}).`;
    }
    return base;
  }
  const truthChunk = _formatValueUnit(
    args.truthValue,
    args.truthUnit,
    args.truthDecimals,
  );
  const truthScn = args.truthScenario ? ` (${args.truthScenario})` : "";
  // Estimate value is optional — when present, surface both numbers.
  if (args.estimateValue != null) {
    const estChunk = _formatValueUnit(
      args.estimateValue,
      args.estimateUnit,
      args.estimateDecimals,
    );
    const estScn = args.estimateScenario ? ` (${args.estimateScenario})` : "";
    return (
      `Design-time ${args.label}${budget}${estScn} ≈ ${estChunk}. ` +
      `${args.truthSource}${truthScn} ≈ ${truthChunk}. ` +
      `Both correct under their own assumptions; the ${args.truthSource} ` +
      `value is authoritative for flight clearance.`
    );
  }
  // Truth-only fallback (no estimate scalar passed by caller).
  return (
    `Design-time ${args.label}${budget} — the ${args.truthSource}${truthScn} ` +
    `value ≈ ${truthChunk} is authoritative.`
  );
}

export function buildEstimateBadgeAriaLabel(
  args: EstimateBadgeTooltipArgs,
): string {
  const budget =
    args.budgetPct != null ? ` plus or minus ${args.budgetPct} percent` : "";
  if (args.truthValue == null) {
    const base =
      `Design-time ${args.label}${budget}. ` +
      `The ${args.truthSource} run is authoritative.`;
    // Same nudge-suffix path as the title builder — keep aria + title
    // in lock-step so screen-reader operators get the same hint.
    if (args.truthScenario) {
      return `${base} ${args.truthScenario}.`;
    }
    return base;
  }
  const truthChunk = _formatValueUnit(
    args.truthValue,
    args.truthUnit,
    args.truthDecimals,
  );
  const truthScn = args.truthScenario ? `, ${args.truthScenario},` : "";
  if (args.estimateValue != null) {
    const estChunk = _formatValueUnit(
      args.estimateValue,
      args.estimateUnit,
      args.estimateDecimals,
    );
    const estScn = args.estimateScenario ? `, ${args.estimateScenario},` : "";
    return (
      `Design-time ${args.label}${budget}${estScn} approximately ${estChunk}. ` +
      `${args.truthSource}${truthScn} approximately ${truthChunk}. ` +
      `The ${args.truthSource} value is authoritative for flight clearance.`
    );
  }
  return (
    `Design-time ${args.label}${budget}. ` +
    `The ${args.truthSource}${truthScn} value approximately ${truthChunk} ` +
    `is authoritative.`
  );
}
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center gap-1 rounded border border-line bg-graphite-surface/50 px-1.5 py-0.5 text-3xs text-text-tertiary"
    :class="isRtl ? 'font-display' : 'font-mono'"
    data-testid="estimate-badge"
    :data-has-truth-value="truthValue != null ? 'true' : 'false'"
    :title="
      localizedTitle ||
      buildEstimateBadgeTitle({
        label,
        budgetPct,
        truthSource,
        truthValue,
        truthUnit,
        truthDecimals,
        truthScenario,
        estimateValue,
        estimateUnit,
        estimateDecimals,
        estimateScenario,
      })
    "
    :aria-label="
      localizedAriaLabel ||
      buildEstimateBadgeAriaLabel({
        label,
        budgetPct,
        truthSource,
        truthValue,
        truthUnit,
        truthDecimals,
        truthScenario,
        estimateValue,
        estimateUnit,
        estimateDecimals,
        estimateScenario,
      })
    "
  >
    <span aria-hidden="true">≈</span>
    <span
      >{{ label
      }}<template v-if="budgetPct != null"> ±{{ budgetPct }}%</template></span
    >
  </span>
</template>
