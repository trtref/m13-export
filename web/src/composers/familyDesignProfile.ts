/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// familyDesignProfile.ts — mission-profile helpers and badge profiles.
//
// Background
// ----------
// Until J-R7.7.5.8 the wizard's six constraint badges were hardcoded
// to the surface-launched-vertical mission profile:
//
//   * Apogee in [5 km, 25 km]
//   * Max g  in [0, 10]
//   * Launch angle = 90° (the BallisticOptions default)
//
// That works for sounding rockets and launch vehicles, but it is wrong
// for every other family in the catalog:
//
//   * Anti-tank ATGMs fly horizontally; their "apogee" is < 200 m and
//     their max-g routinely exceeds 30 g. The vertical preset
//     classified Qabthah1's apogee as RED ("under-performing") and its
//     max-g as RED ("structurally infeasible") — both meaningless.
//   * SAMs fly at high angles toward an aerial target — their range is
//     the design KPI, not the apogee.
//   * Cruise missiles fly level at constant altitude — both Apogee and
//     Max Q badges are misleading.
//
// This module still owns per-family mission-profile helpers for launch,
// simulation, and legacy profile consumers:
//
//   * `getDefaultLaunchAngleDeg(family)` — drives family-aware launch
//                                          setup surfaces outside the
//                                          Stage 1 bottom warning panel.
//   * `getBadgeProfile(family)`          — legacy six-badge profile
//                                          registry kept under test.
//
// The Stage 1 bottom "Design constraints" panel intentionally uses
// `getRocketDataBadgeProfile()` instead, so changing Page 1.0's class
// label cannot change the warning metrics or thresholds.
//
// @req SR-UX-045 SR-DSN-FAMILY-PROFILE-001
//
// J-R7.7.5.8 — Live Design Feedback Wiring Audit.

import type { CanonicalFamily } from '@/types/vehicle_taxonomy.generated'

// ───────────────────────────────────────────────────────────────────────
// Mission profile — coarse classification used to pick launch angle
// ───────────────────────────────────────────────────────────────────────

/**
 * Coarse mission profile. Each canonical family maps to exactly one
 * profile; the profile drives the launch angle preset and which six
 * badges are displayed.
 *
 *   - **vertical**: surface-launched, ~90° pitch — apogee is the KPI.
 *     Sounding, launch vehicle, tactical ballistic missile, HGV boost.
 *   - **high-angle**: surface-to-air engagements, ~60° intercept profile.
 *     SAMs and MANPADS. Range + Max Mach matter more than apogee.
 *   - **mid-angle**: surface artillery / general-purpose tactical, ~45°.
 *     Single-stage tactical, MLRS / artillery rocket.
 *   - **horizontal**: air-launched / sea-skimming / cruise / ATGM, ~5°.
 *     Range, time-to-target and max-g dominate.
 *   - **glide**: hypersonic glide vehicle — boost vertical, then long
 *     glide. Treated as `vertical` for the boost-phase preview but the
 *     badge profile shows Max Mach + Range instead of Apogee.
 */
export type MissionProfile =
  | 'vertical'
  | 'high-angle'
  | 'mid-angle'
  | 'horizontal'
  | 'glide'

// Per-family mapping. Single source of truth — every other module that
// needs to know a family's mission profile MUST go through this table.
const FAMILY_TO_PROFILE: Record<CanonicalFamily, MissionProfile> = {
  // Vertical — surface-launched, apogee-driven.
  tactical_ballistic_missile: 'vertical',

  // Glide — boost vertical then long unpowered glide.
  hypersonic_glide_vehicle: 'glide',

  // High-angle — surface-to-air interception (~60° engagement).
  surface_to_air_atbm: 'high-angle',
  surface_to_air_long_range: 'high-angle',
  surface_to_air_multirole: 'high-angle',
  manpads: 'high-angle',

  // Mid-angle — surface tactical / artillery (~45° quad-elevation).
  single_stage_tactical: 'mid-angle',
  artillery_rocket: 'mid-angle',

  // Horizontal — air-launched, sea-skimming, ATGM, cruise.
  anti_tank_atgm: 'horizontal',
  air_to_ground_atgm: 'horizontal',
  anti_ship_missile: 'horizontal',
  anti_radiation_missile: 'horizontal',
  cruise_missile: 'horizontal',
  loitering_munition: 'horizontal',
  air_to_air_short_range: 'horizontal',
  air_to_air_medium_range: 'horizontal',
}

