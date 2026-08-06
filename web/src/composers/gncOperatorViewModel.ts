import {
  GNC_SEMANTIC_ROLES,
  GNC_TRAJECTORY_ROLES,
  GNC_WORK_MODES,
  type GncAxisStatus,
  type GncConnectionState,
  type GncDataState,
  type GncExecutionContext,
  type GncLimitFact,
  type GncOperatorVerdict,
  type GncOperatorViewModel,
  type GncPredictionFact,
  type GncSemanticRoleDescriptor,
  type GncTerminalFact,
  type GncTimeBasis,
  type GncTimingFact,
  type GncTrajectoryDescriptor,
  type GncWorkMode,
  type GncWorkModeDescriptor,
} from "@/types/gncOperatorInterface";

export interface GncOperatorCopy {
  readonly unavailable: string;
  readonly loading: string;
  readonly pending: string;
  readonly stale: string;
  readonly current: string;
  readonly degraded: string;
  readonly superseded: string;
  readonly noResult: string;
  readonly noResultFingerprint: string;
  readonly acceptedFingerprint: string;
  readonly pendingFingerprint: string;
  readonly staleFingerprint: string;
  readonly terminalNotReached: string;
  readonly terminalUnreliable: string;
  readonly terminalError: string;
  readonly terminalInterim: string;
  // J-GNC-UI-05 §5.3 — recovery affordances when a terminal KPI is gated.
  readonly terminalRecoveryRaiseHorizon: string;
  readonly terminalRecoveryReviewFailure: string;
  readonly terminalRecoveryExtendRun: string;
  readonly terminalRecoveryCompleteLaunchOrigin: string;
  readonly terminalInterimTag: string;
  readonly identityMismatch: string;
  readonly integrityVerified: string;
  readonly authorityUnavailable: string;
  readonly timingCurrent: string;
  readonly timingPending: string;
  readonly timingUnavailable: string;
  readonly verdictUnavailable: string;
  readonly verdictPending: string;
  readonly verdictStale: string;
  readonly verdictDegraded: string;
  readonly verdictSuperseded: string;
  readonly verdictTerminalNotReached: string;
  readonly designRun: string;
  readonly replay: string;
  readonly simulationElapsed: string;
  readonly sampleTimestamp: string;
  readonly connectionConnected: string;
  readonly connectionSyncing: string;
  readonly connectionDisconnected: string;
  readonly connectionError: string;
  readonly activeDraft: string;
  readonly resultMissionVersion: string;
  readonly resultMissionUnavailable: string;
  readonly resultLabel: string;
  readonly outcome: string;
  readonly integrity: string;
  readonly authority: string;
  readonly timing: string;
  readonly trajectoryMissionReference: string;
  readonly trajectoryDiagnosticBaseline: string;
  readonly trajectoryCurrent: string;
  readonly semanticRoleLabels: Readonly<Record<string, string>>;
  readonly workModes: Readonly<
    Record<GncWorkMode, { readonly label: string; readonly question: string }>
  >;
}

export interface GncOperatorResultFacts {
  readonly fingerprintSha256: string | null;
  readonly capturedAt: string | null;
  readonly vehicleId: string | null;
  readonly vehicleVersion: number | null;
  readonly missionVersion: number | null;
  readonly phase: string;
  readonly elapsedSeconds: number | null;
  readonly terminationKind:
    | "ground_impact"
    | "target_intercept"
    | "failed"
    | "horizon"
    | null;
  readonly terminationReason: string | null;
  readonly terminalTimeS: number | null;
  readonly reliable: boolean;
  readonly unreliableReason: string | null;
}

