import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import type { MissionReferenceBindingIdentity } from "@/composers/missionReferenceSeries";
import {
  authorizedGuidanceReferenceRuntimeAcceptance,
  guidanceReferenceRuntimeAcceptanceEquals,
} from "@/composers/referenceRuntimeAcceptance";
import { validatePitchSchedule } from "@/composers/pitchSchedule";
import {
  MAX_PITCH_SCHEDULE_POINTS,
  defaultGuidanceSpec,
  type FrgParamsDraft,
  type GncDraft,
  type GuidanceSpec,
  type PitchScheduleRow,
} from "@/types/gnc";

export interface MissionGuidanceReferencePatch {
  guidanceReferencePackage: NonNullable<
    GncDraft["guidanceReferencePackage"]
  >;
  guidance: GuidanceSpec;
  frgParams: FrgParamsDraft;
}

export interface MissionGuidanceReferenceValues {
  attitudeRows: PitchScheduleRow[];
  preTablePitchHoldDeg: number | null;
  preTableBearingHoldDeg: number | null;
  lateralRows: Array<{
    timeS: number;
    positionM: number;
    velocityMps: number;
  }>;
  lateralKVz: number;
  lateralFiringAzimuthDeg: number;
  lateralCrossTrackSign: -1 | 1;
  burnoutReferenceSpeedMps: number | null;
}

const SHA256_RE = /^[0-9a-f]{64}$/;

export function missionGuidanceReferencePatchIsApplied(
  draft: GncDraft,
  patch: MissionGuidanceReferencePatch,
): boolean {
  // These fields are JSON-only signed-artifact data. Comparing their
  // canonical in-memory JSON shapes prevents a no-op Mission hydration from
  // being reported as a fresh GNC edit and retriggering Auto runs.
  return (
    JSON.stringify(draft.guidanceReferencePackage) ===
      JSON.stringify(patch.guidanceReferencePackage) &&
    JSON.stringify(draft.guidance) === JSON.stringify(patch.guidance) &&
    JSON.stringify(draft.frgParams) === JSON.stringify(patch.frgParams)
  );
}

/**
 * Decode the exact mission-owned values consumed by fused-reserve.
 *
 * Both the Mission trajectory inspector and the GNC projection call this
 * helper. Keeping one decoder prevents the operator plot from accepting,
 * truncating, or re-sampling bytes that the runtime projection rejects.
 */
export function extractMissionGuidanceReferenceValues(
  reference: ReferenceTrajectory,
): MissionGuidanceReferenceValues {
  const referencePackage = reference.reference_package;
  if (!referencePackage) {
    throw new Error("Mission reference package is incomplete");
  }

  const times = reference.guidance_params.pitch_program_schedule_s;
  const pitches = reference.guidance_params.pitch_program_schedule_deg;
  const bearings = reference.guidance_params.pitch_program_bearing_schedule_deg;
  if (
    times.length !== pitches.length ||
    bearings.length !== times.length ||
    times.length < 2 ||
    times.length > MAX_PITCH_SCHEDULE_POINTS
  ) {
    throw new Error("Mission reference attitude arrays do not align");
  }
  const attitudeRows: PitchScheduleRow[] = times.map((timeS, index) => ({
    timeS,
    pitchDeg: pitches[index]!,
    bearingDeg: bearings[index]!,
  }));
  if (
    validatePitchSchedule(attitudeRows) !== null ||
    attitudeRows.some(
      (row) =>
        !Number.isFinite(row.bearingDeg) ||
        !Number.isFinite(row.pitchDeg) ||
        !Number.isFinite(row.timeS),
    )
  ) {
    throw new Error("Mission reference attitude schedule is invalid");
  }

  const attitude = referencePackage.attitude_schedule;
  const lateral = referencePackage.lateral_reference;
  const lateralSamples = lateral.samples_data;
  if (
    !Array.isArray(lateralSamples) ||
    lateralSamples.length !== attitudeRows.length ||
    lateralSamples.length > MAX_PITCH_SCHEDULE_POINTS ||
    !Number.isFinite(lateral.k_vz) ||
    !Number.isFinite(lateral.firing_azimuth_deg) ||
    (lateral.cross_track_sign !== -1 && lateral.cross_track_sign !== 1)
  ) {
    throw new Error("Mission reference lateral schedule is invalid");
  }
  if (
    attitudeRows[0]!.timeS > 0 &&
    (!Number.isFinite(attitude.pre_table_pitch_hold_deg) ||
      !Number.isFinite(attitude.pre_table_bearing_hold_deg))
  ) {
    throw new Error(
      "Mission reference package pre-table hold datums are invalid; regenerate it",
    );
  }
  const lateralRows = lateralSamples.map((sample, index) => {
    const row = {
      timeS: Number(sample.time_s),
      positionM: Number(sample.lateral_position_m),
      velocityMps: Number(sample.lateral_velocity_m_s),
    };
    if (
      !Number.isFinite(row.timeS) ||
      !Number.isFinite(row.positionM) ||
      !Number.isFinite(row.velocityMps) ||
      Math.abs(row.timeS - attitudeRows[index]!.timeS) > 1e-9
    ) {
      throw new Error("Mission reference lateral arrays do not align");
    }
    return row;
  });

  const burnout = referencePackage.burnout_reference;
  const burnoutSamples = burnout.samples_data;
  let burnoutReferenceSpeedMps: number | null = null;
  if (burnout.status === "available") {
    if (
      !Array.isArray(burnoutSamples) ||
      burnoutSamples.length !== 1 ||
      !Number.isFinite(burnoutSamples[0]!.speed_m_s) ||
      burnoutSamples[0]!.speed_m_s <= 0
    ) {
      throw new Error("Mission burnout reference is invalid");
    }
    burnoutReferenceSpeedMps = burnoutSamples[0]!.speed_m_s;
  }

  return {
    attitudeRows,
    preTablePitchHoldDeg:
      attitudeRows[0]!.timeS > 0
        ? attitude.pre_table_pitch_hold_deg!
        : null,
    preTableBearingHoldDeg:
      attitudeRows[0]!.timeS > 0
        ? attitude.pre_table_bearing_hold_deg!
        : null,
    lateralRows,
    lateralKVz: lateral.k_vz!,
    lateralFiringAzimuthDeg: lateral.firing_azimuth_deg!,
    lateralCrossTrackSign: lateral.cross_track_sign!,
    burnoutReferenceSpeedMps,
  };
}

