/**
 * R5.14 — `useMissionAwareness` composable.
 *
 * Polls `/api/awareness/recommend` + `/api/awareness/impact` at a
 * configurable cadence given a reactive `MissionContext`. Provides:
 *
 *   - `recommendations` — sorted critical → warning → info
 *   - `impact`          — predicted landing point (or `null` until first
 *                          successful response)
 *   - `dominantSeverity` — the highest severity seen (drives the
 *                          glanceable status bar tone)
 *
 * The composable is **read-only**: it never POSTs commands or mutates
 * server state. The current command-history route is read-only too;
 * operator actions require a separately authorized production surface.
 */
import { computed, onUnmounted, ref, watch, type Ref } from 'vue'

import * as awarenessApi from '../api/awareness'
import type {
  ImpactPrediction,
  MissionContext,
  Recommendation,
  Severity,
} from '../api/awareness'
import { dominantSeverity } from '../api/awareness'

export interface UseMissionAwarenessOptions {
  /** Polling cadence in ms. Default 1000 ms (HUD refresh rate). */
  pollMs?: number
  /** If true (default), call `start()` immediately. */
  autoStart?: boolean
  /**
   * Optional impact-prediction overrides (drag, ref area, etc.) reused
   * across every poll. The state half is taken from `context`.
   */
  impactOverrides?: Partial<
    Omit<awarenessApi.ImpactRequest, 'state' | 'target_pos_ned_m'>
  >
  /** Fixed target the impact predictor reports miss-distance against. */
  target?: awarenessApi.Vector3 | null
}

export interface UseMissionAwareness {
  recommendations: Ref<Recommendation[]>
  impact: Ref<ImpactPrediction | null>
  dominantSeverity: Ref<Severity | null>
  isPolling: Ref<boolean>
  error: Ref<string | null>
  lastUpdatedMs: Ref<number | null>
  start: () => void
  stop: () => void
  refresh: () => Promise<void>
}

export function useMissionAwareness(
  context: Ref<MissionContext | null>,
  options: UseMissionAwarenessOptions = {},
): UseMissionAwareness {
  const {
    pollMs = 1000,
    autoStart = true,
    impactOverrides = {},
    target = null,
  } = options

  const recommendations = ref<Recommendation[]>([])
  const impact = ref<ImpactPrediction | null>(null)
  const isPolling = ref(false)
  const error = ref<string | null>(null)
  const lastUpdatedMs = ref<number | null>(null)

  let timer: ReturnType<typeof setInterval> | null = null

  const dominant = computed(() => dominantSeverity(recommendations.value))

  async function refresh(): Promise<void> {
    const ctx = context.value
    if (ctx === null) return
    try {
      const [recRes, impactRes] = await Promise.all([
        awarenessApi.fetchRecommendations(ctx),
        awarenessApi.fetchImpactPrediction({
          state: ctx.state,
          target_pos_ned_m: target ?? undefined,
          ...impactOverrides,
        }),
      ])
      recommendations.value = recRes.recommendations
      impact.value = impactRes
      lastUpdatedMs.value = Date.now()
      error.value = null
    } catch (err) {
      error.value = (err as Error).message ?? 'awareness poll failed'
    }
  }

  function start(): void {
    if (timer !== null) return
    isPolling.value = true
    void refresh()
    timer = setInterval(refresh, pollMs)
  }

  function stop(): void {
    if (timer === null) return
    clearInterval(timer)
    timer = null
    isPolling.value = false
  }

  // Refresh immediately whenever the caller swaps in a new context.
  watch(
    () => context.value,
    (next) => {
      if (next !== null && timer !== null) void refresh()
    },
    { deep: true },
  )

  if (autoStart) start()
  onUnmounted(() => stop())

  return {
    recommendations,
    impact,
    dominantSeverity: dominant,
    isPolling,
    error,
    lastUpdatedMs,
    start,
    stop,
    refresh,
  }
}