export interface GncOperatorTrajectoryFacts {
  readonly missionReference: {
    readonly available: boolean;
    readonly loading: boolean;
    readonly error: string | null;
    readonly source: string;
    readonly fingerprint: string | null;
    readonly unit: string;
    readonly frame: string;
  };
  readonly diagnosticBaseline: {
    readonly available: boolean;
    readonly loading: boolean;
    readonly stale: boolean;
    readonly error: string | null;
    readonly source: string;
    readonly fingerprint: string | null;
    readonly executionContext: GncExecutionContext;
    readonly timeBasis: GncTimeBasis;
    readonly unit: string;
    readonly frame: string;
  };
  readonly currentClosedLoop: {
    readonly available: boolean;
    readonly source: string;
    readonly unit: string;
    readonly frame: string;
  };
}

export interface ComposeGncOperatorViewModelFacts {
  readonly activeVehicleId: string | null;
  readonly activeVehicleName: string | null;
  readonly activeVehicleVersion: number | null;
  readonly activeMissionId: string | null;
  readonly activeMissionVersion: number | null;
  readonly result: GncOperatorResultFacts | null;
  readonly outcome: {
    readonly label: string;
    readonly valueText: string | null;
    readonly unit: string | null;
  };
  readonly verdict: Omit<GncOperatorVerdict, "status">;
  readonly running: boolean;
  readonly loading: boolean;
  readonly pending: boolean;
  readonly stale: boolean;
  readonly supersededCount: number;
  readonly error: string | null;
  /**
   * Recovery derived from the same typed run-input facts that produced the
   * visible error. Null means the model has no evidence-backed next action.
   */
  readonly errorRecoveryAction?: string | null;
  readonly authority: {
    readonly value: string;
    readonly reason: string;
    readonly status: GncAxisStatus;
  } | null;
  readonly effectiveContext?: {
    readonly executionContext: GncExecutionContext;
    readonly timeBasis: GncTimeBasis;
    readonly source: string;
    readonly sourceIdentity: string | null;
    readonly detail: string | null;
  };
  readonly connectionStates: {
    readonly vehicle: string;
    readonly mission: string;
    readonly gnc: string;
  };
  readonly trajectories: GncOperatorTrajectoryFacts;
  readonly copy: GncOperatorCopy;
}

const POSITIVE_VERDICTS = new Set(["physical-hit", "accuracy-pass", "ready"]);
const NEGATIVE_VERDICTS = new Set(["invalid", "accuracy-fail"]);

function freeze<T extends object>(value: T): Readonly<T> {
  return Object.freeze(value);
}

function shortIdentity(value: string | null): string {
  if (!value) return "—";
  return value.length > 12 ? `${value.slice(0, 8)}…${value.slice(-4)}` : value;
}

export function deriveGncConnectionState(
  states: ComposeGncOperatorViewModelFacts["connectionStates"],
): GncConnectionState {
  const values = [states.vehicle, states.mission, states.gnc];
  if (values.includes("error")) return "error";
  if (values.includes("offline")) return "disconnected";
  if (values.some((value) => value === "creating" || value === "syncing")) {
    return "syncing";
  }
  if (values.every((value) => value === "synced" || value === "signed")) {
    return "connected";
  }
  return "disconnected";
}

interface GncResultIdentityMismatch {
  readonly vehicle: boolean;
  readonly mission: boolean;
  readonly any: boolean;
}

function resultIdentityMismatch(
  facts: ComposeGncOperatorViewModelFacts,
): GncResultIdentityMismatch {
  const result = facts.result;
  if (!result) return { vehicle: false, mission: false, any: false };
  const vehicleIdMismatch =
    result.vehicleId !== null &&
    facts.activeVehicleId !== null &&
    result.vehicleId !== facts.activeVehicleId;
  const vehicleVersionMismatch =
    result.vehicleVersion !== null &&
    facts.activeVehicleVersion !== null &&
    result.vehicleVersion !== facts.activeVehicleVersion;
  const missionVersionMismatch =
    result.missionVersion !== null &&
    facts.activeMissionVersion !== null &&
    result.missionVersion !== facts.activeMissionVersion;
  const vehicle = vehicleIdMismatch || vehicleVersionMismatch;
  return {
    vehicle,
    mission: missionVersionMismatch,
    any: vehicle || missionVersionMismatch,
  };
}

