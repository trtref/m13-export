// SPDX-License-Identifier: Apache-2.0
// web/src/lib/runSourceTag.ts
/**
 * Rule #90 (Origin-Stamp Integrity Discipline) — F-EXPERT-D6 closure
 * (J-EXPERT-D6.RULE90, 2026-06-05).
 *
 * Single source of truth for the `verdict.kpis.source` integer tag that
 * tells downstream consumers (the sign-off validator, the KPI banner,
 * the audit log, the certification chain) WHICH engine produced the
 * KPI values bundled with this stamp. Pre-Rule-90 the stamp was
 * stringly-typed (numbers 0 / 1 sprinkled inline across the store +
 * Cinema), with the implicit convention:
 *
 *   - 0 = mock preview (frontend mock-telemetry generator)
 *   - 1 = real backend (`POST /api/runs` response)
 *
 * F-EXPERT-D6 revealed a CRITICAL third source the codebase had no
 * stamp for: the Cinema WASM live-physics loop. Pre-fix
 * `handleCrashSave` spread `...v.kpis` over the previous (real-backend)
 * stamp:
 *
 *     sim.update({
 *       verdict: {
 *         ...v,
 *         kpis: {
 *           ...v.kpis,                                  // ← preserves source: 1
 *           apogee_m: Math.round(flightStats.value.apogeeM),  // ← from WASM default factory!
 *           // ... etc
 *         },
 *       },
 *     })
 *
 * The resulting `verdict.kpis` carried `source: 1` (saying "from the
 * real backend") but its `apogee_m` came from a completely different
 * engine (WASM running the catalog default rocket, NOT the user's
 * AIM-9 Lite or whatever real-backend run had been there before). The
 * sign-off validator's `if (verdict.kpis?.source === 0) reject(...)`
 * lets `source: 1` through. The certification chain accepts a signed
 * artifact whose KPIs were never produced by the entity the stamp
 * names.
 *
 * Rule #90 splits the stamp space and makes the WASM-live case visible:
 *
 *   - {@link SOURCE_TAG.MOCK_PREVIEW}  (0) — frontend mock telemetry
 *                                            generator (`mock-telemetry.ts`)
 *   - {@link SOURCE_TAG.REAL_BACKEND}  (1) — `POST /api/runs` response
 *   - {@link SOURCE_TAG.WASM_LIVE}     (2) — WASM in-browser live loop
 *                                            (`useSimLoop`, Cinema Live mode)
 *
 * Every write to `verdict.kpis` MUST set `source` together with the
 * values. The CI gate `tools/check_origin_stamp_integrity.py` (J-EXPERT-
 * D6.RULE90.GATE) enforces this with an AST/regex sweep over `web/src`
 * — any `...verdict.kpis` spread followed by value overrides MUST also
 * override `source`, or it triggers F90.
 *
 * @req SR-RULE90-001 Rule #90 Rule #36 Rule #50 Rule #51 Rule #85
 */

/**
 * The known KPI sources. Add new variants here when (and only when) a
 * new engine starts writing into `verdict.kpis`. Adding a value here
 * does NOT automatically allow signing — the validator
 * (`isSimulateRunSignable`) maintains its own allow-list (currently
 * `REAL_BACKEND` only) and is explicit about which sources it accepts.
 */
export const SOURCE_TAG = {
  /**
   * Frontend mock-telemetry generator (`web/src/lib/mock-telemetry.ts`).
   * Used by the sandbox "preview" flow when the operator wants to see
   * the Cinema scene without hitting the real backend. NEVER signable.
   */
  MOCK_PREVIEW: 0,
  /**
   * Real backend response (`POST /api/runs` -> `RunResponse`). The only
   * source the certification sign-off currently accepts. The KPIs here
   * trace to backend full-rate truth (Rule #51): `RunResponse.peak_q_pa`,
   * `RunResponse.max_altitude`, the computed `maxG`, etc.
   */
  REAL_BACKEND: 1,
  /**
   * WASM in-browser live-physics loop (`useSimLoop`, Cinema Live mode).
   * F-EXPERT-D6 founding instance. The WASM runs an in-browser physics
   * loop against a (currently default-factory) rocket — useful for
   * visualisation, but NOT signable. The validator MUST reject this
   * source with a remediation pointing to Page 4.1 ("trigger a real run
   * before signing"). The KPIs from this engine are NOT backend
   * full-rate truth: they're derived from a subsampled WASM history
   * (Rule #51 violation if they leak into the sign-off chain).
   */
  WASM_LIVE: 2,
  /**
   * Operator-imported recording: either a saved RunResponse JSON or a
   * validated /sim/state archive. It drives the same replay renderers as a
   * backend run, but it is not evidence that this browser just executed the
   * current signed vehicle/mission chain. NEVER signable.
   */
  EXTERNAL_REPLAY: 3,
} as const

