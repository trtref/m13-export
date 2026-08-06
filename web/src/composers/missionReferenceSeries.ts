import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import {
  authorizedGuidanceReferenceRuntimeAcceptance,
  guidanceReferenceRuntimeAcceptanceEquals,
} from "@/composers/referenceRuntimeAcceptance";
import type { GuidanceReferenceRuntimeAcceptance } from "@/types/gnc";

const SHA256_RE = /^[0-9a-f]{64}$/;

export interface MissionReferenceBindingIdentity {
  generationSha256: string;
  rocketId: string;
  caseId: string;
  missionSolveRequestSha256: string;
  runtimeAcceptance?: GuidanceReferenceRuntimeAcceptance;
}

export interface MissionReferencePathPoint {
  timeS: number;
  horizontalRangeM: number;
  altitudeM: number;
  speedMps: number;
  northM: number;
  eastM: number;
  downM: number;
  downrangeM: number;
  crossrangeM: number;
  velocityNorthMps: number;
  velocityEastMps: number;
  velocityDownMps: number;
  downrangeSpeedMps: number;
  crossrangeSpeedMps: number;
  verticalUpSpeedMps: number;
  totalSpeedMps: number;
  flightPathAngleDeg: number;
  bodyPitchDeg: number;
  bodyHeadingDeg: number;
}

export interface MissionReferenceAttitudePoint {
  timeS: number;
  pitchDeg: number;
  bearingDeg: number;
}

/**
 * Plot-only projection of the Mission Page 2.9 artifact.
 *
 * This deliberately is not a TelemetryDataset: the generated artifact now has
 * a truthful realized NED track, velocity and attitude, but still has no roll,
 * body rates, Mach, dynamic pressure, acceleration command, or actuator state.
 * Keeping a dedicated shape prevents missing control channels from being
 * manufactured with zero-valued stand-ins (Rule #36).
 */
export interface MissionReferenceSeries {
  identity: MissionReferenceBindingIdentity & {
    sourceArtifactSha256: string;
  };
  label: string;
  shortHash: string;
  path: MissionReferencePathPoint[];
  attitude: MissionReferenceAttitudePoint[];
}

export type MissionReferenceTrackingChannelId =
  | "tetac_tetam"
  | "psic_psim"
  | "gamac_gamam"
  | "range"
  | "altitude"
  | "speed_vm"
  | "position_x"
  | "position_y"
  | "position_z"
  | "vertical_speed_vz"
  | "acceleration_command_actual"
  | "body_rate_command_actual"
  | "fin_command_actual";

export interface MissionReferenceTrackingChannelDefinition {
  id: MissionReferenceTrackingChannelId;
  legacyPair: string;
  group: "guidance" | "path" | "control";
  availableFromMissionArtifact: boolean;
  artifactCoverage:
    | "command-and-realized"
    | "realized-reference"
    | "unavailable";
  reasonWhenUnavailable: string;
}

/**
 * Formal plot registry for legacy-equivalent Mission reference tracking.
 * Availability is declared per channel; the panel must never fill a missing
 * command/reference side with zeros merely because closed-loop telemetry has
 * an actual side.
 */
