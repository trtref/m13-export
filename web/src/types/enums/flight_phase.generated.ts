// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: core_cpp/include/jihad/dynamics/flight_phase.hpp (FlightPhase enum)
// Generator: tools/cpp_enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/cpp_enum_codegen.py`
// CI enforces: `python3 tools/check_enum_codegen_freshness.py` (exits 1 on drift)
//
// Rule #52 — Enum Cross-Language Codegen.
// Pre-fix `web/src/api/sim.ts::PHASE_NAMES` hand-mapped 6/17 C++
// FlightPhase values with 3 reversed (Launch → "apogee", PoweredAscent
// → "terminal", Armed → "coast") and 11 silently fell through to a
// "coast" fallback. The Stage 4 phase indicator lied for 65% of every
// run; Cinema plume extinguished in the wrong phase; unknown phase ids
// rendered as "coast" with no operator warning. This file is the
// single source of truth for any TS code that reads `flight_phase`
// over the wire.
// =============================================================================

export const FlightPhase = {
  SafeOnPad: 0,
  Preflight: 1,
  Armed: 2,
  Launch: 3,
  PoweredAscent: 4,
  Burnout: 5,
  CoastAscent: 6,
  NearSpaceAscent: 7,
  ExoatmCoast: 8,
  Apogee: 9,
  Midcourse: 10,
  Terminal: 11,
  ImpactPrep: 12,
  Impact: 13,
  MissionComplete: 14,
  SafeMode: 255,
} as const

export type FlightPhaseId = 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 255
export type FlightPhaseName = 'SafeOnPad' | 'Preflight' | 'Armed' | 'Launch' | 'PoweredAscent' | 'Burnout' | 'CoastAscent' | 'NearSpaceAscent' | 'ExoatmCoast' | 'Apogee' | 'Midcourse' | 'Terminal' | 'ImpactPrep' | 'Impact' | 'MissionComplete' | 'SafeMode'

/** All 16 names in C++ declaration order (Rule #20 deterministic). */
export const FLIGHT_PHASE_NAMES = [
  'SafeOnPad',
  'Preflight',
  'Armed',
  'Launch',
  'PoweredAscent',
  'Burnout',
  'CoastAscent',
  'NearSpaceAscent',
  'ExoatmCoast',
  'Apogee',
  'Midcourse',
  'Terminal',
  'ImpactPrep',
  'Impact',
  'MissionComplete',
  'SafeMode',
] as const

/** All 16 numeric codes in C++ declaration order. */
export const FLIGHT_PHASE_IDS = [
  0,
  1,
  2,
  3,
  4,
  5,
  6,
  7,
  8,
  9,
  10,
  11,
  12,
  13,
  14,
  255,
] as const

/** Canonical int → name lookup. */
export const FLIGHT_PHASE_NAME_BY_ID: Readonly<Record<FlightPhaseId, FlightPhaseName>> = {
  0: 'SafeOnPad',
  1: 'Preflight',
  2: 'Armed',
  3: 'Launch',
  4: 'PoweredAscent',
  5: 'Burnout',
  6: 'CoastAscent',
  7: 'NearSpaceAscent',
  8: 'ExoatmCoast',
  9: 'Apogee',
  10: 'Midcourse',
  11: 'Terminal',
  12: 'ImpactPrep',
  13: 'Impact',
  14: 'MissionComplete',
  255: 'SafeMode',
} as const

/** Canonical name → int lookup (inverse). */
export const FLIGHT_PHASE_ID_BY_NAME: Readonly<Record<FlightPhaseName, FlightPhaseId>> = {
  SafeOnPad: 0,
  Preflight: 1,
  Armed: 2,
  Launch: 3,
  PoweredAscent: 4,
  Burnout: 5,
  CoastAscent: 6,
  NearSpaceAscent: 7,
  ExoatmCoast: 8,
  Apogee: 9,
  Midcourse: 10,
  Terminal: 11,
  ImpactPrep: 12,
  Impact: 13,
  MissionComplete: 14,
  SafeMode: 255,
} as const

export type FlightPhaseCategory = 'preflight' | 'boost' | 'coast' | 'apogee' | 'terminal' | 'safe'

/** UI display category — pre-fix this was a hand-written mapping that
 *  lied for 11/17 phases. Now generated alongside the canonical names
 *  so a new C++ value triggers a coverage assertion in the generator. */
export const FLIGHT_PHASE_CATEGORY: Readonly<Record<FlightPhaseId, FlightPhaseCategory>> = {
  0: 'preflight',
  1: 'preflight',
  2: 'preflight',
  3: 'boost',
  4: 'boost',
  5: 'coast',
  6: 'coast',
  7: 'coast',
  8: 'coast',
  9: 'apogee',
  10: 'coast',
  11: 'terminal',
  12: 'terminal',
  13: 'terminal',
  14: 'terminal',
  255: 'safe',
} as const

/** Human-readable HUD / scrubber / Cesium tooltip label. */
export const FLIGHT_PHASE_LABEL: Readonly<Record<FlightPhaseId, string>> = {
  0: 'Safe on pad',
  1: 'Pre-flight',
  2: 'Armed',
  3: 'Launch',
  4: 'Powered ascent',
  5: 'Burnout',
  6: 'Coast ascent',
  7: 'Near-space ascent',
  8: 'Exoatmospheric coast',
  9: 'Apogee',
  10: 'Midcourse',
  11: 'Terminal',
  12: 'Impact prep',
  13: 'Impact',
  14: 'Mission complete',
  255: 'Safe mode',
} as const

/** Safe int → name lookup. Returns "Unknown" for out-of-range ids
 *  (a defensive sentinel — never a silent fallback to "coast"). */
export function flightPhaseName(id: number | null | undefined): FlightPhaseName | 'Unknown' {
  if (id == null) return 'Unknown'
  return (FLIGHT_PHASE_NAME_BY_ID as Readonly<Record<number, FlightPhaseName>>)[id] ?? 'Unknown'
}

/** Safe int → UI category lookup. Returns "safe" for out-of-range
 *  ids — an unknown phase is a malfunction, not healthy coast. */
export function flightPhaseCategory(id: number | null | undefined): FlightPhaseCategory {
  if (id == null) return 'safe'
  return (FLIGHT_PHASE_CATEGORY as Readonly<Record<number, FlightPhaseCategory>>)[id] ?? 'safe'
}

/** Safe int → human label. Returns "Unknown phase ${id}" for out-of-range. */
export function flightPhaseLabel(id: number | null | undefined): string {
  if (id == null) return 'Unknown'
  const label = (FLIGHT_PHASE_LABEL as Readonly<Record<number, string>>)[id]
  return label ?? `Unknown phase ${id}`
}
