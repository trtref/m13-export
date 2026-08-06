// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";

import { buildStagesOverride } from "@/composers/buildStagesOverride";
import {
  buildDefaultAerodynamics,
  freshVehicleDraft,
  makeFreshStage,
} from "@/types/vehicle";

describe("per-stage aerodynamic deck wire", () => {
  it("keeps a stage-2 upload on stage 2 and converts persistence aliases", () => {
    const draft = freshVehicleDraft();
    const booster = makeFreshStage(1);
    const sustainer = makeFreshStage(2);
    booster.aerodynamics = buildDefaultAerodynamics();
    sustainer.aerodynamics = {
      ...buildDefaultAerodynamics(),
      preset: "custom-csv",
      csvFilename: "sustainer-aero.csv",
      csvGrid: {
        machAxis: [0, 3],
        alphaAxisDeg: [0, 15],
        ca: [
          [0.2, 0.25],
          [0.4, 0.45],
        ],
        cn: [
          [0, 1],
          [0, 1.2],
        ],
        cm: [
          [0, -0.1],
          [0, -0.12],
        ],
      },
      aeroTableOverrides: [
        {
          kind: "damping_coeffs",
          header: ["mach", "alpha_deg", "cmq", "cnr", "clp"],
          rows: [
            [0, 0, -1, -1, -0.1],
            [3, 15, -2, -2, -0.2],
          ],
          sourceFilename: "sustainer-damping.csv",
        },
      ],
      dampingUnits: "per_degree",
    };
    draft.stages = [booster, sustainer];

    const wire = buildStagesOverride(draft)!;

    expect(wire).toHaveLength(2);
    expect(wire[0].aero_override).toBeNull();
    expect(wire[0].aero_table_overrides).toBeNull();
    expect(wire[0].aero_damping_units).toBeNull();
    expect(wire[1].aero_override).toEqual({
      mach_axis: [0, 3],
      alpha_axis_deg: [0, 15],
      ca: [
        [0.2, 0.25],
        [0.4, 0.45],
      ],
      cn: [
        [0, 1],
        [0, 1.2],
      ],
      cm: [
        [0, -0.1],
        [0, -0.12],
      ],
      source_filename: "sustainer-aero.csv",
    });
    expect(wire[1].aero_table_overrides).toEqual([
      {
        kind: "damping_coeffs",
        header: ["mach", "alpha_deg", "cmq", "cnr", "clp"],
        rows: [
          [0, 0, -1, -1, -0.1],
          [3, 15, -2, -2, -0.2],
        ],
        source_filename: "sustainer-damping.csv",
      },
    ]);
    expect(wire[1].aero_damping_units).toBe("per_degree");
  });

  it("uses the historical damping basis when an old draft omitted it", () => {
    const draft = freshVehicleDraft();
    const booster = makeFreshStage(1);
    const sustainer = makeFreshStage(2);
    sustainer.aerodynamics = {
      ...buildDefaultAerodynamics(),
      aeroTableOverrides: [
        {
          kind: "damping_coeffs",
          header: ["mach", "alpha_deg", "cmq", "cnr", "clp"],
          rows: [[0, 0, -1, -1, -0.1]],
          sourceFilename: null,
        },
      ],
      dampingUnits: undefined,
    };
    draft.stages = [booster, sustainer];

    expect(buildStagesOverride(draft)![1].aero_damping_units).toBe(
      "per_radian",
    );
  });
});
