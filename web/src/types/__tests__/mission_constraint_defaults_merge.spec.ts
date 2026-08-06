// SPDX-License-Identifier: Apache-2.0
//
// R7.PAGE28-DEFAULT-MERGE — regression lock for the Page 2.7 "blank fields"
// root cause (Rule #15).
//
// Symptom: a catalog-loaded mission showed BLANK Reserves (battery/temp/fuel)
// and absent geofence inputs on Page 2.7 instead of their defaults.
// Root cause: the catalog projector (`_project_constraints`) emits a PARTIAL
// `constraints` object (only the geofence/maxG/max_q_pa keys it has), and the
// page seed effect only filled defaults when the WHOLE object was null — a
// non-null-but-partial object was never back-filled.
// Fix: `withSimulationScenarioConstraintDefaults` read-merges ANY partial source over
// SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS (single source, Rule #23). This spec fails if a
// partial object stops being back-filled, OR if an operator-set 0 ("disabled")
// is ever clobbered by the default (Rule #20 bit-exact).
//
// @req SR-MIS-001 Rule #15 Rule #20 Rule #23
import { describe, expect, it } from "vitest";

import {
  SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
  withSimulationScenarioConstraintDefaults,
} from "@/types/simulationScenario";

describe("withSimulationScenarioConstraintDefaults (R7.PAGE28-DEFAULT-MERGE)", () => {
  it("null / undefined → the full defaults object", () => {
    expect(withSimulationScenarioConstraintDefaults(null)).toEqual(
      SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
    );
    expect(withSimulationScenarioConstraintDefaults(undefined)).toEqual(
      SIMULATION_SCENARIO_CONSTRAINTS_DEFAULTS,
    );
  });

  it("back-fills the Reserves that the catalog projector omits", () => {
    // Mirrors `_project_constraints`: only geofence subset + maxG present.
    const partial = { geofence: { max_altitude_m: 3500 }, maxG: 12 };
    const merged = withSimulationScenarioConstraintDefaults(partial);

    // Present catalog values are kept verbatim.
    expect(merged.geofence.max_altitude_m).toBe(3500);
    expect(merged.maxG).toBe(12);
    // Absent geofence keys fall back to the (disabled) defaults.
    expect(merged.geofence.max_range_km).toBe(0);
    expect(merged.geofence.lateral_bound_km).toBe(0);
    expect(merged.max_q_pa).toBe(0);
    // The Reserves the projector NEVER emits get their sane defaults
    // (this is the field set that previously rendered BLANK).
    expect(merged.minFuelRemainingPct).toBe(5);
    expect(merged.minBatteryV).toBe(11.5);
    expect(merged.max_temp_c).toBe(80);
    expect(merged.noFlyZonesEnabled).toBe(false);
  });

  it('preserves an explicit operator-set 0 = "disabled" (Rule #20)', () => {
    const merged = withSimulationScenarioConstraintDefaults({
      minFuelRemainingPct: 0,
      minBatteryV: 0,
    });
    expect(merged.minFuelRemainingPct).toBe(0);
    expect(merged.minBatteryV).toBe(0);
    // Untouched reserve still defaults.
    expect(merged.max_temp_c).toBe(80);
  });

  it("falls back on non-finite (NaN/Inf) and non-number values", () => {
    const merged = withSimulationScenarioConstraintDefaults({
      maxG: Number.NaN,
      max_q_pa: Number.POSITIVE_INFINITY,
      minBatteryV: "oops" as unknown as number,
      noFlyZonesEnabled: "yes" as unknown as boolean,
    });
    expect(merged.maxG).toBe(0);
    expect(merged.max_q_pa).toBe(0);
    expect(merged.minBatteryV).toBe(11.5);
    expect(merged.noFlyZonesEnabled).toBe(false);
  });

  it("keeps a present false / negative-temp verbatim", () => {
    const merged = withSimulationScenarioConstraintDefaults({
      noFlyZonesEnabled: true,
      max_temp_c: -40,
    });
    expect(merged.noFlyZonesEnabled).toBe(true);
    expect(merged.max_temp_c).toBe(-40);
  });
});
