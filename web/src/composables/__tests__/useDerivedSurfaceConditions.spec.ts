// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5B — useDerivedSurfaceConditions consistency guard.
//
// The surface temperature + pressure are DERIVED from the (profile, altitude)
// pair via the SAME frozen CSV the run consumes, so a hand-typed value can never
// silently contradict the profile (Rule #37 + Rule #74). This spec pins:
//   (1) the derived °C / hPa reproduce the CSV node values bit-exactly
//       (K−273.15 / Pa÷100) — the cross-field-invariant baseline;
//   (2) altitude interpolation is linear + clamp-at-bounds (matches the C++
//       AtmosphereModel interpolator, Rule #14);
//   (3) a missing altitude collapses to sea level (0 m), not an error;
//   (4) a load failure surfaces `error` + leaves the values null (honest "—",
//       Rule #36) rather than a fabricated number;
//   (5) changing the profile ref re-derives.
//
// The real committed ISA table is fed through a fake fetch so the test is
// hermetic + deterministic (Rule #20).
//
// @req SR-ENV-ATM-MSIS-001 Rule #37 Rule #74 Rule #14 Rule #36
import { afterEach, describe, expect, it, vi } from "vitest";
import { ref, nextTick } from "vue";

import {
  useDerivedSurfaceConditions,
  loadProfileTableCached,
  _clearProfileTableCache,
} from "@/composables/useDerivedSurfaceConditions";
import type { AtmosphereProfileId } from "@/lib/atmosphere/defaults";

// A minimal but real-shaped ISA table (the first rows of the committed CSV).
const ISA_CSV = [
  "altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,wind_north_m_s,wind_east_m_s,wind_down_m_s",
  "0,101325,288.15,1.225,340.29,0,0,0",
  "1000,89876,281.65,1.1117,336.43,0,0,0",
  "5000,54048,255.65,0.7364,320.55,0,0,0",
  "10000,26500,223.15,0.4135,299.53,0,0,0",
].join("\n");

// A distinct "polar" table so the profile-change test derives a different value.
const POLAR_CSV = [
  "altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,wind_north_m_s,wind_east_m_s,wind_down_m_s",
  "0,101000,255.15,1.37,320.0,0,0,0",
  "1000,89000,250.15,1.24,317.0,0,0,0",
].join("\n");

function fakeFetch(map: Record<string, string>): typeof fetch {
  return ((url: string) => {
    const body = Object.entries(map).find(([id]) => url.includes(id))?.[1];
    if (body == null) {
      return Promise.resolve({ ok: false, status: 404 } as Response);
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      text: () => Promise.resolve(body),
    } as Response);
  }) as unknown as typeof fetch;
}

afterEach(() => {
  _clearProfileTableCache();
  vi.restoreAllMocks();
});

// Wait for the composable's async derive (load → .text() → parse → interpolate)
// to settle. The chain spans several microtasks (fetch → text → parse), and a
// profile-ref change kicks a fresh chain, so we flush generously.
async function settle(): Promise<void> {
  for (let i = 0; i < 10; i++) {
    await Promise.resolve();
    await nextTick();
  }
}

describe("useDerivedSurfaceConditions — Rule #74 cross-field consistency", () => {
  it("reproduces the CSV sea-level node bit-exactly (K−273.15 / Pa÷100)", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(0);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV }),
    );
    await settle();
    // 288.15 K → 15.00 °C ; 101325 Pa → 1013.25 hPa (the ISA sea-level anchor).
    expect(d.surfaceTempC.value).toBeCloseTo(15.0, 6);
    expect(d.surfacePressureHpa.value).toBeCloseTo(1013.25, 6);
    expect(d.error.value).toBeNull();
    expect(d.loading.value).toBe(false);
  });

  it("reproduces a non-zero node exactly (1000 m row)", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(1000);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV }),
    );
    await settle();
    // 281.65 K → 8.50 °C ; 89876 Pa → 898.76 hPa.
    expect(d.surfaceTempC.value).toBeCloseTo(8.5, 6);
    expect(d.surfacePressureHpa.value).toBeCloseTo(898.76, 6);
  });

  it("interpolates linearly between nodes (500 m → midpoint of 0 and 1000 m)", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(500);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV }),
    );
    await settle();
    // T: (288.15+281.65)/2 = 284.9 K → 11.75 °C. P: (101325+89876)/2 = 95600.5 Pa → 956.005 hPa.
    expect(d.surfaceTempC.value).toBeCloseTo(11.75, 6);
    expect(d.surfacePressureHpa.value).toBeCloseTo(956.005, 6);
  });

  it("clamps below the table (negative altitude → sea-level node)", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(-200);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV }),
    );
    await settle();
    expect(d.surfaceTempC.value).toBeCloseTo(15.0, 6);
  });

  it("treats a null altitude as sea level (0 m), not an error", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(null);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV }),
    );
    await settle();
    expect(d.error.value).toBeNull();
    expect(d.surfaceTempC.value).toBeCloseTo(15.0, 6);
  });

  it("surfaces load_failed + null values on a fetch error (honest —, Rule #36)", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(0);
    // The fake fetch has no entry ⇒ 404 ⇒ loader rejects.
    const d = useDerivedSurfaceConditions(profile, alt, fakeFetch({}));
    await settle();
    expect(d.error.value).toBe("load_failed");
    expect(d.surfaceTempC.value).toBeNull();
    expect(d.surfacePressureHpa.value).toBeNull();
  });

  it("re-derives when the profile ref changes", async () => {
    const profile = ref<AtmosphereProfileId>("isa_standard");
    const alt = ref<number | null>(0);
    const d = useDerivedSurfaceConditions(
      profile,
      alt,
      fakeFetch({ isa_standard: ISA_CSV, polar_avg_solaravg: POLAR_CSV }),
    );
    await settle();
    expect(d.surfaceTempC.value).toBeCloseTo(15.0, 6);
    // Switch to the polar profile: 255.15 K → −18.0 °C.
    profile.value = "polar_avg_solaravg";
    await settle();
    expect(d.surfaceTempC.value).toBeCloseTo(-18.0, 6);
  });
});

describe("loadProfileTableCached — memoisation (Rule #23)", () => {
  it("fetches each profile id at most once", async () => {
    const fetchSpy = vi.fn(fakeFetch({ isa_standard: ISA_CSV }));
    const a = await loadProfileTableCached("isa_standard", fetchSpy as never);
    const b = await loadProfileTableCached("isa_standard", fetchSpy as never);
    expect(a).toBe(b); // same parsed table instance
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it("does not cache a rejection (a transient error is retryable)", async () => {
    const failing = vi.fn(fakeFetch({})); // always 404
    await expect(
      loadProfileTableCached("isa_standard", failing as never),
    ).rejects.toThrow();
    // Second call retries (not served from a poisoned cache entry).
    await expect(
      loadProfileTableCached("isa_standard", failing as never),
    ).rejects.toThrow();
    expect(failing).toHaveBeenCalledTimes(2);
  });
});
