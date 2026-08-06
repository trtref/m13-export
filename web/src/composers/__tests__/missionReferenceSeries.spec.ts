import { describe, expect, it } from "vitest";

import type {
  GeneratedReferencePositionSample,
  ReferenceTrajectory,
} from "@/api/referenceTrajectory";
import {
  buildMissionReferenceSeries,
  type MissionReferenceBindingIdentity,
} from "../missionReferenceSeries";

const generationHash = "a".repeat(64);
const missionHash = "b".repeat(64);
const sourceHash = "c".repeat(64);

const expected: MissionReferenceBindingIdentity = {
  generationSha256: generationHash,
  rocketId: "rocket_canard_warhead_raj",
  caseId: "raj_v4_bl5t1",
  missionSolveRequestSha256: missionHash,
};

function generatedPosition(
  time_s: number,
  downrange_m: number,
  altitude_m: number,
  total_speed_m_s: number,
): GeneratedReferencePositionSample {
  return {
    time_s,
    horizontal_range_m: downrange_m,
    altitude_m,
    speed_m_s: total_speed_m_s,
    north_m: downrange_m,
    east_m: 0,
    down_m: -altitude_m,
    downrange_m,
    crossrange_m: 0,
    velocity_north_m_s: total_speed_m_s,
    velocity_east_m_s: 0,
    velocity_down_m_s: 0,
    downrange_speed_m_s: total_speed_m_s,
    crossrange_speed_m_s: 0,
    vertical_up_speed_m_s: 0,
    total_speed_m_s,
    flight_path_angle_deg: 0,
    body_pitch_deg: 65 - time_s,
    body_heading_deg: 12 + time_s * 0.5,
  };
}

function artifact(): ReferenceTrajectory {
  return {
    rocket_id: expected.rocketId,
    case_id: expected.caseId,
    legacy_case: "BL5T1",
    schema: "jih-m13-reference-trajectory.v1",
    source: {
      simulator: "Raj v4",
      legacy_root_name: "simulator_rajeh_v4",
      source_files: {},
      pitch_conversion: "legacy",
      bearing_conversion: "legacy",
      position_frame: "NED",
    },
    guidance_params: {
      pitch_program_mode: "tabulated",
      pitch_program_schedule_s: [0, 1],
      pitch_program_schedule_deg: [65, 64],
      pitch_program_bearing_schedule_deg: [12, 12.5],
    },
    legacy_reference: {
      position_samples: [],
      burnout: [],
      guidance_event: [],
      zm_samples: [],
    },
    reference_package: {
      schema: "jih-m13-reference-package.v1",
      attitude_schedule: component(),
      lateral_reference: component(),
      reference_path: component(),
      guidance_correction: component(),
      burnout_reference: component(),
      completeness: {
        ready_for_guidance_replay: true,
        ready_for_control_tuning_reference: true,
        available: ["attitude_schedule", "reference_path"],
        partial: [],
        missing: [],
      },
    },
    artifact_sha256: sourceHash,
    generation: {
      generation_artifact_sha256: generationHash,
      source_artifact_sha256: sourceHash,
      mode: "operational_mission_generation",
      status: "mission_reference_ready",
      mission_solve_request_sha256: missionHash,
      guidance_reference_runtime_acceptance: {
        schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
        runtimeStatus: "accepted",
        verificationScope: "software_sil",
        hardwareValidationStatus: "hil_deferred",
      },
      launch_geometry_solution: {
        status: "converged",
        algorithm: "legacy",
        tolerance_m: 100,
        max_iterations: 10,
        requested_max_iterations: 10,
        final_launcher_elevation_deg: 65,
        final_aiming_angle_deg: 0,
        final_launch_heading_deg: 12,
        final_miss_m: 12,
        iterations: [],
      },
      base_angle_refinement: {
        status: "converged",
        algorithm: "legacy",
        acceptance_radius_m: 100,
        final_miss_m: 12,
        authored_base_pitch_deg: 65,
        final_base_pitch_deg: 65,
        final_pitch_table_offset_deg: 0,
        max_iterations: 10,
        requested_max_iterations: 10,
        iterations: [],
      },
      ascent_attitude_schedule: {
        status: "generated",
        source: "modern physical run",
        parity: attitudeParity(),
        authoring_parity: attitudeParity(),
        pitch_schedule: [],
        final_replay_schedule: [],
        lateral_reference: [],
      },
      generated_reference: {
        coordinate_frame: "wgs84_ecef_with_launch_ned_telemetry",
        position_samples: [
          generatedPosition(0, 0, 2255, 0),
          generatedPosition(1, 100, 2300, 110),
        ],
        attitude_schedule: [
          { time_s: 0, pitch_command_deg: 65, bearing_command_deg: 12 },
          { time_s: 1, pitch_command_deg: 64, bearing_command_deg: 12.5 },
        ],
        authored_attitude_state_table: [],
        lateral_samples: [],
        burnout: {},
        guidance_event: {},
        terminal_event: {},
      },
      parity: {
        attitude_and_lateral: attitudeParity(),
        position: {
          compared_samples: 2,
          legacy_samples: 2,
          generated_samples: 2,
          range_rmse_m: 0,
          range_max_abs_m: 0,
          altitude_rmse_m: 0,
          altitude_max_abs_m: 0,
          speed_rmse_m_s: 0,
          speed_max_abs_m_s: 0,
        },
        burnout: {},
        guidance_linearization: {},
        metrics: {},
        acceptance: acceptance(true),
      },
      acceptance: acceptance(true),
      note: "fixture",
    },
  };
}