/** Map a canonical family to its mission profile. */
export function missionProfileFor(family: CanonicalFamily): MissionProfile {
  return FAMILY_TO_PROFILE[family]
}

/**
 * Tactical-family check (J-R7.7.5.11).
 *
 * Returns `true` when the vehicle's mission profile is one where the
 * `deriveRangeM(apogee, theta)` vacuum-parabola approximation is
 * physically wrong:
 *
 *   * **horizontal** — ATGM / AAM / cruise / anti-ship / anti-radiation
 *     / loitering munition. Real flight is guided low-altitude with
 *     drag-dominated decay; the unguided-projectile formula yields
 *     hundreds of km from a sub-km engagement envelope (e.g. Qabthah1
 *     ATGM at 5° → 200 km vs ~4 km spec).
 *   * **high-angle** — SAM / MANPADS. Intercept range is bounded by the
 *     engagement geometry and seeker lock window, not by the apogee.
 *   * **mid-angle** — surface artillery / single-stage tactical. The
 *     vacuum formula over-estimates by ignoring high-altitude drag
 *     losses + air-launched flight phases.
 *
 * For these families the Range badge MUST consume an energy-based
 * estimate (`deriveTacticalRangeM`) instead of the ballistic estimator.
 *
 * Vertical-launch (TBM) and glide (HGV)
 * families return `false` — the unguided-projective vacuum formula is
 * a reasonable upper bound for those regimes and is kept as the badge
 * source.
 *
 * @req SR-UX-RANGE-HONESTY-001
 */
export function isTacticalProfile(family: CanonicalFamily | null): boolean {
  if (family == null) return false
  const p = missionProfileFor(family)
  return p === 'horizontal' || p === 'high-angle' || p === 'mid-angle'
}

