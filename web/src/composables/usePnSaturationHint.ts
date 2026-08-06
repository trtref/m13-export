/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// web/src/composables/usePnSaturationHint.ts
//
// J-R7.CH2.SATURATION-PREVIEW — composable that fetches the Zarchan Ch.2
// PN acceleration-saturation advisory for the Page 3.3 "PN headroom" badge
// AND the Page 4.5 acceptance-bound cross-check.
//
// Reactivity: the consumer passes the wizard inputs as `Ref`s; whenever any
// of them changes, the composable debounces a fresh `POST /api/design/
// pn-saturation-preview`. The 200 ms debounce prevents guidance UI input
// from hammering the backend.
//
// Decision class: ADVISORY ONLY (Rule #34). The consumer MUST render an
// `<EstimateBadge>` next to the values.
//
// @req SR-DSN-PN-SATURATION-001 SR-DSN-PN-SATURATION-002 Rule #20 Rule #34
import { ref, watch, type Ref } from 'vue'
import {
  fetchPnSaturationPreview,
  type PnSaturationRequest,
  type PnSaturationResponse,
} from '@/api/pnSaturation'

export interface PnSaturationInputRefs {
  navRatio: Ref<number>
  accelCapG: Ref<number>
  missileSpeedMps: Ref<number>
  flightTimeS: Ref<number | null>
  headingErrorDeg: Ref<number>
  targetManeuverG: Ref<number>
}

export interface PnSaturationHint {
  result: Ref<PnSaturationResponse | null>
  loading: Ref<boolean>
  error: Ref<PnSaturationError | null>
  refresh: () => Promise<void>
}

export type PnSaturationError =
  | 'inputs_incomplete'
  | 'http_422'
  | 'http_5xx'
  | 'network'

const kDebounceMs = 200
const kG0Mps2 = 9.80665

function isFinitePositive(x: unknown): x is number {
  return typeof x === 'number' && Number.isFinite(x) && x > 0
}

export function usePnSaturationHint(
  inputs: PnSaturationInputRefs,
): PnSaturationHint {
  const result = ref<PnSaturationResponse | null>(null)
  const loading = ref<boolean>(false)
  const error = ref<PnSaturationError | null>(null)

  let timer: ReturnType<typeof setTimeout> | null = null
  let activeToken = 0

  function buildRequest(): PnSaturationRequest | null {
    const navRatio = inputs.navRatio.value
    const cap = inputs.accelCapG.value
    const vM = inputs.missileSpeedMps.value
    const tF = inputs.flightTimeS.value
    const he = inputs.headingErrorDeg.value
    const nT = inputs.targetManeuverG.value
    // Reject obviously-degenerate inputs at the gate so we never bother the
    // server with a request that would 422. The Pydantic + C++ gates remain
    // the authoritative validators.
    if (
      !isFinitePositive(navRatio) || navRatio < 2 ||
      !isFinitePositive(cap) ||
      !isFinitePositive(vM) ||
      !isFinitePositive(tF) ||
      !Number.isFinite(he) ||
      !Number.isFinite(nT) || nT < 0
    ) {
      return null
    }
    return {
      nav_ratio: navRatio,
      accel_cap_g: cap,
      missile_speed_m_s: vM,
      flight_time_s: tF,
      heading_error_deg: Math.abs(he),  // helper takes magnitude
      target_maneuver_g: nT,
      g0_m_s2: kG0Mps2,
    }
  }

  async function doFetch(): Promise<void> {
    const body = buildRequest()
    if (body === null) {
      result.value = null
      error.value = 'inputs_incomplete'
      loading.value = false
      return
    }
    const token = ++activeToken
    loading.value = true
    error.value = null
    try {
      const data = await fetchPnSaturationPreview(body)
      if (token !== activeToken) return
      result.value = data
      error.value = null
    } catch (e: unknown) {
      if (token !== activeToken) return
      const status =
        (e as { response?: { status?: number } }).response?.status
      if (status === 422) error.value = 'http_422'
      else if (typeof status === 'number' && status >= 500) error.value = 'http_5xx'
      else error.value = 'network'
    } finally {
      if (token === activeToken) loading.value = false
    }
  }

  function scheduleFetch(): void {
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      void doFetch()
    }, kDebounceMs)
  }

  watch(
    [
      inputs.navRatio,
      inputs.accelCapG,
      inputs.missileSpeedMps,
      inputs.flightTimeS,
      inputs.headingErrorDeg,
      inputs.targetManeuverG,
    ],
    scheduleFetch,
    { immediate: true },
  )

  return { result, loading, error, refresh: doFetch }
}
