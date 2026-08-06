/**
 * Closed operator-facing contracts for the Stage 3 GNC Live Lab.
 *
 * These types deliberately live outside the simulation wire schema. They
 * describe how already-authoritative facts may be presented without widening
 * Live Lab into a live-hardware command surface.
 *
 * @req J-GNC-UI-01 Rule #36 Rule #73 Rule #94
 */

export const GNC_WORK_MODES = [
  "readiness",
  "compare",
  "diagnose",
  "evidence",
] as const;
export type GncWorkMode = (typeof GNC_WORK_MODES)[number];

export const GNC_DATA_STATES = [
  "loading",
  "current",
  "pending",
  "stale",
  "superseded",
  "error",
  "unavailable",
  "degraded",
] as const;
export type GncDataState = (typeof GNC_DATA_STATES)[number];

/** Live Lab is design/replay only. `live_hardware` is intentionally absent. */
export const GNC_EXECUTION_CONTEXTS = ["design_run", "replay"] as const;
export type GncExecutionContext = (typeof GNC_EXECUTION_CONTEXTS)[number];

export const GNC_TIME_BASES = [
  "simulation_elapsed",
  "mission_elapsed",
  "sample_timestamp",
] as const;
export type GncTimeBasis = (typeof GNC_TIME_BASES)[number];

export const GNC_CONNECTION_STATES = [
  "connected",
  "syncing",
  "disconnected",
  "error",
] as const;
export type GncConnectionState = (typeof GNC_CONNECTION_STATES)[number];

export const GNC_TERMINAL_VALIDITIES = [
  "valid",
  "interim",
  "not_reached",
  "not_applicable",
] as const;
export type GncTerminalValidity = (typeof GNC_TERMINAL_VALIDITIES)[number];

export const GNC_TERMINATION_KINDS = [
  "ground_impact",
  "target_intercept",
  "failed",
  "horizon",
  "error",
  "unavailable",
] as const;
export type GncTerminationKind = (typeof GNC_TERMINATION_KINDS)[number];

/** Exactly the three trajectory identities required by the Live Lab plan. */
export const GNC_TRAJECTORY_ROLES = [
  "mission_reference",
  "diagnostic_no_control_baseline",
  "current_closed_loop",
] as const;
export type GncTrajectoryRole = (typeof GNC_TRAJECTORY_ROLES)[number];

export const GNC_SEMANTIC_ROLES = [
  "mission_reference",
  "diagnostic_no_control_baseline",
  "current_closed_loop",
  "commanded",
  "measured",
  "estimated",
  "predicted",
  "limit",
  "prediction_uncertainty",
  "event",
] as const;
export type GncSemanticRole = (typeof GNC_SEMANTIC_ROLES)[number];

export const GNC_SUBSYSTEMS = [
  "sensors",
  "navigation",
  "guidance",
  "control",
  "allocation",
  "actuation",
] as const;
export type GncSubsystem = (typeof GNC_SUBSYSTEMS)[number];

export const GNC_SUBSYSTEM_STATUSES = [
  "ok",
  "degraded",
  "warning",
  "failed",
  "inhibited",
  "unavailable",
] as const;
export type GncSubsystemStatus = (typeof GNC_SUBSYSTEM_STATUSES)[number];

export const GNC_CAUSAL_ROLES = [
  "symptom",
  "candidate_cause",
  "confirmed_cause",
  "not_isolated",
] as const;
export type GncCausalRole = (typeof GNC_CAUSAL_ROLES)[number];

export const GNC_READINESS_STATES = [
  "pass",
  "fail",
  "unavailable",
  "pending",
] as const;
export type GncReadinessState = (typeof GNC_READINESS_STATES)[number];

export const GNC_TIMING_DOMAINS = [
  "flight_target_wcet",
  "host_simulation_service",
  "telemetry_transport",
  "browser_render",
] as const;
export type GncTimingDomain = (typeof GNC_TIMING_DOMAINS)[number];

export type GncAggregation =
  | "raw"
  | "p50"
  | "p95"
  | "p99"
  | "rate"
  | "error_rate";

export const GNC_CURRENT_RUN_OPERATION = "current_design_run_dispatch" as const;
export type GncCurrentRunOperation = typeof GNC_CURRENT_RUN_OPERATION;
export const GNC_CURRENT_RUN_WINDOW_MAX = 50;
export const GNC_CURRENT_RUN_PERCENTILE_MIN_SAMPLES = 20;

export const GNC_CURRENT_RUN_OUTCOMES = [
  "completed",
  "failed",
  "superseded",
  "cancelled",
] as const;
export type GncCurrentRunOutcome = (typeof GNC_CURRENT_RUN_OUTCOMES)[number];

/**
 * One client-observed current-run dispatch. The store creates the row at the
 * exact dispatch boundary, then settles the same row once with its measured
 * wall-clock duration and outcome. Pending rows deliberately keep their
 * settlement fields null.
 */
