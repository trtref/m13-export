<script setup lang="ts">
/**
 * DerivedBadge — Rule #37 (Input-Derived Physics) UI primitive.
 *
 * The counterpart of `EstimateBadge`: where EstimateBadge marks a value as an
 * advisory approximation, DerivedBadge marks a read-only value as COMPUTED from
 * another authored input (not hand-typed), so the operator understands why the
 * field is not directly editable and where the number comes from.
 *
 * Founding use (J-ENV-MSIS Phase 5B): Stage 2.6 surface temperature / pressure
 * are derived from `(atmosphere profile, launch_altitude_m)` — a hand-typed
 * value could contradict the selected climatology (Rule #74 cross-field
 * invariant). The badge reads e.g. «derived · profile @ 0 m» with a tooltip
 * naming the exact source, and an `Override` action (owned by the parent) lets
 * the operator deviate explicitly.
 *
 * Pure presentational + deterministic (Rule #20). The greppable
 * `data-testid="derived-badge"` mirrors EstimateBadge so a future labeling CI
 * gate can find both.
 */
withDefaults(
  defineProps<{
    /** Short noun shown in the pill (default "derived"). */
    label?: string
    /** Human-readable source shown in the tooltip (e.g. "MSIS midlat profile @ 0 m"). */
    source?: string
  }>(),
  {
    label: 'derived',
    source: '',
  },
)
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center gap-1 rounded border border-line bg-graphite-surface/50 px-1.5 py-0.5 font-mono text-3xs text-text-tertiary"
    data-testid="derived-badge"
    :title="
      source
        ? `Derived from ${source} — not hand-typed. Use Override to deviate.`
        : `Derived value — not hand-typed. Use Override to deviate.`
    "
    :aria-label="
      source
        ? `Derived from ${source}. Not hand-typed. Use Override to deviate.`
        : `Derived value. Not hand-typed. Use Override to deviate.`
    "
  >
    <span aria-hidden="true">ƒ</span>
    <span>{{ label }}</span>
  </span>
</template>
