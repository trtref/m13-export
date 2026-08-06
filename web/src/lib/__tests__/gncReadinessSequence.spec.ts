// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";

import {
  deriveReadinessSequence,
  type ReadinessInput,
} from "@/lib/gncReadinessSequence";

function allGood(): ReadinessInput {
  return {
    vehicleServerState: "synced",
    missionServerState: "synced",
    simSettingsConfirmed: true,
    missionReferenceRequired: true,
    missionReferenceAvailable: true,
    missionReferenceLoading: false,
    missionReferenceError: null,
    runSourceServerState: "synced",
    referenceSourceFresh: true,
    referenceStaleReason: null,
    gncValidationClear: true,
    gncGaps: [],
  };
}

describe("deriveReadinessSequence", () => {
  it("returns 8 gates in the defined order ending with 'ready'", () => {
    const gates = deriveReadinessSequence(allGood());
    expect(gates).toHaveLength(8);
    expect(gates.map((g) => g.id)).toEqual([
      "vehicle_identity_bound",
      "mission_identity_bound",
      "simulation_settings_confirmed",
      "mission_reference_bound_or_not_required",
      "run_source_valid",
      "telemetry_or_replay_source_fresh",
      "blocking_validation_clear",
      "ready",
    ]);
  });

  it("all pass when every input is satisfied", () => {
    const gates = deriveReadinessSequence(allGood());
    expect(gates.every((g) => g.state === "pass")).toBe(true);
    expect(gates.find((g) => g.id === "ready")!.recoveryAction).toBeNull();
  });

  it("fails vehicle gate when not synced + provides recovery action", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      vehicleServerState: "idle",
    });
    const gate = gates.find((g) => g.id === "vehicle_identity_bound")!;
    expect(gate.state).toBe("fail");
    expect(gate.recoveryAction).toContain("Save");
    expect(gates.find((g) => g.id === "ready")!.state).toBe("fail");
  });

  it("fails mission reference gate when required but unavailable", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      missionReferenceAvailable: false,
      missionReferenceRequired: true,
    });
    const gate = gates.find(
      (g) => g.id === "mission_reference_bound_or_not_required",
    )!;
    expect(gate.state).toBe("fail");
    expect(gate.recoveryAction).toContain("Generate");
  });

  it("passes mission reference when not required (regardless of availability)", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      missionReferenceAvailable: false,
      missionReferenceRequired: false,
    });
    expect(
      gates.find((g) => g.id === "mission_reference_bound_or_not_required")!
        .state,
    ).toBe("pass");
  });

  it("fails gnc validation gate and names the gaps", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      gncValidationClear: false,
      gncGaps: ["sensors", "control"],
    });
    const gate = gates.find((g) => g.id === "blocking_validation_clear")!;
    expect(gate.state).toBe("fail");
    expect(gate.reason).toContain("sensors");
    expect(gate.reason).toContain("control");
  });

  it("fails reference freshness and shows the stale reason", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      referenceSourceFresh: false,
      referenceStaleReason: "Reference baseline diverged from the active draft.",
    });
    const gate = gates.find(
      (g) => g.id === "telemetry_or_replay_source_fresh",
    )!;
    expect(gate.state).toBe("fail");
    expect(gate.reason).toContain("diverged");
  });

  it("ready gate aggregates: single failure cascades to not-ready", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      runSourceServerState: "error",
    });
    expect(gates.find((g) => g.id === "ready")!.state).toBe("fail");
    expect(gates.find((g) => g.id === "ready")!.reason).toContain("1");
  });

  it("an in-flight sync is `pending`, never a false `fail` (§5.10)", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      vehicleServerState: "syncing",
    });
    const gate = gates.find((g) => g.id === "vehicle_identity_bound")!;
    expect(gate.state).toBe("pending");
    expect(gate.recoveryAction).toBeNull();
  });

  it("an offline server is `unavailable`, never a false `fail` (§5.10)", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      missionServerState: "offline",
    });
    const gate = gates.find((g) => g.id === "mission_identity_bound")!;
    expect(gate.state).toBe("unavailable");
    expect(gate.recoveryAction).toContain("connection");
  });

  it("aggregate is `pending` (not `fail`) when a gate is pending and none fail", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      missionReferenceLoading: true,
    });
    const ready = gates.find((g) => g.id === "ready")!;
    expect(ready.state).toBe("pending");
    expect(
      gates.find((g) => g.id === "mission_reference_bound_or_not_required")!
        .state,
    ).toBe("pending");
  });

  it("aggregate is `unavailable` when a gate is unavailable and none fail/pending", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      runSourceServerState: "offline",
    });
    expect(gates.find((g) => g.id === "run_source_valid")!.state).toBe(
      "unavailable",
    );
    expect(gates.find((g) => g.id === "ready")!.state).toBe("unavailable");
  });

  it("fails the settings gate until it is confirmed (no hardcoded pass)", () => {
    const gates = deriveReadinessSequence({
      ...allGood(),
      simSettingsConfirmed: false,
    });
    const gate = gates.find((g) => g.id === "simulation_settings_confirmed")!;
    expect(gate.state).toBe("fail");
    expect(gate.recoveryAction).toContain("Confirm");
  });
});
