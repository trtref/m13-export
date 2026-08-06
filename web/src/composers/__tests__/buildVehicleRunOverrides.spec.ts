// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import { buildVehicleRunOverrides } from "@/composers/buildVehicleRunOverrides";
import { freshVehicleDraft } from "@/types/vehicle";

function catalogClone() {
  const draft = freshVehicleDraft();
  draft.physicsLineage = {
    kind: "library-clone",
    representativeId: "rocket_canard_warhead_raj",
    recordedAt: "2026-07-24T00:00:00Z",
  };
  draft.cloneSource = "rocket_canard_warhead_raj";
  draft.frame = {
    length_m: 4.219,
    diameter_m: 0.397,
    finenessRatio: 4.219 / 0.397,
    wallThicknessMm: 2,
    wingSet: null,
  };
  return draft;
}

describe("buildVehicleRunOverrides — Rule #117 differential fork identity", () => {
  it("emits no geometry override for an untouched catalog fork", () => {
    const baseline = catalogClone();
    const fork = structuredClone(baseline);

    const overrides = buildVehicleRunOverrides(fork, baseline);

    expect(overrides.geometry_override).toBeNull();
    expect(overrides.wing_override).toBeNull();
    expect(overrides.mass_override).toBeNull();
    expect(overrides.stages_override).toBeNull();
  });

  it("emits only the edited frame channel", () => {
    const baseline = catalogClone();
    const fork = structuredClone(baseline);
    fork.frame!.diameter_m = 0.41;

    const overrides = buildVehicleRunOverrides(fork, baseline);

    expect(overrides.geometry_override).toEqual({
      length_m: 4.219,
      diameter_m: 0.41,
      wall_thickness_mm: 2,
    });
    expect(overrides.wing_override).toBeNull();
    expect(overrides.mass_override).toBeNull();
    expect(overrides.stages_override).toBeNull();
  });

  it("emits an explicit removal tombstone when a fork deletes a catalog wing", () => {
    const baseline = catalogClone();
    baseline.frame!.wingSet = {
      count: 2,
      root_chord_m: 0.8,
      tip_chord_m: 0.4,
      span_m: 2.0,
      sweep_deg: 30,
      position_from_nose_m: 1.5,
      incidence_deg: 2,
    };
    const fork = structuredClone(baseline);
    fork.frame!.wingSet = null;
    fork.frame!.wingRemoved = true;

    const overrides = buildVehicleRunOverrides(fork, baseline);

    expect(overrides.wing_override).toEqual({ remove: true });
    expect(overrides.geometry_override).toBeNull();
    expect(overrides.mass_override).toBeNull();
    expect(overrides.stages_override).toBeNull();
  });

  it("treats omitted catalog fields and display stage names as inheritance", () => {
    const baseline = catalogClone();
    baseline.stages = [
      {
        name: "Booster",
        propulsion: {
          kind: "solid",
          propulsion_mode: "manual",
          dry_mass_kg: 20,
          propellant_mass_kg: 10,
          solid: {
            nominal_thrust_N: 20_000,
            isp_s: 230,
            burn_time_s: 4,
            nozzle_exit_area_m2: null,
            nozzle_exit_pressure_pa: null,
            nozzle_exit_station_from_nose_m: null,
            dual_thrust: false,
            boost_thrust_N: null,
            boost_duration_s: null,
            sustain_thrust_N: null,
            sustain_duration_s: null,
          },
          liquid: null,
          hybrid: null,
          ramjet: null,
          scramjet: null,
          operator_thrust_curve: [],
          thrust_curve_ref: null,
        },
        finLocation: "canard",
        finSetId: "catalog-fin-set",
        canardGeom: {
          root_chord_m: 0.2,
          tip_chord_m: 0.1,
          span_m: 0.12,
          sweep_deg: 20,
          thickness_m: 0.01,
          position_from_tail_m: 3.5,
        },
      } as unknown as (typeof baseline.stages)[number],
      {
        name: "Sustainer",
        propulsion: {
          kind: "solid",
          propulsion_mode: "manual",
          dry_mass_kg: 5,
          propellant_mass_kg: 0,
          solid: {
            nominal_thrust_N: 0,
            isp_s: 0,
            burn_time_s: 0,
            nozzle_exit_area_m2: null,
            nozzle_exit_pressure_pa: null,
            nozzle_exit_station_from_nose_m: null,
            dual_thrust: false,
            boost_thrust_N: null,
            boost_duration_s: null,
            sustain_thrust_N: null,
            sustain_duration_s: null,
          },
          liquid: null,
          hybrid: null,
          ramjet: null,
          scramjet: null,
          operator_thrust_curve: [],
          thrust_curve_ref: null,
        },
      } as unknown as (typeof baseline.stages)[number],
    ];
    const fork = structuredClone(baseline);
    fork.stages[0]!.name = "booster";
    fork.stages[0]!.finSetId = null;
    fork.stages[0]!.canardGeom = null;
    fork.stages[1]!.name = "warhead";

    expect(buildVehicleRunOverrides(fork, baseline).stages_override).toBeNull();
  });

  it("still emits stages when a concrete physical value changes", () => {
    const baseline = catalogClone();
    baseline.stageMassSemantics = "configuration_snapshots";
    baseline.stages = [
      {
        name: "Booster",
        propulsion: {
          kind: "solid",
          propulsion_mode: "manual",
          dry_mass_kg: 20,
          propellant_mass_kg: 10,
          solid: {
            nominal_thrust_N: 20_000,
            isp_s: 230,
            burn_time_s: 4,
            nozzle_exit_area_m2: null,
            nozzle_exit_pressure_pa: null,
            nozzle_exit_station_from_nose_m: null,
            dual_thrust: false,
            boost_thrust_N: null,
            boost_duration_s: null,
            sustain_thrust_N: null,
            sustain_duration_s: null,
          },
          liquid: null,
          hybrid: null,
          ramjet: null,
          scramjet: null,
          operator_thrust_curve: [],
          thrust_curve_ref: null,
        },
      } as unknown as (typeof baseline.stages)[number],
      {
        name: "Warhead",
        propulsion: {
          kind: "solid",
          propulsion_mode: "manual",
          dry_mass_kg: 5,
          propellant_mass_kg: 0,
          solid: {
            nominal_thrust_N: 0,
            isp_s: 0,
            burn_time_s: 0,
            nozzle_exit_area_m2: null,
            nozzle_exit_pressure_pa: null,
            nozzle_exit_station_from_nose_m: null,
            dual_thrust: false,
            boost_thrust_N: null,
            boost_duration_s: null,
            sustain_thrust_N: null,
            sustain_duration_s: null,
          },
          liquid: null,
          hybrid: null,
          ramjet: null,
          scramjet: null,
          operator_thrust_curve: [],
          thrust_curve_ref: null,
        },
      } as unknown as (typeof baseline.stages)[number],
    ];
    const fork = structuredClone(baseline);
    fork.stages[0]!.propulsion!.dry_mass_kg = 21;

    const overrides = buildVehicleRunOverrides(fork, baseline);
    expect(overrides.stages_override).not.toBeNull();
    expect(overrides.stage_mass_semantics).toBe("configuration_snapshots");
  });

  it("preserves legacy behavior when no catalog baseline is supplied", () => {
    const fork = catalogClone();

    expect(buildVehicleRunOverrides(fork).geometry_override).toEqual({
      length_m: 4.219,
      diameter_m: 0.397,
      wall_thickness_mm: 2,
    });
  });
});