function terminalFact(
  facts: ComposeGncOperatorViewModelFacts,
): GncTerminalFact {
  if (facts.error) {
    return freeze({
      validity: "not_applicable",
      terminationKind: "error",
      reason: facts.copy.noResult,
      terminalTimeS: facts.result?.terminalTimeS ?? null,
      recoveryAction: facts.errorRecoveryAction ?? null,
    });
  }
  const result = facts.result;
  if (!result) {
    return freeze({
      validity: "not_applicable",
      terminationKind: "unavailable",
      reason: facts.copy.noResult,
      terminalTimeS: null,
      recoveryAction: null,
    });
  }
  if (!result.reliable) {
    return freeze({
      validity: "not_applicable",
      terminationKind: result.terminationKind ?? "error",
      reason: result.unreliableReason
        ? `${facts.copy.terminalUnreliable}: ${result.unreliableReason}`
        : facts.copy.terminalUnreliable,
      terminalTimeS: result.terminalTimeS,
      recoveryAction: null,
    });
  }
  if (
    result.terminationKind === "ground_impact" ||
    result.terminationKind === "target_intercept"
  ) {
    return freeze({
      validity: "valid",
      terminationKind: result.terminationKind,
      reason: result.terminationReason ?? facts.verdict.detail,
      terminalTimeS: result.terminalTimeS,
      recoveryAction: null,
    });
  }
  if (
    result.terminationKind === "horizon" ||
    result.terminationKind === "failed"
  ) {
    return freeze({
      validity: "not_reached",
      terminationKind: result.terminationKind,
      reason:
        result.terminationReason ??
        `${facts.copy.terminalNotReached} (${result.terminationKind})`,
      terminalTimeS: result.terminalTimeS,
      // Recovery is grounded in the end cause: a horizon stop is fixed by
      // extending the horizon; a technical failure needs diagnosis first.
      recoveryAction:
        result.terminationKind === "horizon"
          ? facts.copy.terminalRecoveryRaiseHorizon
          : facts.copy.terminalRecoveryReviewFailure,
    });
  }
  return freeze({
    validity: "interim",
    terminationKind: "unavailable",
    reason: facts.copy.terminalInterim,
    terminalTimeS: result.terminalTimeS,
    recoveryAction: facts.copy.terminalRecoveryExtendRun,
  });
}

/**
 * Map the backend's complete-launch-origin rejection to a recovery only when
 * the visible run error names both required wire fields and the active mission
 * really lacks at least one of them. This deliberately returns null for every
 * other error; the operator strip must not invent generic remediation.
 */
export function deriveGncRunErrorRecoveryAction(
  error: string | null,
  launchLatitudeDeg: number | null,
  launchLongitudeDeg: number | null,
  copy: Pick<GncOperatorCopy, "terminalRecoveryCompleteLaunchOrigin">,
): string | null {
  if (!error) return null;
  const hasCompleteLaunchOrigin =
    launchLatitudeDeg !== null &&
    Number.isFinite(launchLatitudeDeg) &&
    launchLongitudeDeg !== null &&
    Number.isFinite(launchLongitudeDeg);
  if (hasCompleteLaunchOrigin) return null;
  if (
    !error.includes("launch_latitude_deg") ||
    !error.includes("launch_longitude_deg")
  ) {
    return null;
  }
  return copy.terminalRecoveryCompleteLaunchOrigin;
}

function dataState(
  facts: ComposeGncOperatorViewModelFacts,
  mismatch: boolean,
  terminal: GncTerminalFact,
): GncDataState {
  if (facts.error) return "error";
  if (facts.running || facts.loading) return "loading";
  if (facts.pending) return "pending";
  if (facts.stale || mismatch) return "stale";
  if (
    facts.result &&
    (!facts.result.reliable || terminal.validity !== "valid")
  ) {
    return "degraded";
  }
  if (facts.supersededCount > 0 && !facts.result) return "superseded";
  if (facts.result) return "current";
  return "unavailable";
}

