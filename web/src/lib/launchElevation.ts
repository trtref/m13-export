// SPDX-License-Identifier: Apache-2.0
// web/src/lib/launchElevation.ts
/**
 * J-MIS-LAUNCH-ELEVATION-UI (2026-06-05) — shared conversion helpers
 * between the operator-facing "elevation (° from horizontal)" display
 * convention and the canonical wire field `attitude_deg` (° from
 * vertical). Founding instance: user request 2026-06-05 — "زاوية الاطلاق
 * تحسب من المستوى العمودي ... اريدها ان تحسب من المستوى الافقي" ("the
 * launch angle is computed from the vertical plane ... I want it
 * computed from the horizontal plane").
 *
 * ## The two reference frames
 *
 * The launch attitude is the angle between the rocket's body axis and
 * the local horizontal/vertical plane at the moment of launch. JIHAD
 * carries TWO names for the same physical quantity because the wire
 * contract and the operator display use opposite conventions:
 *
 * | Convention          | Field name             | Range     | Mnemonic                  |
 * |---------------------|------------------------|-----------|---------------------------|
 * | from vertical       | `attitude_deg`         | [0, 90]   | 0 = straight up           |
 * | from horizontal     | `elevation_deg` (UI)   | [0, 90]   | 0 = horizontal, 90 = up   |
 *
 * Conversion: `elevation_deg = 90 − attitude_deg` (and vice versa).
 *
 * ## Why two conventions?
 *
 * The "from vertical" convention is the LEGACY field name baked into 38
 * catalog YAMLs (`recommended_mission.launch.attitude_deg`), the Python
 * `LaunchSetupSpec.attitude_deg`, the scenario compiler, ~25 test
 * fixtures, and the
 * `RunRequest.launch_pitch_deg = 90 − attitude_deg` wire mapping.
 * Renaming the field would be a Rule #14 cross-language schema bump on
 * dozens of files — Rule #15 minimum-blast-radius makes the surgical
 * fix to flip the UI display layer, not the schema.
 *
 * The "from horizontal" (elevation / quadrant) convention is what every
 * operator-facing surface in JIHAD uses (see the audit table in the
 * file header of `Page23LaunchSetup.vue` for the full sweep — every
 * surface except Stage 2.3 already used it):
 *
 *   * Stage 2.2 carrier_pitch_deg / vessel_pitch_deg: "+ve = nose-up"
 *   * Stage 3.3 pitchProgramBurnoutPitchDeg: "° above horizon"
 *   * Stage 4.1 launchPitchSigmaDeg: σ on launch pitch (from horizontal)
 *   * Stage 4.2 charts attitude axis: pitch (° above horizon)
 *   * GCS AttitudeHorizon: `0 = horizontal, +90 = nose vertical up`
 *   * Cesium / LaunchPlatformPreviewRail: elevation_deg internally
 *   * TopNav MissionSummary: launch_angle_deg (from horizontal)
 *   * RunRequest.launch_pitch_deg (the wire to the run pipeline)
 *
 * This module is the SINGLE SOURCE OF TRUTH for the conversion so that
 * any future operator-facing surface that needs to display launch
 * attitude can import these helpers instead of inlining `90 −` math
 * (Rule #23 reuse-without-coupling; Rule #15 root-cause prevents the
 * inlined-conversion drift that founded the wider sweep).
 *
 * ## Bounds
 *
 * The physical envelope is the same in both frames: a launch at 1°
 * elevation is the same physical orientation as 89° attitude (nearly
 * horizontal launch), and 90° elevation is the same as 0° attitude
 * (perfectly vertical). The Stage 2.3 input clamps elevation to
 * [1, 90] so:
 *
 *   * elevation = 1  ↔ attitude = 89  (nearly-horizontal, e.g. AT4 RPG)
 *   * elevation = 45 ↔ attitude = 45  (ballistic 45° optimum-range)
 *   * elevation = 60 ↔ attitude = 30  (typical SAM tower elevation)
 *   * elevation = 90 ↔ attitude = 0   (vertical-launch silo / VLS cell)
 *
 * The Stage 2.3 input refuses elevation = 0 (perfectly horizontal —
 * not a meaningful "launch" attitude in 6-DOF — the run pipeline would
 * see launch_pitch_deg = 0 with launch_pitch_sigma_deg providing the
 * scatter).
 *
 * @req SR-LAUNCH-UI-001 Rule #14 Rule #15 Rule #20 Rule #23 Rule #25
 */

