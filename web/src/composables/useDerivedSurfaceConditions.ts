// SPDX-License-Identifier: Apache-2.0
// web/src/composables/useDerivedSurfaceConditions.ts
//
// J-ENV-MSIS Phase 5B — derive the launch-site surface temperature + pressure
// from (atmosphere profile, launch_altitude_m) instead of a hand-typed value.
//
// Why derived, not manual (Rule #37 + Rule #74): once Stage 2.6 selects an
// empirical climatology profile (Phase 5A), a hand-typed surface temperature /
// pressure can silently CONTRADICT that profile — the operator could pick a
// polar-winter column yet type 25 °C sea-level, and the run would fly the
// profile's density while the UI claims a different surface state. Deriving both
// from the SAME frozen CSV the run consumes (Phase 4 TabulatedAtmosphere)
// guarantees the cross-field invariant holds by construction. An `Override`
// escape stays available (the sandbox philosophy — everything editable) but
// carries a "may not match the profile" warning.
//
// Reactivity: pass `profileId` + `altitudeM` as Refs; the composable memoises
// the loaded table per profile id (the CSVs are immutable frozen artefacts) and
// re-derives whenever either input changes. On a load failure it surfaces
// `error` and leaves the derived values null so the UI shows an honest "—"
// (Rule #36) rather than a fabricated number.
//
// Determinism (Rule #20): the derivation is a pure interpolation of a static
// table — no wall clock, no RNG — so the same (profile, altitude) → the same
// °C / hPa, matching the C++ / Python consumers node-for-node (Rule #14 parity).
//
// @req SR-ENV-ATM-MSIS-001 Rule #37 Rule #74 Rule #20 Rule #14
import { ref, watch, type Ref } from 'vue'
import {
  loadAtmosphereProfile,
  TabulatedAtmosphere,
} from '@/lib/atmosphere'
import type { AtmosphereProfileId } from '@/lib/atmosphere/defaults'

/** Kelvin → Celsius (the surface-condition UI works in °C). */
const KELVIN_ZERO_C = 273.15
/** Pascal → hectopascal (the surface-pressure UI works in hPa). */
const PA_PER_HPA = 100

export type SurfaceDeriveError = 'load_failed' | 'invalid_inputs'

export interface DerivedSurfaceConditions {
  /** Derived surface temperature (°C), or null until the table loads / on error. */
  surfaceTempC: Ref<number | null>
  /** Derived surface static pressure (hPa), or null. */
  surfacePressureHpa: Ref<number | null>
  /** True while the profile table is being fetched. */
  loading: Ref<boolean>
  /** Last error, or null. */
  error: Ref<SurfaceDeriveError | null>
  /** Force a re-derive (e.g. after a retry). */
  refresh: () => Promise<void>
}

function isFiniteNumber(x: unknown): x is number {
  return typeof x === 'number' && Number.isFinite(x)
}

// Module-level memo: the frozen CSVs never change within a session, so we load
// each profile id at most once and share the parsed table across every page /
// composable instance (Rule #23). Keyed by profile id.
const _tableCache = new Map<string, Promise<TabulatedAtmosphere>>()

/**
 * Load (memoised) the TabulatedAtmosphere for a profile id. Exposed for tests
 * so a fake fetch can seed the cache deterministically.
 */
export function loadProfileTableCached(
  profileId: string,
  fetchImpl?: typeof fetch,
): Promise<TabulatedAtmosphere> {
  const cached = _tableCache.get(profileId)
  if (cached) return cached
  const p = loadAtmosphereProfile(profileId, fetchImpl).catch((e) => {
    // Do not cache a rejection — a transient network error should be retryable.
    _tableCache.delete(profileId)
    throw e
  })
  _tableCache.set(profileId, p)
  return p
}

/** Clear the memo (test isolation only). */
export function _clearProfileTableCache(): void {
  _tableCache.clear()
}

export function useDerivedSurfaceConditions(
  profileId: Ref<AtmosphereProfileId>,
  altitudeM: Ref<number | null>,
  fetchImpl?: typeof fetch,
): DerivedSurfaceConditions {
  const surfaceTempC = ref<number | null>(null)
  const surfacePressureHpa = ref<number | null>(null)
  const loading = ref<boolean>(false)
  const error = ref<SurfaceDeriveError | null>(null)

  let activeToken = 0

  async function doDerive(): Promise<void> {
    const id = profileId.value
    // A missing / non-finite altitude collapses to sea level (0 m) — the launch
    // pad is at MSL when unset; this matches the server default rather than
    // erroring, so a fresh mission still shows a sensible surface state.
    const altM = isFiniteNumber(altitudeM.value) ? altitudeM.value : 0
    const token = ++activeToken
    loading.value = true
    error.value = null
    try {
      const table = await loadProfileTableCached(id, fetchImpl)
      if (token !== activeToken) return // stale — a newer derive superseded us
      const k = table.temperatureK(altM)
      const pa = table.pressurePa(altM)
      if (!Number.isFinite(k) || !Number.isFinite(pa)) {
        error.value = 'invalid_inputs'
        surfaceTempC.value = null
        surfacePressureHpa.value = null
        return
      }
      surfaceTempC.value = k - KELVIN_ZERO_C
      surfacePressureHpa.value = pa / PA_PER_HPA
      error.value = null
    } catch {
      if (token !== activeToken) return
      error.value = 'load_failed'
      // Keep prior values null so the UI shows "—" rather than a stale number.
      surfaceTempC.value = null
      surfacePressureHpa.value = null
    } finally {
      if (token === activeToken) loading.value = false
    }
  }

  watch([profileId, altitudeM], () => void doDerive(), { immediate: true })

  return {
    surfaceTempC,
    surfacePressureHpa,
    loading,
    error,
    refresh: doDerive,
  }
}
