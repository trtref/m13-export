// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5C -- source-level contract for the cinematic scene lifecycle.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, nextTick, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'

import {
  usePreviewCinematicSceneLifecycle,
  type PreviewCinematicSceneSetupContext,
} from '@/components/preview/usePreviewCinematicSceneLifecycle'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicSceneLifecycle.ts'),
  'utf-8',
)

describe('usePreviewCinematicSceneLifecycle', () => {
  it('centralizes Vue mount/unmount ownership for cinematic scenes', () => {
    expect(SRC).toMatch(/import \{ onBeforeUnmount, onMounted, watch \} from 'vue'/)
    expect(SRC).toMatch(/onMounted\(\(\) => \{/)
    expect(SRC).toMatch(/watch\(\s*\(\) => options\.canvas\(\),\s*syncCanvas,/)
    expect(SRC).toMatch(/onBeforeUnmount\(teardownScene\)/)
  })

  it('creates one abortable setup context and passes the real canvas', () => {
    expect(SRC).toMatch(/async function setupScene\(canvas: HTMLCanvasElement\): Promise<void>/)
    expect(SRC).toMatch(/const abort = new AbortController\(\)/)
    expect(SRC).toMatch(/activeAbort = abort/)
    expect(SRC).toMatch(/activeCanvas = canvas/)
    expect(SRC).toMatch(/canvas,\s*\n\s*signal: abort\.signal/)
    expect(SRC).toMatch(/if \(activeAbort === abort && !abort\.signal\.aborted\)/)
  })

  it('owns the RAF loop while renderers only draw one frame', () => {
    expect(SRC).toMatch(/function runFrame\(now: number\): void/)
    expect(SRC).toMatch(/rafId = requestAnimationFrame\(runFrame\)/)
    expect(SRC).toMatch(/options\.frame\(now\)/)
    expect(SRC).toMatch(/cancelAnimationFrame\(rafId\)/)
  })

  it('owns parent resize observation and deterministic teardown', () => {
    expect(SRC).toMatch(/new ResizeObserver\(options\.resize\)/)
    expect(SRC).toMatch(/resizeObserver\.observe\(parent\)/)
    expect(SRC).toMatch(/activeAbort\?\.abort\(\)/)
    expect(SRC).toMatch(/stopFrameLoop\(\)/)
    expect(SRC).toMatch(/stopResizeObserver\(\)/)
    expect(SRC).toMatch(/options\.dispose\(\)/)
  })

  it('sets up when a conditional canvas appears after mount and resets when it remounts', async () => {
    const showCanvas = ref(false)
    const setup = vi.fn(async (_ctx: PreviewCinematicSceneSetupContext) => undefined)
    const frame = vi.fn()
    const resize = vi.fn()
    const dispose = vi.fn()

    const Host = defineComponent({
      setup() {
        const canvasEl = ref<HTMLCanvasElement | null>(null)
        usePreviewCinematicSceneLifecycle({
          canvas: () => canvasEl.value,
          setup,
          frame,
          resize,
          dispose,
        })
        return { canvasEl, showCanvas }
      },
      template: '<div><canvas v-if="showCanvas" ref="canvasEl" /></div>',
    })

    const wrapper = mount(Host)
    await flushPromises()
    expect(setup).not.toHaveBeenCalled()
    expect(dispose).not.toHaveBeenCalled()

    showCanvas.value = true
    await nextTick()
    await flushPromises()
    expect(setup).toHaveBeenCalledTimes(1)
    const firstSetupCall = setup.mock.calls[0]
    expect(firstSetupCall).toBeDefined()
    expect(firstSetupCall![0].canvas).toBeInstanceOf(HTMLCanvasElement)

    showCanvas.value = false
    await nextTick()
    await flushPromises()
    expect(dispose).toHaveBeenCalledTimes(1)

    showCanvas.value = true
    await nextTick()
    await flushPromises()
    expect(setup).toHaveBeenCalledTimes(2)

    wrapper.unmount()
    expect(dispose).toHaveBeenCalledTimes(2)
  })
})
