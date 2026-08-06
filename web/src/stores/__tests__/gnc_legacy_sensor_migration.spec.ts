// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-SENSOR-PITOT-REMOVAL-MIGRATION (2026-06-03) — Vitest regression guard
// for the localStorage migration that strips removed sensor kinds (pitot)
// from a stored GNC draft on load.
//
// Closes a Rule #14 (cross-language schema parity) F10 drift: pitot was
// removed from `shared/schemas/enums/gnc.yaml::SensorKind` on 2026-05-31
// (J-SENSOR-PITOT-REMOVAL — operator request "pitot لا اريده نهائيا") but
// the wizard's localStorage migration in `useGncStore.load()` only handled
// the navigation-chain backend swap. A v3 draft persisted before the enum
// shrink still carried pitot in three places, and Page 3.7 auto-validate
// surfaced four parallel errors:
//
//   sensors.perPhase         → "must list every sensor"
//   sensors.noiseMultipliers → "must list every sensor"
//   sensors.pitot            → "Extra inputs are not permitted"
//   autothrottle             → "Extra inputs are not permitted"
//
// This suite locks the migration semantics so a future enum tweak cannot
// re-introduce the silent legacy-data drift.
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001
import { beforeEach, describe, expect, it } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { useGncStore } from "../useGncStore";
import { SENSOR_KINDS } from "@/types/gnc";

const STORAGE_KEY = "jihad.gnc.draft.v3";

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

