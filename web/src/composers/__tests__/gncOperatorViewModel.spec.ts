import { describe, expect, it } from "vitest";

import {
  assertGncTimeBasis,
  assertLiveLabExecutionContext,
  composeGncOperatorViewModel,
  createGncLimitFact,
  createGncPredictionFact,
  createGncTimingFact,
  deriveGncRunErrorRecoveryAction,
  type ComposeGncOperatorViewModelFacts,
  type GncOperatorCopy,
} from "@/composers/gncOperatorViewModel";
import { deriveGncExecutionMonitor } from "@/lib/gncExecutionMonitor";
import {
  GNC_SEMANTIC_ROLES,
  GNC_TRAJECTORY_ROLES,
  type GncTimingDomain,
} from "@/types/gncOperatorInterface";

const HASH_A = "a".repeat(64);
const HASH_B = "b".repeat(64);

const copy: GncOperatorCopy = {
  unavailable: "Unavailable",
  loading: "Loading",
  pending: "Pending",
  stale: "Stale",
  current: "Current",
  degraded: "Degraded",
  superseded: "Superseded",
  noResult: "No accepted result",
  noResultFingerprint: "No fingerprint",
  acceptedFingerprint: "Accepted backend SHA-256",
  pendingFingerprint: "Fingerprint pending",
  staleFingerprint: "Fingerprint stale",
  terminalNotReached: "Terminal condition not reached",
  terminalUnreliable: "Unreliable result",
  terminalError: "Run error",
  terminalInterim: "Interim result",
  terminalRecoveryRaiseHorizon: "Raise the horizon, then re-run.",
  terminalRecoveryReviewFailure: "Diagnose the failure reason, then re-run.",
  terminalRecoveryExtendRun: "Extend the run, then re-run.",
  terminalRecoveryCompleteLaunchOrigin:
    "Set the mission launch latitude and longitude, then re-run.",
  terminalInterimTag: "INTERIM · not a terminal KPI",
  identityMismatch: "Identity mismatch",
  integrityVerified: "Integrity verified",
  authorityUnavailable: "Authority unavailable",
  timingCurrent: "Timing current",
  timingPending: "Timing pending",
  timingUnavailable: "No authoritative timing evidence",
  verdictUnavailable: "Awaiting accepted result",
  verdictPending: "Run in progress",
  verdictStale: "Result is stale",
  verdictDegraded: "Result degraded",
  verdictSuperseded: "Run superseded",
  verdictTerminalNotReached: "Terminal condition not reached",
  designRun: "Design run",
  replay: "Replay",
  simulationElapsed: "Simulation elapsed",
  sampleTimestamp: "Sample timestamp",
  connectionConnected: "Connected",
  connectionSyncing: "Syncing",
  connectionDisconnected: "Disconnected",
  connectionError: "Connection error",
  activeDraft: "Active draft context",
  resultMissionVersion: "Result mission",
  resultMissionUnavailable: "Result mission unavailable",
  resultLabel: "Result",
  outcome: "Outcome",
  integrity: "Integrity",
  authority: "Authority",
  timing: "Timing",
  trajectoryMissionReference: "Mission reference",
  trajectoryDiagnosticBaseline: "Diagnostic baseline",
  trajectoryCurrent: "Current closed-loop",
  semanticRoleLabels: Object.fromEntries(
    GNC_SEMANTIC_ROLES.map((role) => [role, `role:${role}`]),
  ),
  workModes: {
    readiness: { label: "Readiness", question: "Ready?" },
    compare: { label: "Compare", question: "Different?" },
    diagnose: { label: "Diagnose", question: "Cause?" },
    evidence: { label: "Evidence", question: "Source?" },
  },
};

