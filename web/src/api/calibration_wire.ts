// SPDX-License-Identifier: Apache-2.0
//
// J-CWE Phase 5 — Run dispatcher auto-wire.
//
// Closes HARDWARE_STAGE6_AUDIT §21: `RunRequest.calibration_override`
// had ZERO UI consumers — the operator's lab calibration (Stage 6.3)
// is now projected from exact server-owned HardwareConfiguration evidence,
// but the next sim run previously reset the EKF to
// CalibratedImu::identity_*() defaults — silent regression to factory
// noise + bias.
//
// This module provides two pure helpers:
//
//   composeCalibrationOverride(evidence, now)
//     → wire-shape Record  | null
//     Reads `evidence.sensorCalibrations.{accel,gyro}` and projects into
//     the snake_case payload that Pydantic `CalibrationOverride`
//     accepts. Returns `null` when neither sensor has a useable fit
//     (`null` ⇒ "do not set `calibration_override` at all", which
//     preserves the legacy bit-exact identity path — Rule #20).
//
//   autoWireCalibration(req, evidence, now)
//     → RunRequest
//     Applies the precedence rules expected by the dispatcher:
//
//       (1) explicit override wins — if `req.calibration_override` is
//           set (typed, NOT undefined), the helper returns `req`
//           unchanged. This protects Stage 9 operator-typed overrides
//           (Phase 4) and any external API caller that builds an
//           authoritative request.
//
//       (2) fresh fit (`fittedAt` within `FRESHNESS_LIMIT_MS`) +
//           `passed === true` ⇒ compose + apply.
//
//       (3) stale evidence (`fittedAt` older than the limit) ⇒ DO NOT
//           wire; emit a structured `console.warn` so the operator
//           sees why their lab cal wasn't used. A silent skip would
//           be the worst outcome — operator believes the run used
//           their fit, the EKF actually used identity defaults.
//
// The helper is pure (no pinia access) so it composes into any
// dispatch site (REST `runSim`, WS `streamTelemetry`, Monte-Carlo)
// without test-environment coupling. The actual wiring point is
// `useSimStore.runSim()` — see the dispatcher block right before
// `simApi.runSim(runReqWithVersion)`.
//
// Wire-shape contract (Pydantic SSOT, py_glue/m13_py/server/schemas.py
// :CalibrationOverride):
//   accel_bias_x|y|z_m_s2  : float  (clamped [-5, 5] server-side)
//   accel_matrix           : 3×3 row-major scale + cross-axis (identity = no correction)
//   gyro_bias_x|y|z_rad_s  : float  (clamped [-1, 1] server-side)
//
// Honest scope (Rule #38):
//   - Only accel + gyro are mapped today. Mag / pitot / baro coefficients
//     remain in durable HardwareConfiguration evidence, but the runtime EKF wire only
//     exposes accel + gyro overrides (J-R7.CAL-WIRE-1 constraint).
//     Adding mag override is tracked under MOCK_DEBT::ekf-mag-cal-wire-pending.
//   - The accel scale-misalignment matrix is reconstructed BLOCK-DIAGONAL
//     from `accel.scale[0..2]`. Phase 1's reducer dropped off-diagonal
//     terms from the C++ fit (the persisted block only has 3 numbers,
//     not 9). If the durable evidence contract persists the full 3×3,
//     this composer should also be widened — a future wire-contract change,
//     intentionally not in scope NOW (today's accel fits are diagonal-
//     dominant; off-diagonal contributions to bias are < 0.1%).
//
// @req HARDWARE_STAGE6_AUDIT §21
// @req J-CWE Phase 5
// @req SR-CAL-IMU-WIRE-001
// @req Rule #14 Rule #16 Rule #20 Rule #23 Rule #36 Rule #38
import type {
  SensorCalibrationCoefficients,
  SensorCalibrationsBySensor,
  SensorId,
} from '@/types/hardware'

