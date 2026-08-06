import { describe, expect, it } from "vitest";

import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import {
  buildMissionGuidanceReferencePatch,
  extractMissionGuidanceReferenceValues,
} from "../missionGuidanceReference";

const generationHash = "a".repeat(64);
const sourceHash = "b".repeat(64);
const missionHash = "c".repeat(64);
const runtimeAcceptance = {
  schema: "jih-m13-guidance-reference-runtime-acceptance.v1" as const,
  runtimeStatus: "accepted" as const,
  verificationScope: "software_sil" as const,
  hardwareValidationStatus: "hil_deferred" as const,
};

function missionReference(): ReferenceTrajectory {
  const component = {
    status: "available",
    source: "generation",
    samples: 2,
    consumer: "guidance",
    note: "fixture",
  };
  return {
    schema: "jih-m13-reference-trajectory.v1",
    rocket_id: "rocket_canard_warhead_raj",
    case_id: "raj_v4_bl5t1",
    legacy_case: "BL5T1",
    source: {
      simulator: "Raj",
      legacy_root_name: "simulator_rajeh_v4",
      source_files: {},
      pitch_conversion: "generated",
      bearing_conversion: "generated",
      position_frame: "launch_ned",
    },
    guidance_params: {
      pitch_program_mode: "tabulated",
      pitch_program_schedule_s: [0, 1],
      pitch_program_schedule_deg: [65, 64],
      pitch_program_bearing_schedule_deg: [67, 67.1],
    },
    legacy_reference: {
      position_samples: [],
      burnout: [],
      guidance_event: [],
      zm_samples: [],
    },
    reference_package: {
      schema: "jih-m13-reference-package.v1",
      attitude_schedule: component,
      lateral_reference: {
        ...component,
        samples_data: [
          {
            time_s: 0,
            lateral_position_m: 0,
            lateral_velocity_m_s: 0,
          },
          {
            time_s: 1,
            lateral_position_m: 2,
            lateral_velocity_m_s: 0.5,
          },
        ],
        k_vz: 20,
        firing_azimuth_deg: 67,
        cross_track_sign: 1,
      },
      reference_path: { ...component, status: "not_generated_yet" },
      guidance_correction: {
        ...component,
        status: "not_generated_yet",
      },
      burnout_reference: {
        ...component,
        status: "not_generated_yet",
      },
      completeness: {
        ready_for_guidance_replay: true,
        ready_for_control_tuning_reference: false,
        available: ["attitude_schedule", "lateral_reference"],
        partial: [],
        missing: ["reference_path", "guidance_correction", "burnout_reference"],
      },
    },
    artifact_sha256: sourceHash,
    generation: {
      generation_artifact_sha256: generationHash,
      source_artifact_sha256: sourceHash,
      mode: "operational_mission_generation",
      status: "mission_reference_ready",
      mission_solve_request_sha256: missionHash,
      guidance_reference_runtime_acceptance: runtimeAcceptance,
      acceptance: {
        status: "passed",
        overall_pass: true,
        display_tone: "green",
        checks: [],
        policy: "mission generation evidence",
        semantic_role: "operational_mission_generation_validity",
        qualification_status: "operational_self_validation",
        acceptance_eligible: true,
      },
    },
  } as unknown as ReferenceTrajectory;
}

