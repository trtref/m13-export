/**
 * Propellant-consistency clip — TS mirror of
 * `py_glue/m13_py/server/_propulsion_consistency.py` (J-GAP25, Rule #14/#23).
 *
 * @req SR-UX-PROPULSION-CLIP-001
 */

/** Standard gravity — mirrors `jihad::constants::G0` + Python `G0_MS2`. */
export const G0_MS2 = 9.80665

/**
 * Clip engages only when requested burn overshoots propellant by more than
 * this fraction. Matches Python `_OVERSHOOT_TOLERANCE` bit-for-bit.
 */
export const PROPULSION_BURN_OVERSHOOT_TOLERANCE = 1.01

/**
 * Return the physics-limited solid burn time (s).
 *
 * Clips `requestedBurnS` to `propellantKg / ṁ` when constant-thrust mass flow
 * would exhaust propellant before the requested shutoff. Returns the requested
 * value unchanged when the triple is consistent or inputs are non-finite /
 * non-positive (caller keeps legacy behaviour).
 */
export function realizedSolidBurnTimeS(
  thrustN: number,
  ispS: number,
  requestedBurnS: number,
  propellantKg: number,
): number {
  if (
    !Number.isFinite(thrustN) ||
    !Number.isFinite(ispS) ||
    !Number.isFinite(requestedBurnS) ||
    !Number.isFinite(propellantKg)
  ) {
    return requestedBurnS
  }
  if (
    thrustN <= 0 ||
    ispS <= 0 ||
    requestedBurnS <= 0 ||
    propellantKg <= 0
  ) {
    return requestedBurnS
  }

  const massFlow = thrustN / (ispS * G0_MS2)
  if (massFlow <= 0) return requestedBurnS

  const consumed = massFlow * requestedBurnS
  if (consumed > propellantKg * PROPULSION_BURN_OVERSHOOT_TOLERANCE) {
    return propellantKg / massFlow
  }
  return requestedBurnS
}
