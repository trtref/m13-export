// SPDX-License-Identifier: Apache-2.0
//
// Pure layout maths for the Stage-1 Cesium vehicle preview.
// CATEGORY: design_only

/** The authored model occupies this vertical fraction of the square viewport. */
export const CESIUM_VEHICLE_VERTICAL_FILL = 0.78;

/**
 * Project an authored axial station onto the static preview.
 *
 * `xFromNoseM=0` is the nose and `xFromNoseM=authoredLengthM` is the tail.
 * The output is a percentage so the overlay remains resolution-independent.
 */
export function axialPositionPercent(
  xFromNoseM: number,
  authoredLengthM: number,
  verticalFill = CESIUM_VEHICLE_VERTICAL_FILL,
): number | null {
  if (
    !Number.isFinite(xFromNoseM) ||
    !Number.isFinite(authoredLengthM) ||
    !Number.isFinite(verticalFill) ||
    authoredLengthM <= 0 ||
    verticalFill <= 0 ||
    verticalFill > 1
  ) {
    return null;
  }

  const normalized = Math.min(1, Math.max(0, xFromNoseM / authoredLengthM));
  const insetPercent = ((1 - verticalFill) / 2) * 100;
  return insetPercent + normalized * verticalFill * 100;
}

/** Axial midpoint used by the static-margin callout. */
export function staticMarginMidpointFromNoseM(
  cpFromNoseM: number,
  cgFromNoseM: number,
): number | null {
  if (!Number.isFinite(cpFromNoseM) || !Number.isFinite(cgFromNoseM)) {
    return null;
  }
  return (cpFromNoseM + cgFromNoseM) / 2;
}

export interface EngineeringCalloutPercents {
  cg: number;
  sm: number;
  cp: number;
}

/**
 * Preserve axial ordering while giving adjacent instrument cells enough room.
 * The SVG leader keeps its source-backed body anchor; only the outer DOM cell
 * is spread, so close CP/CG/SM stations remain both truthful and readable.
 */
export function separateEngineeringCalloutPercents(
  source: EngineeringCalloutPercents,
  minimumGapPercent = 10,
  minimumPercent = 5,
  maximumPercent = 95,
): EngineeringCalloutPercents {
  const entries = (
    Object.entries(source) as [keyof EngineeringCalloutPercents, number][]
  )
    .map(
      ([key, value]) =>
        [
          key,
          Math.min(maximumPercent, Math.max(minimumPercent, value)),
        ] as const,
    )
    .sort((left, right) => left[1] - right[1]);

  for (let index = 1; index < entries.length; index += 1) {
    entries[index] = [
      entries[index][0],
      Math.max(entries[index][1], entries[index - 1][1] + minimumGapPercent),
    ];
  }

  const overflow = Math.max(0, entries[entries.length - 1][1] - maximumPercent);
  const underflow = Math.max(0, minimumPercent - (entries[0][1] - overflow));
  const shift = underflow - overflow;
  const result = {} as EngineeringCalloutPercents;
  for (const [key, value] of entries) result[key] = value + shift;
  return result;
}
