/**
 * R5.14.5 — Unit tests for the MIL-STD-2525C symbology catalogue.
 *
 * These pin the public surface of `milsymbol-catalog.ts`:
 *
 *   • every catalogue SIDC is well-formed per `milsymbol.isValid()`.
 *   • `renderSymbolDataUri()` produces a PNG data URI with finite size.
 *   • the renderer is memoised — repeat calls don't re-instantiate
 *     `Symbol` (we observe cache size to verify).
 *   • invalid SIDCs return `null` (cockpit must not crash on a typo).
 *
 * Pure JS — no Cesium / no DOM beyond JSDOM's canvas shim.
 *
 * @req SR-UX-051 SR-UX-055
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import {
  DEFAULT_SYMBOL_SIZE,
  SIDC_LAUNCH,
  SIDC_PREDICTED_IMPACT,
  SIDC_ROCKET,
  SIDC_TARGET_HOSTILE,
  SIDC_TARGET_NEUTRAL,
  SYMBOL_CATALOG,
  _cacheSize,
  _clearSymbolCache,
  isValidSidc,
  renderSymbolDataUri,
} from '../milsymbol-catalog'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

beforeEach(() => {
  _clearSymbolCache()
})

afterEach(() => {
  _clearSymbolCache()
})

// ---------------------------------------------------------------------------
// Catalogue invariants
// ---------------------------------------------------------------------------

describe('milsymbol-catalog — SIDC table', () => {
  it('exposes one entry per cockpit entity kind', () => {
    expect(Object.keys(SYMBOL_CATALOG).sort()).toEqual([
      'launch',
      'predicted_impact',
      'rocket',
      'target_hostile',
      'target_neutral',
    ])
  })

  it.each([
    ['rocket',           SIDC_ROCKET],
    ['launch',           SIDC_LAUNCH],
    ['target_hostile',   SIDC_TARGET_HOSTILE],
    ['target_neutral',   SIDC_TARGET_NEUTRAL],
    ['predicted_impact', SIDC_PREDICTED_IMPACT],
  ])('catalogue.%s wires the documented SIDC %s', (kind, sidc) => {
    expect(SYMBOL_CATALOG[kind as keyof typeof SYMBOL_CATALOG].sidc).toBe(sidc)
  })

  it('SIDC_PREDICTED_IMPACT carries the anticipated status modifier', () => {
    // Position 4 in the SIDC encodes status: 'A' = Anticipated / Planned.
    expect(SIDC_PREDICTED_IMPACT[3]).toBe('A')
  })

  it.each([
    ['rocket',           SIDC_ROCKET],
    ['launch',           SIDC_LAUNCH],
    ['target_hostile',   SIDC_TARGET_HOSTILE],
    ['target_neutral',   SIDC_TARGET_NEUTRAL],
    ['predicted_impact', SIDC_PREDICTED_IMPACT],
  ])('catalogue.%s SIDC is 15 chars (MIL-STD-2525C)', (_kind, sidc) => {
    expect(sidc).toHaveLength(15)
  })

  it('every catalogue SIDC passes milsymbol.isValid()', () => {
    for (const entry of Object.values(SYMBOL_CATALOG)) {
      expect(isValidSidc(entry.sidc)).toBe(true)
    }
  })
})

// ---------------------------------------------------------------------------
// Renderer
// ---------------------------------------------------------------------------

describe('milsymbol-catalog — renderSymbolDataUri', () => {
  it('returns a PNG data URI with finite dimensions for each catalogue SIDC', () => {
    for (const entry of Object.values(SYMBOL_CATALOG)) {
      const out = renderSymbolDataUri(entry.sidc)
      expect(out).not.toBeNull()
      // milsymbol returns SVG-XML data URIs (smaller + scalable); we accept
      // either MIME so a future upstream switch to PNG wouldn't break us.
      expect(
        out!.dataUri.startsWith('data:image/svg+xml')
          || out!.dataUri.startsWith('data:image/png'),
      ).toBe(true)
      expect(out!.width).toBeGreaterThan(0)
      expect(out!.height).toBeGreaterThan(0)
    }
  })

  it('returns null for a malformed SIDC (cockpit must not crash)', () => {
    expect(renderSymbolDataUri('NOTASIDC')).toBeNull()
    expect(renderSymbolDataUri('')).toBeNull()
  })

  it('memoises by (sidc, size) — second call hits the cache', () => {
    expect(_cacheSize()).toBe(0)
    renderSymbolDataUri(SIDC_ROCKET)
    expect(_cacheSize()).toBe(1)
    renderSymbolDataUri(SIDC_ROCKET)        // same params → no growth
    expect(_cacheSize()).toBe(1)
    renderSymbolDataUri(SIDC_ROCKET, 48)    // different size → new entry
    expect(_cacheSize()).toBe(2)
    renderSymbolDataUri(SIDC_LAUNCH)        // different SIDC → new entry
    expect(_cacheSize()).toBe(3)
  })

  it('returns the same data URI on repeated calls (deterministic)', () => {
    const a = renderSymbolDataUri(SIDC_ROCKET)
    const b = renderSymbolDataUri(SIDC_ROCKET)
    expect(a).not.toBeNull()
    expect(b).not.toBeNull()
    expect(a!.dataUri).toBe(b!.dataUri)
    expect(a!.width).toBe(b!.width)
    expect(a!.height).toBe(b!.height)
  })

  it('honours an explicit size argument', () => {
    const small = renderSymbolDataUri(SIDC_ROCKET, 16)
    const large = renderSymbolDataUri(SIDC_ROCKET, 64)
    expect(small).not.toBeNull()
    expect(large).not.toBeNull()
    // Bigger size → bigger rendered icon (axes scale linearly with `size`).
    expect(large!.width).toBeGreaterThan(small!.width)
    expect(large!.height).toBeGreaterThan(small!.height)
  })

  it('uses DEFAULT_SYMBOL_SIZE when no size is given', () => {
    const a = renderSymbolDataUri(SIDC_ROCKET)
    const b = renderSymbolDataUri(SIDC_ROCKET, DEFAULT_SYMBOL_SIZE)
    expect(a).not.toBeNull()
    expect(b).not.toBeNull()
    expect(a!.dataUri).toBe(b!.dataUri)
  })
})

// ---------------------------------------------------------------------------
// isValidSidc — defensive guard
// ---------------------------------------------------------------------------

describe('milsymbol-catalog — isValidSidc', () => {
  it('returns true for well-formed catalogue codes', () => {
    expect(isValidSidc(SIDC_ROCKET)).toBe(true)
    expect(isValidSidc(SIDC_LAUNCH)).toBe(true)
  })

  it('returns false (not throws) for garbage input', () => {
    expect(isValidSidc('')).toBe(false)
    expect(isValidSidc('XYZ')).toBe(false)
  })
})
