// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 4 -- shared playback cursor for PreviewMultiView renderers.

import {
  computed,
  onScopeDispose,
  ref,
  toValue,
  watch,
  type MaybeRefOrGetter,
  type Ref,
} from 'vue'

import type { TrajectoryTimeRange } from '@/lib/preview/trajectoryTypes'

export const PREVIEW_PLAY_SPEEDS = [0.25, 0.5, 1, 2, 4] as const
export type PreviewPlaySpeed = (typeof PREVIEW_PLAY_SPEEDS)[number]

export interface PreviewFrameScheduler {
  requestFrame(cb: (timestampMs: number) => void): number
  cancelFrame(handle: number): void
  now(): number
}

export interface PreviewTimeCursorOptions {
  timeRange: MaybeRefOrGetter<TrajectoryTimeRange | null | undefined>
  initialTime_s?: number
  initialSpeed?: number
  scheduler?: PreviewFrameScheduler
  resumeOnRangeExpand?: boolean
}

export interface PreviewTimeCursor {
  currentSimTime: Ref<number>
  isPlaying: Ref<boolean>
  playSpeed: Ref<number>
  timeRange: Readonly<Ref<TrajectoryTimeRange>>
  duration_s: Readonly<Ref<number>>
  progress: Readonly<Ref<number>>
  canPlay: Readonly<Ref<boolean>>
  waitingForRange: Readonly<Ref<boolean>>
  play: () => void
  pause: () => void
  togglePlay: () => void
  reset: () => void
  seek: (t_s: number) => void
  seekFraction: (fraction: number) => void
  setSpeed: (speed: number) => void
  stepBy: (delta_s: number) => void
}

const DEFAULT_RANGE: TrajectoryTimeRange = { start_s: 0, end_s: 0 }

const browserScheduler: PreviewFrameScheduler = {
  requestFrame(cb) {
    return globalThis.requestAnimationFrame(cb)
  },
  cancelFrame(handle) {
    globalThis.cancelAnimationFrame(handle)
  },
  now() {
    return globalThis.performance?.now?.() ?? Date.now()
  },
}

export function usePreviewTimeCursor(
  options: PreviewTimeCursorOptions,
): PreviewTimeCursor {
  const scheduler = options.scheduler ?? browserScheduler
  const resumeOnRangeExpand = options.resumeOnRangeExpand ?? true
  const timeRange = computed(() => normalizeRange(toValue(options.timeRange)))
  const duration_s = computed(() => timeRange.value.end_s - timeRange.value.start_s)
  const canPlay = computed(() => duration_s.value > 0)
  const currentSimTime = ref(
    clampTime(options.initialTime_s ?? timeRange.value.start_s, timeRange.value),
  )
  const isPlaying = ref(false)
  const playSpeed = ref(normalizeSpeed(options.initialSpeed ?? 1))
  const waitingForRange = ref(false)

  let frameHandle: number | null = null
  let lastFrameMs = scheduler.now()

  const progress = computed(() => {
    if (!canPlay.value) return 0
    return clamp01(
      (currentSimTime.value - timeRange.value.start_s) / duration_s.value,
    )
  })

  function scheduleFrame(): void {
    if (!isPlaying.value || frameHandle !== null) return
    frameHandle = scheduler.requestFrame(onFrame)
  }

  function cancelFrame(): void {
    if (frameHandle === null) return
    scheduler.cancelFrame(frameHandle)
    frameHandle = null
  }

  function onFrame(timestampMs: number): void {
    frameHandle = null
    if (!isPlaying.value) return

    const dtMs = Math.max(0, finiteOr(timestampMs - lastFrameMs, 0))
    lastFrameMs = timestampMs
    const next = currentSimTime.value + (dtMs / 1_000) * playSpeed.value
    currentSimTime.value = clampTime(next, timeRange.value)

    if (currentSimTime.value >= timeRange.value.end_s - 1e-9) {
      isPlaying.value = false
      waitingForRange.value = true
      return
    }
    scheduleFrame()
  }

  function play(): void {
    if (!canPlay.value) return
    if (currentSimTime.value >= timeRange.value.end_s - 1e-9) {
      currentSimTime.value = timeRange.value.start_s
    }
    waitingForRange.value = false
    isPlaying.value = true
    lastFrameMs = scheduler.now()
    scheduleFrame()
  }

  function pause(): void {
    isPlaying.value = false
    waitingForRange.value = false
    cancelFrame()
  }

  function togglePlay(): void {
    if (isPlaying.value) pause()
    else play()
  }

  function reset(): void {
    pause()
    currentSimTime.value = timeRange.value.start_s
  }

  function seek(t_s: number): void {
    currentSimTime.value = clampTime(t_s, timeRange.value)
    waitingForRange.value = false
  }

  function seekFraction(fraction: number): void {
    const f = clamp01(finiteOr(fraction, 0))
    seek(timeRange.value.start_s + f * duration_s.value)
  }

  function setSpeed(speed: number): void {
    playSpeed.value = normalizeSpeed(speed)
  }

  function stepBy(delta_s: number): void {
    seek(currentSimTime.value + finiteOr(delta_s, 0))
  }

  watch(timeRange, (next, prev) => {
    const wasWaitingAtOldEnd =
      waitingForRange.value &&
      currentSimTime.value >= prev.end_s - 1e-9 &&
      next.end_s > prev.end_s + 1e-9

    currentSimTime.value = clampTime(currentSimTime.value, next)
    if (!canPlay.value) pause()
    if (resumeOnRangeExpand && wasWaitingAtOldEnd) play()
  })

  onScopeDispose(() => {
    cancelFrame()
  })

  return {
    currentSimTime,
    isPlaying,
    playSpeed,
    timeRange,
    duration_s,
    progress,
    canPlay,
    waitingForRange,
    play,
    pause,
    togglePlay,
    reset,
    seek,
    seekFraction,
    setSpeed,
    stepBy,
  }
}

function normalizeRange(
  range: TrajectoryTimeRange | null | undefined,
): TrajectoryTimeRange {
  if (!range) return DEFAULT_RANGE
  const start = finiteOr(range.start_s, 0)
  const end = finiteOr(range.end_s, start)
  return {
    start_s: start,
    end_s: Math.max(start, end),
  }
}

function clampTime(t_s: number, range: TrajectoryTimeRange): number {
  const t = finiteOr(t_s, range.start_s)
  return Math.min(range.end_s, Math.max(range.start_s, t))
}

function normalizeSpeed(speed: number): number {
  if (!Number.isFinite(speed) || speed <= 0) return 1
  return speed
}

function finiteOr(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback
}

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value))
}
