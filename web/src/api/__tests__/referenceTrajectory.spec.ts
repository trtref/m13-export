import { beforeEach, describe, expect, it, vi } from "vitest";

import { api, LONG_RUN_TIMEOUT_MS } from "@/api/client";
import {
  generateReferenceTrajectory,
  type ReferenceTrajectory,
} from "@/api/referenceTrajectory";

beforeEach(() => vi.restoreAllMocks());

describe("reference-trajectory generation wire", () => {
  it("uses the long design-run timeout instead of the 10 s CRUD default", async () => {
    const artifact = {
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "raj_v4_bl5t1",
    } as ReferenceTrajectory;
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: artifact });

    await generateReferenceTrajectory(
      "rocket_canard_warhead_raj",
      "raj_v4_bl5t1",
      {
        target: { range_m: 565000.014 },
        reference_authoring: { cp_shift_m: 0.0421912179 },
      },
      {
        enableHighMachCorrections: true,
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/reference-trajectories/generate",
      expect.objectContaining({
        rocket_id: "rocket_canard_warhead_raj",
        case_id: "raj_v4_bl5t1",
        enable_high_mach_corrections: true,
        // No fixed Choice-3 override was requested: the server's adaptive
        // system solver remains authoritative.
        generator_settings: null,
        gnc_discrete_commands: null,
        mission_solve_request: expect.objectContaining({
          reference_authoring: { cp_shift_m: 0.0421912179 },
        }),
      }),
      { timeout: LONG_RUN_TIMEOUT_MS },
    );
  });

  it("serializes an operator-edited Raj setting into the generation request", async () => {
    const artifact = {
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "mission_generated_v1",
    } as ReferenceTrajectory;
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: artifact });

    await generateReferenceTrajectory(
      "rocket_canard_warhead_raj",
      "mission_generated_v1",
      { target: { range_m: 565000.014 } },
      {
        refinementToleranceM: 75,
        refinementMaxIterations: 84,
        generatorSettings: {
          algorithmId: "fixed_choice3_v1",
          launcherInitialElevationDeg: 66.5,
          launcherInitialAimingDeg: 0,
          launcherNearRangeThresholdM: 450_000,
          launcherNearPitchGain: 5,
          launcherNearAimingGain: 15,
          launcherFarPitchGain: 17.25,
          launcherFarAimingGain: 20,
          tableAuthoringTeta0Deg: 65.225262,
          basePitchInitialDeg: 55,
          stage1MaxRangeM: 1_050_000,
          basePitchStage1Gain: 7,
          basePitchRangeBreaksM: [1_500_001, 1_700_001, 1_900_001, 2_200_001],
          basePitchGainBelow1500Km: 15,
          basePitchGainBelow1700Km: 20,
          basePitchGainBelow1900Km: 30,
          basePitchGainBelow2200Km: 55,
          basePitchGainAtOrAbove2200Km: 40,
          launcherElevationCeilingDeg: 90,
          basePitchCeilingDeg: 80,
          linearizationDelayFromBurnS: 35,
        },
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/reference-trajectories/generate",
      expect.objectContaining({
        refinement_tolerance_m: 75,
        refinement_max_iterations: 84,
        generator_settings: expect.objectContaining({
          launcher_initial_elevation_deg: 66.5,
          launcher_far_pitch_gain: 17.25,
        }),
      }),
      { timeout: LONG_RUN_TIMEOUT_MS },
    );
  });

  it("carries the GNC-owned separation policy into reference generation", async () => {
    const artifact = {
      rocket_id: "rocket_canard_warhead_mex397",
      case_id: "mission_generated_v1",
    } as ReferenceTrajectory;
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: artifact });
    const commands = {
      schemaVersion: "m13.gnc-discrete-commands.v2" as const,
      transitions: [
        {
          stageNumber: 1,
          separationTrigger: "condition_set" as const,
          conditions: {
            operator: "any" as const,
            minimumStageElapsedS: 5,
            dynamicPressureBelowPa: 3_000,
            elapsedTimeAtLeastS: 80,
            verticalVelocityBelowMS: 0,
            burnoutEnabled: false,
          },
          sequence: {
            stopControlToBeltS: 0.03,
            beltToPushS: 0.05,
            pushToSeparationS: 0,
          },
          ignitionDelayS: 0.226,
        },
      ],
    };

    await generateReferenceTrajectory(
      "rocket_canard_warhead_mex397",
      "mission_generated_v1",
      { target: { range_m: 400_000 } },
      { gncDiscreteCommands: commands },
    );

    expect(post).toHaveBeenCalledWith(
      "/reference-trajectories/generate",
      expect.objectContaining({ gnc_discrete_commands: commands }),
      { timeout: LONG_RUN_TIMEOUT_MS },
    );
  });

  it("preserves configuration-snapshot stage semantics beside stage overrides", async () => {
    const artifact = {
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "mission_generated_v1",
    } as ReferenceTrajectory;
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: artifact });
    const stages = [{ name: "Launch configuration" }];

    await generateReferenceTrajectory(
      "rocket_canard_warhead_raj",
      "mission_generated_v1",
      { target: { range_m: 565000.014 } },
      {
        vehicleOverrides: {
          stages_override: stages,
          stage_mass_semantics: "configuration_snapshots",
        },
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/reference-trajectories/generate",
      expect.objectContaining({
        stages_override: stages,
        stage_mass_semantics: "configuration_snapshots",
      }),
      { timeout: LONG_RUN_TIMEOUT_MS },
    );
  });

  it("recovers the saved result after the browser transport times out", async () => {
    const generationSha256 = "f".repeat(64);
    const artifact = {
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "raj_v4_bl5t1",
    } as ReferenceTrajectory;
    const timeoutError = Object.assign(
      new Error("timeout of 900000ms exceeded"),
      {
        isAxiosError: true,
        code: "ECONNABORTED",
        toJSON: () => ({}),
      },
    );
    const post = vi
      .spyOn(api, "post")
      .mockRejectedValueOnce(timeoutError)
      .mockResolvedValueOnce({
        data: {
          schema: "jih-m13-reference-trajectory-generation-status.v1",
          request_sha256: "a".repeat(64),
          status: "completed",
          generation_sha256: generationSha256,
          error_detail: null,
        },
      });
    const get = vi.spyOn(api, "get").mockResolvedValue({ data: artifact });
    const recoveryStates: boolean[] = [];

    const result = await generateReferenceTrajectory(
      "rocket_canard_warhead_raj",
      "raj_v4_bl5t1",
      { target: { range_m: 565000.014 } },
      {
        onRecoveryStateChange: (recovering) => {
          recoveryStates.push(recovering);
        },
      },
    );

    const submittedRequest = post.mock.calls[0]?.[1];
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/reference-trajectories/generation-status",
      submittedRequest,
    );
    expect(get).toHaveBeenCalledWith(
      `/reference-trajectories/generated/${generationSha256}`,
    );
    expect(recoveryStates).toEqual([true, false]);
    expect(result).toBe(artifact);
  });

  it("recovers the saved result after a browser/proxy network detach", async () => {
    const generationSha256 = "e".repeat(64);
    const artifact = {
      rocket_id: "rocket_canard_warhead_raj",
      case_id: "mission_generated_v1",
    } as ReferenceTrajectory;
    const networkDetach = Object.assign(new Error("Network Error"), {
      isAxiosError: true,
      code: "ERR_NETWORK",
      response: undefined,
      toJSON: () => ({}),
    });
    const post = vi
      .spyOn(api, "post")
      .mockRejectedValueOnce(networkDetach)
      .mockResolvedValueOnce({
        data: {
          schema: "jih-m13-reference-trajectory-generation-status.v1",
          request_sha256: "b".repeat(64),
          status: "completed",
          generation_sha256: generationSha256,
          error_detail: null,
        },
      });
    const get = vi.spyOn(api, "get").mockResolvedValue({ data: artifact });
    const recoveryStates: boolean[] = [];

    const result = await generateReferenceTrajectory(
      "rocket_canard_warhead_raj",
      "mission_generated_v1",
      { target: { range_m: 565000.014 } },
      {
        onRecoveryStateChange: (recovering) => {
          recoveryStates.push(recovering);
        },
      },
    );

    const submittedRequest = post.mock.calls[0]?.[1];
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/reference-trajectories/generation-status",
      submittedRequest,
    );
    expect(get).toHaveBeenCalledWith(
      `/reference-trajectories/generated/${generationSha256}`,
    );
    expect(recoveryStates).toEqual([true, false]);
    expect(result).toBe(artifact);
  });

  it("surfaces the persisted backend failure during timeout recovery", async () => {
    const timeoutError = Object.assign(new Error("timeout"), {
      isAxiosError: true,
      code: "ECONNABORTED",
      toJSON: () => ({}),
    });
    vi.spyOn(api, "post")
      .mockRejectedValueOnce(timeoutError)
      .mockResolvedValueOnce({
        data: {
          schema: "jih-m13-reference-trajectory-generation-status.v1",
          request_sha256: "a".repeat(64),
          status: "failed",
          generation_sha256: null,
          error_detail: "solver did not converge",
        },
      });
    const recoveryStates: boolean[] = [];

    await expect(
      generateReferenceTrajectory(
        "rocket_canard_warhead_raj",
        "raj_v4_bl5t1",
        { target: { range_m: 565000.014 } },
        {
          onRecoveryStateChange: (recovering) => {
            recoveryStates.push(recovering);
          },
        },
      ),
    ).rejects.toThrow(
      "Reference generation failed on the server: solver did not converge",
    );
    expect(recoveryStates).toEqual([true, false]);
  });
});
