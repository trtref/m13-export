export const REPLAY_AXIS_CONVENTIONS = [
  "ned-frd",
  "ned-frd-reverse-longitudinal",
] as const;

export type ReplayAxisConvention = (typeof REPLAY_AXIS_CONVENTIONS)[number];

export type ReplayModelBasis =
  | "cesium-x-forward"
  | "three-y-forward";

export type QuaternionComponents = readonly [
  x: number,
  y: number,
  z: number,
  w: number,
];

/**
 * Local-model correction applied after the source body→NED attitude.
 *
 * Canonical recordings use NED world axes and an FRD body. The authored
 * rocket nose is its positive longitudinal axis. Some imported meshes encode
 * that longitudinal axis backwards; the explicit reverse option turns the
 * model 180° about an axis perpendicular to its semantic nose without touching
 * position, telemetry, or chart values. Cesium entities use local +X as the
 * nose; the authored Three build group uses local +Y. Those bases therefore
 * require different raw correction quaternions for the same semantic action.
 */
export function replayAxisCorrectionQuaternion(
  convention: ReplayAxisConvention,
  basis: ReplayModelBasis,
): QuaternionComponents {
  switch (convention) {
    case "ned-frd":
      return [0, 0, 0, 1];
    case "ned-frd-reverse-longitudinal":
      return basis === "cesium-x-forward"
        ? [0, 1, 0, 0]
        : [1, 0, 0, 0];
    default: {
      const exhaustive: never = convention;
      throw new TypeError(`Unsupported replay axis convention: ${exhaustive}`);
    }
  }
}

/** Right-multiply a source attitude by the local-model correction. */
export function correctReplayQuaternion(
  source: QuaternionComponents,
  convention: ReplayAxisConvention,
  basis: ReplayModelBasis,
): QuaternionComponents {
  const [ax, ay, az, aw] = source;
  const [bx, by, bz, bw] = replayAxisCorrectionQuaternion(convention, basis);
  return [
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ];
}