// ───────────────────────────────────────────────────────────────────────
// Effective lift-to-drag ratios per tactical family (J-R7.7.5.11)
// ───────────────────────────────────────────────────────────────────────
//
// Powers `deriveTacticalRangeM` — the energy-conservation upper-bound
// glide range estimate used by the N3 Range badge for tactical
// vehicles where the vacuum-parabola formula is invalid.
//
// Methodology
// -----------
// `range ≈ V_burnout² × (L/D)_eff / (2 × g)` is the classic energy
// equation for unpowered glide from a given specific kinetic energy.
// For tactical missiles whose post-boost flight is wing-borne or
// drag-dominated, this is a defensible upper bound that responds
// monotonically to design parameters (more thrust → higher V_bo →
// longer range; more wing area → larger L/D → longer range).
//
// L/D source — J-F-G.1 closure (2026-06-05):
//
// Stage 1's bottom warning panel now passes `family = null` and uses
// `derivedTrimLd` from `useDesignFeedback.trimLd` as the only live
// range formula input; when that per-spec value is missing, the panel
// falls back to the rocket's cached mission envelope instead of a
// family label. The family-constant table below remains as a fallback
// ladder for legacy/other callers that explicitly pass a family:
//
//   1. WASM not yet loaded (`isReady === false` during the first ~1s
//      after mount).
//   2. The deployed WASM bundle predates the J-F-G binding (tracked
//      in `MOCK_DEBT::trim-ld-wasm-rebuild`).
//   3. The derivation returned 0.0 (degenerate spec — missing mass,
//      diameter, lifting surfaces, etc.).
//
// In all three cases the consumer keeps the wizard responsive by
// piping the family-typical L/D forward. The PRIMARY path (post-J-F-G)
// is the per-spec derivation. Founding context: pre-J-F-G the
// family-constant L/D was the ONLY path — the Range badge ignored
// fin/wing/body geometry entirely (a partial Rule #37 violation that
// escaped CI because `tools/check_input_derived_physics.py` scopes
// `core_cpp/src/` + `py_glue/m13_py/server/` and not `web/src/`).
//
// L/D values are family-level **engineering estimates** of the trim
// L/D in cruise/glide phase, drawn from publicly-discussed missile
// aerodynamic literature:
//
//   * Fleeman, "Tactical Missile Design", AIAA Education Series,
//     2nd ed. (2006) — Tables 2.3, 9.5, and Chapter 9 trim-L/D charts.
//   * Fleeman, "Missile Design and System Engineering", AIAA (2012)
//     — Chapter 8 lift-drag treatment for cruise vs ballistic regimes.
//   * Janes Strategic Weapons / Land Warfare summaries (open
//     literature) for class-typical engagement envelopes.
//
// The values are deliberately conservative — they represent
// flight-envelope-typical L/D, not peak L/D, so the badge does not
// over-promise range. They are NOT per-rocket — that's exactly why
// they're now a fallback rather than the primary source. The PRIMARY
// path post-J-F-G is `core.derive_trim_ld(spec, mach, alt)` (see
// `core_cpp/src/design/trim_ld.cpp` for the algorithm). This table
// activates only as the fallback ladder (WASM not loaded / pre-J-F-G
// bundle / degenerate spec). Closes the Rule #37 partial violation
// the audit caught 2026-06-05.
//
// Range categories (qualitative):
//   ATGM (drag-dominated, small fins, line-of-sight)         L/D ≈ 0.8
//   Surface artillery (mostly ballistic, minimal lift)       L/D ≈ 0.3
//   Single-stage tactical (mid-angle ballistic + small fins) L/D ≈ 0.5
//   MANPADS (small body, mid-fins)                           L/D ≈ 1.5
//   AAM short-range (mid-body strakes)                       L/D ≈ 2.5
//   AAM medium-range (mid-body wings, supersonic cruise)     L/D ≈ 3.5
//   SAM ATBM (high-alpha capable interceptor)                L/D ≈ 2.5
//   SAM long-range / multirole (mid-body wings)              L/D ≈ 3.0
//   Anti-radiation (wings + standoff)                        L/D ≈ 3.5
//   Anti-ship (sea-skimming wings)                           L/D ≈ 7.0
//   Cruise missile (wing-borne sustained level flight)       L/D ≈ 8.0
//   Loitering munition (high-AR wings, propeller-loiter)     L/D ≈ 8.0
//
// @req SR-UX-RANGE-HONESTY-001
// allow-hardcoded-physics: J-F-G.1 fallback ladder — per-spec derive_trim_ld is the primary path; this table only activates when WASM is unavailable or family is unknown.
const LIFT_TO_DRAG_BY_FAMILY: Record<CanonicalFamily, number> = {
  // Vertical / glide — `deriveTacticalRangeM` does not apply, but
  // include them with placeholder values so the table remains
  // exhaustive over `CanonicalFamily` (TypeScript exhaustiveness
  // check at the lookup site). Callers MUST gate on
  // `isTacticalProfile` first.
  // sounding_rocket + launch_vehicle REMOVED J-R7.7.5.23.
  tactical_ballistic_missile: 0,
  hypersonic_glide_vehicle: 0,

  // High-angle interceptors
  surface_to_air_atbm: 2.5,
  surface_to_air_long_range: 3.0,
  surface_to_air_multirole: 3.0,
  manpads: 1.5,

  // Mid-angle surface tactical
  single_stage_tactical: 0.5,
  artillery_rocket: 0.3,

  // Horizontal / sea-skimming / cruise
  anti_tank_atgm: 0.8,
  air_to_ground_atgm: 1.0,
  anti_ship_missile: 7.0,
  anti_radiation_missile: 3.5,
  cruise_missile: 8.0,
  loitering_munition: 8.0,
  air_to_air_short_range: 2.5,
  air_to_air_medium_range: 3.5,
}

