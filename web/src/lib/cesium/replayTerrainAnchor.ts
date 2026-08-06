/**
 * Uniform vertical-datum correction for an external replay.
 *
 * The source trajectory remains immutable. The returned offset is added only
 * to rendered world altitudes, placing the t=0 finite-body support on the
 * resolved surface while preserving every relative altitude delta.
 */
export function replayTerrainDatumOffsetM(
  renderedReferenceAltitudeM: number,
  surfaceAltitudeM: number,
  finiteBodySupportM: number,
  contactMarginM: number,
): number {
  for (const [name, value] of Object.entries({
    renderedReferenceAltitudeM,
    surfaceAltitudeM,
    finiteBodySupportM,
    contactMarginM,
  })) {
    if (!Number.isFinite(value)) {
      throw new TypeError(`${name} must be finite`);
    }
  }
  return (
    surfaceAltitudeM +
    Math.max(0, finiteBodySupportM) +
    Math.max(0, contactMarginM) -
    renderedReferenceAltitudeM
  );
}
