import type { ReferenceTrajectory } from "@/api/referenceTrajectory";
import type { GuidanceReferenceRuntimeAcceptance } from "@/types/gnc";

const MIGRATED_SOFTWARE_ACCEPTANCE: GuidanceReferenceRuntimeAcceptance = {
  schema: "jih-m13-guidance-reference-runtime-acceptance.v1",
  runtimeStatus: "accepted",
  verificationScope: "software_sil",
  hardwareValidationStatus: "hil_deferred",
};

export function parseGuidanceReferenceRuntimeAcceptance(
  value: unknown,
): GuidanceReferenceRuntimeAcceptance | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Record<string, unknown>;
  return candidate.schema ===
    "jih-m13-guidance-reference-runtime-acceptance.v1" &&
    candidate.runtimeStatus === "accepted" &&
    candidate.verificationScope === "software_sil" &&
    candidate.hardwareValidationStatus === "hil_deferred"
    ? (candidate as unknown as GuidanceReferenceRuntimeAcceptance)
    : null;
}

export function guidanceReferenceRuntimeAcceptanceEquals(
  left: GuidanceReferenceRuntimeAcceptance | undefined,
  right: GuidanceReferenceRuntimeAcceptance,
  allowMigratedMissing: boolean,
): boolean {
  if (left === undefined) return allowMigratedMissing;
  return (
    left.schema === right.schema &&
    left.runtimeStatus === right.runtimeStatus &&
    left.verificationScope === right.verificationScope &&
    left.hardwareValidationStatus === right.hardwareValidationStatus
  );
}

export function authorizedGuidanceReferenceRuntimeAcceptance(
  reference: ReferenceTrajectory,
): GuidanceReferenceRuntimeAcceptance | null {
  const generation = reference.generation;
  const acceptance = generation?.acceptance;
  const completeness = reference.reference_package?.completeness;
  if (
    !generation ||
    generation.mode !== "operational_mission_generation" ||
    !acceptance ||
    acceptance.overall_pass !== true ||
    !completeness
  ) {
    return null;
  }
  const runtimeAcceptance =
    generation.guidance_reference_runtime_acceptance ??
    MIGRATED_SOFTWARE_ACCEPTANCE;
  if (runtimeAcceptance === null) return null;
  if (
    runtimeAcceptance.runtimeStatus !== "accepted" ||
    runtimeAcceptance.verificationScope !== "software_sil" ||
    runtimeAcceptance.hardwareValidationStatus !== "hil_deferred" ||
    completeness.ready_for_guidance_replay !== true
  ) {
    return null;
  }
  return runtimeAcceptance;
}
