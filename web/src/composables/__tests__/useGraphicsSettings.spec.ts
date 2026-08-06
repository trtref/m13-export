/**
 * Vitest unit tests for `useGraphicsSettings` (R-PBR.A4).
 *
 * Covers:
 *   - QUALITY_FEATURES matrix (every preset has a sensible config).
 *   - Persistence to LocalStorage + reload on instantiation.
 *   - autoDetectQuality() fallback when window/WebGL absent (SSR-safe).
 *   - Reactive `features` ref tracks the current quality.
 *
 * We run in plain Node (no jsdom dep) and stub `localStorage` + `window`
 * for the small slice of tests that needs them.
 */
import { readFileSync } from 'node:fs'

import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'

import {
  QUALITY_FEATURES,
  QUALITY_PRESETS,
  _resetGraphicsSettingsForTests,
  autoDetectQuality,
  useGraphicsSettings,
  type GraphicsQuality,
} from '../useGraphicsSettings'

// ---------------------------------------------------------------------------
// Test setup
// ---------------------------------------------------------------------------

/** Tiny in-memory replacement for `localStorage` (Node has no DOM). */
function installFakeLocalStorage(): void {
  const store = new Map<string, string>()
  const fake: Storage = {
    get length() {
      return store.size
    },
    clear: () => store.clear(),
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => {
      store.set(k, String(v))
    },
    removeItem: (k) => {
      store.delete(k)
    },
    key: (i) => Array.from(store.keys())[i] ?? null,
  }
  const g = globalThis as { localStorage?: Storage }
  g.localStorage = fake
}

// Install once before any test runs — module-level singleton in the
// composable already touched `localStorage` at import time, so we
// patch right after to be safe for subsequent calls.
beforeAll(installFakeLocalStorage)

beforeEach(() => {
  _resetGraphicsSettingsForTests()
})

afterEach(() => {
  try {
    localStorage.removeItem('jihad.graphicsQuality.v1')
  } catch {
    /* ignore */
  }
})

describe('useGraphicsSettings — QUALITY_FEATURES matrix', () => {
  it('lists exactly 4 presets in descending capability order', () => {
    expect(QUALITY_PRESETS).toEqual(['ultra', 'high', 'medium', 'low'])
  })

  it.each(QUALITY_PRESETS)('preset %s has a feature row', (q) => {
    const f = QUALITY_FEATURES[q]
    expect(f).toBeDefined()
    expect(typeof f.hdr).toBe('boolean')
    expect(typeof f.bloom).toBe('boolean')
    expect(typeof f.ssao).toBe('boolean')
    expect(typeof f.aces).toBe('boolean')
    expect(typeof f.layeredWebglEffects).toBe('boolean')
    expect(f.maxDpr).toBeGreaterThan(0)
  })

  it('reserves the second full-screen WebGL effects layer for high tiers', () => {
    expect(QUALITY_FEATURES.ultra.layeredWebglEffects).toBe(true)
    expect(QUALITY_FEATURES.high.layeredWebglEffects).toBe(true)
    expect(QUALITY_FEATURES.medium.layeredWebglEffects).toBe(false)
    expect(QUALITY_FEATURES.low.layeredWebglEffects).toBe(false)
  })

  it('SSAO is reserved for ultra only', () => {
    expect(QUALITY_FEATURES.ultra.ssao).toBe(true)
    expect(QUALITY_FEATURES.high.ssao).toBe(false)
    expect(QUALITY_FEATURES.medium.ssao).toBe(false)
    expect(QUALITY_FEATURES.low.ssao).toBe(false)
  })

  it('low disables every post-FX flag', () => {
    const f = QUALITY_FEATURES.low
    expect(f.hdr).toBe(false)
    expect(f.bloom).toBe(false)
    expect(f.ssao).toBe(false)
    expect(f.aces).toBe(false)
  })

  it('quality capability is monotonic', () => {
    // higher tier ⇒ at least as many flags enabled.
    function flagCount(q: GraphicsQuality): number {
      const f = QUALITY_FEATURES[q]
      return Number(f.hdr) + Number(f.bloom) + Number(f.ssao) + Number(f.aces)
    }
    expect(flagCount('ultra')).toBeGreaterThanOrEqual(flagCount('high'))
    expect(flagCount('high')).toBeGreaterThanOrEqual(flagCount('medium'))
    expect(flagCount('medium')).toBeGreaterThanOrEqual(flagCount('low'))
  })
})

describe('useGraphicsSettings — composable', () => {
  it('exposes a reactive quality ref and feature matrix', () => {
    const s = useGraphicsSettings()
    expect(QUALITY_PRESETS).toContain(s.quality.value)
    expect(s.features.value).toEqual(QUALITY_FEATURES[s.quality.value])
  })

  it('setQuality updates both quality and features ref', () => {
    const s = useGraphicsSettings()
    s.setQuality('ultra')
    expect(s.quality.value).toBe('ultra')
    expect(s.features.value).toEqual(QUALITY_FEATURES.ultra)

    s.setQuality('low')
    expect(s.quality.value).toBe('low')
    expect(s.features.value).toEqual(QUALITY_FEATURES.low)
  })

  it('persists the picked quality across calls', () => {
    const a = useGraphicsSettings()
    a.setQuality('high')
    const stored = localStorage.getItem('jihad.graphicsQuality.v1')
    expect(stored).toBe('high')
    // Even without re-instantiation, the module-level singleton remembers.
    const b = useGraphicsSettings()
    expect(b.quality.value).toBe('high')
  })

  it('reset() drops back to the auto-detected default', () => {
    const s = useGraphicsSettings()
    s.setQuality('low')
    s.reset()
    // Auto-detect picks one of the 4 presets.
    expect(QUALITY_PRESETS).toContain(s.quality.value)
  })
})

describe('useGraphicsSettings — autoDetectQuality', () => {
  it('returns one of the documented presets', () => {
    const q = autoDetectQuality()
    expect(QUALITY_PRESETS).toContain(q)
  })

  it('does not throw inside jsdom (no WebGL2 / no GPU)', () => {
    expect(() => autoDetectQuality()).not.toThrow()
  })

  it('releases the detached capability-probe context in production source', () => {
    const source = readFileSync(
      new URL('../useGraphicsSettings.ts', import.meta.url),
      'utf8',
    )
    expect(source).toMatch(
      /getExtension\('WEBGL_lose_context'\)\?\.loseContext\(\)/,
    )
  })
})
