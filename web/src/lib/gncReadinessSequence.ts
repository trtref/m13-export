// SPDX-License-Identifier: Apache-2.0
/**
 * J-GNC-UI-05 §5.10 — readiness sequence derivation.
 *
 * Derives the 8 operator-readiness gates from the authoritative store states.
 * Pure function: takes factual inputs (store snapshots), returns an array of
 * `GncReadinessFact` objects. No invented data — each gate reads an existing
 * authoritative store signal (Rule #3 / #36) and resolves to one of the four
 * plan states (pass / fail / unavailable / pending): an in-flight sync is
 * `pending`, an unreachable server is `unavailable`, and only a genuine unmet
 * condition is `fail`. The gates are conditions, NOT a countdown — there is no
 * decorative timer (plan §3.21).
 *
 * @req Rule #3 Rule #22 Rule #36
 */
import type {
  GncReadinessFact,
  GncReadinessState,
} from "@/types/gncOperatorInterface";

export type ReadinessGateId = GncReadinessFact["id"];

/**
 * Persistence server-state for the vehicle / mission stores. Mirrors
 * `VehicleServerState` / `SimulationScenarioServerState` structurally (re-declared so this
 * pure lib stays free of the Pinia stores, matching the mock-telemetry pattern).
 */
export type ReadinessBindingState =
  | "idle"
  | "creating"
  | "syncing"
  | "synced"
  | "offline"
  | "error"
  | "signed";

/** GNC run-source server-state (no `creating` phase). */
export type ReadinessRunSourceState =
  | "idle"
  | "syncing"
  | "synced"
  | "signed"
  | "offline"
  | "error";

export interface ReadinessInput {
  vehicleServerState: ReadinessBindingState;
  missionServerState: ReadinessBindingState;
  /** Authoritative confirm flag from the sim-settings gate (lab store). */
  simSettingsConfirmed: boolean;
  missionReferenceRequired: boolean;
  missionReferenceAvailable: boolean;
  missionReferenceLoading: boolean;
  missionReferenceError: string | null;
  runSourceServerState: ReadinessRunSourceState;
  referenceSourceFresh: boolean;
  referenceStaleReason: string | null;
  gncValidationClear: boolean;
  gncGaps: readonly string[];
}

interface GateResolution {
  readonly state: GncReadinessState;
  readonly reason: string;
  readonly recoveryAction: string | null;
}

/**
 * Map a persistence server-state onto the readiness quad-state. `syncing` /
 * `creating` are genuinely in-flight → `pending`; `offline` means the server is
 * unreachable so the fact cannot be established → `unavailable`; a hard `error`
 * or an `idle` (never-saved) record is `fail`. Collapsing all of these into a
 * single `fail` (the founding gap) claimed a certainty the app did not have
 * (Rule #36 / §5.10).
 */
function resolveBinding(
  serverState: ReadinessBindingState,
  boundReason: string,
  entity: string,
  saveRecovery: string,
): GateResolution {
  switch (serverState) {
    case "synced":
    case "signed":
      return { state: "pass", reason: boundReason, recoveryAction: null };
    case "creating":
    case "syncing":
      return {
        state: "pending",
        reason: `${entity} is saving to the server…`,
        recoveryAction: null,
      };
    case "offline":
      return {
        state: "unavailable",
        reason: `${entity} sync is offline — server unreachable, cannot confirm.`,
        recoveryAction: "Restore the server connection, then retry.",
      };
    case "error":
      return {
        state: "fail",
        reason: `${entity} failed to sync to the server.`,
        recoveryAction: saveRecovery,
      };
    case "idle":
    default:
      return {
        state: "fail",
        reason: `${entity} is not saved or synced to the server.`,
        recoveryAction: saveRecovery,
      };
  }
}

/** Run-source reachability quad-state (idle = not yet established → pending). */
function resolveRunSource(
  serverState: ReadinessRunSourceState,
): GateResolution {
  switch (serverState) {
    case "synced":
    case "signed":
      return {
        state: "pass",
        reason: "Run source (simulation API) is reachable.",
        recoveryAction: null,
      };
    case "syncing":
      return {
        state: "pending",
        reason: "Run source is validating…",
        recoveryAction: null,
      };
    case "offline":
      return {
        state: "unavailable",
        reason: "Run source is offline — simulation server unreachable.",
        recoveryAction: "Check the server connection, then retry.",
      };
    case "error":
      return {
        state: "fail",
        reason: "Run source reported an error.",
        recoveryAction: "Check server connection and retry.",
      };
    case "idle":
    default:
      return {
        state: "pending",
        reason: "Run source not yet established.",
        recoveryAction: null,
      };
  }
}

