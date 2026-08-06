/**
 * useIsAirBreathing — Stage 3 propulsion-kind probe (Rule #23 shared helper).
 *
 * Founded 2026-06-04 (J-STAGE3-CONSISTENCY.G9) by extracting the duplicated
 * `isAirBreathing` computed from `Page33Guidance.vue` (autothrottle panel,
 * lines 60-71) so both the autothrottle gate (J-ATH, existing) and the new
 * cruise-altitude gate (G9) read the SAME truth without copy-paste.
 *
 * The probe checks two paths in priority order (mirror of the original
 * Page33Guidance logic — Rule #20 bit-exact preservation):
 *
 *   1. The **draft composer path** — if the operator authored stages on
 *      Stage 1.3, `vehicle.draft.stages[*].propulsion.kind` is the source of
 *      truth (a freshly-designed vehicle the user is iterating on).
 *   2. The **catalog fallback path** — for an unmodified loaded rocket the
 *      draft has no `stages` entries; `rocket.propertiesById[id].propulsion_type`
 *      (the canonical catalog block) is consulted. The preset id resolves via
 *      the same chain Page 3.3 uses (`vehicle.draft.cloneSource`
 *      → `rocket.selectedId` → `rocket.defaultRocketId` → `single_stage_tactical`).
 *
 * "Air-breathing" = any of {`turbofan`, `turbojet`, `ramjet`, `scramjet`} on
 * ANY stage. This matches the backend SoT (`_warnings.py`
 * `_AUTOTHROTTLE_AIR_BREATHING_KINDS`) — both surfaces agree (Rule #14).
 *
 * The composable is REACTIVE: changing the vehicle propulsion on Stage 1.3,
 * cloning a different rocket, or fetching catalog properties live re-evaluates
 * the flag. Callers consume the returned `Ref<boolean>` directly in `v-if`
 * / `disabled` / `:title` bindings — no manual subscription needed.
 *
 * @req SR-CTL-AUTOTHROTTLE-001 SR-GUI-CRUISE-001 Rule #18 Rule #23
 */
import { computed, watchEffect, type Ref } from 'vue'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useRocketStore } from '@/stores/useRocketStore'

// The 4 canonical air-breathing propulsion kinds — mirrors the backend
// `_AUTOTHROTTLE_AIR_BREATHING_KINDS` frozenset in `_warnings.py`. Drift
// between the two would mean the wizard greys out differently than the
// run-path warning fires (Rule #14 cross-language parity).
const AIR_BREATHING_KINDS: readonly string[] = Object.freeze([
  'turbofan',
  'turbojet',
  'ramjet',
  'scramjet',
])

/**
 * Returns a reactive `Ref<boolean>` that is `true` iff the currently-selected
 * vehicle (draft preferred, catalog fallback) carries an air-breathing
 * propulsion on at least one stage.
 *
 * The composable does NOT fetch catalog properties itself — that side effect
 * lives in the consumer (`Page33Guidance.vue` runs `rocket.propertiesFor(id)`
 * in a `watchEffect`). The composable READS from `rocket.propertiesById`
 * which is populated by that fetch; missing-from-catalog ⇒ falls back to
 * draft-only judgment.
 */
export function useIsAirBreathing(): Ref<boolean> {
  const vehicle = useVehicleStore()
  const rocket = useRocketStore()

  // Resolve the preset id the same way Page 3.3 does — the priority chain
  // mirrors `_presetId()` at `Page33Guidance.vue:48-54` so the answer agrees
  // even when the operator has switched the rocket selection.
  //
  // J-FIX-FAMILY-AS-ID (2026-06-04) — Pre-fix the fallback was
  // `'single_stage_tactical'` (a family alias the server understands ONLY as
  // the /api/runs preset, NOT as a rocket id). The watchEffect below would
  // then issue `GET /api/rockets/single_stage_tactical/properties` and earn
  // a silent 404 on every blank-draft mount (Rule #36 fabricated input). The
  // fallback is now `null` — the watchEffect skips the fetch and the
  // draft-only path answers correctly.
  const presetId = computed<string | null>(() =>
    // J-CLONESOURCE-OPT-OUT: operator's library pick is the input to fluid-state heuristic
    vehicle.draft.cloneSource
    ?? rocket.selectedId
    ?? rocket.defaultRocketId
    ?? null,
  )

  // Best-effort catalog fetch — same call Page 3.3 used to make inline. Lives
  // here so any consumer of the composable automatically benefits, without
  // each call site needing to remember the side effect. Errors are swallowed
  // because the draft-only path is the legitimate fallback (Rule #15 — no
  // band-aid: missing catalog ≠ runtime failure; the operator can still
  // author propulsion on Stage 1.3 and the draft path will answer correctly).
  watchEffect(() => {
    const id = presetId.value
    if (!id) return
    void rocket.propertiesFor(id).catch(() => {})
  })

  return computed<boolean>(() => {
    const stages = vehicle.draft.stages ?? []
    for (const s of stages) {
      const k = s.propulsion?.kind ?? null
      if (k && AIR_BREATHING_KINDS.includes(k)) return true
    }
    const id = presetId.value
    if (!id) return false  // no rocket resolved + no draft propulsion ⇒ no air-breathing
    const pt = rocket.propertiesById[id]?.propulsion_type ?? null
    return pt != null && AIR_BREATHING_KINDS.includes(pt)
  })
}

// Re-export the canonical kinds list so a test fixture or another composable
// can verify against the SAME set (Rule #14 parity tooling).
export const AIR_BREATHING_PROPULSION_KINDS = AIR_BREATHING_KINDS