function gradeStatus(kind: string): GncAxisStatus {
  if (NEGATIVE_VERDICTS.has(kind)) return "negative";
  if (POSITIVE_VERDICTS.has(kind)) return "positive";
  return "caution";
}

function dominantVerdict(
  facts: ComposeGncOperatorViewModelFacts,
  state: GncDataState,
  terminal: GncTerminalFact,
  mismatch: boolean,
): GncOperatorVerdict {
  if (state === "error") {
    return freeze({
      kind: "error",
      label: facts.copy.terminalError,
      detail: facts.error ?? terminal.reason,
      status: "negative",
    });
  }
  if (state === "loading" || state === "pending") {
    return freeze({
      kind: state,
      label: facts.copy.verdictPending,
      detail: facts.copy.timingPending,
      status: "pending",
    });
  }
  if (state === "stale") {
    return freeze({
      kind: "stale",
      label: facts.copy.verdictStale,
      detail: mismatch
        ? facts.copy.identityMismatch
        : facts.copy.staleFingerprint,
      status: "caution",
    });
  }
  if (state === "superseded") {
    return freeze({
      kind: "superseded",
      label: facts.copy.verdictSuperseded,
      detail: facts.copy.pendingFingerprint,
      status: "caution",
    });
  }
  if (state === "unavailable") {
    return freeze({
      kind: "unavailable",
      label: facts.copy.verdictUnavailable,
      detail: facts.copy.noResult,
      status: "unavailable",
    });
  }
  if (terminal.validity === "not_reached") {
    return freeze({
      kind: "terminal-not-reached",
      label: facts.copy.verdictTerminalNotReached,
      detail: terminal.reason,
      status: "caution",
    });
  }
  if (
    state === "degraded" ||
    terminal.validity === "not_applicable" ||
    terminal.validity === "interim"
  ) {
    return freeze({
      kind: "degraded",
      label: facts.copy.verdictDegraded,
      detail: terminal.reason,
      status: "caution",
    });
  }
  return freeze({
    ...facts.verdict,
    status: gradeStatus(facts.verdict.kind),
  });
}

function trajectoryState(
  available: boolean,
  loading: boolean,
  stale: boolean,
  error: string | null,
): GncDataState {
  if (error) return "error";
  if (loading) return "loading";
  if (stale) return "stale";
  return available ? "current" : "unavailable";
}

function semanticRoleDescriptors(
  copy: GncOperatorCopy,
): readonly GncSemanticRoleDescriptor[] {
  const styles: Readonly<
    Record<
      (typeof GNC_SEMANTIC_ROLES)[number],
      Pick<GncSemanticRoleDescriptor, "lineStyle" | "tone">
    >
  > = {
    mission_reference: { lineStyle: "dashed", tone: "reference" },
    diagnostic_no_control_baseline: {
      lineStyle: "dotted",
      tone: "diagnostic",
    },
    current_closed_loop: { lineStyle: "solid", tone: "current" },
    commanded: { lineStyle: "solid", tone: "command" },
    measured: { lineStyle: "solid", tone: "neutral" },
    estimated: { lineStyle: "solid", tone: "diagnostic" },
    predicted: { lineStyle: "dotted", tone: "neutral" },
    limit: { lineStyle: "dashed", tone: "limit" },
    prediction_uncertainty: { lineStyle: "band", tone: "neutral" },
    event: { lineStyle: "marker", tone: "neutral" },
  };
  return freeze(
    GNC_SEMANTIC_ROLES.map((role) =>
      freeze({
        role,
        label: copy.semanticRoleLabels[role] ?? role,
        ...styles[role],
      }),
    ),
  );
}

function workModes(copy: GncOperatorCopy): readonly GncWorkModeDescriptor[] {
  return freeze(
    GNC_WORK_MODES.map((id) =>
      freeze({
        id,
        label: copy.workModes[id].label,
        question: copy.workModes[id].question,
      }),
    ),
  );
}

