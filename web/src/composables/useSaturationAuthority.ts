/**
 * J-MARGINS-MIGRATE §F.canvas — shared fin-authority acceleration limit.
 *
 * Module-singleton: the Stage 3 `GncAccelSaturationCard` WRITES the
 * vehicle's available lateral acceleration (`n_available_g`, from
 * POST /api/design/vehicle-acceleration-saturation — aero-derived, never
 * hand-typed, Rule #37) and the `GncLiveComparisonPanel` guidance chart
 * READS it to draw the `|a_cmd|(t)` vs authority band (plan §10.7):
 * one fetch, two consumers (Rule #23 — same pattern as
 * `useStabilityMarginsSweep`).
 *
 * Provenance (Rule #34/#36): the authority is a DESIGN-TIME estimate at
 * the card's analysis Mach/altitude — the band is advisory; the 6-DOF
 * run (fin saturation flags on the wire) stays authoritative.
 */
import { ref, shallowRef } from 'vue'

/** Available lateral acceleration in g (n_max_achievable_g). */
const nAvailableG = shallowRef<number | null>(null)
/** Mach the authority was computed at (display provenance). */
const authorityMach = ref<number | null>(null)

export function useSaturationAuthority() {
  function set(nG: number, mach: number): void {
    if (!Number.isFinite(nG) || nG <= 0) return
    nAvailableG.value = nG
    authorityMach.value = Number.isFinite(mach) ? mach : null
  }

  function clear(): void {
    nAvailableG.value = null
    authorityMach.value = null
  }

  return { nAvailableG, authorityMach, set, clear }
}