export const MISSION_REFERENCE_TRACKING_CHANNELS: ReadonlyArray<MissionReferenceTrackingChannelDefinition> =
  Object.freeze([
    {
      id: "tetac_tetam",
      legacyPair: "tetac ↔ tetam",
      group: "guidance",
      availableFromMissionArtifact: true,
      artifactCoverage: "command-and-realized",
      reasonWhenUnavailable: "",
    },
    {
      id: "psic_psim",
      legacyPair: "psic ↔ psim",
      group: "guidance",
      availableFromMissionArtifact: true,
      artifactCoverage: "command-and-realized",
      reasonWhenUnavailable: "",
    },
    {
      id: "gamac_gamam",
      legacyPair: "gamac ↔ gamam",
      group: "guidance",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable:
        "realized flight-path angle is generated; its command schedule is not",
    },
    {
      id: "range",
      legacyPair: "range reference ↔ actual",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable: "",
    },
    {
      id: "altitude",
      legacyPair: "altitude reference ↔ actual",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable: "",
    },
    {
      id: "speed_vm",
      legacyPair: "Vm reference ↔ actual",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable: "",
    },
    {
      id: "position_x",
      legacyPair: "Xm ↔ Xt",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable:
        "realized north/downrange position is generated; a separate position command is not",
    },
    {
      id: "position_y",
      legacyPair: "Ym ↔ Yt",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable:
        "realized east/crossrange position is generated; a separate position command is not",
    },
    {
      id: "position_z",
      legacyPair: "Zm ↔ zm_c",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable:
        "realized NED down/altitude is generated; a separate Z command is not",
    },
    {
      id: "vertical_speed_vz",
      legacyPair: "Vzm ↔ vzm_c",
      group: "path",
      availableFromMissionArtifact: true,
      artifactCoverage: "realized-reference",
      reasonWhenUnavailable:
        "realized vertical velocity is generated; a vertical-speed command is not",
    },
    {
      id: "acceleration_command_actual",
      legacyPair: "acceleration command ↔ actual",
      group: "control",
      availableFromMissionArtifact: false,
      artifactCoverage: "unavailable",
      reasonWhenUnavailable:
        "reference acceleration command is not generated yet",
    },
    {
      id: "body_rate_command_actual",
      legacyPair: "body-rate command ↔ actual",
      group: "control",
      availableFromMissionArtifact: false,
      artifactCoverage: "unavailable",
      reasonWhenUnavailable: "reference body-rate command is not generated yet",
    },
    {
      id: "fin_command_actual",
      legacyPair: "fin command ↔ actual",
      group: "control",
      availableFromMissionArtifact: false,
      artifactCoverage: "unavailable",
      reasonWhenUnavailable: "reference fin command is not generated yet",
    },
  ]);

function assertSha256(value: string, field: string): void {
  if (!SHA256_RE.test(value)) {
    throw new Error(`Mission reference ${field} is not a valid SHA-256`);
  }
}

function finiteNumber(
  row: Record<string, number>,
  key: string,
  context: string,
): number {
  const value = row[key];
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(
      `Mission reference ${context}.${key} is not finite; regenerate and adopt it again from Mission Page 2.9`,
    );
  }
  return value;
}

function assertStrictTimeOrder(
  rows: ReadonlyArray<{ timeS: number }>,
  channel: string,
): void {
  for (let index = 1; index < rows.length; index += 1) {
    if (rows[index]!.timeS <= rows[index - 1]!.timeS) {
      throw new Error(
        `Mission reference ${channel} time is not strictly increasing`,
      );
    }
  }
}

