/**
 * R5.14.5 — MIL-STD-2525C symbology catalogue + memoised renderer.
 *
 * Provides:
 *
 *  • `SIDC` table — the 15-character symbol identifiers used by JIHAD's
 *    Mission Awareness layer (rocket, launch site, target, predicted
 *    impact, no-fly polygons).
 *
 *  • `renderSymbolDataUri(sidc, size?)` — memoised wrapper around
 *    `milsymbol.Symbol(...).toDataURL()`. The Cesium overlay calls this
 *    once per (sidc, size) pair; subsequent calls in the live loop hit
 *    the cache (HUD frame budget: zero allocations after the first
 *    paint).
 *
 *  • `isValidSidc(sidc)` — `milsymbol.isValid()` proxy so unit tests
 *    can pin the catalogue without instantiating Cesium.
 *
 * Why a separate module?
 *   The Cesium overlay is hard to unit-test (WebGL, GPU, async loader).
 *   Keeping the SIDC table + renderer here means vitest can verify the
 *   catalogue, cache behaviour, and option mapping in pure JS — the
 *   layer file then just plumbs viewer entities.
 *
 * @req SR-UX-051 SR-UX-055
 */
import ms from 'milsymbol'

// ---------------------------------------------------------------------------
// SIDC catalogue (15-char MIL-STD-2525C codes)
// ---------------------------------------------------------------------------
//
// SIDC layout — 15 characters:
//
//   pos | meaning                              | values
//   ----|--------------------------------------|---------------------------
//    1  | Coding scheme                        | 'S' = Warfighting
//    2  | Affiliation                          | 'F' Friend  'H' Hostile
//                                                 'N' Neutral 'U' Unknown
//    3  | Battle dimension                     | 'A' Air     'G' Ground
//                                                 'S' Sea     'U' Sub-surf
//                                                 'P' Space   'F' SOF
//    4  | Status                               | 'P' Present 'A' Anticipated
//   5-10| Function ID (icon)                   | symbol-specific
//   11-12| Modifier                            | '--'
//   13-14| Country                             | '--'
//    15 | Order of battle                      | '*'
//
// We use the bare-minimum codes that milsymbol can render unambiguously
// and that any 2525C-trained operator can read.

/** Friendly air-launched missile / rocket — the live asset. */
export const SIDC_ROCKET = 'SFAPMFF---*****'

/** Friendly ground installation — the launch site / pad. */
export const SIDC_LAUNCH = 'SFGPI-----*****'

/** Hostile ground unit — the planned target (when hostile classification). */
export const SIDC_TARGET_HOSTILE = 'SHGPU-----*****'

/** Neutral ground unit — the planned target (when neutral / test range). */
export const SIDC_TARGET_NEUTRAL = 'SNGPU-----*****'

/**
 * Friendly air anticipated/planned missile — predicted impact marker.
 *
 * Identical to `SIDC_ROCKET` except position 4 ('Status') is 'A'
 * (Anticipated / Planned) instead of 'P' (Present). Visually milsymbol
 * draws the same icon with a dashed frame, which is the MIL-STD-2525C
 * convention for "predicted / planned" vs the solid "present" frame.
 */
export const SIDC_PREDICTED_IMPACT = 'SFAAMFF---*****'

/** Catalogue grouped by entity type. UI tone (label, color) lives here. */
export const SYMBOL_CATALOG: Record<
  string,
  { sidc: string; label: string; tone: 'friend' | 'hostile' | 'neutral' | 'planned' }
> = {
  rocket: {
    sidc: SIDC_ROCKET,
    label: 'ROCKET',
    tone: 'friend',
  },
  launch: {
    sidc: SIDC_LAUNCH,
    label: 'LAUNCH',
    tone: 'friend',
  },
  target_hostile: {
    sidc: SIDC_TARGET_HOSTILE,
    label: 'TARGET',
    tone: 'hostile',
  },
  target_neutral: {
    sidc: SIDC_TARGET_NEUTRAL,
    label: 'TARGET',
    tone: 'neutral',
  },
  predicted_impact: {
    sidc: SIDC_PREDICTED_IMPACT,
    label: 'PIP',
    tone: 'planned',
  },
} as const

export type EntityKind = keyof typeof SYMBOL_CATALOG

// ---------------------------------------------------------------------------
// Renderer + cache
// ---------------------------------------------------------------------------

/** Default rendering size in pixels. Cesium billboards rescale anyway. */
export const DEFAULT_SYMBOL_SIZE = 32

interface CacheEntry {
  dataUri: string
  width: number
  height: number
}

// Module-scoped cache: (sidc + ':' + size) → data URI.
// In normal cockpit operation we ship at most a dozen distinct symbols,
// so the cache stays tiny — no eviction policy needed.
const _cache: Map<string, CacheEntry> = new Map()

/** Test-only — clears the symbol cache. */
export function _clearSymbolCache(): void {
  _cache.clear()
}

/**
 * Render a MIL-STD-2525C symbol to a PNG data URI, cached by (sidc, size).
 *
 * Returns `null` on invalid SIDC so the Cesium layer can skip the entity
 * instead of crashing the live view.
 */
export function renderSymbolDataUri(
  sidc: string,
  size: number = DEFAULT_SYMBOL_SIZE,
): CacheEntry | null {
  const key = `${sidc}:${size}`
  const hit = _cache.get(key)
  if (hit !== undefined) return hit

  const symbol = new ms.Symbol(sidc, { size })
  // milsymbol returns `true` (valid) or an object with errors on invalid.
  // We treat anything other than literal `true` as invalid.
  if (symbol.isValid() !== true) return null

  const { width, height } = symbol.getSize()
  const entry: CacheEntry = {
    dataUri: symbol.toDataURL(),
    width,
    height,
  }
  _cache.set(key, entry)
  return entry
}

/** Pure helper — does milsymbol consider this SIDC well-formed? */
export function isValidSidc(sidc: string): boolean {
  try {
    return new ms.Symbol(sidc).isValid() === true
  } catch {
    return false
  }
}

/** For tests + debug: report cache size. */
export function _cacheSize(): number {
  return _cache.size
}