function component() {
  return {
    status: "available" as const,
    source: "generated",
    samples: 2,
    consumer: "test",
    note: "fixture",
  };
}

function attitudeParity() {
  return {
    compared_samples: 2,
    pitch_rmse_deg: 0,
    pitch_max_abs_deg: 0,
    bearing_rmse_deg: 0,
    bearing_max_abs_deg: 0,
    lateral_position_rmse_m: 0,
    lateral_velocity_rmse_m_s: 0,
  };
}

function acceptance(overallPass: boolean) {
  return {
    status: overallPass ? ("passed" as const) : ("failed" as const),
    overall_pass: overallPass,
    display_tone: overallPass ? ("green" as const) : ("amber" as const),
    checks: [],
    policy: "fixture",
  };
}

describe("buildMissionReferenceSeries", () => {
  it("maps the generated command schedule and realized physical track", () => {
    const series = buildMissionReferenceSeries(artifact(), expected);

    expect(series.identity).toMatchObject({
      generationSha256: generationHash,
      sourceArtifactSha256: sourceHash,
      missionSolveRequestSha256: missionHash,
    });
    expect(series.path[1]).toMatchObject({
      timeS: 1,
      horizontalRangeM: 100,
      altitudeM: 2300,
      speedMps: 110,
      northM: 100,
      eastM: 0,
      downM: -2300,
      totalSpeedMps: 110,
      flightPathAngleDeg: 0,
      bodyPitchDeg: 64,
      bodyHeadingDeg: 12.5,
    });
    expect(series.attitude[1]).toEqual({
      timeS: 1,
      pitchDeg: 64,
      bearingDeg: 12.5,
    });
    expect(series).not.toHaveProperty("samples");
  });

  it("reads the current guidance-table layout when the historical attitude array is absent", () => {
    const current = artifact();
    delete current.generation!.generated_reference.attitude_schedule;
    current.generation!.generated_reference.guidance_tables = {
      time_s: [0, 1],
      pitch_command_deg: [65, 64],
      bearing_command_deg: [12, 12.5],
      sample_count: 2,
    };

    expect(buildMissionReferenceSeries(current, expected).attitude).toEqual([
      { timeS: 0, pitchDeg: 65, bearingDeg: 12 },
      { timeS: 1, pitchDeg: 64, bearingDeg: 12.5 },
    ]);
  });

  it("fails clearly when a current artifact has no realized path", () => {
    const current = artifact();
    delete current.generation!.generated_reference.position_samples;

    expect(() => buildMissionReferenceSeries(current, expected)).toThrow(
      /no realized physical path.*Page 2.9/,
    );
  });

  it("rejects rocket and mission provenance mismatches", () => {
    expect(() =>
      buildMissionReferenceSeries(artifact(), {
        ...expected,
        rocketId: "another_rocket",
      }),
    ).toThrow(/rocket mismatch/);
    expect(() =>
      buildMissionReferenceSeries(artifact(), {
        ...expected,
        missionSolveRequestSha256: "d".repeat(64),
      }),
    ).toThrow(/mission-input hash mismatch/);
  });

  it("rejects failed parity instead of exposing a ready-looking series", () => {
    const failed = artifact();
    failed.generation!.acceptance = acceptance(false);
    expect(() => buildMissionReferenceSeries(failed, expected)).toThrow(
      /runtime acceptance does not match its sealed evidence/,
    );
  });

  it("rejects non-finite or non-monotonic plot rows", () => {
    const invalid = artifact();
    invalid.generation!.generated_reference.position_samples![1]!.speed_m_s =
      Number.NaN;
    expect(() => buildMissionReferenceSeries(invalid, expected)).toThrow(
      /path.speed_m_s is not finite/,
    );

    const reversed = artifact();
    reversed.generation!.generated_reference.attitude_schedule![1]!.time_s = 0;
    expect(() => buildMissionReferenceSeries(reversed, expected)).toThrow(
      /attitude schedule time is not strictly increasing/,
    );
  });

  it("decodes an old v1 wire shape but rejects it for active plotting", () => {
    const oldPersistedArtifact = artifact();
    delete oldPersistedArtifact.generation!.generated_reference
      .position_samples![0]!.north_m;

    expect(() =>
      buildMissionReferenceSeries(oldPersistedArtifact, expected),
    ).toThrow(/path.north_m is not finite/);
  });
});