// A pre-2026-05-31 draft snapshot — the minimal subset needed to reproduce
// the four validation errors the user reported in Page 3.7. Other fields
// stay null/default so the load() shape is realistic without being noisy.
function legacyDraftWithPitot(): unknown {
  return {
    sensors: {
      mode: "ideal",
      perPhase: {
        boost: { imu: true, gps: false, baro: true, mag: false, pitot: false },
        coast: { imu: true, gps: true, baro: true, mag: true, pitot: false },
        terminal: {
          imu: true,
          gps: true,
          baro: false,
          mag: false,
          pitot: false,
        },
      },
      noiseMultipliers: {
        imu: 1.0,
        gps: 1.0,
        baro: 1.0,
        mag: 1.0,
        pitot: 1.0,
      },
      imu: null,
      baro: null,
      mag: null,
      gps: null,
      pitot: null, // ← legacy chip slot — must be deleted
      faults: null,
    },
    navigation: null,
    guidance: null,
    autothrottle: null,
    seeker: null,
    control: null,
    allocation: null,
    actuators: null,
    tuning: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

describe("useGncStore.load() — legacy sensor-kind migration (pitot)", () => {
  it("strips pitot from every perPhase row when loading a pre-2026-05-31 draft", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacyDraftWithPitot()));
    const gnc = useGncStore();
    const phases = gnc.draft.sensors?.perPhase as Record<
      string,
      Record<string, boolean>
    > | null;
    expect(phases).not.toBeNull();
    for (const phase of Object.keys(phases ?? {})) {
      expect(Object.keys((phases ?? {})[phase])).toEqual([...SENSOR_KINDS]);
      expect((phases ?? {})[phase]).not.toHaveProperty("pitot");
    }
  });

  it("strips pitot from noiseMultipliers when loading a legacy draft", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacyDraftWithPitot()));
    const gnc = useGncStore();
    const mults = gnc.draft.sensors?.noiseMultipliers as Record<
      string,
      number
    > | null;
    expect(mults).not.toBeNull();
    expect(Object.keys(mults ?? {})).toEqual([...SENSOR_KINDS]);
    expect(mults).not.toHaveProperty("pitot");
  });

  it("strips the standalone sensors.pitot chip slot on load", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacyDraftWithPitot()));
    const gnc = useGncStore();
    expect(gnc.draft.sensors).not.toHaveProperty("pitot");
  });

  it("preserves the other operator-authored sensor knobs (mode + canonical slots)", () => {
    const legacy = legacyDraftWithPitot() as Record<string, unknown> & {
      sensors: Record<string, unknown> & {
        noiseMultipliers: Record<string, number>;
        imu: unknown;
      };
    };
    legacy.sensors.mode = "library";
    legacy.sensors.imu = { chipRef: "bmi088", overrides: null };
    legacy.sensors.noiseMultipliers.imu = 2.5;
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacy));
    const gnc = useGncStore();
    const s = gnc.draft.sensors as Record<string, unknown> | null;
    expect(s).not.toBeNull();
    expect((s ?? {}).mode).toBe("library");
    expect((s ?? {}).imu).toMatchObject({ chipRef: "bmi088" });
    expect((s ?? {}).baro).toMatchObject({ chipRef: "bmp388" });
    expect((s ?? {}).mag).toMatchObject({ chipRef: "bmm150" });
    expect((s ?? {}).gps).toMatchObject({ chipRef: "ublox-zed-f9p" });
    expect(
      ((s ?? {}).noiseMultipliers as Record<string, number>).imu,
    ).toBeCloseTo(2.5, 6);
  });

  it("is idempotent — re-loading an already-clean draft is a no-op", () => {
    const legacy = legacyDraftWithPitot();
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacy));
    // First load triggers the migration + persists the clean draft (watch
    // → persist runs on the next tick, so re-serialise explicitly).
    const gnc = useGncStore();
    const cleaned = JSON.parse(JSON.stringify(gnc.draft));
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cleaned));

    setActivePinia(createPinia());
    const gnc2 = useGncStore();
    expect(JSON.parse(JSON.stringify(gnc2.draft))).toStrictEqual(cleaned);
  });

  it("does nothing when sensors is null (a freshly-created draft)", () => {
    // Fresh draft = no localStorage entry → load() returns freshGncDraft.
    const gnc = useGncStore();
    expect(gnc.draft.sensors).toBeNull();
  });

  it("forward-compat: drops any future-removed sensor kind, not just pitot", () => {
    const legacy = legacyDraftWithPitot() as Record<string, unknown> & {
      sensors: Record<string, unknown> & {
        perPhase: Record<string, Record<string, boolean>>;
        noiseMultipliers: Record<string, number>;
      };
    };
    // Inject a hypothetical removed kind to prove the migration reads
    // SENSOR_KINDS at runtime (Rule #23 single source of truth).
    legacy.sensors.perPhase.boost.lidar = true;
    legacy.sensors.noiseMultipliers.lidar = 1.5;
    (legacy.sensors as Record<string, unknown>).lidar = {
      chipRef: "old",
      overrides: null,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(legacy));
    const gnc = useGncStore();
    const phases = gnc.draft.sensors?.perPhase as Record<
      string,
      Record<string, boolean>
    > | null;
    expect(phases?.boost).not.toHaveProperty("lidar");
    expect(gnc.draft.sensors).not.toHaveProperty("lidar");
    expect(gnc.draft.sensors?.noiseMultipliers).not.toHaveProperty("lidar");
  });
});

