/**
 * Bench store (J-R5.0.9) — single source of truth for the R5 bench
 * surface in the UI.
 *
 * Holds:
 *   • The catalogue of registered benches (from `/api/bench/list`).
 *   • Cached recent runs per unit serial.
 *   • The active TwinState (refresh-driven, polled every `pollMs`).
 *   • A `currentUnit` selection consumed by the bench cards / twin view.
 *
 * Per `.windsurfrules` Rule #1 (Backend-First) we never invent state —
 * the backend is the source of truth, this store is a thin cache.
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  type BenchEntry,
  type BenchRunDetail,
  type BenchRunSummary,
  type TwinState,
  getRunDetail,
  getTwinState,
  listBenches,
  listRuns,
} from '@/api/bench'

const DEFAULT_POLL_MS = 2000

export const useBenchStore = defineStore('bench', () => {
  // ---- Catalogue ----------------------------------------------------------
  const benches = ref<BenchEntry[]>([])
  const benchesLoading = ref(false)
  const benchesError = ref<string | null>(null)

  async function refreshBenches() {
    benchesLoading.value = true
    benchesError.value = null
    try {
      benches.value = await listBenches()
    } catch (err) {
      benchesError.value = (err as Error).message ?? String(err)
    } finally {
      benchesLoading.value = false
    }
  }

  // ---- Selection ----------------------------------------------------------
  const currentUnit = ref<string>('TEST-0001')
  const activeBench = ref<string | null>(null)
  function setCurrentUnit(unit: string) {
    currentUnit.value = unit.trim() || 'TEST-0001'
  }
  function setActiveBench(bench: string | null) {
    activeBench.value = bench
  }

  // ---- Run history --------------------------------------------------------
  const runsByUnit = ref<Record<string, BenchRunSummary[]>>({})
  const runDetails = ref<Record<string, BenchRunDetail>>({})

  async function refreshRuns(unitSerial?: string) {
    const unit = unitSerial ?? currentUnit.value
    runsByUnit.value[unit] = await listRuns(unit)
  }

  async function fetchRunDetail(unitSerial: string, runId: string) {
    const key = `${unitSerial}/${runId}`
    runDetails.value[key] = await getRunDetail(unitSerial, runId)
    return runDetails.value[key]
  }

  // ---- Twin state ---------------------------------------------------------
  const twin = ref<TwinState | null>(null)
  const twinError = ref<string | null>(null)
  let pollHandle: ReturnType<typeof setInterval> | null = null
  let pollMs = DEFAULT_POLL_MS

  async function refreshTwin() {
    try {
      twin.value = await getTwinState({
        bench: activeBench.value ?? undefined,
        unitSerial: currentUnit.value,
      })
      twinError.value = null
    } catch (err) {
      twinError.value = (err as Error).message ?? String(err)
    }
  }

  function startTwinPolling(intervalMs: number = DEFAULT_POLL_MS) {
    pollMs = intervalMs
    stopTwinPolling()
    void refreshTwin()
    pollHandle = setInterval(() => void refreshTwin(), pollMs)
  }

  function stopTwinPolling() {
    if (pollHandle) clearInterval(pollHandle)
    pollHandle = null
  }

  // ---- Selectors ----------------------------------------------------------
  const benchById = computed(() => {
    const m = new Map<string, BenchEntry>()
    for (const b of benches.value) m.set(b.id, b)
    return m
  })

  const availableBenches = computed(() =>
    benches.value.filter((b) => b.status === 'available'),
  )

  const plannedBenches = computed(() =>
    benches.value.filter((b) => b.status === 'planned'),
  )

  const latestVerdictByBench = computed(() => {
    const out = new Map<string, BenchRunSummary | null>()
    const runs = runsByUnit.value[currentUnit.value] ?? []
    for (const b of benches.value) out.set(b.id, null)
    for (const r of runs) {
      const prev = out.get(r.bench)
      if (!prev || r.finished_utc > prev.finished_utc) out.set(r.bench, r)
    }
    return out
  })

  return {
    // catalogue
    benches,
    benchesLoading,
    benchesError,
    refreshBenches,
    // selection
    currentUnit,
    activeBench,
    setCurrentUnit,
    setActiveBench,
    // runs
    runsByUnit,
    runDetails,
    refreshRuns,
    fetchRunDetail,
    // twin
    twin,
    twinError,
    refreshTwin,
    startTwinPolling,
    stopTwinPolling,
    // selectors
    benchById,
    availableBenches,
    plannedBenches,
    latestVerdictByBench,
  }
})
