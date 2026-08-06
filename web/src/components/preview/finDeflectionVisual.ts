// SPDX-License-Identifier: Apache-2.0

/**
 * Shared display boundary for actuator fin telemetry.
 *
 * The run wire carries post-actuator `fin_deflections` in radians. Both the
 * Three.js replay and the Cesium GLB node transforms consume this helper so a
 * scrubber time maps to one deterministic physical pose in every world mode.
 */
export const MAX_VISUAL_FIN_DEFLECTION_RAD = Math.PI / 2;
export const LOGGED_FIN_CHANNEL_COUNT = 4;

export function loggedFinDeflectionRad(
  values: readonly number[] | null | undefined,
  index: number,
): number {
  const value = values?.[index];
  if (typeof value !== "number" || !Number.isFinite(value)) return 0;
  return Math.max(
    -MAX_VISUAL_FIN_DEFLECTION_RAD,
    Math.min(MAX_VISUAL_FIN_DEFLECTION_RAD, value),
  );
}

export function loggedFinDeflectionVector(
  values: readonly number[] | null | undefined,
  count: number,
): number[] {
  return Array.from({ length: Math.max(0, count) }, (_, index) =>
    loggedFinDeflectionRad(values, index),
  );
}
