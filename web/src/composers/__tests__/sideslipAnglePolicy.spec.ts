import { describe, expect, it } from "vitest";

import { buildStagesOverride } from "@/composers/buildStagesOverride";
import {
  buildDefaultAerodynamics,
  freshVehicleDraft,
  makeFreshStage,
} from "@/types/vehicle";

describe("sideslip angle policy wire", () => {
  it("carries a per-stage choice without changing sibling stages", () => {
    const draft = freshVehicleDraft();
    draft.missionClass = "two-stage";
    draft.stages = [makeFreshStage(0), makeFreshStage(1)];
    draft.aerodynamics = buildDefaultAerodynamics();
    draft.stages[0].aerodynamics = buildDefaultAerodynamics();
    draft.stages[1].aerodynamics = buildDefaultAerodynamics();
    draft.stages[1].aerodynamics!.sideslipAnglePolicy = "axial_yaw_plane";

    const stages = buildStagesOverride(draft)!;
    expect(stages[0].sideslip_angle_policy).toBe(
      "three_dimensional_velocity",
    );
    expect(stages[1].sideslip_angle_policy).toBe("axial_yaw_plane");
  });
});

describe("CA angle policy wire", () => {
  it("carries a per-stage CA lookup convention without changing siblings", () => {
    const draft = freshVehicleDraft();
    draft.missionClass = "two-stage";
    draft.stages = [makeFreshStage(0), makeFreshStage(1)];
    draft.aerodynamics = buildDefaultAerodynamics();
    draft.stages[0].aerodynamics = buildDefaultAerodynamics();
    draft.stages[1].aerodynamics = buildDefaultAerodynamics();
    draft.stages[1].aerodynamics!.caAnglePolicy = "pitch_plane_alpha";

    const stages = buildStagesOverride(draft)!;
    expect(stages[0].ca_angle_policy).toBe("total_angle");
    expect(stages[1].ca_angle_policy).toBe("pitch_plane_alpha");
  });
});
