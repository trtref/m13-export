// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5C -- reusable lifecycle host for the cinematic preview scene.
//
// The renderer-specific scene still lives in Page44Cinema for this slice. This
// composable owns only the browser lifecycle primitives that every future
// PreviewCinematic renderer needs: abortable setup, resize observation, RAF, and
// deterministic teardown.

import { onBeforeUnmount, onMounted, watch } from 'vue'

export interface PreviewCinematicSceneSetupContext {
  canvas: HTMLCanvasElement
  signal: AbortSignal
  observeCanvasParent: () => void
  startFrameLoop: () => void
}

export interface UsePreviewCinematicSceneLifecycleOptions {
  canvas: () => HTMLCanvasElement | null
  setup: (ctx: PreviewCinematicSceneSetupContext) => void | Promise<void>
  frame: (now: number) => void
  resize: () => void
  dispose: () => void
}

export function usePreviewCinematicSceneLifecycle(
  options: UsePreviewCinematicSceneLifecycleOptions,
): void {
  let activeAbort: AbortController | null = null
  let activeCanvas: HTMLCanvasElement | null = null
  let resizeObserver: ResizeObserver | null = null
  let rafId = 0
  let mounted = false
  let stopCanvasWatch: (() => void) | null = null

  function stopFrameLoop(): void {
    if (rafId !== 0) {
      cancelAnimationFrame(rafId)
      rafId = 0
    }
  }

  function runFrame(now: number): void {
    rafId = requestAnimationFrame(runFrame)
    options.frame(now)
  }

  function startFrameLoop(): void {
    stopFrameLoop()
    rafId = requestAnimationFrame(runFrame)
  }

  function stopResizeObserver(): void {
    resizeObserver?.disconnect()
    resizeObserver = null
  }

  function observeCanvasParent(): void {
    stopResizeObserver()
    const parent = options.canvas()?.parentElement
    if (!parent) return
    resizeObserver = new ResizeObserver(options.resize)
    resizeObserver.observe(parent)
  }

  async function setupScene(canvas: HTMLCanvasElement): Promise<void> {
    if (!mounted) return

    const abort = new AbortController()
    activeAbort = abort
    activeCanvas = canvas

    await options.setup({
      canvas,
      signal: abort.signal,
      observeCanvasParent: () => {
        if (activeAbort === abort && !abort.signal.aborted) {
          observeCanvasParent()
        }
      },
      startFrameLoop: () => {
        if (activeAbort === abort && !abort.signal.aborted) {
          startFrameLoop()
        }
      },
    })
  }

  function disposeActiveScene(): void {
    if (activeAbort === null && activeCanvas === null) return
    activeAbort?.abort()
    activeAbort = null
    activeCanvas = null
    stopFrameLoop()
    stopResizeObserver()
    options.dispose()
  }

  function syncCanvas(canvas: HTMLCanvasElement | null): void {
    if (!mounted) return
    if (canvas === activeCanvas) return

    disposeActiveScene()
    if (!canvas) return

    void setupScene(canvas)
  }

  function teardownScene(): void {
    mounted = false
    stopCanvasWatch?.()
    stopCanvasWatch = null
    disposeActiveScene()
  }

  onMounted(() => {
    mounted = true
    // The canvas may be inside a conditional branch. Page 4.4 mounts with
    // no telemetry, auto-runs, then renders the canvas after the run returns.
    // Watching the getter makes late canvas creation and tab-driven teardown
    // first-class instead of requiring a route remount.
    stopCanvasWatch = watch(
      () => options.canvas(),
      syncCanvas,
      { immediate: true, flush: 'post' },
    )
  })

  onBeforeUnmount(teardownScene)
}
