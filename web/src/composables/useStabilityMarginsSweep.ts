/**
 * J-MARGINS-MIGRATE — shared vehicle stability-margins sweep state.
 *
 * Module-singleton composable: the Stage 3 GNC Live-Lab
 * `GncStabilityMarginsCard` DRIVES the sweep (POST
 * /api/design/vehicle-stability-sweep) and the `GncLiveComparisonPanel`
 * GM/PM band READS the same result — one fetch, two consumers
 * (Rule #23 shared state, no duplicate wire).
 *
 * The sweep inputs come from the SAME `buildRequest()` closure the run
 * button uses (Rule #100/#101 — the margins judge exactly the controller
 * wire the run would fly), plus the catalog lineage preset id
 * (`resolveLineagePresetId`) for the vehicle airframe.
 *
 * Provenance: the sweep is a FIXED-ALTITUDE linearised estimate
 * (Rule #34) — the card labels it "advisory"; the 6-DOF run stays
 * authoritative.
 */
import { computed, ref, shallowRef } from 'vue'

import type { RunRequest } from '@/api/sim'
import {
  sweepVehicleStability,
  type StabilitySweepPoint,
  type VehicleStabilitySweepRequest,
  type VehicleStabilitySweepResponse,
} from '@/api/designStudio'

// ── module-singleton state (shared across all consumers) ───────────────────
const result = shallowRef<VehicleStabilitySweepResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
/** JSON fingerprint of the last COMPLETED request — dedupes refreshes. */
const lastRequestKey = ref<string | null>(null)
/** Inputs of the last COMPLETED sweep — the comparison panel reuses them
 * for the post-run trajectory-derived re-sweep (plan E.1 client path). */
const lastInputs = shallowRef<SweepInputs | null>(null)
/** monotonically increasing fetch id — stale responses are dropped */
let fetchSeq = 0
let debounceTimer: ReturnType<typeof setTimeout> | null = null

export interface SweepInputs {
  presetId: string
  controlBackend: string
  controlParams: Record<string, unknown> | null
  altitudeM: number
  /** optional trajectory-derived (mach, altitude) pairs (post-run E.1) */
  flightPoints?: [number, number][] | null
}

/** Extract the sweep inputs from the live run wire + lineage preset.
 * Returns null (with a reason) when the configuration cannot be swept —
 * the card renders the reason instead of a chart (Rule #94). */
export function sweepInputsFromRun(
  run: RunRequest | null,
  presetId: string | null,
): { inputs: SweepInputs | null; reason: string | null } {
  if (!run) return { inputs: null, reason: 'no-run-request' }
  if (!presetId) return { inputs: null, reason: 'no-catalog-lineage' }
  const backend = run.control_backend ?? null
  if (!backend) return { inputs: null, reason: 'no-controller' }
  if (backend === 'passthrough') {
    return { inputs: null, reason: 'passthrough' }
  }
  return {
    inputs: {
      presetId,
      controlBackend: backend,
      controlParams:
        (run.control_params as Record<string, unknown> | null) ?? null,
      altitudeM: run.launch_altitude_m ?? 5000,
    },
    reason: null,
  }
}

function toWireRequest(inputs: SweepInputs): VehicleStabilitySweepRequest {
  return {
    preset_id: inputs.presetId,
    control_backend: inputs.controlBackend,
    control_params: inputs.controlParams,
    flight_points: inputs.flightPoints ?? null,
    altitude_m: inputs.altitudeM,
  }
}

async function fetchNow(inputs: SweepInputs): Promise<void> {
  const req = toWireRequest(inputs)
  const key = JSON.stringify(req)
  if (key === lastRequestKey.value && result.value) return
  const seq = ++fetchSeq
  loading.value = true
  error.value = null
  try {
    const data = await sweepVehicleStability(req)
    if (seq !== fetchSeq) return // stale — a newer sweep superseded us
    result.value = data
    lastRequestKey.value = key
    lastInputs.value = inputs
  } catch (e: unknown) {
    if (seq !== fetchSeq) return
    const err = e as {
      response?: { status?: number; data?: { detail?: unknown } }
      message?: string
    }
    const detail = err?.response?.data?.detail
    error.value =
      typeof detail === 'string'
        ? detail
        : detail
          ? JSON.stringify(detail)
          : (err?.message ?? String(e))
    result.value = null
    lastRequestKey.value = null
  } finally {
    if (seq === fetchSeq) loading.value = false
  }
}

export function useStabilityMarginsSweep() {
  /** Debounced sweep refresh (leading-edge false). The card calls this on
   * mount + whenever the operator's controller knobs change. */
  function requestSweep(inputs: SweepInputs, debounceMs = 300): void {
    if (debounceTimer) clearTimeout(debounceTimer)
    debounceTimer = setTimeout(() => {
      debounceTimer = null
      void fetchNow(inputs)
    }, debounceMs)
  }

  /** Immediate sweep (post-run trajectory-derived path, explicit refresh). */
  async function runSweep(inputs: SweepInputs): Promise<void> {
    if (debounceTimer) {
      clearTimeout(debounceTimer)
      debounceTimer = null
    }
    await fetchNow(inputs)
  }

  function clear(): void {
    if (debounceTimer) {
      clearTimeout(debounceTimer)
      debounceTimer = null
    }
    fetchSeq++
    result.value = null
    error.value = null
    loading.value = false
    lastRequestKey.value = null
    lastInputs.value = null
  }

  const points = computed<StabilitySweepPoint[]>(
    () => result.value?.sweep ?? [],
  )

  return {
    result,
    points,
    loading,
    error,
    lastInputs,
    requestSweep,
    runSweep,
    clear,
  }
}