/** Standard gravity (m/s²) — local copy avoids importing constants module. */
const G_M_S2 = 9.80665

/**
 * Pick the effective L/D for the Range badge — derived-from-spec
 * primary path with the family-constant fallback ladder (J-F-G.1).
 *
 * Returns `null` when neither a positive derived L/D nor a positive
 * family L/D is available (vertical / glide families, or unknown
 * family — caller skips the range estimate entirely).
 *
 * Founding context (J-F-G.1, 2026-06-05): pre-fix the badge ALWAYS
 * used the family constant — the wizard's Range estimate ignored
 * fin/wing/body geometry edits (partial Rule #37 violation). Post-
 * fix the badge consumes the per-spec derivation from
 * `core.derive_trim_ld` (via `useDesignFeedback.trimLd`) and only
 * falls back to the family constant in the three documented cases
 * listed in the LIFT_TO_DRAG_BY_FAMILY header comment.
 *
 * @param derivedTrimLd  Per-spec L/D from `useDesignFeedback.trimLd`
 *                       (null when WASM not ready / pre-J-F-G WASM
 *                       bundle / degenerate spec). When > 0, wins.
 * @param family         Canonical family for the fallback table.
 */
export function pickRangeLd(
  derivedTrimLd: number | null | undefined,
  family: CanonicalFamily | null,
): number | null {
  // Primary path — per-spec derivation responds to geometry edits.
  if (
    derivedTrimLd != null &&
    Number.isFinite(derivedTrimLd) &&
    derivedTrimLd > 0
  ) {
    return derivedTrimLd
  }
  // Fallback ladder — family-typical constant.
  if (family == null) return null
  const ld = LIFT_TO_DRAG_BY_FAMILY[family]
  if (ld <= 0) return null // vertical/glide placeholder
  return ld
}

/**
 * Energy-conservation upper-bound range estimate for tactical missiles
 * (J-R7.7.5.11, with J-F-G.1 L/D-derivation upgrade).
 *
 *   range_m ≈ V_burnout² × (L/D)_eff / (2 × g)
 *
 * Returns metres. The N3 Range badge formats it as kilometres.
 *
 * With a positive `derivedTrimLd`, this is family-agnostic and can be
 * used by the Stage 1 data-only warning panel with `family = null`.
 * When relying on the family fallback (no derived L/D), use it only for
 * `isTacticalProfile(family) === true`; vertical / glide callers should
 * use `deriveRangeM(apogee, theta)` instead.
 *
 * Returns `null` when:
 *   * neither a positive derived L/D nor a positive family fallback
 *     exists
 *   * `burnoutSpeedMps == null` (BallisticResult not yet populated by
 *     WASM, e.g. before the first compute lands)
 *
 * Returns `0` when `burnoutSpeedMps <= 0` (degenerate design, no
 * propulsion).
 *
 * The formula is a **physical upper bound** — actual range is lower
 * due to drag losses, terrain following, seeker FOV constraints, fuel
 * timing, and target-side maneuvering. It is far better than the
 * vacuum parabola for tactical regimes (which over-shoots by 50-100x)
 * and responds monotonically to design parameter changes (Live Design
 * Feedback contract — SR-UX-045).
 *
 * J-F-G.1 (2026-06-05) — `derivedTrimLd` (optional 3rd arg) is the
 * per-spec L/D from `useDesignFeedback.trimLd` (`core.derive_trim_ld`
 * binding). When supplied and > 0, it WINS over the family-constant
 * lookup. The fallback ladder activates only when WASM is not yet
 * loaded, the bundle predates the J-F-G binding, or the spec is
 * degenerate. Backward-compatible: pre-J-F-G callers (no 3rd arg)
 * stay byte-identical with the family-constant path.
 *
 * @req SR-UX-045 SR-UX-RANGE-HONESTY-001 SR-DSN-TRIM-LD-001
 */
