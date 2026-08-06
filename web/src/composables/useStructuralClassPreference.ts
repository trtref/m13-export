// SPDX-License-Identifier: Apache-2.0
//
// useStructuralClassPreference — durable client-side store for the Max-Q
// envelope structural class picker (Page 1.9 Review).
//
// F-3 closure (Rule #16). The structural class is a DESIGN-TIME advisory
// threshold for the Max-Q envelope verdict (F-2 already labels that verdict
// as an estimate). It is NOT a flight parameter — the simulator never
// consumes it — so it deliberately stays out of the signed vehicle artifact
// and the backend `VehicleDraft` schema (no API-boundary crossing, so Rule
// #14 / the run-reachability registry do not apply).
//
// Pre-fix the picker was a page-local `ref`, so the operator's choice
// silently reset to `Sounding` on every navigation away and back — a
// confusing UX for an advisory verdict that visibly changed with no
// operator action. Persisting it to `localStorage` makes the choice durable
// across navigation and reload without polluting the artifact.
//
// Future direction: the eventual home is the Page 1.2 frame schema, derived
// from wall material + thickness (Rule #18 derive-cache-verify), at which
// point this composable retires. Until that schema migration lands, this is
// the honest, durable, artifact-free representation.
//
// @req SR-DSN-Q-ENVELOPE-001 Rule #16
import { computed, type WritableComputedRef } from 'vue'
import { useLocalStorage } from '@vueuse/core'
import { StructuralClass } from '@/lib/wasm/types'
import { STRUCTURAL_CLASSES } from '@/composers/qEnvelope'

/** Single source of truth for the persistence key (greppable, testable). */
export const STRUCTURAL_CLASS_STORAGE_KEY =
  'jihad.review.qenvelope.structuralClass'

/**
 * Reactive, localStorage-backed structural class with an out-of-range guard.
 *
 * A corrupted or stale persisted value (e.g. a future enum reorder, or a
 * hand-edited `localStorage`) clamps back to `Sounding` rather than feeding
 * an invalid enum into the C++ `evaluate_q_envelope` binding (Rule #13
 * fail-safe — never pass garbage across the WASM boundary).
 */
export function useStructuralClassPreference(): WritableComputedRef<StructuralClass> {
  // `flush: 'sync'` persists the choice to localStorage the instant the
  // operator changes it, so a component unmount / immediate navigation can
  // never lose the write (the default 'pre' flush defers to the next tick).
  const raw = useLocalStorage<StructuralClass>(
    STRUCTURAL_CLASS_STORAGE_KEY,
    StructuralClass.Sounding,
    { flush: 'sync' },
  )
  return computed<StructuralClass>({
    get: () =>
      STRUCTURAL_CLASSES.includes(raw.value as StructuralClass)
        ? (raw.value as StructuralClass)
        : StructuralClass.Sounding,
    set: (value) => {
      raw.value = value
    },
  })
}