describe("buildMissionGuidanceReferencePatch", () => {
  it("uses the same exact decoded rows exposed by the Mission inspector", () => {
    const reference = missionReference();
    const values = extractMissionGuidanceReferenceValues(reference);
    const patch = buildMissionGuidanceReferencePatch(
      reference,
      {
        generationSha256: generationHash,
        rocketId: reference.rocket_id,
        caseId: reference.case_id,
        missionSolveRequestSha256: missionHash,
        runtimeAcceptance,
      },
      null,
      null,
    );

    expect(patch.frgParams?.boost_pitch_schedule_s).toEqual(
      values.attitudeRows.map((row) => row.timeS),
    );
    expect(patch.frgParams?.boost_lateral_position_m).toEqual(
      values.lateralRows.map((row) => row.positionM),
    );
    expect(patch.frgParams?.boost_lateral_velocity_m_s).toEqual(
      values.lateralRows.map((row) => row.velocityMps),
    );
  });

  it("projects a valid mission-generated package with HIL deferred", () => {
    const reference = missionReference();
    const patch = buildMissionGuidanceReferencePatch(
      reference,
      {
        generationSha256: generationHash,
        rocketId: reference.rocket_id,
        caseId: reference.case_id,
        missionSolveRequestSha256: missionHash,
        runtimeAcceptance,
      },
      null,
      null,
    );

    expect(reference.generation!.acceptance.overall_pass).toBe(true);
    expect(patch.guidanceReferencePackage.runtimeAcceptance).toEqual(
      runtimeAcceptance,
    );
    expect(patch.guidanceReferencePackage.readyForGuidanceReplay).toBe(true);
    expect(patch.guidanceReferencePackage.readyForControlTuningReference).toBe(
      false,
    );
    expect(patch.frgParams?.boost_pitch_schedule_deg).toEqual([65, 64]);
    expect(patch.frgParams?.boost_lateral_position_m).toEqual([0, 2]);
  });

  it("projects the mission burnout reference without replacing trim policy", () => {
    const reference = missionReference();
    reference.reference_package!.burnout_reference = {
      status: "available",
      source: "legacy_reference.burnout",
      samples: 1,
      consumer: "guidance.velocity_correction_trigger",
      note: "fixture",
      samples_data: [
        {
          time_s: 23.6,
          speed_m_s: 2316.754036,
          body_pitch_rad: 0.814176,
        },
      ],
    };
    reference.reference_package!.completeness.available.push(
      "burnout_reference",
    );
    reference.reference_package!.completeness.missing =
      reference.reference_package!.completeness.missing.filter(
        (component) => component !== "burnout_reference",
      );
    const existingFrgParams = {
      boost_velocity_trim: {
        burnout_speed_mps: 1111,
        kv: 0.7,
        lateral_ref_speed_mps: 0,
        k_lateral: 10,
        reference_pitch_deg: 65.2252625,
        pitch_ramp_s: 0.5,
        shaping_model: "legacy_raj_v4" as const,
        guided_mode: true,
        trajectory_raise_enabled: false,
        hgv_mode: false,
      },
    };
    const patch = buildMissionGuidanceReferencePatch(
      reference,
      {
        generationSha256: generationHash,
        rocketId: reference.rocket_id,
        caseId: reference.case_id,
        missionSolveRequestSha256: missionHash,
        runtimeAcceptance,
      },
      null,
      existingFrgParams,
    );

    expect(patch.frgParams?.boost_burnout_reference_speed_mps).toBe(
      2316.754036,
    );
    expect(patch.frgParams?.boost_velocity_trim).toEqual(
      existingFrgParams.boost_velocity_trim,
    );
    expect(patch.guidanceReferencePackage.appliedComponents).toContain(
      "burnout_reference",
    );
  });

  it("rejects a diagnostic artifact when the Mission omitted runtime acceptance", () => {
    const reference = missionReference();
    reference.generation!.mode = "independent_reference_authoring";
    reference.generation!.acceptance.overall_pass = false;
    delete reference.generation!.guidance_reference_runtime_acceptance;
    expect(() =>
      buildMissionGuidanceReferencePatch(
        reference,
        {
          generationSha256: generationHash,
          rocketId: reference.rocket_id,
          caseId: reference.case_id,
          missionSolveRequestSha256: missionHash,
        },
        null,
        null,
      ),
    ).toThrow(/identity or acceptance is invalid/);
  });

  it("carries mission datums for a schedule that starts after launch", () => {
    const reference = missionReference();
    reference.guidance_params.pitch_program_schedule_s = [1.09, 1.69];
    reference.reference_package!.lateral_reference.samples_data![0]!.time_s = 1.09;
    reference.reference_package!.lateral_reference.samples_data![1]!.time_s = 1.69;
    reference.reference_package!.attitude_schedule.pre_table_pitch_hold_deg =
      36.577;
    reference.reference_package!.attitude_schedule.pre_table_bearing_hold_deg =
      67.08786977;
    reference.reference_inputs = {
      source_file: "laun.dat",
      note: "fixture",
      launch: { altitude_m: 2200, latitude_deg: 15, longitude_deg: 44 },
      target: { altitude_m: 40, latitude_deg: 22, longitude_deg: 41 },
      engagement: {
        range_m: 565000,
        firing_azimuth_deg: 67.29016577,
        aiming_azimuth_deg: 0.202296,
        launcher_elevation_deg: 67.527384,
        teta0_deg: 65.225262,
        target_position_ned_m: [1, 2, 3],
      },
    };
    const patch = buildMissionGuidanceReferencePatch(
      reference,
      {
        generationSha256: generationHash,
        rocketId: reference.rocket_id,
        caseId: reference.case_id,
        missionSolveRequestSha256: missionHash,
        runtimeAcceptance,
      },
      null,
      null,
    );
    expect(patch.frgParams?.boost_pre_table_pitch_hold_deg).toBe(36.577);
    expect(patch.frgParams?.boost_pre_table_bearing_hold_deg).toBe(67.08786977);
    expect(patch.frgParams).toMatchObject({
      boost_pitch_schedule_s: [1.09, 1.69],
      boost_pitch_schedule_deg: [65, 64],
      boost_bearing_schedule_deg: [67, 67.1],
      boost_pre_table_pitch_hold_deg: 36.577,
      boost_pre_table_bearing_hold_deg: 67.08786977,
      boost_lateral_schedule_s: [1.09, 1.69],
      boost_lateral_position_m: [0, 2],
      boost_lateral_velocity_m_s: [0, 0.5],
      boost_lateral_k_vz: 20,
      boost_lateral_firing_azimuth_deg: 67,
      boost_lateral_cross_track_sign: 1,
    });
  });

  it("uses the sealed realized hold even when authoring seeds drift", () => {
    const reference = missionReference();
    reference.guidance_params.pitch_program_schedule_s = [1.09, 1.69];
    reference.reference_package!.lateral_reference.samples_data![0]!.time_s = 1.09;
    reference.reference_package!.lateral_reference.samples_data![1]!.time_s = 1.69;
    reference.reference_package!.attitude_schedule.pre_table_pitch_hold_deg = 38;
    reference.reference_package!.attitude_schedule.pre_table_bearing_hold_deg = 66;
    reference.reference_inputs = {
      source_file: "laun.dat",
      note: "fixture",
      launch: { altitude_m: 0, latitude_deg: 0, longitude_deg: 0 },
      target: { altitude_m: 0, latitude_deg: 1, longitude_deg: 1 },
      engagement: {
        range_m: 1,
        firing_azimuth_deg: 120,
        aiming_azimuth_deg: 0,
        launcher_elevation_deg: 20,
        teta0_deg: 55,
        target_position_ned_m: [1, 2, 3],
      },
    };

    const values = extractMissionGuidanceReferenceValues(reference);

    expect(values.preTablePitchHoldDeg).toBe(38);
    expect(values.preTableBearingHoldDeg).toBe(66);
  });

  it("rejects an old package with no sealed pre-table hold", () => {
    const reference = missionReference();
    reference.guidance_params.pitch_program_schedule_s = [1.09, 1.69];
    reference.reference_package!.lateral_reference.samples_data![0]!.time_s = 1.09;
    reference.reference_package!.lateral_reference.samples_data![1]!.time_s = 1.69;

    expect(() => extractMissionGuidanceReferenceValues(reference)).toThrow(
      /regenerate it/,
    );
  });
});