export function composeGncOperatorViewModel(
  facts: ComposeGncOperatorViewModelFacts,
): GncOperatorViewModel {
  const copy = facts.copy;
  const identityMismatch = resultIdentityMismatch(facts);
  const mismatch = identityMismatch.any;
  const terminal = terminalFact(facts);
  const state = dataState(facts, mismatch, terminal);
  const result = facts.result;
  const verdict = dominantVerdict(facts, state, terminal, mismatch);
  const effectiveContext = facts.effectiveContext ?? {
    executionContext: "design_run" as const,
    timeBasis: "simulation_elapsed" as const,
    source: copy.designRun,
    sourceIdentity: null,
    detail: copy.simulationElapsed,
  };
  const contextState: GncDataState =
    result || effectiveContext.sourceIdentity ? "current" : "unavailable";
  const connectionState = deriveGncConnectionState(facts.connectionStates);
  const connectionLabel: Readonly<Record<GncConnectionState, string>> = {
    connected: copy.connectionConnected,
    syncing: copy.connectionSyncing,
    disconnected: copy.connectionDisconnected,
    error: copy.connectionError,
  };
  const connectionDisplayState: Readonly<
    Record<GncConnectionState, GncDataState>
  > = {
    connected: "current",
    syncing: "pending",
    disconnected: "degraded",
    error: "error",
  };
  const connectionReason = `vehicle:${facts.connectionStates.vehicle} · mission:${facts.connectionStates.mission} · gnc:${facts.connectionStates.gnc}`;

  const activeVehicleName = facts.activeVehicleName?.trim() || null;
  const activeVehicleIdentity =
    facts.activeVehicleId ?? result?.vehicleId ?? null;
  const vehicleDetail =
    [
      identityMismatch.vehicle ? copy.identityMismatch : null,
      facts.activeVehicleId
        ? `${copy.activeDraft} · ${shortIdentity(facts.activeVehicleId)}`
        : null,
      result?.vehicleId
        ? `${copy.resultLabel} · ${shortIdentity(result.vehicleId)}`
        : null,
    ]
      .filter((value): value is string => value !== null)
      .join(" · ") || null;

  const fingerprintStatus =
    state === "pending" || state === "loading"
      ? "pending"
      : state === "stale"
        ? "stale"
        : state === "superseded"
          ? "superseded"
          : result?.fingerprintSha256
            ? "accepted"
            : "unavailable";
  const fingerprintReason =
    fingerprintStatus === "accepted"
      ? copy.acceptedFingerprint
      : fingerprintStatus === "pending"
        ? copy.pendingFingerprint
        : fingerprintStatus === "stale"
          ? copy.staleFingerprint
          : copy.noResultFingerprint;

  let outcomeStatus: GncAxisStatus = "unavailable";
  if (terminal.validity === "valid") {
    outcomeStatus = NEGATIVE_VERDICTS.has(facts.verdict.kind)
      ? "negative"
      : POSITIVE_VERDICTS.has(facts.verdict.kind)
        ? "positive"
        : "caution";
  } else if (facts.running || facts.pending) {
    outcomeStatus = "pending";
  } else if (result || facts.error) {
    outcomeStatus =
      terminal.validity === "not_reached" ? "caution" : "negative";
  }
  const outcomeValue =
    terminal.validity === "valid" && facts.outcome.valueText
      ? facts.outcome.valueText
      : copy.unavailable;

  const integrityStatus: GncAxisStatus = facts.error
    ? "negative"
    : mismatch || result?.reliable === false
      ? "negative"
      : !result
        ? facts.running || facts.pending
          ? "pending"
          : "unavailable"
        : "positive";
  const integrityReason = facts.error
    ? facts.error
    : mismatch
      ? copy.identityMismatch
      : result?.reliable === false
        ? (result.unreliableReason ?? copy.terminalUnreliable)
        : result
          ? copy.integrityVerified
          : copy.noResult;

  const timingStatus: GncAxisStatus =
    state === "error"
      ? "negative"
      : state === "stale" || state === "degraded" || state === "superseded"
        ? "caution"
        : state === "loading" || state === "pending"
          ? "pending"
          : state === "current"
            ? "positive"
            : "unavailable";
  const timingValue =
    state === "loading"
      ? copy.loading
      : state === "pending"
        ? copy.pending
        : state === "stale"
          ? copy.stale
          : state === "degraded"
            ? copy.degraded
            : state === "superseded"
              ? copy.superseded
              : state === "current"
                ? copy.current
                : copy.unavailable;

  const firstCause = verdict.detail;

  const defaultWorkMode: GncWorkMode =
    !result && !facts.error
      ? "readiness"
      : facts.error ||
          mismatch ||
          terminal.validity === "not_reached" ||
          terminal.validity === "not_applicable" ||
          NEGATIVE_VERDICTS.has(facts.verdict.kind) ||
          facts.verdict.kind === "partial"
        ? "diagnose"
        : "readiness";

  const trajectoryFacts = facts.trajectories;
  const trajectories: readonly GncTrajectoryDescriptor[] = freeze([
    freeze({
      role: GNC_TRAJECTORY_ROLES[0],
      label: copy.trajectoryMissionReference,
      source: trajectoryFacts.missionReference.source,
      state: trajectoryState(
        trajectoryFacts.missionReference.available,
        trajectoryFacts.missionReference.loading,
        false,
        trajectoryFacts.missionReference.error,
      ),
      fingerprint: trajectoryFacts.missionReference.fingerprint,
      executionContext: "design_run",
      timeBasis: "simulation_elapsed",
      unit: trajectoryFacts.missionReference.unit,
      frame: trajectoryFacts.missionReference.frame,
    }),
    freeze({
      role: GNC_TRAJECTORY_ROLES[1],
      label: copy.trajectoryDiagnosticBaseline,
      source: trajectoryFacts.diagnosticBaseline.source,
      state: trajectoryState(
        trajectoryFacts.diagnosticBaseline.available,
        trajectoryFacts.diagnosticBaseline.loading,
        trajectoryFacts.diagnosticBaseline.stale,
        trajectoryFacts.diagnosticBaseline.error,
      ),
      fingerprint: trajectoryFacts.diagnosticBaseline.fingerprint,
      executionContext: trajectoryFacts.diagnosticBaseline.executionContext,
      timeBasis: trajectoryFacts.diagnosticBaseline.timeBasis,
      unit: trajectoryFacts.diagnosticBaseline.unit,
      frame: trajectoryFacts.diagnosticBaseline.frame,
    }),
    freeze({
      role: GNC_TRAJECTORY_ROLES[2],
      label: copy.trajectoryCurrent,
      source: trajectoryFacts.currentClosedLoop.source,
      state,
      fingerprint: result?.fingerprintSha256 ?? null,
      executionContext: "design_run",
      timeBasis: "simulation_elapsed",
      unit: trajectoryFacts.currentClosedLoop.unit,
      frame: trajectoryFacts.currentClosedLoop.frame,
    }),
  ]);

  return freeze({
    dataState: state,
    executionContext: effectiveContext.executionContext,
    timeBasis: effectiveContext.timeBasis,
    connection: freeze({
      state: connectionState,
      displayState: connectionDisplayState[connectionState],
      label: connectionLabel[connectionState],
      reason: connectionReason,
    }),
    identity: freeze({
      vehicle: freeze({
        value: activeVehicleName ?? shortIdentity(activeVehicleIdentity),
        rawValue: activeVehicleIdentity ?? null,
        detail: vehicleDetail,
        state: identityMismatch.vehicle
          ? "stale"
          : activeVehicleIdentity
            ? "current"
            : "unavailable",
      }),
      mission: freeze({
        value: facts.activeMissionId
          ? facts.activeMissionVersion !== null
            ? `${copy.activeDraft} · v${facts.activeMissionVersion}`
            : copy.activeDraft
          : result?.missionVersion !== null &&
              result?.missionVersion !== undefined
            ? `${copy.resultMissionVersion} v${result.missionVersion}`
            : copy.resultMissionUnavailable,
        rawValue: facts.activeMissionId,
        detail:
          [
            facts.activeMissionId
              ? `${copy.activeDraft} · ${shortIdentity(facts.activeMissionId)}${
                  facts.activeMissionVersion !== null
                    ? ` · v${facts.activeMissionVersion}`
                    : ""
                }`
              : null,
            result?.missionVersion !== null &&
            result?.missionVersion !== undefined
              ? `${copy.resultMissionVersion} · v${result.missionVersion}`
              : null,
          ]
            .filter((value): value is string => value !== null)
            .join(" · ") || null,
        state: identityMismatch.mission
          ? "stale"
          : facts.activeMissionId
            ? "current"
            : result?.missionVersion !== null &&
                result?.missionVersion !== undefined
              ? "current"
              : "unavailable",
      }),
      result: freeze({
        value: shortIdentity(
          result?.fingerprintSha256 ?? effectiveContext.sourceIdentity,
        ),
        rawValue:
          result?.fingerprintSha256 ?? effectiveContext.sourceIdentity ?? null,
        detail: result?.capturedAt ?? effectiveContext.detail,
        state: result ? state : contextState,
      }),
      source: freeze({
        value: effectiveContext.source,
        detail: effectiveContext.detail,
        state: contextState,
      }),
      context: freeze({
        value:
          effectiveContext.executionContext === "replay"
            ? copy.replay
            : copy.designRun,
        detail: effectiveContext.source,
        state: contextState,
      }),
      timeBasis: freeze({
        value:
          effectiveContext.timeBasis === "sample_timestamp"
            ? copy.sampleTimestamp
            : copy.simulationElapsed,
        detail: effectiveContext.detail,
        state: contextState,
      }),
      phase: freeze({
        value: result?.phase || copy.unavailable,
        detail: result ? copy.designRun : null,
        state: result ? state : "unavailable",
      }),
      elapsed: freeze({
        value:
          result?.elapsedSeconds !== null &&
          result?.elapsedSeconds !== undefined &&
          Number.isFinite(result.elapsedSeconds)
            ? `${result.elapsedSeconds.toFixed(2)} s`
            : "—",
        detail:
          effectiveContext.timeBasis === "sample_timestamp"
            ? copy.sampleTimestamp
            : copy.simulationElapsed,
        state: result ? state : "unavailable",
      }),
      freshness: freeze({
        value: timingValue,
        detail:
          state === "pending" || state === "loading"
            ? copy.timingPending
            : copy.timingCurrent,
        state,
      }),
    }),
    decision: freeze({
      verdict,
      firstCause,
      terminal,
    }),
    axes: freeze([
      freeze({
        id: "outcome",
        label: copy.outcome,
        value: outcomeValue,
        reason:
          terminal.validity === "valid"
            ? facts.verdict.detail
            : terminal.reason,
        unit: terminal.validity === "valid" ? facts.outcome.unit : null,
        status: outcomeStatus,
      }),
      freeze({
        id: "integrity",
        label: copy.integrity,
        value:
          integrityStatus === "positive"
            ? copy.current
            : integrityStatus === "pending"
              ? copy.pending
              : integrityStatus === "unavailable"
                ? copy.unavailable
                : copy.degraded,
        reason: integrityReason,
        unit: null,
        status: integrityStatus,
      }),
      freeze({
        id: "authority",
        label: copy.authority,
        value: facts.authority?.value ?? copy.unavailable,
        reason: facts.authority?.reason ?? copy.authorityUnavailable,
        unit: null,
        status: facts.authority?.status ?? "unavailable",
      }),
      freeze({
        id: "timing",
        label: copy.timing,
        value:
          state === "pending" || state === "loading"
            ? timingValue
            : copy.unavailable,
        reason:
          state === "pending" || state === "loading"
            ? copy.timingPending
            : copy.timingUnavailable,
        unit: null,
        status:
          state === "pending" || state === "loading"
            ? timingStatus
            : "unavailable",
      }),
    ]),
    workModes: workModes(copy),
    defaultWorkMode,
    trajectories,
    semanticRoles: semanticRoleDescriptors(copy),
    fingerprint: freeze({
      resultSha256: result?.fingerprintSha256 ?? null,
      shortLabel: shortIdentity(result?.fingerprintSha256 ?? null),
      status: fingerprintStatus,
      reason: fingerprintReason,
    }),
  });
}