function validFacts(): ComposeGncOperatorViewModelFacts {
  return {
    activeVehicleId: "veh-non-default-42",
    activeVehicleName: "Research Vehicle 42",
    activeVehicleVersion: 17,
    activeMissionId: "mission-non-default-9",
    activeMissionVersion: 23,
    result: {
      fingerprintSha256: HASH_A,
      capturedAt: "2026-07-26T12:34:56Z",
      vehicleId: "veh-non-default-42",
      vehicleVersion: 17,
      missionVersion: 23,
      phase: "Mission Complete",
      elapsedSeconds: 81.25,
      terminationKind: "target_intercept",
      terminationReason: "target terminal condition reached",
      terminalTimeS: 81.25,
      reliable: true,
      unreliableReason: null,
    },
    outcome: {
      label: "Terminal range",
      valueText: "37.5 ft",
      unit: "ft",
    },
    verdict: {
      kind: "accuracy-pass",
      label: "Accuracy pass",
      detail: "Terminal range is inside the authored radius.",
    },
    running: false,
    loading: false,
    pending: false,
    stale: false,
    supersededCount: 0,
    error: null,
    authority: null,
    connectionStates: {
      vehicle: "synced",
      mission: "signed",
      gnc: "synced",
    },
    trajectories: {
      missionReference: {
        available: true,
        loading: false,
        error: null,
        source: "mission-artifact-7",
        fingerprint: HASH_B,
        unit: "ft",
        frame: "NED",
      },
      diagnosticBaseline: {
        available: true,
        loading: false,
        stale: false,
        error: null,
        source: "no-control run",
        fingerprint: HASH_B,
        executionContext: "design_run",
        timeBasis: "simulation_elapsed",
        unit: "ft",
        frame: "NED",
      },
      currentClosedLoop: {
        available: true,
        source: "/api/runs · catalog-x",
        unit: "ft",
        frame: "NED",
      },
    },
    copy,
  };
}

const TIMING_UNAVAILABLE: Record<GncTimingDomain, string> = {
  host_simulation_service: "No run",
  telemetry_transport: "No live stream",
  browser_render: "No production collector",
  flight_target_wcet: "No target evidence",
};