export function deriveTacticalRangeM(
  burnoutSpeedMps: number | null | undefined,
  family: CanonicalFamily | null,
  derivedTrimLd?: number | null,
): number | null {
  if (burnoutSpeedMps == null) return null
  if (!Number.isFinite(burnoutSpeedMps)) return null
  if (burnoutSpeedMps <= 0) return 0
  const ld = pickRangeLd(derivedTrimLd, family)
  if (ld == null || ld <= 0) return null
  return (burnoutSpeedMps * burnoutSpeedMps * ld) / (2 * G_M_S2)
}

// ───────────────────────────────────────────────────────────────────────
// Launch angle (degrees from horizontal) per profile
// ───────────────────────────────────────────────────────────────────────

const PROFILE_TO_LAUNCH_ANGLE_DEG: Record<MissionProfile, number> = {
  vertical: 90,
  glide: 90, // boost phase is still vertical; glide phase begins post-burnout
  'high-angle': 60,
  'mid-angle': 45,
  horizontal: 5,
}

/**
 * Default launch elevation in degrees (measured from horizontal) for the
 * given canonical family. Drives `BallisticOptions.launch_angle_deg` so
 * the apogee / max-Q / max-g estimate matches the actual flight regime
 * the family is designed for.
 *
 * Returns 90° (the legacy default) when `family` is null — keeps the
 * estimator producing the same numbers it did before J-R7.7.5.8 for
 * drafts that have not picked a family yet.
 */
export function getDefaultLaunchAngleDeg(
  family: CanonicalFamily | null,
): number {
  if (family == null) return 90
  return PROFILE_TO_LAUNCH_ANGLE_DEG[missionProfileFor(family)]
}

// ───────────────────────────────────────────────────────────────────────
// Missile expected average speed per family (m/s)
// ───────────────────────────────────────────────────────────────────────
//
// Order-of-magnitude average forward speed during the homing phase. The
// PN saturation preview uses it to estimate initial heading-error demand
// before an authoritative closed-loop 6-DOF run is available.
const FAMILY_DEFAULT_SPEED_MPS: Record<CanonicalFamily, number> = {
  air_to_air_short_range: 800,
  air_to_air_medium_range: 1200,
  surface_to_air_atbm: 1500,
  surface_to_air_long_range: 1500,
  surface_to_air_multirole: 1000,
  manpads: 600,
  anti_tank_atgm: 250,
  air_to_ground_atgm: 300,
  anti_ship_missile: 250,
  anti_radiation_missile: 600,
  artillery_rocket: 600,
  loitering_munition: 60,
  tactical_ballistic_missile: 1500,
  cruise_missile: 250,
  single_stage_tactical: 350,
  hypersonic_glide_vehicle: 2500,
}

/**
 * Default missile expected average speed (m/s) per canonical family for
 * design-time demand previews. Returns 300 m/s when the family is unknown.
 */
export function getDefaultMissileSpeedMps(
  family: CanonicalFamily | null,
): number {
  if (family == null) return 300
  return FAMILY_DEFAULT_SPEED_MPS[family] ?? 300
}

// ───────────────────────────────────────────────────────────────────────
// Badge profile — which 6 metrics + which ok/warn ranges
// ───────────────────────────────────────────────────────────────────────

/**
 * Every metric the constraint-badge overlay knows how to render. The
 * family profile selects six of these for display.
 */
export type BadgeMetric =
  | 'static_margin'
  | 'tw_liftoff'
  | 'fineness'
  | 'apogee'
  | 'range'
  | 'max_q'
  | 'max_g'
  | 'max_mach'
  | 'burn_time'

export interface BadgeRange {
  ok: readonly [number, number]
  warn?: readonly [number, number]
}