function requiredText(value: string, field: string): string {
  const trimmed = value.trim();
  if (!trimmed) throw new Error(`${field} is required`);
  return trimmed;
}

function finitePositive(value: number, field: string): number {
  if (!Number.isFinite(value) || value <= 0) {
    throw new Error(`${field} must be finite and greater than zero`);
  }
  return value;
}

export function assertLiveLabExecutionContext(
  value: string,
): GncExecutionContext {
  if (value !== "design_run" && value !== "replay") {
    throw new Error(
      `Unsupported Live Lab execution context: ${value}. Live hardware belongs to GCS.`,
    );
  }
  return value;
}

export function assertGncTimeBasis(value: string): GncTimeBasis {
  if (
    value !== "simulation_elapsed" &&
    value !== "mission_elapsed" &&
    value !== "sample_timestamp"
  ) {
    throw new Error(`Unsupported GNC time basis: ${value}`);
  }
  return value;
}

export function createGncPredictionFact(
  value: GncPredictionFact,
): GncPredictionFact {
  return freeze({
    ...value,
    predictionSource: requiredText(value.predictionSource, "predictionSource"),
    predictionModelId: requiredText(
      value.predictionModelId,
      "predictionModelId",
    ),
    predictionGeneratedAt: requiredText(
      value.predictionGeneratedAt,
      "predictionGeneratedAt",
    ),
    predictionHorizon: finitePositive(
      value.predictionHorizon,
      "predictionHorizon",
    ),
    predictionValidUntil: requiredText(
      value.predictionValidUntil,
      "predictionValidUntil",
    ),
    predictionUncertaintyKind: requiredText(
      value.predictionUncertaintyKind,
      "predictionUncertaintyKind",
    ),
    timeBasis: assertGncTimeBasis(value.timeBasis),
    unit: requiredText(value.unit, "unit"),
  });
}