export interface GncCurrentRunLifecycleEvent {
  readonly operationId: GncCurrentRunOperation;
  readonly requestId: number;
  readonly startedAtMs: number;
  readonly settledAtMs: number | null;
  readonly durationMs: number | null;
  readonly outcome: GncCurrentRunOutcome | null;
}

export type GncFingerprintStatus =
  | "accepted"
  | "pending"
  | "stale"
  | "superseded"
  | "unavailable";

export type GncAxisId = "outcome" | "integrity" | "authority" | "timing";
export type GncAxisStatus =
  | "positive"
  | "caution"
  | "negative"
  | "unavailable"
  | "pending";

export interface GncOperatorVerdict {
  readonly kind: string;
  readonly label: string;
  readonly detail: string;
  /** Presentation status after data-state and terminal-validity dominance. */
  readonly status: GncAxisStatus;
}

export interface GncOperatorIdentityFact {
  readonly value: string;
  /** Exact identity behind a deliberately compact operator-facing value. */
  readonly rawValue?: string | null;
  readonly detail: string | null;
  readonly state: GncDataState;
}

export interface GncConnectionFact {
  readonly state: GncConnectionState;
  readonly displayState: GncDataState;
  readonly label: string;
  readonly reason: string;
}

export interface GncTerminalFact {
  readonly validity: GncTerminalValidity;
  readonly terminationKind: GncTerminationKind;
  readonly reason: string;
  readonly terminalTimeS: number | null;
  /**
   * J-GNC-UI-05 §5.3 — operator recovery affordance when the run did not reach
   * a valid terminal condition (e.g. "Raise the horizon, then re-run"). `null`
   * when the outcome is valid or no recovery applies.
   */
  readonly recoveryAction: string | null;
}

export interface GncAxisSummary {
  readonly id: GncAxisId;
  readonly label: string;
  readonly value: string;
  readonly reason: string;
  readonly unit: string | null;
  readonly status: GncAxisStatus;
}

export interface GncTrajectoryDescriptor {
  readonly role: GncTrajectoryRole;
  readonly label: string;
  readonly source: string;
  readonly state: GncDataState;
  readonly fingerprint: string | null;
  readonly executionContext: GncExecutionContext;
  readonly timeBasis: GncTimeBasis;
  readonly unit: string;
  readonly frame: string;
}

export interface GncSemanticRoleDescriptor {
  readonly role: GncSemanticRole;
  readonly label: string;
  readonly lineStyle: "solid" | "dashed" | "dotted" | "band" | "marker";
  readonly tone:
    | "current"
    | "reference"
    | "diagnostic"
    | "command"
    | "neutral"
    | "limit";
}

export interface GncSubsystemHealthFact {
  readonly subsystem: GncSubsystem;
  readonly status: GncSubsystemStatus;
  readonly reasonCode: string;
  readonly reasonText: string;
  readonly source: string;
  readonly sampleTime: number | string | null;
  readonly resultFingerprint: string | null;
  readonly vehicleId: string | null;
  readonly causalRole: GncCausalRole;
  readonly linkedEventId: string | null;
  readonly linkedChartId: string | null;
  readonly operatorAction: string | null;
}

export interface GncReadinessFact {
  readonly id:
    | "simulation_settings_confirmed"
    | "vehicle_identity_bound"
    | "mission_identity_bound"
    | "mission_reference_bound_or_not_required"
    | "run_source_valid"
    | "telemetry_or_replay_source_fresh"
    | "blocking_validation_clear"
    | "ready";
  readonly state: GncReadinessState;
  readonly reason: string;
  readonly source: string;
  readonly recoveryAction: string | null;
}

export interface GncTimingFact {
  readonly timingDomain: GncTimingDomain;
  readonly aggregation: GncAggregation;
  readonly value: number;
  readonly unit: string;
  readonly source: string;
  readonly windowStart: string;
  readonly windowEnd: string;
  readonly sampleCount: number;
  readonly targetProfile: string | null;
  readonly runtimeBuildId: string | null;
  readonly sloThreshold: number | null;
  /** Operation population measured by this fact; never a guessed backend op. */
  readonly operationId?: GncCurrentRunOperation;
  /** Human-readable denominator kept adjacent to rate/count facts. */
  readonly denominator?: string | null;
  /** Bounded rolling dispatch window used by the collector. */
  readonly windowMaxDispatches?: number;
  /** Minimum settled population required before percentile publication. */
  readonly minimumPercentileSamples?: number;
  /** False means p50/p95/p99 must remain absent from the fact list. */
  readonly percentileWindowComplete?: boolean;
}