/**
 * Clamp an elevation input from the operator to the [1, 90] launch
 * envelope. Refuses elevation = 0 (perfectly horizontal, not a
 * meaningful 6-DOF launch attitude) and elevation > 90 (over-vertical,
 * not physical). Mirrors the inverse of the Stage 2.3 input clamps:
 *
 *   * elevation = 1  ↔ attitude = 89
 *   * elevation = 90 ↔ attitude = 0
 *
 * Non-finite (NaN / Infinity) and undefined defaults to 90 (vertical)
 * so a malformed paste doesn't write garbage to the wire.
 *
 * @example
 *   clampElevationDeg(60)   → 60
 *   clampElevationDeg(0)    → 1   (clamp to floor)
 *   clampElevationDeg(95)   → 90  (clamp to ceiling)
 *   clampElevationDeg(NaN)  → 90  (safe default = vertical)
 */
export function clampElevationDeg(elevationDeg: number): number {
  if (!Number.isFinite(elevationDeg)) return 90
  return Math.max(1, Math.min(90, elevationDeg))
}

/**
 * Wrap a compass azimuth (°) into the canonical half-open [0, 360) range.
 *
 * Azimuth is a heading on the compass circle, so it WRAPS rather than
 * clamps: 360° is the same bearing as 0° (North), 450° is the same as
 * 90° (East), and −10° is the same as 350°. This is the single source
 * of truth for that wrap (Rule #23) — the Stage 2.3 azimuth input and
 * the lead-advisory azimuth copy action both call it so they cannot drift.
 *
 * The formula `((x % 360) + 360) % 360` is correct for the FULL real
 * line, including large-magnitude negatives — unlike the older inline
 * `(x + 360) % 360`, which left any value below −360 negative (e.g.
 * −450 → −90 in JavaScript, where `%` keeps the sign of the dividend).
 *
 * Non-finite (NaN / Infinity) defaults to 0 (North) so a malformed
 * paste never writes garbage to the wire (Rule #13).
 *
 * @example
 *   wrapAzimuthDeg(90)    → 90
 *   wrapAzimuthDeg(360)   → 0     (same bearing as North)
 *   wrapAzimuthDeg(450)   → 90    (full wrap, not "invalid")
 *   wrapAzimuthDeg(-10)   → 350
 *   wrapAzimuthDeg(-450)  → 270   (robust for < −360)
 *   wrapAzimuthDeg(NaN)   → 0     (safe default = North)
 */
export function wrapAzimuthDeg(azimuthDeg: number): number {
  if (!Number.isFinite(azimuthDeg)) return 0
  return ((azimuthDeg % 360) + 360) % 360
}

/**
 * `<ModifiedBadge>` formatter for a field-path holding a launch
 * `elevation_deg` value (° from HORIZONTAL — the canonical convention
 * used everywhere after J-LAUNCH-ELEVATION-UNIFY 2026-06-12). Renders
 * the value directly with no frame conversion so the badge tooltip and
 * the input field above it read the same way (Rule #88 disclosure
 * proximity: the source-tag travels with the value).
 *
 * `null` / `undefined` defer to the badge's default sentinels ("—"
 * for null, "<unset>" for undefined) so the operator sees the same
 * "missing-value" hint shape across the wizard.
 *
 * @example
 *   formatElevationDeg(35)        → "35° from horizontal"
 *   formatElevationDeg(90)        → "90° from horizontal"
 *   formatElevationDeg(null)      → "—"
 *   formatElevationDeg(undefined) → "<unset>"
 *   formatElevationDeg(NaN)       → "NaN"  (Rule #13 — surface the bad value)
 */
export function formatElevationDeg(v: unknown): string {
  if (v === null) return '—'
  if (v === undefined) return '<unset>'
  if (typeof v !== 'number') return String(v)
  if (!Number.isFinite(v)) return String(v)
  return `${v.toLocaleString(undefined, { maximumFractionDigits: 1 })}° from horizontal`
}