export function createGncLimitFact(value: GncLimitFact): GncLimitFact {
  return freeze({
    ...value,
    limitId: requiredText(value.limitId, "limitId"),
    limitKind: requiredText(value.limitKind, "limitKind"),
    limitUnit: requiredText(value.limitUnit, "limitUnit"),
    limitFrame: requiredText(value.limitFrame, "limitFrame"),
    limitSource: requiredText(value.limitSource, "limitSource"),
    limitVersion: requiredText(value.limitVersion, "limitVersion"),
    limitValidFrom: requiredText(value.limitValidFrom, "limitValidFrom"),
    timeBasis: assertGncTimeBasis(value.timeBasis),
  });
}

export function createGncTimingFact(value: GncTimingFact): GncTimingFact {
  if (value.timingDomain === "flight_target_wcet") {
    requiredText(value.targetProfile ?? "", "targetProfile");
    requiredText(value.runtimeBuildId ?? "", "runtimeBuildId");
  }
  if (value.sampleCount <= 0 || !Number.isInteger(value.sampleCount)) {
    throw new Error("sampleCount must be a positive integer");
  }
  return freeze({
    ...value,
    source: requiredText(value.source, "source"),
    unit: requiredText(value.unit, "unit"),
    windowStart: requiredText(value.windowStart, "windowStart"),
    windowEnd: requiredText(value.windowEnd, "windowEnd"),
  });
}
