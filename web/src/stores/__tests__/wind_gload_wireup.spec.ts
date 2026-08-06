// SPDX-License-Identifier: Apache-2.0
//
// Vitest regression guard for the R3.x variable-wind + g-load envelope
// wire-up. Locks two contracts:
//
//   1. ``windLayersToProfile`` — converts Page27Environment's
//      meteorological tuples (altitude / speed / heading) into the NED
//      vector format the server's RunRequest.wind_profile expects, with
//      the meteorological "blowing FROM" sign convention.
//
//   2. ``RunVerdict`` carries optional ``wind`` + ``gLoad`` reports —
//      both are typed (no any) and default to null on legacy runs.
//
// @req SR-AER-WIND-001 SR-CONS-GLOAD-001
import { describe, expect, it } from "vitest";
import { windLayersToProfile, type MissionWindLayer } from "../useSimStore";
import type { RunVerdict } from "@/types/sim";

describe("windLayersToProfile", () => {
  it("returns an empty array for null / empty input", () => {
    expect(windLayersToProfile(null)).toEqual([]);
    expect(windLayersToProfile(undefined)).toEqual([]);
    expect(windLayersToProfile([])).toEqual([]);
  });

  it('uses meteorological "blowing FROM" sign convention', () => {
    // 0° = wind from the north → NED vector points -N (rocket feels
    // wind pushing south).
    const fromN: MissionWindLayer[] = [
      { altitude_m: 0, speed_mps: 10, heading_deg: 0 },
    ];
    const profile = windLayersToProfile(fromN);
    expect(profile).toHaveLength(1);
    expect(profile[0].north_m_s).toBeCloseTo(-10, 6);
    expect(profile[0].east_m_s).toBeCloseTo(0, 6);
  });

  it("rotates 90° east → -E vector", () => {
    // 90° = wind from the east → NED vector points -E.
    const fromE: MissionWindLayer[] = [
      { altitude_m: 1000, speed_mps: 5, heading_deg: 90 },
    ];
    const profile = windLayersToProfile(fromE);
    expect(profile[0].north_m_s).toBeCloseTo(0, 6);
    expect(profile[0].east_m_s).toBeCloseTo(-5, 6);
  });

  it("preserves altitude and clamps negatives to zero", () => {
    const layers: MissionWindLayer[] = [
      { altitude_m: -500, speed_mps: 3, heading_deg: 270 },
      { altitude_m: 5000, speed_mps: 12, heading_deg: 270 },
    ];
    const profile = windLayersToProfile(layers);
    expect(profile[0].altitude_m).toBe(0);
    expect(profile[1].altitude_m).toBe(5000);
  });

  it("always sets down_m_s to zero (vertical wind not surfaced)", () => {
    const layers: MissionWindLayer[] = [
      { altitude_m: 0, speed_mps: 10, heading_deg: 45 },
      { altitude_m: 1000, speed_mps: 20, heading_deg: 180 },
    ];
    for (const node of windLayersToProfile(layers)) {
      expect(node.down_m_s).toBe(0);
    }
  });

  it("drops nodes whose altitude is non-finite", () => {
    const layers = [
      { altitude_m: 0, speed_mps: 5, heading_deg: 270 },
      { altitude_m: NaN, speed_mps: 10, heading_deg: 0 },
      { altitude_m: 1000, speed_mps: 8, heading_deg: 90 },
    ];
    const profile = windLayersToProfile(layers);
    expect(profile).toHaveLength(2);
    expect(profile.map((n) => n.altitude_m)).toEqual([0, 1000]);
  });
});

describe("RunVerdict shape", () => {
  it("accepts wind + gLoad reports without losing type safety", () => {
    const v: RunVerdict = {
      status: "pass",
      startedAt: null,
      endedAt: null,
      kpis: {},
      ablation: null,
      spin: null,
      wind: {
        profile_active: true,
        nodes_supplied: 4,
        max_wind_speed_m_s: 25.5,
        max_wind_altitude_m: 12000,
      },
      gLoad: {
        g_load_max_configured: 50,
        peak_g_load: 32.4,
        peak_time_s: 8.7,
        violated: false,
      },
    };
    // The presence of the typed properties is the test — TS would have
    // failed compilation if either field were spelled wrong or wrong-typed.
    expect(v.wind?.nodes_supplied).toBe(4);
    expect(v.gLoad?.violated).toBe(false);
  });

  it("keeps wind / gLoad nullable for legacy runs", () => {
    const v: RunVerdict = {
      status: "pass",
      startedAt: null,
      endedAt: null,
      kpis: {},
      ablation: null,
      spin: null,
      wind: null,
      gLoad: null,
    };
    expect(v.wind).toBeNull();
    expect(v.gLoad).toBeNull();
  });
});
