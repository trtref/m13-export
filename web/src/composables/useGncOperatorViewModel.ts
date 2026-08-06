import { computed } from "vue";

import {
  composeGncOperatorViewModel,
  deriveGncRunErrorRecoveryAction,
} from "@/composers/gncOperatorViewModel";
import { useGncLiveLabSummary } from "@/composables/useGncLiveLabSummary";
import { t } from "@/i18n/useI18n";
import { useGncLiveComparison } from "@/stores/useGncLiveComparison";
import { useGncStore } from "@/stores/useGncStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { flightPhaseLabel } from "@/types/enums/flight_phase.generated";
import type {
  GncExecutionContext,
  GncTimeBasis,
  GncWorkMode,
} from "@/types/gncOperatorInterface";

function simulationFingerprint(
  identity:
    | ReturnType<typeof useGncLiveComparison>["currentExportIdentity"]
    | ReturnType<typeof useGncLiveComparison>["referenceExportIdentity"],
): string | null {
  if (!identity || identity.source_kind !== "simulation") return null;
  return identity.run_snapshot?.request_hash ?? null;
}

export function useGncOperatorViewModel() {
  const lab = useGncLiveComparison();
  const gnc = useGncStore();
  const vehicle = useVehicleStore();
  const mission = useSimulationScenarioStore();
  const summary = useGncLiveLabSummary();

  const viewModel = computed(() => {
    const response = lab.currentRunResponse;
    const snapshot = response?.run_snapshot ?? null;
    const impact = response?.impact_event ?? null;
    const referenceIdentity = lab.referenceExportIdentity;
    const errorMessage = summary.errorMessage.value;
    const launchSite = mission.draft.launchSite;
    const terminalRecoveryCompleteLaunchOrigin = t(
      "gncOperator.reasons.terminalRecoveryCompleteLaunchOrigin",
    );
    const errorRecoveryAction = deriveGncRunErrorRecoveryAction(
      errorMessage,
      launchSite?.lat_deg ?? null,
      launchSite?.lon_deg ?? null,
      { terminalRecoveryCompleteLaunchOrigin },
    );

    const diagnosticExecutionContext: GncExecutionContext =
      lab.referenceSource === "telemetry" ? "replay" : "design_run";
    const diagnosticTimeBasis: GncTimeBasis =
      lab.referenceSource === "telemetry"
        ? "sample_timestamp"
        : "simulation_elapsed";
    const replaySourceIdentity =
      referenceIdentity?.source_kind === "mcap"
        ? referenceIdentity.archive.archive_id
        : simulationFingerprint(referenceIdentity);
    const effectiveContext =
      !response && lab.referenceSource === "telemetry"
        ? {
            executionContext: "replay" as const,
            timeBasis: "sample_timestamp" as const,
            source: lab.referenceLabel || t("gncOperator.context.replay"),
            sourceIdentity: replaySourceIdentity,
            detail: t("gncOperator.context.sampleTimestamp"),
          }
        : {
            executionContext: "design_run" as const,
            timeBasis: "simulation_elapsed" as const,
            source: response
              ? `/api/runs · ${response.preset}`
              : t("gncOperator.context.designRun"),
            sourceIdentity: snapshot?.request_hash ?? null,
            detail: t("gncOperator.context.simulationElapsed"),
          };

    const workModeCopy = (
      id: GncWorkMode,
    ): { label: string; question: string } => ({
      label: t(`gncOperator.workModes.${id}.label`),
      question: t(`gncOperator.workModes.${id}.question`),
    });

    const missAvailable = summary.missText.value !== "—";
    const apogeeAvailable = summary.apogeeText.value !== "—";
    const outcome = missAvailable
      ? {
          label: summary.missLabel.value,
          valueText: summary.missText.value,
          unit: "m",
        }
      : apogeeAvailable
        ? {
            label: t("gncLiveLab.apogee"),
            valueText: summary.apogeeText.value,
            unit: "km",
          }
        : {
            label: t("gncOperator.axes.outcome"),
            valueText: null,
            unit: null,
          };

    return composeGncOperatorViewModel({
      activeVehicleId: vehicle.serverId,
      activeVehicleName: vehicle.draft.name,
      activeVehicleVersion: vehicle.serverVersion,
      activeMissionId: mission.serverId,
      activeMissionVersion: mission.serverVersion,
      result: response
        ? {
            fingerprintSha256: snapshot?.request_hash ?? null,
            capturedAt: snapshot?.captured_at ?? null,
            vehicleId: snapshot?.vehicle_id ?? null,
            vehicleVersion: snapshot?.vehicle_draft_version ?? null,
            missionVersion: snapshot?.mission_draft_version ?? null,
            phase: flightPhaseLabel(response.flight_phase_final),
            elapsedSeconds: Number.isFinite(response.final_time)
              ? response.final_time
              : null,
            terminationKind: impact?.kind ?? null,
            terminationReason: impact?.reason ?? null,
            terminalTimeS:
              impact && Number.isFinite(impact.t_s) ? impact.t_s : null,
            reliable: response.reliable !== false,
            unreliableReason: response.unreliable_reason ?? null,
          }
        : null,
      outcome,
      verdict: summary.labVerdict.value,
      running: lab.runningCurrent || lab.runningReference,
      loading: lab.loadingReference || lab.missionReferenceLoading,
      pending: lab.pendingCurrentRun,
      stale:
        lab.referenceStale ||
        lab.referenceFrozenDiverged ||
        lab.designComparisonMismatch,
      supersededCount: lab.currentRunSuperseded,
      error: errorMessage,
      errorRecoveryAction,
      authority: null,
      effectiveContext,
      connectionStates: {
        vehicle: vehicle.serverState,
        mission: mission.serverState,
        gnc: gnc.serverState,
      },
      trajectories: {
        missionReference: {
          available: lab.missionReference !== null,
          loading: lab.missionReferenceLoading,
          error: lab.missionReferenceError?.message ?? null,
          source:
            lab.missionReference?.label ??
            t("gncOperator.trajectory.missionReferenceUnavailable"),
          fingerprint: lab.missionReference?.identity.generationSha256 ?? null,
          unit: "m",
          frame: "launch-relative NED",
        },
        diagnosticBaseline: {
          available: lab.referenceTrajectory !== null,
          loading: lab.loadingReference || lab.runningReference,
          stale: lab.referenceStale || lab.referenceFrozenDiverged,
          error: lab.referenceError?.message ?? null,
          source: summary.referenceDisplayLabel.value,
          fingerprint:
            referenceIdentity?.source_kind === "mcap"
              ? referenceIdentity.archive.archive_id
              : simulationFingerprint(referenceIdentity),
          executionContext: diagnosticExecutionContext,
          timeBasis: diagnosticTimeBasis,
          unit: "m",
          frame: "launch-relative NED",
        },
        currentClosedLoop: {
          available: lab.currentTrajectory !== null,
          source: response
            ? `/api/runs · ${response.preset}`
            : t("gncOperator.trajectory.currentUnavailable"),
          unit: "m",
          frame: "launch-relative NED",
        },
      },
      copy: {
        unavailable: t("gncOperator.unavailable"),
        loading: t("gncOperator.states.loading"),
        pending: t("gncOperator.states.pending"),
        stale: t("gncOperator.states.stale"),
        current: t("gncOperator.states.current"),
        degraded: t("gncOperator.states.degraded"),
        superseded: t("gncOperator.states.superseded"),
        noResult: t("gncOperator.reasons.noResult"),
        noResultFingerprint: t("gncOperator.reasons.noResultFingerprint"),
        acceptedFingerprint: t("gncOperator.reasons.acceptedFingerprint"),
        pendingFingerprint: t("gncOperator.reasons.pendingFingerprint"),
        staleFingerprint: t("gncOperator.reasons.staleFingerprint"),
        terminalNotReached: t("gncOperator.reasons.terminalNotReached"),
        terminalUnreliable: t("gncOperator.reasons.terminalUnreliable"),
        terminalError: t("gncOperator.reasons.terminalError"),
        terminalInterim: t("gncOperator.reasons.terminalInterim"),
        terminalRecoveryRaiseHorizon: t(
          "gncOperator.reasons.terminalRecoveryRaiseHorizon",
        ),
        terminalRecoveryReviewFailure: t(
          "gncOperator.reasons.terminalRecoveryReviewFailure",
        ),
        terminalRecoveryExtendRun: t(
          "gncOperator.reasons.terminalRecoveryExtendRun",
        ),
        terminalRecoveryCompleteLaunchOrigin,
        terminalInterimTag: t("gncOperator.reasons.terminalInterimTag"),
        identityMismatch: t("gncOperator.reasons.identityMismatch"),
        integrityVerified: t("gncOperator.reasons.integrityVerified"),
        authorityUnavailable: t("gncOperator.reasons.authorityUnavailable"),
        timingCurrent: t("gncOperator.reasons.timingCurrent"),
        timingPending: t("gncOperator.reasons.timingPending"),
        timingUnavailable: t("gncOperator.reasons.timingUnavailable"),
        verdictUnavailable: t("gncOperator.verdict.unavailable"),
        verdictPending: t("gncOperator.verdict.pending"),
        verdictStale: t("gncOperator.verdict.stale"),
        verdictDegraded: t("gncOperator.verdict.degraded"),
        verdictSuperseded: t("gncOperator.verdict.superseded"),
        verdictTerminalNotReached: t("gncOperator.verdict.terminalNotReached"),
        designRun: t("gncOperator.context.designRun"),
        replay: t("gncOperator.context.replay"),
        simulationElapsed: t("gncOperator.context.simulationElapsed"),
        sampleTimestamp: t("gncOperator.context.sampleTimestamp"),
        connectionConnected: t("gncOperator.connection.connected"),
        connectionSyncing: t("gncOperator.connection.syncing"),
        connectionDisconnected: t("gncOperator.connection.disconnected"),
        connectionError: t("gncOperator.connection.error"),
        activeDraft: t("gncOperator.identity.activeDraft"),
        resultMissionVersion: t("gncOperator.identity.resultMissionVersion"),
        resultMissionUnavailable: t(
          "gncOperator.identity.resultMissionUnavailable",
        ),
        resultLabel: t("gncOperator.identity.result"),
        outcome: t("gncOperator.axes.outcome"),
        integrity: t("gncOperator.axes.integrity"),
        authority: t("gncOperator.axes.authority"),
        timing: t("gncOperator.axes.timing"),
        trajectoryMissionReference: t(
          "gncOperator.trajectory.missionReference",
        ),
        trajectoryDiagnosticBaseline: t(
          "gncOperator.trajectory.diagnosticBaseline",
        ),
        trajectoryCurrent: t("gncOperator.trajectory.current"),
        semanticRoleLabels: {
          mission_reference: t("gncOperator.semanticRoles.missionReference"),
          diagnostic_no_control_baseline: t(
            "gncOperator.semanticRoles.diagnosticBaseline",
          ),
          current_closed_loop: t("gncOperator.semanticRoles.current"),
          commanded: t("gncOperator.semanticRoles.commanded"),
          measured: t("gncOperator.semanticRoles.measured"),
          estimated: t("gncOperator.semanticRoles.estimated"),
          predicted: t("gncOperator.semanticRoles.predicted"),
          limit: t("gncOperator.semanticRoles.limit"),
          prediction_uncertainty: t(
            "gncOperator.semanticRoles.predictionUncertainty",
          ),
          event: t("gncOperator.semanticRoles.event"),
        },
        workModes: {
          readiness: workModeCopy("readiness"),
          compare: workModeCopy("compare"),
          diagnose: workModeCopy("diagnose"),
          evidence: workModeCopy("evidence"),
        },
      },
    });
  });

  return {
    ...summary,
    viewModel,
  };
}
