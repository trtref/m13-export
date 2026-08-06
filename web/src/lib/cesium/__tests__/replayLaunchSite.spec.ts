import { describe, expect, it } from "vitest";

import { generateMockTelemetry } from "@/lib/mock-telemetry";
import {
  rebasePlaceholderExternalReplay,
  resolveReplayLaunchSite,
} from "../replayLaunchSite";

const fallback = { lat_deg: 15.0, lon_deg: 44.0, alt_m: 2000 };

describe("resolveReplayLaunchSite", () => {
  it("keeps replay identity ahead of a newer mutable draft", () => {
    expect(
      resolveReplayLaunchSite(
        { lat: 15.3694, lon: 44.191, alt: 2250 },
        { lat_deg: 30, lon_deg: 40, alt_m: 100 },
        fallback,
      ),
    ).toEqual({ latDeg: 15.3694, lonDeg: 44.191, altM: 2250 });
  });

  it("uses the authored launch site when legacy telemetry has no run origin", () => {
    expect(
      resolveReplayLaunchSite(
        null,
        { lat_deg: 12.5, lon_deg: 45.5, alt_m: 1700 },
        fallback,
      ),
    ).toEqual({ latDeg: 12.5, lonDeg: 45.5, altM: 1700 });
  });

  it("rejects non-finite coordinates and uses the documented fallback", () => {
    expect(
      resolveReplayLaunchSite(
        { lat: Number.NaN, lon: 44.191, alt: 2250 },
        { lat_deg: Number.NaN, lon_deg: 45.5, alt_m: 1700 },
        fallback,
      ),
    ).toEqual({ latDeg: 15, lonDeg: 44, altM: 2000 });
  });
});

describe("rebasePlaceholderExternalReplay", () => {
  it("rebases the known zero-coordinate placeholder from N/E offsets", () => {
    const dataset = generateMockTelemetry({ dt: 1, seed: 42 });
    for (const sample of dataset.samples) {
      sample.lat = 0;
      sample.lon = 0;
    }
    dataset.samples[0].north_m = 0;
    dataset.samples[0].east_m = 0;
    dataset.samples[1].north_m = 1_000;
    dataset.samples[1].east_m = 500;
    dataset.meta.launchSite = { lat: 0, lon: 0, alt: 0 };
    dataset.meta.impactSite = { lat: 0, lon: 0, alt: 0 };

    const result = rebasePlaceholderExternalReplay(dataset, fallback);

    expect(result.geodeticOrigin).toBe("mission-rebased");
    expect(result.dataset).not.toBe(dataset);
    expect(result.dataset.meta.launchSite).toEqual({
      lat: fallback.lat_deg,
      lon: fallback.lon_deg,
      alt: fallback.alt_m,
    });
    expect(result.dataset.samples[0]).toMatchObject({
      lat: fallback.lat_deg,
      lon: fallback.lon_deg,
    });
    expect(result.dataset.samples[1].lat).toBeGreaterThan(fallback.lat_deg);
    expect(result.dataset.samples[1].lon).toBeGreaterThan(fallback.lon_deg);
    expect(result.dataset.meta.impactSite.lat).toBe(
      result.dataset.samples.at(-1)?.lat,
    );
  });

  it("preserves a recording carrying real coordinates byte-for-byte", () => {
    const dataset = generateMockTelemetry({ dt: 1, seed: 42 });
    const before = dataset.samples.map(({ lat, lon }) => ({ lat, lon }));

    const result = rebasePlaceholderExternalReplay(dataset, {
      lat_deg: 30,
      lon_deg: 40,
      alt_m: 100,
    });

    expect(result.geodeticOrigin).toBe("recorded");
    expect(result.dataset).toBe(dataset);
    expect(result.dataset.samples.map(({ lat, lon }) => ({ lat, lon }))).toEqual(
      before,
    );
  });

  it("feeds the rebased meta origin directly to the Cesium resolver", () => {
    const dataset = generateMockTelemetry({ dt: 1, seed: 42 });
    for (const sample of dataset.samples) {
      sample.lat = 0;
      sample.lon = 0;
    }
    const rebased = rebasePlaceholderExternalReplay(dataset, fallback);

    expect(
      resolveReplayLaunchSite(
        rebased.dataset.meta.launchSite,
        { lat_deg: 1, lon_deg: 2, alt_m: 3 },
        { lat_deg: 4, lon_deg: 5, alt_m: 6 },
      ),
    ).toEqual({ latDeg: 15, lonDeg: 44, altM: 2000 });
  });
});
