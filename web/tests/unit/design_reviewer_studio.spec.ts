/**
 * J-R7.5.3 — Design Reviewer Studio unit coverage.
 *
 * Mixes (a) source-text contract checks on `DesignReviewerStudioView.vue`
 * + the six tab components (the codebase has no `@vue/test-utils`
 * dependency, so we follow the existing `compliance_dashboard.spec.ts`
 * pattern) with (b) live mocked POSTs through the API client and the
 * Pinia store to assert request/response wiring.
 *
 * Covers — per the J-R7.5.3 acceptance gate — at least the eight
 * required assertions:
 *
 *   1. View ships all six Studio tab ids (the TabBar renders them).
 *   2. The first tab in `DESIGN_TOOL_ORDER` is the default ('hinf').
 *   3. The view dispatches to a different component per tab.
 *   4. Every tab exposes a Compute button + result area data-test.
 *   5. Submit → request body shape matches the schema for ≥ 2 tabs
 *      (H∞ + Word-Length here).
 *   6. Successful response populates the store's `lastJobFor(tool)`.
 *   7. Server `detail` errors surface on the job's `error` field.
 *   8. `resultToJsonBlob` produces a downloadable JSON Blob.
 *
 * The component file is read off disk for the source-text checks so a
 * silent rename / removal of any testid / endpoint trips CI before
 * Playwright ever runs.
 *
 * @req SR-DSN-STEV-UI-001 SR-DSN-STEV-G234-001 SR-DSN-STEV-G6910-001
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '@/api/client'
import {
  DESIGN_TOOL_ORDER,
  DESIGN_TOOL_META,
  defaultHinfRequest,
  defaultWordLengthRequest,
  resultToJsonBlob,
  type HinfResponse,
  type WordLengthResponse,
} from '@/api/designStudio'
import { useDesignStudioStore } from '@/stores/useDesignStudioStore'

// ---------------------------------------------------------------------------
// Source-text helpers
// ---------------------------------------------------------------------------

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

const VIEW_SRC = readSrc('src/views/DesignReviewerStudioView.vue')
const TAB_SRCS: Record<string, string> = {
  hinf: readSrc('src/views/design-studio/HinfWeightsTab.vue'),
  ltr: readSrc('src/views/design-studio/LtrRecoveryTab.vue'),
  word_length: readSrc('src/views/design-studio/WordLengthTab.vue'),
  arx: readSrc('src/views/design-studio/ArxIdentifierTab.vue'),
  truncation: readSrc('src/views/design-studio/BalancedTruncationTab.vue'),
  eig: readSrc('src/views/design-studio/EigenstructureAssignmentTab.vue'),
}

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function fakeHinfResponse(): HinfResponse {
  return {
    state_space: {
      A: [[-10]],
      B: [[1]],
      C: [[99.9]],
      D: [[0.1]],
    },
    h_inf_norm: 100,
    peak_omega: 0.01,
    weight_type: 'low_pass',
  }
}

function fakeWordLengthResponse(): WordLengthResponse {
  return {
    sweep: [
      {
        n_bits: 8,
        range: 1.2,
        lsb: 0.009375,
        peak_error_abs: 0.004,
        rms_error: 0.0025,
        saturation_count: 0,
        sample_count: 64,
      },
    ],
    range: 1.2,
    sample_count: 64,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// 1. Six tabs declared
// ---------------------------------------------------------------------------

describe('DesignReviewerStudioView — tab registry', () => {
  it('declares exactly the six operator-supplied-plant design tools', () => {
    expect(DESIGN_TOOL_ORDER).toHaveLength(6)
    // Each entry has a meta record.
    for (const id of DESIGN_TOOL_ORDER) {
      expect(DESIGN_TOOL_META[id]).toBeDefined()
      expect(DESIGN_TOOL_META[id].endpoint).toMatch(/^\/design\//)
    }
  })

  it('the view imports all six tab components', () => {
    expect(VIEW_SRC).toContain("from './design-studio/HinfWeightsTab.vue'")
    expect(VIEW_SRC).toContain("from './design-studio/LtrRecoveryTab.vue'")
    expect(VIEW_SRC).toContain("from './design-studio/WordLengthTab.vue'")
    expect(VIEW_SRC).toContain("from './design-studio/ArxIdentifierTab.vue'")
    expect(VIEW_SRC).toContain(
      "from './design-studio/BalancedTruncationTab.vue'",
    )
    expect(VIEW_SRC).toContain(
      "from './design-studio/EigenstructureAssignmentTab.vue'",
    )
  })
})

// ---------------------------------------------------------------------------
// 2. Default tab
// ---------------------------------------------------------------------------

describe('DesignReviewerStudioView — default tab', () => {
  it('falls back to the first tool in DESIGN_TOOL_ORDER (hinf)', () => {
    // Vehicle-bound stability and acceleration gates live in GNC Live Lab;
    // the standalone Studio starts with its first synthesis tool.
    expect(DESIGN_TOOL_ORDER[0]).toBe('hinf')
    expect(VIEW_SRC).toContain("return 'hinf'")
    expect(VIEW_SRC).toMatch(/ref<DesignTool>\(_coerceTab\(route\.query\.tab\)\)/)
  })
})

// ---------------------------------------------------------------------------
// 3. Tab dispatch
// ---------------------------------------------------------------------------

describe('DesignReviewerStudioView — per-tab component dispatch', () => {
  it.each([
    ['hinf', 'HinfWeightsTab'],
    ['ltr', 'LtrRecoveryTab'],
    ['word_length', 'WordLengthTab'],
    ['arx', 'ArxIdentifierTab'],
    ['truncation', 'BalancedTruncationTab'],
    ['eig', 'EigenstructureAssignmentTab'],
  ])('routes %s → %s', (tab, component) => {
    // Both the case label and the returned component appear in the
    // switch statement inside `currentComponent`.
    expect(VIEW_SRC).toContain(`case '${tab}':`)
    expect(VIEW_SRC).toContain(`return ${component}`)
  })
})

// ---------------------------------------------------------------------------
// 4. Per-tab Compute button + result + error data-tests
// ---------------------------------------------------------------------------

describe('Tab components — Compute / result / error surface', () => {
  // `testidPrefix` is the kebab-cased form used inside templates (the
  // store keys stay snake_cased — only the testids are hyphenated to
  // match Vue's conventional attribute style).
  const TABS: Array<{ id: string; testidPrefix: string; computeLabels: RegExp }> = [
    { id: 'hinf', testidPrefix: 'hinf', computeLabels: /Synthesi[sz]e/ },
    { id: 'ltr', testidPrefix: 'ltr', computeLabels: /Recover|Design/ },
    { id: 'word_length', testidPrefix: 'word-length', computeLabels: /Analy[sz]e/ },
    { id: 'arx', testidPrefix: 'arx', computeLabels: /Identify|Fit/ },
    { id: 'truncation', testidPrefix: 'truncation', computeLabels: /Reduce|Truncate/ },
    { id: 'eig', testidPrefix: 'eig', computeLabels: /Assign|Compute/ },
  ]

  it.each(TABS)('$id ships submit / result / error testids', ({ id, testidPrefix }) => {
    const src = TAB_SRCS[id]
    expect(src).toContain(`data-test="${testidPrefix}-submit"`)
    expect(src).toContain(`data-test="${testidPrefix}-result"`)
    expect(src).toContain(`data-test="${testidPrefix}-error"`)
    expect(src).toContain(`data-test="${testidPrefix}-export"`)
  })

  it.each(TABS)('$id button text matches the action verb', ({ id, computeLabels }) => {
    expect(TAB_SRCS[id]).toMatch(computeLabels)
  })

  it.each(TABS)('$id calls store.submit with its own tool id', ({ id }) => {
    expect(TAB_SRCS[id]).toContain(`tool: '${id}'`)
  })
})

// ---------------------------------------------------------------------------
// 5 + 6. Request payload shape + success population (via the store + axios spy)
// ---------------------------------------------------------------------------

describe('Store submit — request body wiring', () => {
  it('H∞: posts the default request to /design/hinf/synthesize', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: fakeHinfResponse() } as never)
    const store = useDesignStudioStore()
    const params = defaultHinfRequest()
    await store.submit({ tool: 'hinf', params })

    expect(spy).toHaveBeenCalledTimes(1)
    const [url, body] = spy.mock.calls[0]
    expect(url).toBe('/design/hinf/synthesize')
    expect(body).toMatchObject({
      K_dc: params.K_dc,
      K_inf: params.K_inf,
      omega_c: params.omega_c,
      weight_type: 'low_pass',
      omega_grid_n: params.omega_grid_n,
    })

    const job = store.lastJobFor('hinf')
    expect(job?.status).toBe('completed')
    expect((job?.result as HinfResponse).h_inf_norm).toBe(100)
  })

  it('Word-Length: posts the bit_widths array verbatim', async () => {
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: fakeWordLengthResponse() } as never)
    const store = useDesignStudioStore()
    const params = defaultWordLengthRequest()
    await store.submit({ tool: 'word_length', params })

    expect(spy).toHaveBeenCalledTimes(1)
    const [url, body] = spy.mock.calls[0]
    expect(url).toBe('/design/word-length/analyze')
    expect(body).toMatchObject({
      range: params.range,
      bit_widths: params.bit_widths,
      max_bits: params.max_bits,
    })
    expect(((body as { reference: number[] }).reference).length).toBe(
      params.reference.length,
    )
    const job = store.lastJobFor('word_length')
    expect(job?.status).toBe('completed')
  })
})

// ---------------------------------------------------------------------------
// 7. Error surfacing
// ---------------------------------------------------------------------------

describe('Store submit — error surfacing', () => {
  it("captures the backend's `detail` string on job.error", async () => {
    vi.spyOn(api, 'post').mockRejectedValue({
      response: { data: { detail: 'omega_c must be > 0' } },
    } as never)
    const store = useDesignStudioStore()
    await store.submit({ tool: 'hinf', params: defaultHinfRequest() })
    const job = store.lastJobFor('hinf')
    expect(job?.status).toBe('failed')
    expect(job?.error).toBe('omega_c must be > 0')
    expect(job?.result).toBeNull()
  })

  it('falls back to the Error message when no detail field exists', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('Network down'))
    const store = useDesignStudioStore()
    await store.submit({ tool: 'word_length', params: defaultWordLengthRequest() })
    const job = store.lastJobFor('word_length')
    expect(job?.status).toBe('failed')
    expect(job?.error).toBe('Network down')
  })
})

// ---------------------------------------------------------------------------
// 8. JSON export
// ---------------------------------------------------------------------------

describe('Export to JSON', () => {
  it('resultToJsonBlob returns an application/json Blob round-trippable to the input', async () => {
    const fixture = fakeHinfResponse()
    const blob = resultToJsonBlob(fixture)
    expect(blob.type).toBe('application/json')
    const text = await blob.text()
    expect(JSON.parse(text)).toEqual(fixture)
  })

  it('store.exportResult returns a Blob for a completed job and null otherwise', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({ data: fakeHinfResponse() } as never)
    const store = useDesignStudioStore()
    expect(store.exportResult('does-not-exist')).toBeNull()
    await store.submit({ tool: 'hinf', params: defaultHinfRequest() })
    const job = store.lastJobFor('hinf')
    expect(job).not.toBeNull()
    const blob = store.exportResult(job!.id)
    expect(blob).not.toBeNull()
    expect(blob!.type).toBe('application/json')
  })

  it('every tab triggers a download via a click()ed anchor with revoked object URL', () => {
    for (const id of Object.keys(TAB_SRCS)) {
      const src = TAB_SRCS[id]
      // The export handler uses URL.createObjectURL → click() → revoke;
      // assertion is structural so a refactor that drops the revoke
      // (memory leak) is visible immediately.
      expect(src).toContain('URL.createObjectURL(blob)')
      expect(src).toContain('a.click()')
      expect(src).toContain('URL.revokeObjectURL(url)')
    }
  })
})