/**
 * Compile-time union of every legal source value. Use this in function
 * signatures (`source: SourceTagValue`) so the TypeScript checker
 * rejects ad-hoc magic numbers at call sites.
 */
export type SourceTagValue = (typeof SOURCE_TAG)[keyof typeof SOURCE_TAG]

/**
 * Sources the sign-off validator accepts. Anything outside this set
 * MUST be rejected by `isSimulateRunSignable` with a specific
 * remediation. The allow-list is intentionally minimal: only RUNS that
 * traced through the real backend (Rule #51 backend full-rate truth)
 * are eligible for the certification chain.
 *
 * Adding a new value here is a Rule #50 + Rule #51 + Rule #67
 * decision — do NOT widen this set without an explicit AGENTS.md
 * §sign-off-discipline edit.
 */
export const SIGNABLE_SOURCES: ReadonlySet<SourceTagValue> = new Set([
  SOURCE_TAG.REAL_BACKEND,
])

/**
 * Type-safe `verdict.kpis.source` reader. Pre-Rule-90 the field was
 * accessed as `verdict.kpis?.source` and got an `unknown` because
 * `kpis` is `Record<string, number | string>`. This helper centralises
 * the narrow + maps unknown values to `null` (defensive parsing — the
 * field MUST be one of the legal values; anything else is a parse
 * failure surfaced by the gate).
 *
 * Returns `null` for missing / non-numeric / unknown values so callers
 * can distinguish "tag absent" (treat as untrusted) from "tag present
 * but legal".
 */
export function readSourceTag(
  kpis: Record<string, unknown> | null | undefined,
): SourceTagValue | null {
  if (kpis == null) return null
  const raw = kpis.source
  if (typeof raw !== 'number' || !Number.isInteger(raw)) return null
  if (raw === SOURCE_TAG.MOCK_PREVIEW) return SOURCE_TAG.MOCK_PREVIEW
  if (raw === SOURCE_TAG.REAL_BACKEND) return SOURCE_TAG.REAL_BACKEND
  if (raw === SOURCE_TAG.WASM_LIVE) return SOURCE_TAG.WASM_LIVE
  if (raw === SOURCE_TAG.EXTERNAL_REPLAY) return SOURCE_TAG.EXTERNAL_REPLAY
  return null
}

/**
 * Human-readable name for the source tag. Used in toast messages, audit
 * rows, and the sign-off rejection reason. The strings here are the
 * canonical names — UI components should NOT re-translate or
 * abbreviate them; the operator should see the same name in every
 * surface that names the source.
 */
export function sourceTagName(source: SourceTagValue | null): string {
  switch (source) {
    case SOURCE_TAG.MOCK_PREVIEW:
      return 'mock preview'
    case SOURCE_TAG.REAL_BACKEND:
      return 'real backend (/api/runs)'
    case SOURCE_TAG.WASM_LIVE:
      return 'WASM live (Cinema in-browser physics)'
    case SOURCE_TAG.EXTERNAL_REPLAY:
      return 'external recording (Cinema replay import)'
    default:
      return 'unknown / missing'
  }
}

/**
 * True iff this source is allowed through the sign-off validator.
 * Wraps `SIGNABLE_SOURCES.has(...)` so callers don't need to import the
 * set + narrow null themselves.
 */
export function isSignableSource(source: SourceTagValue | null): boolean {
  return source != null && SIGNABLE_SOURCES.has(source)
}
