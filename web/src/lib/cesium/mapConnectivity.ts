// SPDX-License-Identifier: Apache-2.0

/** Inputs are injectable so connectivity policy remains deterministic in tests. */
export interface MapConnectivityInputs {
  forcedOfflineFlag?: unknown;
  navigatorOnline?: boolean | null;
}

function isTruthyFlag(value: unknown): boolean {
  const normalized = String(value ?? "")
    .trim()
    .toLowerCase();
  return normalized === "1" || normalized === "true";
}

/**
 * Decide whether public map services may be contacted.
 *
 * The deployment flag is authoritative for air-gapped operation. Browser
 * `navigator.onLine` is only a fast hint: when it says online, the terrain
 * provider still has to complete a real network request and otherwise falls
 * back to the local Yemen cache.
 */
export function shouldUseOnlineMaps(
  inputs: MapConnectivityInputs = {},
): boolean {
  const forcedOfflineFlag =
    inputs.forcedOfflineFlag === undefined
      ? import.meta.env.VITE_JIHAD_CESIUM_OFFLINE
      : inputs.forcedOfflineFlag;
  if (isTruthyFlag(forcedOfflineFlag)) return false;

  const navigatorOnline =
    inputs.navigatorOnline === undefined
      ? typeof navigator === "undefined"
        ? null
        : navigator.onLine
      : inputs.navigatorOnline;
  return navigatorOnline !== false;
}