export interface BadgeSpec {
  metric: BadgeMetric
  /** Display label rendered as the badge title. */
  label: string
  /** SI / display unit. Empty string for dimensionless ratios. */
  unit: string
  /** Decimal places for the readout. */
  decimals: number
  /** ok / warn thresholds on the metric value. */
  range: BadgeRange
  /** Optional SR tag for the data-sr attribute (audit trail). */
  formulaSr?: string
}

// ── Default ranges (vertical-mission baseline) ────────────────────────
//
// Numbers mirror the pre-J-R7.7.5.8 hardcoded ranges so the existing
// vertical-preset behaviour is bit-exact for any family that maps to
// `vertical`.

const STATIC_MARGIN_BADGE: BadgeSpec = {
  metric: 'static_margin',
  label: 'Static margin',
  unit: 'cal',
  decimals: 2,
  range: { ok: [1.0, 2.5], warn: [0.5, 3.5] },
  formulaSr: 'SR-UX-045',
}

const TW_BADGE_VERTICAL: BadgeSpec = {
  metric: 'tw_liftoff',
  label: 'T/W liftoff',
  unit: '',
  decimals: 1,
  range: { ok: [2.5, 5.0], warn: [1.5, 7.0] },
}

const TW_BADGE_HORIZONTAL: BadgeSpec = {
  metric: 'tw_liftoff',
  label: 'T/W liftoff',
  unit: '',
  decimals: 1,
  // J-R7.10.5-FOLLOWUP-2 — Widened to ATGM boost-phase realism.
  //
  // Pre-fix the band was [1.0, 2.5] / [0.5, 4.0] — pulled from the
  // sustain-motor regime of dual-pulse ATGMs (Javelin sustain ≈ 1.5,
  // Hellfire sustain ≈ 2). But the wizard's T/W LIFTOFF metric reads
  // the BOOST motor's instantaneous thrust at t=0, when realistic
  // single-stage and dual-pulse ATGMs sit firmly in the 5–30 range:
  //
  //   Kornet (9M133)          ~1.5 kN / 27 kg → T/W ≈ 5.7
  //   TOW (BGM-71)            ~1.6 kN / 22 kg → T/W ≈ 7.4
  //   Hellfire boost          ~3.5 kN / 50 kg → T/W ≈ 7.1
  //   Spike LR boost          ~3   kN / 14 kg → T/W ≈ 21.9
  //   Javelin boost           ~3   kN / 12 kg → T/W ≈ 25.5
  //   Qabthah1 (catalog mean) ~0.8 kN / 12.74 kg → T/W ≈ 6.5
  //
  // Old [1, 2.5] band falsely RED-flagged every real-world ATGM at the
  // boost phase. Widened band: ok [3, 30] captures the bulk of the
  // boost regime; warn [1, 60] covers torque-heavy outliers (compact
  // anti-armor) and lazier sustain-dominant tubes. Anything > 60 is
  // genuinely suspicious (stale `nominal_thrust_N` from a broken
  // catalog parser or a fabricated thrust override).
  range: { ok: [3, 30], warn: [1, 60] },
}

const FINENESS_BADGE: BadgeSpec = {
  metric: 'fineness',
  label: 'Fineness',
  unit: '',
  decimals: 1,
  range: { ok: [10, 14], warn: [6, 18] },
}

const FINENESS_BADGE_STUBBY: BadgeSpec = {
  // ATGMs and short-range AAMs run lower fineness ratios (Javelin = 8.4,
  // Stinger = 13). The "stubby is bad" warning would be a false
  // positive; widen the ok band.
  metric: 'fineness',
  label: 'Fineness',
  unit: '',
  decimals: 1,
  range: { ok: [7, 18], warn: [5, 25] },
}

const APOGEE_BADGE: BadgeSpec = {
  metric: 'apogee',
  label: 'Apogee',
  unit: 'm',
  decimals: 0,
  range: { ok: [5_000, 25_000], warn: [2_000, 40_000] },
}

