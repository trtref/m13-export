// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import { buildStagesOverride } from "@/composers/buildStagesOverride";
import { freshVehicleDraft } from "@/types/vehicle";

describe("buildStagesOverride — solid nozzle projection contract", () => {
  it("emits identical authoring and flattened runtime nozzle values", () => {
    const draft = freshVehicleDraft();
    draft.stages = [
      {
        index: 1,
        name: "main",
        finConfig: "X",
        finCount: 4,
        finLocation: "tail",
        propulsion: {
          name: "main",
          kind: "solid",
          dry_mass_kg: 240,
          propellant_mass_kg: 121,
          solid: {
            nominal_thrust_N: 32_908.011329192545,
            isp_s: 235.00000273890717,
            burn_time_s: 8.05,
            nozzle_exit_area_m2: 0.015,
            nozzle_exit_pressure_pa: 81_234,
            nozzle_exit_station_from_nose_m: 3.75,
            dual_thrust: false,
            boost_thrust_N: null,
            boost_duration_s: null,
            sustain_thrust_N: null,
            sustain_duration_s: null,
          },
          liquid: null,
          hybrid: null,
          turbofan: null,
          turbojet: null,
          ramjet: null,
          scramjet: null,
          propulsion_mode: "curve",
          thrust_curve_ref: "agm88_lite/thrust_curve.csv",
          operator_thrust_curve: [],
        },
      } as unknown as (typeof draft.stages)[number],
    ];

    const stages = buildStagesOverride(draft);

    expect(stages).toHaveLength(1);
    const stage = stages![0]!;
    expect(stage.nozzle_exit_area_m2).toBe(0.015);
    expect(stage.nozzle_exit_pressure_pa).toBe(81_234);
    expect(stage.nozzle_exit_station_from_nose_m).toBe(3.75);
    expect(stage.propulsion_spec?.solid?.nozzle_exit_area_m2).toBe(
      stage.nozzle_exit_area_m2,
    );
    expect(stage.propulsion_spec?.solid?.nozzle_exit_pressure_pa).toBe(
      stage.nozzle_exit_pressure_pa,
    );
    expect(
      stage.propulsion_spec?.solid?.nozzle_exit_station_from_nose_m,
    ).toBe(stage.nozzle_exit_station_from_nose_m);
  });
});
