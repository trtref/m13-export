// SPDX-License-Identifier: Apache-2.0
//
// Page-2.10 signability wire contract.  This endpoint is the read-only mirror
// of the trajectory/vehicle semantic gate enforced by scenario signing.
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import {
  validateSimulationScenarioSignability,
  type SimulationScenarioSignabilityReport,
} from "../simulationScenarios";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("validateSimulationScenarioSignability API client", () => {
  it("GETs the encoded scenario endpoint and returns the typed reference report", async () => {
    const response: SimulationScenarioSignabilityReport = {
      scenarioId: "mission/a b",
      valid: false,
      errorCount: 1,
      warningCount: 0,
      issues: [
        {
          severity: "error",
          code: "MISSION_REFERENCE_NOT_ADOPTED",
          message: "Generate and adopt a reference before signing",
          field: "trajectory.activeGncReferenceHash",
        },
      ],
    };
    const get = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: response } as never);

    const result = await validateSimulationScenarioSignability("mission/a b");

    expect(get).toHaveBeenCalledWith(
      "/design/simulation-scenarios/mission%2Fa%20b/validate-signability",
    );
    expect(result).toEqual(response);
    expect(result.issues[0].code).toBe("MISSION_REFERENCE_NOT_ADOPTED");
  });

  it("propagates server failures so the review cannot show a false pass", async () => {
    vi.spyOn(api, "get").mockRejectedValue(new Error("mission not found"));

    await expect(validateSimulationScenarioSignability("missing")).rejects.toThrow(
      "mission not found",
    );
  });
});