export function buildMissionReferenceSeries(
  reference: ReferenceTrajectory,
  expected: MissionReferenceBindingIdentity,
): MissionReferenceSeries {
  assertSha256(expected.generationSha256, "generation hash");
  assertSha256(
    expected.missionSolveRequestSha256,
    "mission solve request hash",
  );

  const generation = reference.generation;
  if (!generation) {
    throw new Error("Mission reference artifact has no generated payload");
  }
  if (reference.rocket_id !== expected.rocketId) {
    throw new Error(
      `Mission reference rocket mismatch: expected ${expected.rocketId}, received ${reference.rocket_id}`,
    );
  }
  if (reference.case_id !== expected.caseId) {
    throw new Error(
      `Mission reference case mismatch: expected ${expected.caseId}, received ${reference.case_id}`,
    );
  }
  if (generation.generation_artifact_sha256 !== expected.generationSha256) {
    throw new Error("Mission reference generation hash mismatch");
  }
  if (
    generation.mission_solve_request_sha256 !==
    expected.missionSolveRequestSha256
  ) {
    throw new Error("Mission reference mission-input hash mismatch");
  }
  const runtimeAcceptance =
    authorizedGuidanceReferenceRuntimeAcceptance(reference);
  if (
    runtimeAcceptance === null ||
    !guidanceReferenceRuntimeAcceptanceEquals(
      expected.runtimeAcceptance,
      runtimeAcceptance,
      generation.acceptance.overall_pass === true,
    )
  ) {
    throw new Error(
      "Mission reference runtime acceptance does not match its sealed evidence",
    );
  }
  if (!reference.reference_package?.completeness.ready_for_guidance_replay) {
    throw new Error("Mission reference is not ready for guidance replay");
  }

  assertSha256(generation.source_artifact_sha256, "source artifact hash");

  const positionSamples = generation.generated_reference.position_samples;
  if (!Array.isArray(positionSamples)) {
    throw new Error(
      "Mission reference has no realized physical path; inspect or regenerate it on Mission Page 2.9 before using GNC tracking plots",
    );
  }
  const path = positionSamples.map(
    (sample): MissionReferencePathPoint => ({
      timeS: finiteNumber(
        sample as unknown as Record<string, number>,
        "time_s",
        "path",
      ),
      horizontalRangeM: finiteNumber(
        sample as unknown as Record<string, number>,
        "horizontal_range_m",
        "path",
      ),
      altitudeM: finiteNumber(
        sample as unknown as Record<string, number>,
        "altitude_m",
        "path",
      ),
      speedMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "speed_m_s",
        "path",
      ),
      northM: finiteNumber(
        sample as unknown as Record<string, number>,
        "north_m",
        "path",
      ),
      eastM: finiteNumber(
        sample as unknown as Record<string, number>,
        "east_m",
        "path",
      ),
      downM: finiteNumber(
        sample as unknown as Record<string, number>,
        "down_m",
        "path",
      ),
      downrangeM: finiteNumber(
        sample as unknown as Record<string, number>,
        "downrange_m",
        "path",
      ),
      crossrangeM: finiteNumber(
        sample as unknown as Record<string, number>,
        "crossrange_m",
        "path",
      ),
      velocityNorthMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "velocity_north_m_s",
        "path",
      ),
      velocityEastMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "velocity_east_m_s",
        "path",
      ),
      velocityDownMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "velocity_down_m_s",
        "path",
      ),
      downrangeSpeedMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "downrange_speed_m_s",
        "path",
      ),
      crossrangeSpeedMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "crossrange_speed_m_s",
        "path",
      ),
      verticalUpSpeedMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "vertical_up_speed_m_s",
        "path",
      ),
      totalSpeedMps: finiteNumber(
        sample as unknown as Record<string, number>,
        "total_speed_m_s",
        "path",
      ),
      flightPathAngleDeg: finiteNumber(
        sample as unknown as Record<string, number>,
        "flight_path_angle_deg",
        "path",
      ),
      bodyPitchDeg: finiteNumber(
        sample as unknown as Record<string, number>,
        "body_pitch_deg",
        "path",
      ),
      bodyHeadingDeg: finiteNumber(
        sample as unknown as Record<string, number>,
        "body_heading_deg",
        "path",
      ),
    }),
  );
  const directAttitude = generation.generated_reference.attitude_schedule;
  const guidanceTables = generation.generated_reference.guidance_tables;
  const tableTimes = Array.isArray(guidanceTables?.time_s)
    ? guidanceTables.time_s
    : null;
  const tablePitch = Array.isArray(guidanceTables?.pitch_command_deg)
    ? guidanceTables.pitch_command_deg
    : null;
  const tableBearing = Array.isArray(guidanceTables?.bearing_command_deg)
    ? guidanceTables.bearing_command_deg
    : null;
  const attitudeSamples =
    Array.isArray(directAttitude) && directAttitude.length > 0
      ? directAttitude
      : tableTimes &&
          tablePitch &&
          tableBearing &&
          tableTimes.length === tablePitch.length &&
          tableTimes.length === tableBearing.length
        ? tableTimes.map((time_s, index) => ({
            time_s,
            pitch_command_deg: tablePitch[index],
            bearing_command_deg: tableBearing[index],
          }))
        : null;
  if (!attitudeSamples) {
    throw new Error(
      "Mission reference has no complete attitude command table; regenerate it on Mission Page 2.9",
    );
  }
  const attitude = attitudeSamples.map(
    (sample): MissionReferenceAttitudePoint => ({
      timeS: finiteNumber(sample, "time_s", "attitude"),
      pitchDeg: finiteNumber(sample, "pitch_command_deg", "attitude"),
      bearingDeg: finiteNumber(sample, "bearing_command_deg", "attitude"),
    }),
  );

  if (path.length < 2) {
    throw new Error("Mission reference path contains fewer than two samples");
  }
  if (attitude.length < 2) {
    throw new Error(
      "Mission reference attitude schedule contains fewer than two samples",
    );
  }
  assertStrictTimeOrder(path, "path");
  assertStrictTimeOrder(attitude, "attitude schedule");

  return {
    identity: {
      ...expected,
      sourceArtifactSha256: generation.source_artifact_sha256,
    },
    label: `Mission reference · ${expected.generationSha256.slice(0, 8)}`,
    shortHash: expected.generationSha256.slice(0, 8),
    path,
    attitude,
  };
}