describe("composeGncOperatorViewModel", () => {
  it("binds non-default result identity, units, source and time basis", () => {
    const model = composeGncOperatorViewModel(validFacts());

    expect(model.identity.vehicle.value).toBe("Research Vehicle 42");
    expect(model.identity.vehicle.rawValue).toBe("veh-non-default-42");
    expect(model.identity.mission.value).toBe("Active draft context · v23");
    expect(model.identity.mission.rawValue).toBe("mission-non-default-9");
    expect(model.identity.mission.detail).toContain("mission-");
    expect(model.identity.mission.detail).toContain("Result mission · v23");
    expect(model.identity.result.value).toBe("aaaaaaaa…aaaa");
    expect(model.identity.phase.value).toBe("Mission Complete");
    expect(model.identity.elapsed.value).toBe("81.25 s");
    expect(model.axes[0]).toMatchObject({
      id: "outcome",
      value: "37.5 ft",
      unit: "ft",
      status: "positive",
    });
    expect(model.executionContext).toBe("design_run");
    expect(model.timeBasis).toBe("simulation_elapsed");
    expect(model.connection).toMatchObject({
      state: "connected",
      displayState: "current",
    });
    expect(model.fingerprint.resultSha256).toBe(HASH_A);
    expect(model.fingerprint.status).toBe("accepted");
    expect(model.decision.verdict).toMatchObject({
      kind: "accuracy-pass",
      status: "positive",
    });
    expect(model.axes[3]).toMatchObject({
      id: "timing",
      value: "Unavailable",
      status: "unavailable",
      reason: "No authoritative timing evidence",
    });
  });

  it("always exposes exactly the three distinct trajectory roles", () => {
    const model = composeGncOperatorViewModel(validFacts());

    expect(model.trajectories.map(({ role }) => role)).toEqual(
      GNC_TRAJECTORY_ROLES,
    );
    expect(model.trajectories).toHaveLength(3);
    expect(new Set(model.trajectories.map(({ role }) => role)).size).toBe(3);
    expect(model.semanticRoles.map(({ role }) => role)).toEqual(
      GNC_SEMANTIC_ROLES,
    );
  });

  it.each(["horizon", "failed"] as const)(
    "withholds a numeric terminal KPI after %s termination",
    (terminationKind) => {
      const facts = validFacts();
      const model = composeGncOperatorViewModel({
        ...facts,
        result: {
          ...facts.result!,
          terminationKind,
          terminationReason: `${terminationKind} before terminal condition`,
        },
      });

      expect(model.decision.terminal.validity).toBe("not_reached");
      expect(model.axes[0].value).toBe("Unavailable");
      expect(model.axes[0].value).not.toContain("37.5");
      expect(model.decision.verdict).toMatchObject({
        kind: "terminal-not-reached",
        status: "caution",
      });
      expect(model.defaultWorkMode).toBe("diagnose");
    },
  );

  it("attaches a termination-grounded recovery action when the KPI is gated (§5.3)", () => {
    const facts = validFacts();
    const horizon = composeGncOperatorViewModel({
      ...facts,
      result: { ...facts.result!, terminationKind: "horizon" },
    });
    expect(horizon.decision.terminal.recoveryAction).toBe(
      "Raise the horizon, then re-run.",
    );
    const failed = composeGncOperatorViewModel({
      ...facts,
      result: { ...facts.result!, terminationKind: "failed" },
    });
    expect(failed.decision.terminal.recoveryAction).toBe(
      "Diagnose the failure reason, then re-run.",
    );
  });

  it("leaves recoveryAction null when the terminal outcome is valid", () => {
    const model = composeGncOperatorViewModel(validFacts());
    expect(model.decision.terminal.validity).toBe("valid");
    expect(model.decision.terminal.recoveryAction).toBeNull();
  });

  it("carries an evidence-backed run-error recovery into the terminal gate", () => {
    const facts = validFacts();
    const error =
      "round-earth targeting requires both launch_latitude_deg and launch_longitude_deg";
    const recoveryAction = deriveGncRunErrorRecoveryAction(
      error,
      null,
      null,
      copy,
    );
    const model = composeGncOperatorViewModel({
      ...facts,
      result: null,
      error,
      errorRecoveryAction: recoveryAction,
    });

    expect(model.decision.firstCause).toBe(error);
    expect(model.decision.terminal).toMatchObject({
      validity: "not_applicable",
      reason: copy.noResult,
      recoveryAction:
        "Set the mission launch latitude and longitude, then re-run.",
    });
  });

  it("does not invent a recovery for unrelated errors or a complete origin", () => {
    expect(
      deriveGncRunErrorRecoveryAction("network unavailable", null, null, copy),
    ).toBeNull();
    expect(
      deriveGncRunErrorRecoveryAction(
        "requires launch_latitude_deg and launch_longitude_deg",
        24.7,
        46.7,
        copy,
      ),
    ).toBeNull();
  });

  it("withholds terminal KPIs from an unreliable numeric response", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      result: {
        ...facts.result!,
        reliable: false,
        unreliableReason: "non_finite",
      },
    });

    expect(model.dataState).toBe("degraded");
    expect(model.decision.terminal.validity).toBe("not_applicable");
    expect(model.axes[0].value).toBe("Unavailable");
    expect(model.axes[1].status).toBe("negative");
    expect(model.decision.verdict).toMatchObject({
      kind: "degraded",
      status: "caution",
      label: "Result degraded",
    });
  });

  it("makes snapshot/draft identity drift visibly stale", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      activeVehicleId: "veh-edited-after-run",
      activeVehicleVersion: 18,
      activeMissionVersion: 24,
    });

    expect(model.dataState).toBe("stale");
    expect(model.identity.vehicle.state).toBe("stale");
    expect(model.identity.mission.state).toBe("stale");
    expect(model.identity.mission.value).toBe("Active draft context · v24");
    expect(model.identity.mission.detail).toContain("mission-");
    expect(model.identity.mission.detail).toContain("v24");
    expect(model.identity.mission.detail).toContain("v23");
    expect(model.fingerprint.status).toBe("stale");
    expect(model.decision.firstCause).toBe("Identity mismatch");
    expect(model.decision.verdict).toMatchObject({
      kind: "stale",
      status: "caution",
      label: "Result is stale",
    });
    expect(model.defaultWorkMode).toBe("diagnose");
  });

  it("does not render unavailable state as ready or positive", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      result: null,
      outcome: { label: "Outcome", valueText: null, unit: null },
      verdict: {
        kind: "ready",
        label: "Ready",
        detail: "No advisories",
      },
      trajectories: {
        ...facts.trajectories,
        currentClosedLoop: {
          ...facts.trajectories.currentClosedLoop,
          available: false,
        },
      },
    });

    expect(model.dataState).toBe("unavailable");
    expect(model.decision.verdict).toMatchObject({
      kind: "unavailable",
      label: "Awaiting accepted result",
      status: "unavailable",
    });
    expect(model.decision.verdict.label).not.toBe("Ready");
    expect(model.axes.every(({ status }) => status !== "positive")).toBe(true);
    expect(model.axes[0].value).toBe("Unavailable");
    expect(model.defaultWorkMode).toBe("readiness");
  });

  it.each([
    {
      name: "loading",
      override: { running: true },
      kind: "loading",
      status: "pending",
      label: "Run in progress",
    },
    {
      name: "pending",
      override: { pending: true },
      kind: "pending",
      status: "pending",
      label: "Run in progress",
    },
    {
      name: "explicitly stale",
      override: { stale: true },
      kind: "stale",
      status: "caution",
      label: "Result is stale",
    },
  ])(
    "lets $name state dominate a legacy positive verdict",
    ({ override, kind, status, label }) => {
      const facts = validFacts();
      const model = composeGncOperatorViewModel({
        ...facts,
        ...override,
        verdict: {
          kind: "ready",
          label: "Ready",
          detail: "Legacy positive verdict",
        },
      });

      expect(model.decision.verdict).toMatchObject({ kind, status, label });
      expect(model.decision.verdict.label).not.toBe("Ready");
    },
  );

  it("shows active mission context while retaining result mission provenance", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      activeMissionId: "mission-draft-after-result-88",
      activeMissionVersion: 24,
    });

    expect(model.identity.mission).toMatchObject({
      value: "Active draft context · v24",
      rawValue: "mission-draft-after-result-88",
      state: "stale",
    });
    expect(model.identity.mission.detail).toContain("Active draft context");
    expect(model.identity.mission.detail).toContain("mission-");
    expect(model.identity.mission.detail).toContain("t-88");
    expect(model.identity.mission.detail).toContain("Result mission · v23");
  });

  it("does not mark Mission stale for a vehicle-only identity mismatch", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      activeVehicleId: "vehicle-switched-after-run",
    });

    expect(model.dataState).toBe("stale");
    expect(model.identity.vehicle.state).toBe("stale");
    expect(model.identity.mission.state).toBe("current");
  });

  it("keeps replay semantics on an imported diagnostic reference only", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      trajectories: {
        ...facts.trajectories,
        diagnosticBaseline: {
          ...facts.trajectories.diagnosticBaseline,
          executionContext: "replay",
          timeBasis: "sample_timestamp",
          source: "MCAP archive 19",
        },
      },
    });

    expect(model.executionContext).toBe("design_run");
    expect(model.trajectories[1]).toMatchObject({
      executionContext: "replay",
      timeBasis: "sample_timestamp",
    });
  });

  it("switches the effective source context to replay without claiming a result", () => {
    const facts = validFacts();
    const model = composeGncOperatorViewModel({
      ...facts,
      result: null,
      effectiveContext: {
        executionContext: "replay",
        timeBasis: "sample_timestamp",
        source: "MCAP archive 19",
        sourceIdentity: "archive-non-default-19",
        detail: "Sample timestamp",
      },
    });

    expect(model.executionContext).toBe("replay");
    expect(model.timeBasis).toBe("sample_timestamp");
    expect(model.identity.source.value).toBe("MCAP archive 19");
    expect(model.identity.result.value).toContain("archive-");
    expect(model.identity.result.rawValue).toBe("archive-non-default-19");
    expect(model.identity.context.value).toBe("Replay");
    expect(model.identity.timeBasis.value).toBe("Sample timestamp");
    expect(model.decision.verdict.status).toBe("unavailable");
  });

  it.each([
    {
      states: { vehicle: "offline", mission: "synced", gnc: "synced" },
      state: "disconnected",
      displayState: "degraded",
    },
    {
      states: { vehicle: "synced", mission: "error", gnc: "synced" },
      state: "error",
      displayState: "error",
    },
  ])("makes $state connection state explicit", ({ states, ...expected }) => {
    const model = composeGncOperatorViewModel({
      ...validFacts(),
      connectionStates: states,
    });

    expect(model.connection).toMatchObject(expected);
    expect(model.connection.reason).toContain(`vehicle:${states.vehicle}`);
  });
});

