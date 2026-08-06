// SPDX-License-Identifier: Apache-2.0

import type { TelemetryDataset, TelemetrySample } from "@/lib/mock-telemetry";
import { nedToGeographic } from "@/lib/geo-projection";

export interface ReplayLaunchSite {
  lat: number;
  lon: number;
  alt: number;
}

export interface AuthoredLaunchSite {
  lat_deg: number;
  lon_deg: number;
  alt_m: number;
}

export interface CesiumLaunchSite {
  latDeg: number;
  lonDeg: number;
  altM: number;
}

export type ExternalReplayGeodeticOrigin = "recorded" | "mission-rebased";

export interface RebasedExternalReplay {
  dataset: TelemetryDataset;
  geodeticOrigin: ExternalReplayGeodeticOrigin;
}

function hasFiniteCoordinates(
  site: ReplayLaunchSite | null | undefined,
): site is ReplayLaunchSite {
  return Boolean(
    site && Number.isFinite(site.lat) && Number.isFinite(site.lon),
  );
}

function hasFiniteAuthoredCoordinates(
  site: AuthoredLaunchSite | null | undefined,
): site is AuthoredLaunchSite {
  return Boolean(
    site && Number.isFinite(site.lat_deg) && Number.isFinite(site.lon_deg),
  );
}

/**
 * Bind a replay to the coordinates captured by its run.
 *
 * The mutable mission draft is only a fallback for legacy/no-run datasets.
 * This prevents editing the draft after a run from moving old telemetry to a
 * different launch site (Rules #73/#89). The caller supplies the application's
 * documented visual fallback so this helper never invents a location.
 */
export function resolveReplayLaunchSite(
  runSite: ReplayLaunchSite | null | undefined,
  authoredSite: AuthoredLaunchSite | null | undefined,
  fallbackSite: AuthoredLaunchSite,
): CesiumLaunchSite {
  if (hasFiniteCoordinates(runSite)) {
    return {
      latDeg: runSite.lat,
      lonDeg: runSite.lon,
      altM: Number.isFinite(runSite.alt) ? runSite.alt : 0,
    };
  }
  const source = hasFiniteAuthoredCoordinates(authoredSite)
    ? authoredSite
    : fallbackSite;
  return {
    latDeg: source.lat_deg,
    lonDeg: source.lon_deg,
    altM: Number.isFinite(source.alt_m) ? source.alt_m : 0,
  };
}

function isZeroGeodeticPlaceholder(dataset: TelemetryDataset): boolean {
  if (dataset.samples.length === 0) return false;
  return dataset.samples.every(
    (sample) => sample.lat === 0 && sample.lon === 0,
  );
}

/**
 * Re-anchor the exact zero-coordinate placeholder produced by CSV/JSONL
 * archives that had no geographic columns. Any recording carrying at least
 * one non-zero coordinate is returned untouched, preserving its recorded
 * geographic identity. The returned dataset is a new object only when a
 * rebase is necessary, so validation can complete before the store commits it.
 */
export function rebasePlaceholderExternalReplay(
  dataset: TelemetryDataset,
  authoredSite: AuthoredLaunchSite,
): RebasedExternalReplay {
  if (!hasFiniteAuthoredCoordinates(authoredSite)) {
    throw new TypeError(
      "A finite mission launch site is required to anchor external telemetry",
    );
  }
  if (!isZeroGeodeticPlaceholder(dataset)) {
    return { dataset, geodeticOrigin: "recorded" };
  }

  const origin = {
    lat: authoredSite.lat_deg,
    lon: authoredSite.lon_deg,
    alt: Number.isFinite(authoredSite.alt_m) ? authoredSite.alt_m : 0,
  };
  const samples: TelemetrySample[] = dataset.samples.map((sample) => {
    const northM =
      typeof sample.north_m === "number" && Number.isFinite(sample.north_m)
        ? sample.north_m
        : 0;
    const eastM =
      typeof sample.east_m === "number" && Number.isFinite(sample.east_m)
        ? sample.east_m
        : 0;
    const geographic = nedToGeographic(origin, {
      north_m: northM,
      east_m: eastM,
    });
    return { ...sample, lat: geographic.lat, lon: geographic.lon };
  });
  const last = samples[samples.length - 1];
  return {
    dataset: {
      ...dataset,
      samples,
      meta: {
        ...dataset.meta,
        launchSite: { lat: origin.lat, lon: origin.lon, alt: origin.alt },
        impactSite: {
          ...dataset.meta.impactSite,
          lat: last.lat,
          lon: last.lon,
        },
      },
    },
    geodeticOrigin: "mission-rebased",
  };
}
