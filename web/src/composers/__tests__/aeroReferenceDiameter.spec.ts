// SPDX-License-Identifier: Apache-2.0

import { describe, expect, it } from "vitest";

import { buildStagesOverride } from "@/composers/buildStagesOverride";
import {
  buildDefaultAerodynamics,
  freshVehicleDraft,
  makeFreshStage,
} from "@/types/vehicle";

describe("per-stage aerodynamic reference dimensions wire", () => {
  it("keeps inheritance null until the operator explicitly edits D_body and S_ref", () => {
    const draft = freshVehicleDraft();
    const booster = makeFreshStage(1);
    const warhead = makeFreshStage(2);
    booster.aerodynamics = buildDefaultAerodynamics();
    warhead.aerodynamics = buildDefaultAerodynamics();
    draft.stages = [booster, warhead];

    const inherited = buildStagesOverride(draft)!;
    expect(inherited[0].reference_diameter_m).toBeNull();
    expect(inherited[1].reference_diameter_m).toBeNull();
    expect(inherited[0].reference_area_m2).toBeNull();
    expect(inherited[1].reference_area_m2).toBeNull();

    warhead.aerodynamics.referenceDiameterM = 0.1;
    warhead.aerodynamics.referenceAreaM2 = 0.12378581913490842;
    const authored = buildStagesOverride(draft)!;
    expect(authored[0].reference_diameter_m).toBeNull();
    expect(authored[1].reference_diameter_m).toBe(0.1);
    expect(authored[0].reference_area_m2).toBeNull();
    expect(authored[1].reference_area_m2).toBe(0.12378581913490842);
  });
});