/**
 * Project one accepted Mission Page 2.9 artifact into the exact GNC draft
 * fields consumed by fused-reserve runtime.
 *
 * This is deliberately independent of the Guidance inspector lifecycle:
 * opening/collapsing a UI card must never decide whether the runtime receives
 * an already-adopted mission package.
 */
export function buildMissionGuidanceReferencePatch(
  reference: ReferenceTrajectory,
  expected: MissionReferenceBindingIdentity,
  existingGuidance: GuidanceSpec | null,
  existingFrgParams: FrgParamsDraft | null,
): MissionGuidanceReferencePatch {
  const generation = reference.generation;
  const referencePackage = reference.reference_package;
  const runtimeAcceptance =
    authorizedGuidanceReferenceRuntimeAcceptance(reference);
  if (!generation || !referencePackage) {
    throw new Error("Mission reference package is incomplete");
  }
  if (
    !SHA256_RE.test(expected.generationSha256) ||
    !SHA256_RE.test(expected.missionSolveRequestSha256) ||
    reference.rocket_id !== expected.rocketId ||
    reference.case_id !== expected.caseId ||
    generation.generation_artifact_sha256 !== expected.generationSha256 ||
    generation.mission_solve_request_sha256 !==
      expected.missionSolveRequestSha256 ||
    runtimeAcceptance === null ||
    !guidanceReferenceRuntimeAcceptanceEquals(
      expected.runtimeAcceptance,
      runtimeAcceptance,
      generation.acceptance.overall_pass === true,
    ) ||
    referencePackage.completeness.ready_for_guidance_replay !== true
  ) {
    throw new Error("Mission reference identity or acceptance is invalid");
  }

  const values = extractMissionGuidanceReferenceValues(reference);
  const { attitudeRows, lateralRows, burnoutReferenceSpeedMps } = values;

  const completeness = referencePackage.completeness;
  const missingComponents = [...completeness.partial, ...completeness.missing];
  const guidance = existingGuidance ?? defaultGuidanceSpec();
  return {
    guidanceReferencePackage: {
      schema: "jih-m13-guidance-reference-package-binding.v1",
      rocketId: reference.rocket_id,
      caseId: reference.case_id,
      artifactSha256: expected.generationSha256,
      sourceArtifactSha256: generation.source_artifact_sha256,
      missionSolveRequestSha256: expected.missionSolveRequestSha256,
      runtimeAcceptance,
      readyForGuidanceReplay: completeness.ready_for_guidance_replay,
      readyForControlTuningReference:
        completeness.ready_for_control_tuning_reference,
      appliedComponents:
        completeness.available.includes("attitude_schedule") &&
        completeness.available.includes("lateral_reference")
          ? [
              "attitude_schedule",
              "lateral_reference",
              ...(burnoutReferenceSpeedMps === null
                ? []
                : ["burnout_reference"]),
            ]
          : [],
      missingComponents,
    },
    guidance: {
      ...guidance,
      // The package supplies the table. It never changes the operator's law
      // sequence; a pitch-program segment consumes it when selected.
      program: guidance.program,
      pitchProgramMode: "tabulated",
      pitchSchedule: attitudeRows,
    },
    frgParams: {
      ...(existingFrgParams ?? {}),
      boost_pitch_schedule_s: attitudeRows.map((row) => row.timeS),
      boost_pitch_schedule_deg: attitudeRows.map((row) => row.pitchDeg),
      boost_bearing_schedule_deg: attitudeRows.map((row) => row.bearingDeg!),
      ...(values.preTablePitchHoldDeg !== null
        ? {
            boost_pre_table_pitch_hold_deg: values.preTablePitchHoldDeg,
            boost_pre_table_bearing_hold_deg: values.preTableBearingHoldDeg!,
          }
        : {}),
      boost_lateral_schedule_s: lateralRows.map((row) => row.timeS),
      boost_lateral_position_m: lateralRows.map((row) => row.positionM),
      boost_lateral_velocity_m_s: lateralRows.map((row) => row.velocityMps),
      boost_lateral_k_vz: values.lateralKVz,
      boost_lateral_firing_azimuth_deg: values.lateralFiringAzimuthDeg,
      boost_lateral_cross_track_sign: values.lateralCrossTrackSign,
      ...(burnoutReferenceSpeedMps === null
        ? {}
        : {
            boost_burnout_reference_speed_mps: burnoutReferenceSpeedMps,
          }),
    },
  };
}
