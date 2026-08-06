import { t } from "@/i18n/useI18n";
import type { SuiteStatus, VerifyIssue } from "@/types/verify";

const ISSUE_MESSAGE_KEYS: Readonly<Record<string, string>> = Object.freeze({
  MISSING_ROCKET_ID: "stage5.issue.missingRocket",
  MISSING_VEHICLE_ID: "stage5.issue.missingVehicle",
  MISSING_MISSION_ID: "stage5.issue.missingMission",
  UNKNOWN_ROCKET: "stage5.issue.unknownRocket",
  ROCKET_CATALOG_UNAVAILABLE: "stage5.issue.catalogUnavailable",
  VEHICLE_NOT_FOUND: "stage5.issue.vehicleNotFound",
  VEHICLE_NOT_SIGNED: "stage5.issue.vehicleNotSigned",
  VEHICLE_SIGNATURE_EVIDENCE_MISSING: "stage5.issue.vehicleSignatureMissing",
  VEHICLE_CATALOG_LINEAGE_MISSING: "stage5.issue.vehicleLineageMissing",
  VEHICLE_ROCKET_ID_MISMATCH: "stage5.issue.vehicleRocketMismatch",
  MISSION_NOT_FOUND: "stage5.issue.missionNotFound",
  MISSION_NOT_SIGNED: "stage5.issue.missionNotSigned",
  MISSION_SIGNATURE_EVIDENCE_MISSING: "stage5.issue.missionSignatureMissing",
  MISSION_VEHICLE_ID_MISMATCH: "stage5.issue.identityMismatch",
  PROPERTY_SIM_INIT_FAILED: "stage5.issue.executionFailed",
  DIFFERENTIAL_SIM_FAILED: "stage5.issue.executionFailed",
  NATIVE_WASM_PARITY_EXECUTION_FAILED: "stage5.issue.executionFailed",
  WASM_PARITY_RUNTIME_STALE: "stage5.issue.wasmRuntimeStale",
  FIRMWARE_REPLAY_EXECUTION_FAILED: "stage5.issue.executionFailed",
  EMPTY_HISTORY: "stage5.issue.emptyHistory",
  QUAT_NORM_DRIFT: "stage5.issue.quaternionDrift",
  MASS_NOT_MONOTONE: "stage5.issue.massNotMonotone",
  NON_FINITE_STATE: "stage5.issue.nonFiniteState",
  HISTORY_LENGTH_MISMATCH: "stage5.issue.historyMismatch",
  DETERMINISM_VIOLATION: "stage5.issue.determinismViolation",
  NATIVE_PARITY_RUNTIME_MISSING: "stage5.issue.runtimeMissing",
  WASM_PARITY_RUNTIME_MISSING: "stage5.issue.runtimeMissing",
  FIRMWARE_REPLAY_RUNTIME_MISSING: "stage5.issue.runtimeMissing",
  SANITIZER_NOT_CONFIGURED: "stage5.issue.sanitizerNotConfigured",
  SANITIZER_KIND_INVALID: "stage5.issue.sanitizerConfiguration",
  SANITIZER_TIMEOUT_CONFIG_INVALID: "stage5.issue.sanitizerConfiguration",
  SANITIZER_COMMAND_TOO_LONG: "stage5.issue.sanitizerConfiguration",
  SANITIZER_ARGUMENT_LIMIT: "stage5.issue.sanitizerConfiguration",
  SANITIZER_TIMEOUT: "stage5.issue.sanitizerTimeout",
  SANITIZER_CMD_NOT_FOUND: "stage5.issue.runtimeMissing",
  NON_ZERO_EXIT: "stage5.issue.nonZeroExit",
});

export interface SuiteStatusPresentation {
  label: string;
  tone: "muted" | "accent" | "success" | "warning" | "danger";
  icon: "hourglass" | "loader" | "check" | "info" | "x" | "alert";
  spinning: boolean;
}

export function suiteStatusPresentation(
  status: SuiteStatus,
): SuiteStatusPresentation {
  switch (status) {
    case "idle":
      return {
        label: t("stage5.status.idle"),
        tone: "muted",
        icon: "hourglass",
        spinning: false,
      };
    case "running":
      return {
        label: t("stage5.status.run"),
        tone: "accent",
        icon: "loader",
        spinning: true,
      };
    case "pass":
      return {
        label: t("stage5.status.pass"),
        tone: "success",
        icon: "check",
        spinning: false,
      };
    case "fail":
      return {
        label: t("stage5.status.fail"),
        tone: "danger",
        icon: "x",
        spinning: false,
      };
    case "skip":
      return {
        label: t("stage5.status.skip"),
        tone: "warning",
        icon: "info",
        spinning: false,
      };
    case "error":
      return {
        label: t("stage5.status.error"),
        tone: "danger",
        icon: "alert",
        spinning: false,
      };
  }
}

export function suiteStatusLabel(status: SuiteStatus): string {
  return suiteStatusPresentation(status).label;
}

export function issueSeverityLabel(severity: VerifyIssue["severity"]): string {
  return t(`stage5.severity.${severity}`);
}

export interface PresentedVerifyIssue {
  summary: string;
  technicalDetail: string | null;
}

/**
 * Translate the operator decision, while retaining unknown backend text as
 * explicitly labelled technical evidence. Backend prose is never mistaken
 * for a localised instruction.
 */
export function presentVerifyIssue(issue: VerifyIssue): PresentedVerifyIssue {
  const key = ISSUE_MESSAGE_KEYS[issue.code];
  return {
    summary: key ? t(key) : t("stage5.issue.unknown"),
    technicalDetail: issue.message.trim() || null,
  };
}
