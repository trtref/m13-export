// SPDX-License-Identifier: Apache-2.0
//
// J-GNC-SENSOR-DENSIFY (2026-07-01) — direct unit suite for the shared
// `densifySensorSpec` normaliser (Rule #23 single source, Rule #59 test the
// gate). Every WRITE boundary into `gnc.draft.sensors` funnels through this
// function so the store can never hold a partial `SensorSelectionSpec` and the
// run-wire is always a valid `SensorsConfig` (no "must list every sensor" 422).
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001
import { describe, expect, it } from "vitest";

import {
  DEFAULT_LIBRARY_SENSOR_CHIP_REFS,
  DEFAULT_SENSOR_NOISE_MULTIPLIERS,
  DEFAULT_SENSOR_PER_PHASE,
  densifySensorSpec,
  type SensorSelectionSpec,
} from "@/types/gnc";

const CANONICAL_KINDS = ["baro", "gps", "imu", "mag"];
const CANONICAL_PHASES = ["boost", "coast", "terminal"];

function sortedKeys(o: Record<string, unknown>): string[] {
  return Object.keys(o).sort();
}

describe("densifySensorSpec", () => {
  it("fills a partial noiseMultipliers (imu-only, the Qabthah1 shape) to every kind", () => {
    const partial = {
      mode: "library",
      noiseMultipliers: { imu: 1.0 },
      perPhase: DEFAULT_SENSOR_PER_PHASE,
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(partial);
    expect(sortedKeys(out.noiseMultipliers)).toEqual(CANONICAL_KINDS);
    expect(out.noiseMultipliers.gps).toBe(1.0);
    expect(out.noiseMultipliers.baro).toBe(1.0);
    expect(out.noiseMultipliers.mag).toBe(1.0);
  });

  it("preserves an authored non-nominal multiplier and fills the gaps with 1.0", () => {
    const partial = {
      mode: "ideal",
      noiseMultipliers: { gps: 3.5 },
      perPhase: DEFAULT_SENSOR_PER_PHASE,
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(partial);
    expect(out.noiseMultipliers.gps).toBeCloseTo(3.5, 6);
    expect(out.noiseMultipliers.imu).toBe(1.0);
  });

  it("replaces a non-finite multiplier (NaN/Infinity) with the nominal 1.0", () => {
    const partial = {
      mode: "ideal",
      noiseMultipliers: { imu: Number.NaN, gps: Number.POSITIVE_INFINITY },
      perPhase: DEFAULT_SENSOR_PER_PHASE,
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(partial);
    expect(Number.isFinite(out.noiseMultipliers.imu)).toBe(true);
    expect(out.noiseMultipliers.imu).toBe(1.0);
    expect(out.noiseMultipliers.gps).toBe(1.0);
  });

  it("fills a perPhase row missing a kind with the canonical default", () => {
    const partial = {
      mode: "ideal",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: {
        boost: { imu: true },
        coast: DEFAULT_SENSOR_PER_PHASE.coast,
        terminal: DEFAULT_SENSOR_PER_PHASE.terminal,
      },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(partial);
    expect(sortedKeys(out.perPhase.boost)).toEqual(CANONICAL_KINDS);
    // Canonical boost row: gps off, baro on, mag off.
    expect(out.perPhase.boost.gps).toBe(false);
    expect(out.perPhase.boost.baro).toBe(true);
    // Authored value survives.
    expect(out.perPhase.boost.imu).toBe(true);
  });

  it("fills a perPhase phase that is missing entirely with the canonical row", () => {
    const partial = {
      mode: "ideal",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: { boost: DEFAULT_SENSOR_PER_PHASE.boost },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(partial);
    expect(sortedKeys(out.perPhase)).toEqual(CANONICAL_PHASES);
    expect(out.perPhase.terminal).toEqual(DEFAULT_SENSOR_PER_PHASE.terminal);
  });

  it("drops a removed sensor kind (pitot) from noiseMultipliers and perPhase", () => {
    const legacy = {
      mode: "ideal",
      noiseMultipliers: { imu: 1, gps: 1, baro: 1, mag: 1, pitot: 1 },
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
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(legacy);
    expect(out.noiseMultipliers).not.toHaveProperty("pitot");
    expect(out.perPhase.boost).not.toHaveProperty("pitot");
    expect(sortedKeys(out.noiseMultipliers)).toEqual(CANONICAL_KINDS);
  });

  it("drops a legacy chip slot named after a removed kind (sensors.pitot)", () => {
    const legacy = {
      mode: "library",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: DEFAULT_SENSOR_PER_PHASE,
      imu: { chipRef: "bmi088", overrides: null },
      pitot: { chipRef: "ms4525do", overrides: null },
    } as unknown as SensorSelectionSpec & { pitot: unknown };
    const out = densifySensorSpec(legacy) as SensorSelectionSpec &
      Record<string, unknown>;
    expect(out).not.toHaveProperty("pitot");
    // Canonical chip slot preserved.
    expect(out.imu).toMatchObject({ chipRef: "bmi088" });
  });

  it("fills omitted active library chip refs (stale partial localStorage shape)", () => {
    const spec = {
      mode: "library",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: DEFAULT_SENSOR_PER_PHASE,
      imu: { chipRef: "bmi088", overrides: null },
      gps: { chipRef: "ublox-zed-f9p", overrides: null },
      faults: { imuBiasDegPerHr: 5 },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(spec);
    expect(out.mode).toBe("library");
    expect(out.imu).toMatchObject({ chipRef: "bmi088" });
    expect(out.gps).toMatchObject({ chipRef: "ublox-zed-f9p" });
    expect(out.baro).toMatchObject({
      chipRef: DEFAULT_LIBRARY_SENSOR_CHIP_REFS.baro,
    });
    expect(out.mag).toMatchObject({
      chipRef: DEFAULT_LIBRARY_SENSOR_CHIP_REFS.mag,
    });
    expect(out.faults).toMatchObject({ imuBiasDegPerHr: 5 });
  });

  it("preserves an explicitly absent aiding sensor when its phase column is off", () => {
    const spec = {
      mode: "library",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: {
        boost: { imu: true, gps: false, baro: true, mag: true },
        coast: { imu: true, gps: false, baro: true, mag: true },
        terminal: { imu: true, gps: false, baro: true, mag: true },
      },
      imu: { chipRef: "bmi088" },
      gps: null,
      baro: { chipRef: "bmp388" },
      mag: { chipRef: "bmm150" },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(spec);
    expect(out.gps).toBeNull();
    expect(out.perPhase.boost.gps).toBe(false);
    expect(out.perPhase.coast.gps).toBe(false);
    expect(out.perPhase.terminal.gps).toBe(false);
  });

  it("keeps a custom override-only sensor active without inventing a chip", () => {
    const spec = {
      mode: "custom",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: DEFAULT_SENSOR_PER_PHASE,
      imu: { chipRef: "bmi088" },
      gps: { chipRef: null, overrides: { posNoiseM: 5 } },
      baro: { chipRef: "bmp388" },
      mag: { chipRef: "bmm150" },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(spec);
    expect(out.gps).toEqual({ chipRef: null, overrides: { posNoiseM: 5 } });
    expect(out.perPhase.coast.gps).toBe(true);
  });

  it("strips active library overrides because overrides belong to custom mode", () => {
    const spec = {
      mode: "library",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: DEFAULT_SENSOR_PER_PHASE,
      imu: { chipRef: "bmi088", overrides: { gyroBiasStabilityDph: 2 } },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(spec);
    expect(out.imu).toStrictEqual({ chipRef: "bmi088" });
  });

  it("clears chip slots in ideal mode so ideal never violates the server contract", () => {
    const spec = {
      mode: "ideal",
      noiseMultipliers: DEFAULT_SENSOR_NOISE_MULTIPLIERS,
      perPhase: DEFAULT_SENSOR_PER_PHASE,
      imu: { chipRef: "bmi088", overrides: null },
      baro: { chipRef: "bmp388", overrides: null },
      faults: { imuBiasDegPerHr: 5 },
    } as unknown as SensorSelectionSpec;
    const out = densifySensorSpec(spec);
    expect(out.imu).toBeNull();
    expect(out.baro).toBeNull();
    expect(out.faults).toMatchObject({ imuBiasDegPerHr: 5 });
  });

  it("is idempotent — a clean spec round-trips value-identical", () => {
    const clean = {
      mode: "ideal",
      noiseMultipliers: { ...DEFAULT_SENSOR_NOISE_MULTIPLIERS },
      perPhase: {
        boost: { ...DEFAULT_SENSOR_PER_PHASE.boost },
        coast: { ...DEFAULT_SENSOR_PER_PHASE.coast },
        terminal: { ...DEFAULT_SENSOR_PER_PHASE.terminal },
      },
      imu: null,
      baro: null,
      mag: null,
      gps: null,
      faults: null,
    } as unknown as SensorSelectionSpec;
    const once = densifySensorSpec(clean);
    const twice = densifySensorSpec(once);
    expect(twice).toStrictEqual(once);
  });
});
