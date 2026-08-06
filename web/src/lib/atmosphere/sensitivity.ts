// SPDX-License-Identifier: Apache-2.0
// web/src/lib/atmosphere/sensitivity.ts
//
// J-ENV-MSIS Phase 5E — atmosphere sensitivity comparison (pure helpers).
//
// The plan's Stage 4.6 "Compare scenarios" surface was retired in
// J-STAGE4-LIVE.PHASE-2 (its features moved into the GNC Live Lab live
// comparison panel), so the ISA-vs-MSIS side-by-side sensitivity readout
// lands there instead: the panel compares the gray reference trajectory
// against the cyan current one, and when the two runs flew through
// DIFFERENT atmosphere profiles (e.g. the reference was generated before
// the operator changed Stage 2.6), the apogee / max-Q deltas partly
// reflect ATMOSPHERE, not GNC. That conflation must be disclosed
// (Rule #36 output provenance + Rule #89 identity continuity), and the
// physical direction explained (Rule #94 decision support).
//
// Pure functions — no store access, no i18n; the panel supplies labels.
// Rule #20: same inputs → same outputs, no clock/RNG.
//
// @req Rule #20 Rule #23 Rule #36 Rule #89 Rule #94

import type { AtmosphereProvenanceLite } from '@/lib/mock-telemetry'

/**
 * The profile id a dataset flew through. A dataset without provenance
 * (legacy run / MCAP import / mock preview) flew the server's default —
 * the extended US-Standard (ISA) reference — because the server only
 * emits provenance when `atmosphere_profile_id` resolved to a profile.
 */
export function resolveProfileId(
  provenance: AtmosphereProvenanceLite | null | undefined,
): string {
  return provenance?.profile_id ?? 'isa_standard'
}

/** True when the profile represents the US-Standard (ISA) reference. */
export function isIsaProfile(profileId: string): boolean {
  return profileId === 'isa_standard'
}

/** One side of the comparison — the numbers the sensitivity row needs. */
export interface AtmosphereSensitivitySide {
  provenance?: AtmosphereProvenanceLite | null
  /** Backend truth apogee (m), `meta.apogee_m`. */
  apogeeM: number | null
  /** Backend truth peak dynamic pressure (Pa), `meta.max_q_pa`. */
  maxQPa: number | null
}

export interface AtmosphereSensitivityResult {
  /** True when the two runs flew through different atmosphere profiles. */
  differs: boolean
  refProfileId: string
  curProfileId: string
  /**
   * current − reference apogee (m). `null` when either side lacks a
   * finite apogee (Rule #36 — never a fabricated 0 delta).
   */
  deltaApogeeM: number | null
  /** current − reference peak-q (Pa). `null` when either side missing. */
  deltaMaxQPa: number | null
}

function finiteOrNull(v: number | null | undefined): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

/**
 * Compare the atmosphere identity + the atmosphere-sensitive KPIs of two
 * runs. The deltas are computed regardless of `differs` — the caller
 * decides whether to attribute them to atmosphere (differs=true) or to
 * GNC (differs=false).
 */
export function compareAtmospheres(
  reference: AtmosphereSensitivitySide,
  current: AtmosphereSensitivitySide,
): AtmosphereSensitivityResult {
  const refProfileId = resolveProfileId(reference.provenance)
  const curProfileId = resolveProfileId(current.provenance)
  const refApogee = finiteOrNull(reference.apogeeM)
  const curApogee = finiteOrNull(current.apogeeM)
  const refMaxQ = finiteOrNull(reference.maxQPa)
  const curMaxQ = finiteOrNull(current.maxQPa)
  return {
    differs: refProfileId !== curProfileId,
    refProfileId,
    curProfileId,
    deltaApogeeM:
      refApogee !== null && curApogee !== null ? curApogee - refApogee : null,
    deltaMaxQPa:
      refMaxQ !== null && curMaxQ !== null ? curMaxQ - refMaxQ : null,
  }
}