// J-GNC-UI-05 §5.11 — execution / service monitoring drill-down.
// Reached by the `Timing` axis on stall / stale / timeout (or opened manually
// for audit). NOT a fifth work mode — a drill-down inside Evidence.
export const GNC_TIMING_TRIGGERS = [
  "manual",
  "stall",
  "stale",
  "timeout",
] as const;
export type GncTimingTrigger = (typeof GNC_TIMING_TRIGGERS)[number];

/**
 * One timing domain's report. `available === false` carries the reason the
 * domain has no source (§5.11 «تعرض غير متاح مع السبب») — never a substituted
 * value from another domain. `flight_target_wcet` is OMITTED entirely (not
 * even listed) when it has no traceable target evidence.
 */
export interface GncTimingDomainReport {
  readonly domain: GncTimingDomain;
  readonly available: boolean;
  readonly unavailableReason: string | null;
  readonly facts: readonly GncTimingFact[];
}

export type GncServiceSloStatus = "unavailable" | "pass" | "fail";

export type GncServiceSloReport =
  | {
      readonly status: "unavailable";
      readonly owner: null;
      readonly version: null;
      readonly threshold: null;
      readonly unit: null;
      readonly reason: null;
    }
  | {
      readonly status: "pass" | "fail";
      readonly owner: string;
      readonly version: string;
      readonly threshold: number;
      readonly unit: string;
      readonly reason: string;
    };

export interface GncExecutionMonitorModel {
  readonly trigger: GncTimingTrigger;
  readonly domains: readonly GncTimingDomainReport[];
  readonly anyAvailable: boolean;
  /**
   * Production is `unavailable` until an authoritative owner, version and
   * threshold are supplied. Synthetic pass/fail inputs exist only for the
   * production-composer truth-table test.
   */
  readonly serviceSlo: GncServiceSloReport;
}

export interface GncPredictionFact {
  readonly predictionSource: string;
  readonly predictionModelId: string;
  readonly predictionGeneratedAt: string;
  readonly predictionHorizon: number;
  readonly predictionValidUntil: string;
  readonly predictionUncertaintyKind: string;
  readonly predictionUncertaintyValue: number | null;
  readonly timeBasis: GncTimeBasis;
  readonly unit: string;
}

export interface GncLimitFact {
  readonly limitId: string;
  readonly limitKind: string;
  readonly limitValueOrGeometry: number | readonly number[];
  readonly limitUnit: string;
  readonly limitFrame: string;
  readonly limitSource: string;
  readonly limitVersion: string;
  readonly limitSeverity: "advisory" | "warning" | "critical";
  readonly limitValidFrom: string;
  readonly limitValidUntil: string | null;
  readonly timeBasis: GncTimeBasis;
}

export interface GncChartAxisContract {
  readonly id: string;
  readonly label: string;
  readonly unit: string;
  readonly frame: string;
  readonly scale: "linear" | "log";
}

export interface GncChartContract {
  readonly id: string;
  readonly question: string;
  readonly description: string;
  readonly source: string;
  readonly xAxis: GncChartAxisContract;
  readonly yAxes: readonly GncChartAxisContract[];
  readonly normalization: "none" | "authoritative_limit_percent";
  readonly stacking: "disabled" | "documented";
  readonly sampleCadence: string;
}

export interface GncFingerprintFact {
  /** Backend SHA-256 result fingerprint; never a locally-derived semantic key. */
  readonly resultSha256: string | null;
  readonly shortLabel: string;
  readonly status: GncFingerprintStatus;
  readonly reason: string;
}

export interface GncWorkModeDescriptor {
  readonly id: GncWorkMode;
  readonly label: string;
  readonly question: string;
}

export interface GncOperatorViewModel {
  readonly dataState: GncDataState;
  readonly executionContext: GncExecutionContext;
  readonly timeBasis: GncTimeBasis;
  readonly connection: GncConnectionFact;
  readonly identity: {
    readonly vehicle: GncOperatorIdentityFact;
    readonly mission: GncOperatorIdentityFact;
    readonly result: GncOperatorIdentityFact;
    readonly source: GncOperatorIdentityFact;
    readonly context: GncOperatorIdentityFact;
    readonly timeBasis: GncOperatorIdentityFact;
    readonly phase: GncOperatorIdentityFact;
    readonly elapsed: GncOperatorIdentityFact;
    readonly freshness: GncOperatorIdentityFact;
  };
  readonly decision: {
    readonly verdict: GncOperatorVerdict;
    readonly firstCause: string;
    readonly terminal: GncTerminalFact;
  };
  readonly axes: readonly GncAxisSummary[];
  readonly workModes: readonly GncWorkModeDescriptor[];
  readonly defaultWorkMode: GncWorkMode;
  readonly trajectories: readonly GncTrajectoryDescriptor[];
  readonly semanticRoles: readonly GncSemanticRoleDescriptor[];
  readonly fingerprint: GncFingerprintFact;
}