/** Mission-reference gate: not-required → pass; loading → pending; else bound/fail. */
function resolveMissionReference(input: ReadinessInput): GateResolution {
  if (!input.missionReferenceRequired) {
    return {
      state: "pass",
      reason: "Mission reference is not required for this configuration.",
      recoveryAction: null,
    };
  }
  if (input.missionReferenceLoading) {
    return {
      state: "pending",
      reason: "Mission reference is generating…",
      recoveryAction: null,
    };
  }
  if (input.missionReferenceAvailable) {
    return {
      state: "pass",
      reason: "Mission reference is available and adopted.",
      recoveryAction: null,
    };
  }
  if (input.missionReferenceError) {
    return {
      state: "fail",
      reason: `Mission reference failed: ${input.missionReferenceError}`,
      recoveryAction:
        "Regenerate and adopt the mission reference from Stage 2.9.",
    };
  }
  return {
    state: "fail",
    reason: "Mission reference required but not generated/adopted.",
    recoveryAction: "Generate and adopt the mission reference from Stage 2.9.",
  };
}

/**
 * Reference/replay freshness. `pending` while it regenerates, `unavailable`
 * when a required reference is absent (nothing to check yet), else pass/fail on
 * the authoritative stale flags.
 */
function resolveFreshness(input: ReadinessInput): GateResolution {
  if (input.missionReferenceLoading) {
    return {
      state: "pending",
      reason: "Reference source is regenerating…",
      recoveryAction: null,
    };
  }
  if (input.missionReferenceRequired && !input.missionReferenceAvailable) {
    return {
      state: "unavailable",
      reason: "No reference source yet to check freshness.",
      recoveryAction: null,
    };
  }
  if (input.referenceSourceFresh) {
    return {
      state: "pass",
      reason: "Reference/replay source is current (not stale).",
      recoveryAction: null,
    };
  }
  return {
    state: "fail",
    reason:
      input.referenceStaleReason ??
      "Reference source is stale or diverged from the active draft.",
    recoveryAction: "Regenerate the reference baseline for the current draft.",
  };
}

/**
 * Aggregate readiness. Precedence (worst first): any `fail` → fail; else any
 * `unavailable` → unavailable; else any `pending` → pending; else pass. The
 * aggregate never reads `pass` while a genuine unknown is outstanding.
 */
function resolveAggregate(
  gates: readonly GncReadinessFact[],
): GncReadinessFact {
  const nonPass = gates.filter((g) => g.state !== "pass");
  const state: GncReadinessState = gates.some((g) => g.state === "fail")
    ? "fail"
    : gates.some((g) => g.state === "unavailable")
      ? "unavailable"
      : gates.some((g) => g.state === "pending")
        ? "pending"
        : "pass";
  return {
    id: "ready",
    state,
    reason:
      state === "pass"
        ? "All readiness conditions are satisfied."
        : `${nonPass.length} condition(s) not met.`,
    source: "derived from above gates",
    recoveryAction: state === "pass" ? null : "Resolve the conditions above.",
  };
}

export function deriveReadinessSequence(
  input: ReadinessInput,
): GncReadinessFact[] {
  const vehicle = resolveBinding(
    input.vehicleServerState,
    "Vehicle identity is saved and synced.",
    "Vehicle",
    "Save the vehicle draft.",
  );
  const mission = resolveBinding(
    input.missionServerState,
    "Mission identity is saved and synced.",
    "Mission",
    "Save the mission draft.",
  );
  const missionReference = resolveMissionReference(input);
  const runSource = resolveRunSource(input.runSourceServerState);
  const freshness = resolveFreshness(input);

  const gates: GncReadinessFact[] = [
    {
      id: "vehicle_identity_bound",
      state: vehicle.state,
      reason: vehicle.reason,
      source: "vehicleStore.serverState",
      recoveryAction: vehicle.recoveryAction,
    },
    {
      id: "mission_identity_bound",
      state: mission.state,
      reason: mission.reason,
      source: "missionStore.serverState",
      recoveryAction: mission.recoveryAction,
    },
    {
      id: "simulation_settings_confirmed",
      state: input.simSettingsConfirmed ? "pass" : "fail",
      reason: input.simSettingsConfirmed
        ? "Simulation settings (dt, duration, integrator) are confirmed."
        : "Simulation settings have not been confirmed.",
      source: "lab.simSettingsConfirmed",
      recoveryAction: input.simSettingsConfirmed
        ? null
        : "Confirm the simulation settings gate.",
    },
    {
      id: "mission_reference_bound_or_not_required",
      state: missionReference.state,
      reason: missionReference.reason,
      source: "lab.missionReference",
      recoveryAction: missionReference.recoveryAction,
    },
    {
      id: "run_source_valid",
      state: runSource.state,
      reason: runSource.reason,
      source: "gncStore.serverState",
      recoveryAction: runSource.recoveryAction,
    },
    {
      id: "telemetry_or_replay_source_fresh",
      state: freshness.state,
      reason: freshness.reason,
      source: "lab.referenceStale",
      recoveryAction: freshness.recoveryAction,
    },
    {
      id: "blocking_validation_clear",
      state: input.gncValidationClear ? "pass" : "fail",
      reason: input.gncValidationClear
        ? "No blocking validation errors in GNC configuration."
        : `GNC configuration gaps: ${input.gncGaps.join(", ") || "unknown"}.`,
      source: "gncStore.readinessGaps",
      recoveryAction: input.gncValidationClear
        ? null
        : "Complete the missing GNC configuration sections.",
    },
  ];

  gates.push(resolveAggregate(gates));
  return gates;
}