describe("production physical verdict × SERVICE SLO independence", () => {
  const physicalVerdicts = ["pass", "fail"] as const;
  const serviceVerdicts = ["pass", "fail"] as const;

  function productionPaths(
    physical: (typeof physicalVerdicts)[number],
    service: (typeof serviceVerdicts)[number],
  ) {
    const facts = validFacts();
    const physicalModel = composeGncOperatorViewModel({
      ...facts,
      verdict:
        physical === "pass"
          ? facts.verdict
          : {
              kind: "accuracy-fail",
              label: "Accuracy fail",
              detail: "Terminal range exceeds the authored radius.",
            },
    });
    const executionModel = deriveGncExecutionMonitor({
      trigger: "manual",
      facts: [],
      unavailableReasons: TIMING_UNAVAILABLE,
      serviceSloEvaluation: {
        status: service,
        owner: "synthetic-ui07-contract",
        version: "test-v1",
        threshold: 5_000,
        unit: "ms",
        reason: `synthetic ${service}`,
      },
    });
    return { physicalModel, executionModel };
  }

  it.each(
    physicalVerdicts.flatMap((physical) =>
      serviceVerdicts.map((service) => ({ physical, service })),
    ),
  )(
    "preserves physical=$physical and service=$service through both production composers",
    ({ physical, service }) => {
      const { physicalModel, executionModel } = productionPaths(
        physical,
        service,
      );
      expect(physicalModel.decision.verdict.status).toBe(
        physical === "pass" ? "positive" : "negative",
      );
      expect(executionModel.serviceSlo.status).toBe(service);
    },
  );

  it("changing SERVICE SLO leaves the production physical decision unchanged", () => {
    for (const physical of physicalVerdicts) {
      const servicePass = productionPaths(physical, "pass");
      const serviceFail = productionPaths(physical, "fail");
      expect(servicePass.physicalModel.decision).toEqual(
        serviceFail.physicalModel.decision,
      );
    }
  });

  it("changing the physical verdict leaves the production SERVICE SLO report unchanged", () => {
    for (const service of serviceVerdicts) {
      const physicalPass = productionPaths("pass", service);
      const physicalFail = productionPaths("fail", service);
      expect(physicalPass.executionModel.serviceSlo).toEqual(
        physicalFail.executionModel.serviceSlo,
      );
    }
  });

  it("keeps production SERVICE SLO unavailable when no policy is supplied", () => {
    const model = deriveGncExecutionMonitor({
      trigger: "manual",
      facts: [],
      unavailableReasons: TIMING_UNAVAILABLE,
    });
    expect(model.serviceSlo).toEqual({
      status: "unavailable",
      owner: null,
      version: null,
      threshold: null,
      unit: null,
      reason: null,
    });
  });
});

