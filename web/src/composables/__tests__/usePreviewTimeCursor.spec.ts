// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 4 -- deterministic tests for the shared Preview time cursor.

import { describe, expect, it } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'

import {
  usePreviewTimeCursor,
  type PreviewFrameScheduler,
  type PreviewTimeCursor,
} from '@/composables/usePreviewTimeCursor'
import type { TrajectoryTimeRange } from '@/lib/preview/trajectoryTypes'

class ManualFrameScheduler implements PreviewFrameScheduler {
  private callbacks = new Map<number, (timestampMs: number) => void>()
  private nextHandle = 1
  nowMs = 0

  requestFrame(cb: (timestampMs: number) => void): number {
    const handle = this.nextHandle++
    this.callbacks.set(handle, cb)
    return handle
  }

  cancelFrame(handle: number): void {
    this.callbacks.delete(handle)
  }

  now(): number {
    return this.nowMs
  }

  pendingFrames(): number {
    return this.callbacks.size
  }

  advance(ms: number): void {
    this.nowMs += ms
    const pending = [...this.callbacks.values()]
    this.callbacks.clear()
    pending.forEach((cb) => cb(this.nowMs))
  }
}

function withCursor<T>(
  cursorFactory: () => PreviewTimeCursor,
  run: (cursor: PreviewTimeCursor) => T,
): T {
  const scope = effectScope()
  let cursor: PreviewTimeCursor | null = null
  scope.run(() => {
    cursor = cursorFactory()
  })
  if (cursor === null) throw new Error('cursor factory did not run')
  const result = run(cursor)
  if (isPromiseLike(result)) {
    return result.finally(() => scope.stop()) as T
  }
  scope.stop()
  return result
}

function isPromiseLike<T>(value: T | Promise<T>): value is Promise<T> {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as { finally?: unknown }).finally === 'function'
  )
}

describe('usePreviewTimeCursor', () => {
  it('clamps seek values to the source time range and exposes progress', () => {
    const scheduler = new ManualFrameScheduler()
    withCursor(
      () => usePreviewTimeCursor({
        timeRange: { start_s: 2, end_s: 12 },
        initialTime_s: -10,
        scheduler,
      }),
      (cursor) => {
        expect(cursor.currentSimTime.value).toBe(2)
        expect(cursor.duration_s.value).toBe(10)
        expect(cursor.progress.value).toBe(0)

        cursor.seek(7)
        expect(cursor.currentSimTime.value).toBe(7)
        expect(cursor.progress.value).toBe(0.5)

        cursor.seek(Number.POSITIVE_INFINITY)
        expect(cursor.currentSimTime.value).toBe(2)

        cursor.seekFraction(0.25)
        expect(cursor.currentSimTime.value).toBe(4.5)

        cursor.seekFraction(2)
        expect(cursor.currentSimTime.value).toBe(12)
      },
    )
  })

  it('advances on requestAnimationFrame time with the selected play speed', () => {
    const scheduler = new ManualFrameScheduler()
    withCursor(
      () => usePreviewTimeCursor({
        timeRange: { start_s: 0, end_s: 10 },
        scheduler,
      }),
      (cursor) => {
        cursor.play()
        expect(cursor.isPlaying.value).toBe(true)
        expect(scheduler.pendingFrames()).toBe(1)

        scheduler.advance(500)
        expect(cursor.currentSimTime.value).toBeCloseTo(0.5)
        expect(scheduler.pendingFrames()).toBe(1)

        cursor.setSpeed(4)
        scheduler.advance(250)
        expect(cursor.currentSimTime.value).toBeCloseTo(1.5)
      },
    )
  })

  it('pauses cleanly and cancels the queued frame', () => {
    const scheduler = new ManualFrameScheduler()
    withCursor(
      () => usePreviewTimeCursor({
        timeRange: { start_s: 0, end_s: 10 },
        scheduler,
      }),
      (cursor) => {
        cursor.play()
        expect(scheduler.pendingFrames()).toBe(1)
        cursor.pause()
        expect(cursor.isPlaying.value).toBe(false)
        expect(scheduler.pendingFrames()).toBe(0)

        scheduler.advance(1_000)
        expect(cursor.currentSimTime.value).toBe(0)
      },
    )
  })

  it('stops at the end and togglePlay restarts from the beginning', () => {
    const scheduler = new ManualFrameScheduler()
    withCursor(
      () => usePreviewTimeCursor({
        timeRange: { start_s: 0, end_s: 1 },
        scheduler,
      }),
      (cursor) => {
        cursor.play()
        scheduler.advance(1_500)

        expect(cursor.currentSimTime.value).toBe(1)
        expect(cursor.isPlaying.value).toBe(false)
        expect(cursor.waitingForRange.value).toBe(true)
        expect(scheduler.pendingFrames()).toBe(0)

        cursor.togglePlay()
        expect(cursor.currentSimTime.value).toBe(0)
        expect(cursor.isPlaying.value).toBe(true)
      },
    )
  })

  it('normalizes invalid ranges and speeds without leaking playback', async () => {
    const scheduler = new ManualFrameScheduler()
    const range = ref<TrajectoryTimeRange>({ start_s: 0, end_s: 10 })
    await withCursor(
      () => usePreviewTimeCursor({
        timeRange: range,
        initialSpeed: Number.NaN,
        scheduler,
      }),
      async (cursor) => {
        expect(cursor.playSpeed.value).toBe(1)
        cursor.setSpeed(-2)
        expect(cursor.playSpeed.value).toBe(1)

        cursor.play()
        cursor.seek(8)
        range.value = { start_s: 4, end_s: 3 }
        await nextTick()

        expect(cursor.timeRange.value).toEqual({ start_s: 4, end_s: 4 })
        expect(cursor.currentSimTime.value).toBe(4)
        expect(cursor.canPlay.value).toBe(false)
        expect(cursor.isPlaying.value).toBe(false)
        expect(scheduler.pendingFrames()).toBe(0)
      },
    )
  })

  it('resumes automatically when a live source extends after hitting maxT', async () => {
    const scheduler = new ManualFrameScheduler()
    const range = ref<TrajectoryTimeRange>({ start_s: 0, end_s: 1 })
    await withCursor(
      () => usePreviewTimeCursor({
        timeRange: range,
        scheduler,
      }),
      async (cursor) => {
        cursor.play()
        scheduler.advance(1_000)
        expect(cursor.currentSimTime.value).toBe(1)
        expect(cursor.isPlaying.value).toBe(false)
        expect(cursor.waitingForRange.value).toBe(true)

        range.value = { start_s: 0, end_s: 2 }
        await nextTick()
        expect(cursor.isPlaying.value).toBe(true)
        expect(cursor.waitingForRange.value).toBe(false)

        scheduler.advance(500)
        expect(cursor.currentSimTime.value).toBeCloseTo(1.5)
      },
    )
  })
})
