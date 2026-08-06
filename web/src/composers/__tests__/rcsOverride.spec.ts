import { describe, expect, it } from "vitest";

import {
  assertAllocationPlantRealizable,
  buildRcsOverrideForRun,
} from "@/composers/rcsOverride";
import { freshRcsConfig } from "@/types/components";
import type { ActuatorSubsystems } from "@/types/gnc";

function canonicalActuators(): ActuatorSubsystems {
  return {
    hasTVC: false,
    hasRCS: true,
    rcsConfig: freshRcsConfig(),
    finServoModel: null,
  };
}

describe("allocator → RCS plant projection", () => {
  it("projects the canonical six-command array in native axis order", () => {
    const request = buildRcsOverrideForRun(canonicalActuators(), "rcs");
    expect(request?.thrusters.map((thruster) => thruster.name)).toEqual([
      "roll-positive",
      "roll-negative",
      "pitch-positive",
      "pitch-negative",
      "yaw-positive",
      "yaw-negative",
    ]);
  });

  it("rejects an enabled but missing/empty RCS model", () => {
    expect(() =>
      buildRcsOverrideForRun(
        { ...canonicalActuators(), rcsConfig: null },
        "rcs",
      ),
    ).toThrow("model is missing");
    const empty = canonicalActuators();
    empty.rcsConfig = { ...freshRcsConfig(), thrusters: [] };
    expect(() => buildRcsOverrideForRun(empty, "fins")).toThrow(
      "thruster array is empty",
    );
  });

  it("blocks TVC and active ballistic nullification before dispatch", () => {
    expect(() =>
      assertAllocationPlantRealizable("tvc", null, true),
    ).toThrow("not consumed");
    expect(() =>
      assertAllocationPlantRealizable("ballistic-passthrough", null, true),
    ).toThrow("discard");
    expect(() =>
      assertAllocationPlantRealizable("ballistic-passthrough", null, false),
    ).not.toThrow();
  });

  it("is deterministic across an RCS→fins→RCS A→B→A sequence", () => {
    const actuators = canonicalActuators();
    const a1 = buildRcsOverrideForRun(actuators, "rcs");
    const b = buildRcsOverrideForRun(
      { ...actuators, hasRCS: false },
      "fins",
    );
    const a2 = buildRcsOverrideForRun(actuators, "rcs");
    expect(a1).toEqual(a2);
    expect(b).toBeNull();
  });
});