describe("prediction, limit and timing contract constructors", () => {
  it("requires prediction source, model, horizon, time basis and units", () => {
    expect(() =>
      createGncPredictionFact({
        predictionSource: "",
        predictionModelId: "model-9",
        predictionGeneratedAt: "2026-07-26T12:00:00Z",
        predictionHorizon: 20,
        predictionValidUntil: "2026-07-26T12:00:20Z",
        predictionUncertaintyKind: "none_published",
        predictionUncertaintyValue: null,
        timeBasis: "simulation_elapsed",
        unit: "m",
      }),
    ).toThrow(/predictionSource/);

    expect(
      createGncPredictionFact({
        predictionSource: "backend predictor",
        predictionModelId: "model-9",
        predictionGeneratedAt: "2026-07-26T12:00:00Z",
        predictionHorizon: 20,
        predictionValidUntil: "2026-07-26T12:00:20Z",
        predictionUncertaintyKind: "sigma",
        predictionUncertaintyValue: 3,
        timeBasis: "simulation_elapsed",
        unit: "m",
      }),
    ).toMatchObject({ predictionHorizon: 20, unit: "m" });
  });

  it("requires authoritative limit provenance, frame and unit", () => {
    expect(() =>
      createGncLimitFact({
        limitId: "keep-out-9",
        limitKind: "geofence",
        limitValueOrGeometry: [1, 2, 3],
        limitUnit: "",
        limitFrame: "WGS84",
        limitSource: "mission constraints",
        limitVersion: "v7",
        limitSeverity: "critical",
        limitValidFrom: "2026-07-26T00:00:00Z",
        limitValidUntil: null,
        timeBasis: "mission_elapsed",
      }),
    ).toThrow(/limitUnit/);
  });

  it("rejects unsupported prediction and limit time bases at the wire", () => {
    expect(() =>
      createGncPredictionFact({
        predictionSource: "backend predictor",
        predictionModelId: "model-9",
        predictionGeneratedAt: "2026-07-26T12:00:00Z",
        predictionHorizon: 20,
        predictionValidUntil: "2026-07-26T12:00:20Z",
        predictionUncertaintyKind: "none_published",
        predictionUncertaintyValue: null,
        timeBasis: "flight_target" as never,
        unit: "m",
      }),
    ).toThrow(/Unsupported GNC time basis: flight_target/);

    expect(() =>
      createGncLimitFact({
        limitId: "keep-out-9",
        limitKind: "geofence",
        limitValueOrGeometry: [1, 2, 3],
        limitUnit: "m",
        limitFrame: "WGS84",
        limitSource: "mission constraints",
        limitVersion: "v7",
        limitSeverity: "critical",
        limitValidFrom: "2026-07-26T00:00:00Z",
        limitValidUntil: null,
        timeBasis: "wall_clock" as never,
      }),
    ).toThrow(/Unsupported GNC time basis: wall_clock/);

    expect(assertGncTimeBasis("sample_timestamp")).toBe("sample_timestamp");
    expect(() => assertGncTimeBasis("wall_clock")).toThrow(
      /Unsupported GNC time basis/,
    );
  });

  it("cannot relabel host timing as flight-target evidence without target identity", () => {
    expect(() =>
      createGncTimingFact({
        timingDomain: "flight_target_wcet",
        aggregation: "p99",
        value: 12,
        unit: "ms",
        source: "browser performance observer",
        windowStart: "2026-07-26T12:00:00Z",
        windowEnd: "2026-07-26T12:05:00Z",
        sampleCount: 50,
        targetProfile: null,
        runtimeBuildId: null,
        sloThreshold: null,
      }),
    ).toThrow(/targetProfile/);

    expect(
      createGncTimingFact({
        timingDomain: "browser_render",
        aggregation: "p99",
        value: 12,
        unit: "ms",
        source: "browser performance observer",
        windowStart: "2026-07-26T12:00:00Z",
        windowEnd: "2026-07-26T12:05:00Z",
        sampleCount: 50,
        targetProfile: null,
        runtimeBuildId: "web-build-22",
        sloThreshold: null,
      }).timingDomain,
    ).toBe("browser_render");
  });

  it("rejects live hardware and command-authority contexts in Live Lab", () => {
    expect(assertLiveLabExecutionContext("design_run")).toBe("design_run");
    expect(assertLiveLabExecutionContext("replay")).toBe("replay");
    expect(() => assertLiveLabExecutionContext("live_hardware")).toThrow(
      /belongs to GCS/,
    );
  });
});
