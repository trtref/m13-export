// SPDX-License-Identifier: Apache-2.0

/** The semantic reference carried by `TelemetrySample.alt`. */
export type TelemetryAltitudeReference = "launch_relative" | "absolute";

export interface TelemetryAltitudeLike {
  alt: number;
  alt_world_m?: number;
}

/**
 * Resolve the absolute height Cesium must receive.
 *
 * `alt_world_m` is authoritative when the backend emitted `geodetic_lla`.
 * "World" is deliberately datum-neutral here: some mission inputs are MSL
 * while geodetic engines commonly use HAE, and this renderer must preserve the
 * run's numeric vertical reference rather than silently claim a conversion it
 * did not perform. Legacy/mock launch-relative data is translated by the run's
 * launch altitude. No zero clamp is applied because below-sea-level sites are
 * valid.
 */
export function resolveTelemetryWorldAltitudeM(
  sample: TelemetryAltitudeLike,
  launchAltitudeM: number | null | undefined,
  reference: TelemetryAltitudeReference,
): number {
  if (Number.isFinite(sample.alt_world_m)) return sample.alt_world_m as number;

  const sampleAltitudeM = Number.isFinite(sample.alt) ? sample.alt : 0;
  if (reference !== "launch_relative") return sampleAltitudeM;
  const originAltitudeM = Number.isFinite(launchAltitudeM)
    ? (launchAltitudeM as number)
    : 0;
  return originAltitudeM + sampleAltitudeM;
}
