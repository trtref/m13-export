// SPDX-License-Identifier: Apache-2.0

/**
 * Fixed equinox noon is the deterministic astronomical anchor for Cinema.
 * The launch longitude offset below moves that instant to local solar noon,
 * keeping Cesium's physical sun/atmosphere in daylight without consulting the
 * operator workstation clock.
 */
export const CINEMA_DAYLIGHT_EQUINOX_NOON_UTC_ISO =
  "2026-03-20T12:00:00Z";

const SECONDS_PER_SOLAR_DEGREE = 24 * 60 * 60 / 360;

/** Seconds to add to 12:00 UTC so it becomes local solar noon at longitude. */
export function cinemaLocalSolarNoonOffsetS(longitudeDeg: number): number {
  if (
    !Number.isFinite(longitudeDeg) ||
    longitudeDeg < -180 ||
    longitudeDeg > 180
  ) {
    throw new RangeError(
      `Cinema daylight longitude must be finite within [-180, 180] deg; got ${longitudeDeg}`,
    );
  }
  // East-positive longitude reaches noon before Greenwich; west-positive UTC
  // offset therefore moves the common equinox anchor in the opposite sign.
  return -longitudeDeg * SECONDS_PER_SOLAR_DEGREE;
}