const APOGEE_BADGE_HIGH_ANGLE: BadgeSpec = {
  metric: 'apogee',
  label: 'Apogee',
  unit: 'm',
  decimals: 0,
  // Patriot-class engagement altitude is 15-25 km; SM-6 reaches 40 km.
  range: { ok: [10_000, 35_000], warn: [3_000, 60_000] },
}

const RANGE_BADGE_HORIZONTAL: BadgeSpec = {
  metric: 'range',
  label: 'Range',
  unit: 'km',
  decimals: 1,
  // ATGM band: Javelin 2.5 km, Hellfire 8 km, Spike-NLOS 25 km.
  range: { ok: [1, 25], warn: [0.5, 80] },
}

const RANGE_BADGE_MID: BadgeSpec = {
  metric: 'range',
  label: 'Range',
  unit: 'km',
  decimals: 0,
  // Artillery / single-stage tactical: BM-21 20 km, Smerch 90 km.
  range: { ok: [10, 90], warn: [3, 150] },
}

const RANGE_BADGE_HIGH_ANGLE: BadgeSpec = {
  metric: 'range',
  label: 'Range',
  unit: 'km',
  decimals: 0,
  // SAM band: Stinger 8 km, Patriot PAC-3 35 km, S-400 250 km.
  range: { ok: [10, 250], warn: [3, 500] },
}

const MAX_Q_BADGE: BadgeSpec = {
  metric: 'max_q',
  label: 'Max Q',
  unit: 'kPa',
  decimals: 1,
  range: { ok: [0, 60], warn: [0, 80] },
}

const MAX_G_BADGE_VERTICAL: BadgeSpec = {
  metric: 'max_g',
  label: 'Max g',
  unit: '',
  decimals: 1,
  range: { ok: [0, 10], warn: [0, 15] },
}

const MAX_G_BADGE_TACTICAL: BadgeSpec = {
  metric: 'max_g',
  label: 'Max g',
  unit: '',
  // Tactical missiles routinely pull 20-40 g during boost or terminal
  // turns; the launch-vehicle [0, 10] band would always trip RED.
  decimals: 1,
  range: { ok: [0, 30], warn: [0, 50] },
}

// Note: a non-hypersonic Max Mach badge (ok [1.5, 5.0]) is intentionally
// omitted — every family that currently needs Max Mach in its profile is
// hypersonic-class. Add a `MAX_MACH_BADGE` constant if a supersonic AAM
// profile starts requiring it.

const MAX_MACH_BADGE_HYPERSONIC: BadgeSpec = {
  metric: 'max_mach',
  label: 'Max Mach',
  unit: '',
  decimals: 1,
  range: { ok: [5.0, 12.0], warn: [3.0, 25.0] },
}

const BURN_TIME_BADGE: BadgeSpec = {
  metric: 'burn_time',
  label: 'Burn time',
  unit: 's',
  decimals: 1,
  range: { ok: [3, 30], warn: [0.5, 120] },
}

// ───────────────────────────────────────────────────────────────────────
// Profile registry — six badges per profile
// ───────────────────────────────────────────────────────────────────────