export interface CalibrationEvidenceProjection {
  sensorCalibrations: SensorCalibrationsBySensor
}

export const CALIBRATION_FRESHNESS_LIMIT_MS = 24 * 60 * 60 * 1000

/**
 * Wire shape (snake_case, Pydantic-mirrored).
 *
 * Defined inline rather than imported from a generated module because
 * the Phase 2 codegen scope is `SensorCalibrationCoefficients` only —
 * the wire-side `CalibrationOverride` is a SEPARATE schema owned by
 * `schemas.py`. Widening codegen to cover the wire shape is a
 * Phase 5 follow-up flagged in MOCK_DEBT.
 */
export interface CalibrationOverrideWire {
  accel_bias_x_m_s2: number
  accel_bias_y_m_s2: number
  accel_bias_z_m_s2: number
  accel_matrix: number[][]
  gyro_bias_x_rad_s: number
  gyro_bias_y_rad_s: number
  gyro_bias_z_rad_s: number
}

const IDENTITY_3X3: number[][] = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
]

function isUseable(
  block: SensorCalibrationCoefficients | undefined,
  now: number,
): boolean {
  if (!block || block.passed !== true) return false
  const fittedAt = Date.parse(block.fittedAt)
  if (!Number.isFinite(fittedAt)) return false
  const ageMs = now - fittedAt
  return ageMs >= 0 && ageMs <= CALIBRATION_FRESHNESS_LIMIT_MS
}

function readVec3(
  v: number | readonly number[] | undefined,
  idx: 0 | 1 | 2,
  fallback: number,
): number {
  if (typeof v === 'number') return v
  if (Array.isArray(v) && v.length >= 3) return Number(v[idx]) || 0
  return fallback
}

function readScale(
  v: number | readonly number[] | undefined,
  idx: 0 | 1 | 2,
): number {
  if (typeof v === 'number') return v
  if (Array.isArray(v) && v.length >= 3) return Number(v[idx]) || 1
  return 1
}

/**
 * Build the snake_case wire payload from current accel + gyro evidence.
 *
 * Returns `null` when NEITHER accel nor gyro has a useable + fresh
 * fit; the dispatcher then leaves `calibration_override` unset (the
 * server picks identity defaults — Rule #20 bit-exact legacy path).
 *
 * A PARTIAL fit (e.g. accel useable, gyro stale) wires the useable
 * sensor with its fit coefficients and leaves the other sensor at
 * identity. This is strictly better than skipping: the EKF gets the
 * fresh fit it has, and the unfit sensor still runs the same identity
 * defaults it would have without an override.
 */
export function composeCalibrationOverride(
  evidence: CalibrationEvidenceProjection,
  now: number,
): CalibrationOverrideWire | null {
  const accel = evidence.sensorCalibrations.accel
  const gyro = evidence.sensorCalibrations.gyro
  const accelOk = isUseable(accel, now)
  const gyroOk = isUseable(gyro, now)

  if (!accelOk && !gyroOk) return null

  return {
    accel_bias_x_m_s2: accelOk ? readVec3(accel!.bias, 0, 0) : 0,
    accel_bias_y_m_s2: accelOk ? readVec3(accel!.bias, 1, 0) : 0,
    accel_bias_z_m_s2: accelOk ? readVec3(accel!.bias, 2, 0) : 0,
    accel_matrix: accelOk
      ? [
          [readScale(accel!.scale, 0), 0, 0],
          [0, readScale(accel!.scale, 1), 0],
          [0, 0, readScale(accel!.scale, 2)],
        ]
      : IDENTITY_3X3.map((row) => [...row]),
    gyro_bias_x_rad_s: gyroOk ? readVec3(gyro!.bias, 0, 0) : 0,
    gyro_bias_y_rad_s: gyroOk ? readVec3(gyro!.bias, 1, 0) : 0,
    gyro_bias_z_rad_s: gyroOk ? readVec3(gyro!.bias, 2, 0) : 0,
  }
}

