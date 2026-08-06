// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// J-PMV Phase 5 -- source-level contract for the cinematic preview shell.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import PreviewCinematic from '@/components/preview/PreviewCinematic.vue'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/PreviewCinematic.vue'),
  'utf-8',
)

describe('PreviewCinematic.vue', () => {
  it('owns the cinematic canvas frame and exposes the canvas element', () => {
    expect(SRC).toContain('data-testid="preview-cinematic"')
    expect(SRC).toContain('data-testid="preview-cinematic-canvas"')
    expect(SRC).toContain('ref="canvasEl"')
    expect(SRC).toMatch(/const canvasEl = ref<HTMLCanvasElement \| null>\(null\)/)
    expect(SRC).toMatch(/function getCanvasElement\(\): HTMLCanvasElement \| null/)
    expect(SRC).toMatch(/return canvasEl\.value/)
    expect(SRC).toContain(
      ':data-renderer-active="props.canvasActive ? \'true\' : \'false\'"',
    )
    expect(SRC).toContain('defineExpose({ getCanvasElement })')
  })

  it('keeps renderer-free asset preparation reachable when effects are disabled', async () => {
    const wrapper = mount(PreviewCinematic, {
      props: {
        theater: true,
        expandLabel: 'Expand',
        collapseLabel: 'Collapse',
        canvasActive: false,
      },
    })
    const exposed = wrapper.vm as unknown as {
      getCanvasElement: () => HTMLCanvasElement | null
    }

    expect(
      wrapper.get('[data-testid="preview-cinematic-canvas"]').attributes(
        'data-renderer-active',
      ),
    ).toBe('false')
    expect(exposed.getCanvasElement()).toBeInstanceOf(HTMLCanvasElement)

    await wrapper.setProps({ canvasActive: true })
    expect(exposed.getCanvasElement()).toBeInstanceOf(HTMLCanvasElement)
  })

  it('keeps theater mode as shell state, not scene state', () => {
    expect(SRC).toMatch(/theater: boolean/)
    expect(SRC).toMatch(/toggleable\?: boolean/)
    expect(SRC).toMatch(/toggleable: true/)
    expect(SRC).toContain(':data-theater="props.theater ? \'true\' : \'false\'"')
    expect(SRC).not.toContain('<Teleport')
    expect(SRC).not.toContain('fixed inset-0')
    expect(SRC).not.toContain('h-screen')
    expect(SRC).toContain('absolute inset-0 z-20')
    expect(SRC).toContain('absolute inset-0 z-20 rounded-none border-0 shadow-none')
    expect(SRC).toContain('h-full min-h-0')
    expect(SRC).toMatch(/props\.theater[\s\S]*?'absolute inset-0 z-20/)
    expect(SRC).toMatch(
      /props\.theater \? 'h-full min-h-0' : 'h-\[72vh\] min-h-\[460px\]'/,
    )
  })

  it('owns the lucide theater toggle and emits one shell event', () => {
    expect(SRC).toMatch(/import \{ Maximize2, Minimize2 \} from 'lucide-vue-next'/)
    expect(SRC).toMatch(/\(e: 'toggle-theater'\): void/)
    expect(SRC).toContain('data-action="toggle-theater"')
    expect(SRC).toMatch(/v-if="props\.toggleable"/)
    expect(SRC).toMatch(/@click="emit\('toggle-theater'\)"/)
    expect(SRC).toMatch(/<Minimize2[\s\S]*?v-if="props\.theater"/)
    expect(SRC).toMatch(/<Maximize2[\s\S]*?v-else/)
  })

  it('provides overlay slots for the current Page44 HUD and toolbar', () => {
    expect(SRC).toMatch(/<slot\s*\/>/)
    expect(SRC).toContain('data-testid="preview-cinematic-toolbar"')
    expect(SRC).toMatch(/<slot name="toolbar"\s*\/>/)
  })
})