// J-GNC-SENSOR-DENSIFY (2026-07-01) — the *converse* of the pitot-strip
// suite above. A draft that is MISSING canonical keys (the shape a
// partially-authored catalog reference projects — e.g. Qabthah1 authored
// only `noise_multipliers: { imu: 1.0 }`) must self-heal to a COMPLETE
// SensorsConfig on load, so `GncFlowView` can wire it to `/api/gnc/compare`
// without the "must list every sensor" 422 the operator reported.
describe("useGncStore.load() — partial sensor densification (missing keys)", () => {
  function draftWithPartialNoise(): unknown {
    return {
      sensors: {
        mode: "library",
        // Only imu authored — the exact Qabthah1 catalog shape.
        noiseMultipliers: { imu: 1.0 },
        perPhase: {
          boost: { imu: true, gps: false, baro: true, mag: false },
          coast: { imu: true, gps: true, baro: true, mag: true },
          terminal: { imu: true, gps: true, baro: false, mag: false },
        },
        imu: { chipRef: "bmi088", overrides: null },
        baro: null,
        mag: null,
        gps: null,
        faults: null,
      },
      navigation: null,
      guidance: null,
      autothrottle: null,
      seeker: null,
      control: null,
      allocation: null,
      actuators: null,
      tuning: null,
      createdAt: null,
      lastEditedAt: null,
    };
  }

  it("fills a partial noiseMultipliers to every canonical kind (missing → 1.0)", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(draftWithPartialNoise()));
    const gnc = useGncStore();
    const mults = gnc.draft.sensors?.noiseMultipliers as Record<
      string,
      number
    > | null;
    expect(mults).not.toBeNull();
    expect(Object.keys(mults ?? {}).sort()).toEqual([...SENSOR_KINDS].sort());
    // Authored value preserved, gaps filled with the nominal identity 1.0.
    expect((mults ?? {}).imu).toBeCloseTo(1.0, 6);
    expect((mults ?? {}).gps).toBeCloseTo(1.0, 6);
    expect((mults ?? {}).baro).toBeCloseTo(1.0, 6);
    expect((mults ?? {}).mag).toBeCloseTo(1.0, 6);
    expect(gnc.draft.sensors?.baro).toMatchObject({ chipRef: "bmp388" });
    expect(gnc.draft.sensors?.mag).toMatchObject({ chipRef: "bmm150" });
    expect(gnc.draft.sensors?.gps).toMatchObject({ chipRef: "ublox-zed-f9p" });
  });

  it("preserves a non-nominal authored multiplier while filling the rest", () => {
    const partial = draftWithPartialNoise() as Record<string, unknown> & {
      sensors: { noiseMultipliers: Record<string, number> };
    };
    partial.sensors.noiseMultipliers = { gps: 3.0 };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(partial));
    const gnc = useGncStore();
    const mults = gnc.draft.sensors?.noiseMultipliers as Record<string, number>;
    expect(mults.gps).toBeCloseTo(3.0, 6);
    expect(mults.imu).toBeCloseTo(1.0, 6);
    expect(Object.keys(mults).sort()).toEqual([...SENSOR_KINDS].sort());
  });

  it("fills a perPhase row that is missing a kind (missing → canonical default)", () => {
    const partial = draftWithPartialNoise() as Record<string, unknown> & {
      sensors: { perPhase: Record<string, Record<string, boolean>> };
    };
    // coast row drops mag entirely.
    partial.sensors.perPhase.coast = { imu: true, gps: true, baro: true };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(partial));
    const gnc = useGncStore();
    const coast = gnc.draft.sensors?.perPhase?.coast as Record<string, boolean>;
    expect(Object.keys(coast).sort()).toEqual([...SENSOR_KINDS].sort());
    // canonical coast default has mag = true.
    expect(coast.mag).toBe(true);
  });

  it("fills a perPhase phase that is missing entirely (missing → canonical row)", () => {
    const partial = draftWithPartialNoise() as Record<string, unknown> & {
      sensors: { perPhase: Record<string, Record<string, boolean>> };
    };
    delete partial.sensors.perPhase.terminal;
    localStorage.setItem(STORAGE_KEY, JSON.stringify(partial));
    const gnc = useGncStore();
    const terminal = gnc.draft.sensors?.perPhase?.terminal as Record<
      string,
      boolean
    >;
    expect(terminal).toBeDefined();
    expect(Object.keys(terminal).sort()).toEqual([...SENSOR_KINDS].sort());
    // canonical terminal default: imu+gps on, baro+mag off.
    expect(terminal.imu).toBe(true);
    expect(terminal.gps).toBe(true);
    expect(terminal.baro).toBe(false);
    expect(terminal.mag).toBe(false);
  });
});