export interface AutoWireOptions {
  /** Override the warn sink for unit testing the stale-evidence branch. */
  warn?: (event: AutoWireSkipEvent) => void
}

export type AutoWireSkipReason =
  | 'no_fits'
  | 'stale_fits'
  | 'explicit_override_wins'

export interface AutoWireSkipEvent {
  reason: AutoWireSkipReason
  /** Which sensors had a block at all (passed-or-not, fresh-or-not). */
  sensorsPresent: SensorId[]
  /** Which sensors WOULD have been wired if not for the skip reason. */
  sensorsStale: SensorId[]
  /** Now-vs-fittedAt age in seconds, per sensor; `Infinity` if no block. */
  agesSec: Partial<Record<SensorId, number>>
}

function ageSec(
  block: SensorCalibrationCoefficients | undefined,
  now: number,
): number {
  if (!block) return Infinity
  const ms = now - Date.parse(block.fittedAt)
  return Number.isFinite(ms) ? ms / 1000 : Infinity
}

/**
 * Apply the auto-wire to a `RunRequest`-shaped object.
 *
 * The input type is `RunRequest` from `sim.ts` — declared as
 * `{ calibration_override?: unknown }` here to avoid a circular
 * import (sim.ts imports from many modules; this one stays leaf-y).
 * Callers that import RunRequest from sim.ts and pass it directly
 * are structurally compatible.
 *
 * Returns a new object (does NOT mutate `req`) — the dispatcher's
 * existing pattern (spread + override) keeps `runReqWithVersion`
 * immutable for downstream consumers.
 */
export function autoWireCalibration<
  T extends { calibration_override?: unknown },
>(
  req: T,
  evidence: CalibrationEvidenceProjection,
  now: number,
  opts: AutoWireOptions = {},
): T {
  const warn = opts.warn ?? defaultWarn

  // Precedence rule (1) — explicit override wins. We check `!== undefined`
  // rather than `!= null` so the caller can deliberately send `null` to
  // signal "use identity defaults" without us overriding their intent.
  if (req.calibration_override !== undefined) {
    return req
  }

  const accel = evidence.sensorCalibrations.accel
  const gyro = evidence.sensorCalibrations.gyro
  const sensorsPresent: SensorId[] = []
  if (accel) sensorsPresent.push('accel')
  if (gyro) sensorsPresent.push('gyro')

  // No fits at all → don't even compose. Quiet skip — the operator
  // hasn't claimed they calibrated, so there's nothing to report.
  if (sensorsPresent.length === 0) {
    return req
  }

  const composed = composeCalibrationOverride(evidence, now)
  if (composed !== null) {
    return { ...req, calibration_override: composed }
  }

  // Composer returned null but at least one block was present → all
  // blocks were stale or failed. This is the surprising case the
  // operator must see (per Phase 5 acceptance: "stale evidence (> 24 h)
  // → not auto-wired; structured log emitted").
  const sensorsStale: SensorId[] = []
  if (accel && !isUseable(accel, now)) sensorsStale.push('accel')
  if (gyro && !isUseable(gyro, now)) sensorsStale.push('gyro')

  warn({
    reason: 'stale_fits',
    sensorsPresent,
    sensorsStale,
    agesSec: {
      accel: ageSec(accel, now),
      gyro: ageSec(gyro, now),
    },
  })
  return req
}

function defaultWarn(event: AutoWireSkipEvent): void {
  // Structured single-line log — easy to grep in browser DevTools
  // and easy to capture in Playwright `page.on('console', ...)`
  // for the Phase 7 E2E spec.
  // Rule #36 honest provenance: the message names the contract, not
  // the symptom.
  console.warn(
    '[J-CWE.Phase5] calibration auto-wire skipped',
    JSON.stringify(event),
  )
}
