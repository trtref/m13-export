// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncReviewCard.compile.spec.ts
//
// J-GNC.G2 — "Download compiled config" CTA mount tests.
//
// Closes MOCK_DEBT::ui-orphan-gnc-compileGncConfig: the `compileGncConfig`
// wrapper (POST /api/gnc-config/compile-to-sim) shipped + was wire-tested but
// had no Vue caller (Rule #49 orphan). The legacy mount point the debt named
// (Page37Review.vue) was deleted in the GNC wizard migration — the real
// review/sign surface is now GncReviewCard.vue, which is where this CTA lands
// (sibling to the raw-YAML copy/download).
//
// These mount the card, expand the YAML preview (the button lives in that
// action row) and assert:
//
//   * wire     — the click calls compileGncConfig(gnc.draft) + downloads the
//                `{summary, compiled}` JSON via a Blob + anchor click;
//   * fail-loud — a backend 422 surfaces inline (Rule #13), no crash.
//
// @req Rule #49 · Rule #13 · Rule #38
import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import GncReviewCard from '../GncReviewCard.vue'
import { useGncStore } from '@/stores/useGncStore'

const { compileMock } = vi.hoisted(() => ({ compileMock: vi.fn() }))
vi.mock('@/api/gnc', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/gnc')>()
  return { ...actual, compileGncConfig: compileMock }
})

// Heavy children stubbed (each has its own spec) — keeps this isolated
// to the CTA's own contract.
vi.mock('@/components/ApprovalGate.vue', () => ({
  default: {
    name: 'ApprovalGate',
    props: ['stageId', 'payload', 'pageNumber', 'summary'],
    template: '<div data-stub="approval-gate" />',
  },
}))
vi.mock('@/components/wizard/RecommendedGncCard.vue', () => ({
  default: {
    name: 'RecommendedGncCard',
    template: '<div data-stub="recommended-gnc-card" />',
  },
}))

beforeEach(() => {
  if (typeof localStorage !== 'undefined') localStorage.clear()
  setActivePinia(createPinia())
  vi.clearAllMocks()
})

async function expandYaml(w: ReturnType<typeof mount>): Promise<void> {
  await w.find('[data-action="yaml-expand"]').trigger('click')
}

describe('GncReviewCard — Download compiled config (J-GNC.G2)', () => {
  it('renders the compiled-download CTA in the YAML action row', async () => {
    // onMounted validate() must not hit the network.
    const gnc = useGncStore()
    vi.spyOn(gnc, 'validate').mockResolvedValue(null)
    const w = mount(GncReviewCard)
    await expandYaml(w)
    expect(w.find('[data-action="compiled-download"]').exists()).toBe(true)
  })

  it('compiles the live draft + downloads {summary, compiled} as JSON', async () => {
    const gnc = useGncStore()
    vi.spyOn(gnc, 'validate').mockResolvedValue(null)
    compileMock.mockResolvedValue({
      summary: ['navigation.backend = ekf22'],
      compiled: { 'navigation.backend': 'ekf22' },
    })

    // jsdom lacks URL.createObjectURL / revokeObjectURL — stub both.
    const createObjectURL = vi.fn(() => 'blob:dummy')
    const revokeObjectURL = vi.fn()
    Object.assign(URL, { createObjectURL, revokeObjectURL })

    // Spy on the anchor click so the jsdom navigation no-op is observable.
    const real = document.createElement.bind(document)
    const anchorClick = vi.fn()
    let downloadName = ''
    vi.spyOn(document, 'createElement').mockImplementation((tag: string) => {
      const node = real(tag) as HTMLAnchorElement
      if (tag === 'a') {
        node.click = anchorClick
        Object.defineProperty(node, 'download', {
          set: (v: string) => {
            downloadName = v
          },
          get: () => downloadName,
          configurable: true,
        })
      }
      return node
    })

    const w = mount(GncReviewCard)
    await expandYaml(w)
    await w.find('[data-action="compiled-download"]').trigger('click')
    await new Promise((r) => setTimeout(r, 0))

    expect(compileMock).toHaveBeenCalledTimes(1)
    expect(compileMock).toHaveBeenCalledWith(gnc.draft)
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(anchorClick).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledTimes(1)
    // Filename: gnc-compiled-<slug>-<iso>.json (Rule #38 explicit extension).
    expect(downloadName).toMatch(/^gnc-compiled-.*\.json$/)
    // No error banner on the happy path.
    expect(w.find('[data-state="compile-error"]').exists()).toBe(false)
    vi.restoreAllMocks()
  })

  it('surfaces a backend 422 inline without crashing the card (Rule #13)', async () => {
    const gnc = useGncStore()
    vi.spyOn(gnc, 'validate').mockResolvedValue(null)
    compileMock.mockRejectedValue(
      new Error('navigation.backend is not a runnable id'),
    )

    const w = mount(GncReviewCard)
    await expandYaml(w)
    await w.find('[data-action="compiled-download"]').trigger('click')
    await new Promise((r) => setTimeout(r, 0))

    const banner = w.find('[data-state="compile-error"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('not a runnable id')
  })
})