const PROFILE_BADGES: Record<MissionProfile, readonly BadgeSpec[]> = {
  // Vertical baseline — bit-exact with the pre-J-R7.7.5.8 hardcoded set.
  vertical: [
    STATIC_MARGIN_BADGE,
    TW_BADGE_VERTICAL,
    FINENESS_BADGE,
    APOGEE_BADGE,
    MAX_Q_BADGE,
    MAX_G_BADGE_VERTICAL,
  ],

  // High-angle SAM — apogee + max Mach matter; max g widened.
  'high-angle': [
    STATIC_MARGIN_BADGE,
    TW_BADGE_VERTICAL,
    FINENESS_BADGE,
    APOGEE_BADGE_HIGH_ANGLE,
    RANGE_BADGE_HIGH_ANGLE,
    MAX_G_BADGE_TACTICAL,
  ],

  // Mid-angle artillery / surface tactical.
  'mid-angle': [
    STATIC_MARGIN_BADGE,
    TW_BADGE_VERTICAL,
    FINENESS_BADGE,
    RANGE_BADGE_MID,
    MAX_Q_BADGE,
    MAX_G_BADGE_TACTICAL,
  ],

  // Horizontal launch — apogee/maxQ less informative; show range +
  // burn time instead. Fineness band widened, max-g raised.
  horizontal: [
    STATIC_MARGIN_BADGE,
    TW_BADGE_HORIZONTAL,
    FINENESS_BADGE_STUBBY,
    RANGE_BADGE_HORIZONTAL,
    BURN_TIME_BADGE,
    MAX_G_BADGE_TACTICAL,
  ],

  // Hypersonic glide vehicle — boost vertical preview, glide-phase
  // KPIs (Mach, range) take precedence.
  glide: [
    STATIC_MARGIN_BADGE,
    TW_BADGE_VERTICAL,
    FINENESS_BADGE,
    RANGE_BADGE_HIGH_ANGLE,
    MAX_MACH_BADGE_HYPERSONIC,
    MAX_G_BADGE_TACTICAL,
  ],
}

const ROCKET_DATA_BADGES: readonly BadgeSpec[] = [
  STATIC_MARGIN_BADGE,
  TW_BADGE_HORIZONTAL,
  FINENESS_BADGE_STUBBY,
  RANGE_BADGE_HORIZONTAL,
  BURN_TIME_BADGE,
  MAX_G_BADGE_TACTICAL,
]

/**
 * Family-agnostic badge profile for the Stage 1 live design panel.
 * Warning colors must follow authored rocket data, not Page 1.0's
 * classification label.
 */
export function getRocketDataBadgeProfile(): readonly BadgeSpec[] {
  return ROCKET_DATA_BADGES
}

export const DATA_ONLY_DESIGN_LAUNCH_ANGLE_DEG = 45

/**
 * Six-badge profile for the supplied family.
 *
 * Returns the vertical-mission default when `family` is null so a draft
 * still being filled in keeps showing the historical badges instead of
 * "—" placeholders.
 */
export function getBadgeProfile(
  family: CanonicalFamily | null,
): readonly BadgeSpec[] {
  if (family == null) return PROFILE_BADGES.vertical
  return PROFILE_BADGES[missionProfileFor(family)]
}

// ───────────────────────────────────────────────────────────────────────
// Range derivation from BallisticResult + launch angle
// ───────────────────────────────────────────────────────────────────────

/**
 * Vacuum-trajectory range estimate from the ballistic estimator output.
 *
 * The estimator integrates a 1-DoF along-trajectory state; altitude is
 * recovered as `pos × sin(theta)`. For a symmetric vacuum parabola the
 * horizontal range relates to the apogee and the launch angle by:
 *
 *     range = 4 × apogee / tan(theta)        for 0 < theta < 90
 *
 * Drag biases the actual range below this number, so the badge ok/warn
 * thresholds are calibrated as upper-bound expectations.
 *
 * Caveats:
 *   - Returns 0 when launch angle ≤ 0° or ≥ 90° (estimator does not
 *     produce a horizontal extent in those degenerate cases).
 *   - Returns 0 when apogee_m ≤ 0 (rocket failed to lift off).
 *   - Does NOT account for booster-cutoff range; the result is the
 *     full ground-to-ground vacuum-trajectory horizontal extent.
 */
export function deriveRangeM(
  apogeeM: number,
  launchAngleDeg: number,
): number {
  if (apogeeM <= 0) return 0
  if (launchAngleDeg <= 0 || launchAngleDeg >= 90) return 0
  const theta = (launchAngleDeg * Math.PI) / 180
  const tan = Math.tan(theta)
  if (tan <= 1e-9) return 0
  return (4 * apogeeM) / tan
}
