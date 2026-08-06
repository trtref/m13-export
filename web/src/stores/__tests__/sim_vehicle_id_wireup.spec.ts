// @vitest-environment jsdom
/**
 * Store-level wire test for Rule #75 (Wizard-Store ⟷ Backend-Record
 * Identity Synchronization) — SG-#75 closure
 * (J-FIX-WIZARD-BACKEND-IDENTITY 2026-06-04).
 *
 * Pins the contract that `useSimStore.startMockRun()` forwards
 * `useVehicleStore.serverId` as `RunRequest.vehicle_id` whenever the
 * local draft has been signed (`signedAt != null`). Unsigned drafts
 * MUST stay on the legacy `vehicle_id: null` path so the sandbox
 * workflow keeps iterating freely (Rule #34 sandbox philosophy).
 *
 * @req SR-DSN-RUN-VEHICLE-IDENTITY-001 Rule #75 Rule #34
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "@/api/client";
import type { LaunchModeRequest } from "@/api/sim";
import { freshVehicleDraft } from "@/types/vehicle";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import { useSimStore } from "../useSimStore";
import { useVehicleStore } from "../useVehicleStore";

function mockEmptyRunResponse() {
  const runSnapshot: {
    request_hash: string;
    vehicle_draft_version: number | null;
    mission_draft_version: number | null;
    captured_at: string;
    vehicle_id: string | null;
    launch_mode_at_run: LaunchModeRequest | null;
    scheduler_rates: {
      nav_rate_hz: number;
      guidance_rate_hz: number;
      control_rate_hz: number;
      telemetry_rate_hz: number;
      health_rate_hz: number;
    } | null;
  } = {
    request_hash: "a".repeat(64),
    vehicle_draft_version: null,
    mission_draft_version: null,
    captured_at: new Date().toISOString(),
    vehicle_id: null,
    launch_mode_at_run: null,
    scheduler_rates: null,
  };
  return {
    data: {
      preset: "single_stage_tactical",
      duration: 30,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      peak_q_pa: 0,
      peak_lateral_g: 0,
      success: false,
      impact_event: null,
      miss: null,
      envelope: {
        max_q_pa_configured: 0,
        peak_q_pa: 0,
        geofence_max_range_m_configured: 0,
        peak_range_m: 0,
        geofence_max_altitude_m_configured: 0,
        peak_altitude_m: 0,
        geofence_lateral_bound_m_configured: 0,
        peak_lateral_m: 0,
        violated: false,
        violation_reason: "",
      },
      g_load: null,
      ablation: null,
      spin: null,
      wind: null,
      aero: null,
      propulsion: null,
      seeker: null,
      rcs: null,
      launcher: null,
      acceptance: null,
      warnings: [],
      history: [],
      run_snapshot: runSnapshot,
    },
  };
}

function mockExecutionAuthority(
  id: string,
  version: number,
  draft = freshVehicleDraft(),
) {
  return {
    data: {
      verified: true as const,
      record: {
        id,
        ownerActor: "operator",
        draft,
        version,
        parentVehicleId: null,
        variantOfRocketId: "rocket_canard_warhead_raj",
        signedAt: "2026-07-27T00:00:00.000Z",
        signedBy: "operator",
        signedHash: "b".repeat(64),
        signedHashAlgorithmVersion: 2,
        signedManifest: {} as never,
      },
    },
  };
}

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("useSimStore.startMockRun — Rule #75 vehicle_id wire", () => {
  it("forwards vehicle_id=null when the local draft is NOT signed (sandbox path)", async () => {
    const veh = useVehicleStore();
    veh.serverId = "184f7652-71dd-4428-a27c-be34e76e4b8e";
    veh.signedAt = null; // EXPLICITLY unsigned

    const spy = vi.spyOn(api, "post").mockResolvedValue(mockEmptyRunResponse());
    const sim = useSimStore();
    await sim.startMockRun();

    expect(spy).toHaveBeenCalled();
    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.vehicle_id).toBeNull();
  });

  it("forwards vehicle_id=<serverId> when the local draft IS signed", async () => {
    const SIGNED_ID = "184f7652-71dd-4428-a27c-be34e76e4b8e";
    const veh = useVehicleStore();
    veh.serverId = SIGNED_ID;
    veh.signedAt = new Date().toISOString();
    veh.signedHash = "a".repeat(64);
    veh.serverVersion = 4;

    vi.spyOn(api, "get").mockResolvedValue(
      mockExecutionAuthority(SIGNED_ID, 4),
    );
    const spy = vi.spyOn(api, "post").mockResolvedValue(mockEmptyRunResponse());
    const sim = useSimStore();
    await sim.startMockRun();

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.vehicle_id).toBe(SIGNED_ID);
  });

  it("forwards vehicle_id=null when serverId is null even if signedAt is set (impossible state defensive)", async () => {
    // This SHOULDN'T happen in practice (no serverId ⇒ never signed) but
    // the wire MUST be defensive: never invent an id we don't have.
    const veh = useVehicleStore();
    veh.serverId = null;
    veh.signedAt = new Date().toISOString();

    const spy = vi.spyOn(api, "post").mockResolvedValue(mockEmptyRunResponse());
    const sim = useSimStore();
    await sim.startMockRun();

    const body = spy.mock.calls[0][1] as Record<string, unknown>;
    expect(body.vehicle_id).toBeNull();
  });

  it("captures lastRunSnapshot.vehicleIdAtRun from the response echo", async () => {
    const ECHO_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
    const response = mockEmptyRunResponse();
    response.data.run_snapshot.vehicle_id = ECHO_ID;
    vi.spyOn(api, "post").mockResolvedValue(response);

    const sim = useSimStore();
    await sim.startMockRun();

    expect(sim.lastRunSnapshot?.vehicleIdAtRun).toBe(ECHO_ID);
    expect(sim.runVehicleProvenance).toBe("signed");
  });

  it("captures an immutable vehicle draft before the async run request resolves", async () => {
    const veh = useVehicleStore();
    veh.draft.name = "Raj at submission";

    const response = mockEmptyRunResponse();
    vi.spyOn(api, "post").mockImplementation(async () => {
      // Reproduce an operator edit while POST /api/runs is still in flight.
      // The completed replay must retain the submitted vehicle identity.
      veh.draft.name = "Edited after submission";
      return response;
    });

    const sim = useSimStore();
    await sim.startMockRun();

    expect(veh.draft.name).toBe("Edited after submission");
    expect(sim.lastRunSnapshot?.vehicleDraftAtRun?.name).toBe(
      "Raj at submission",
    );
    expect(sim.lastRunSnapshot?.vehicleDraftAtRun).not.toBe(veh.draft);
    expect(Object.isFrozen(sim.lastRunSnapshot?.vehicleDraftAtRun)).toBe(true);
  });

  it("loads mission-pinned vehicle B before submitting and snapshots B instead of live vehicle A", async () => {
    const LIVE_A_ID = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa";
    const PINNED_B_ID = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb";
    const liveA = useVehicleStore();
    liveA.serverId = LIVE_A_ID;
    liveA.signedAt = "2026-07-28T00:00:00.000Z";
    liveA.signedHash = "a".repeat(64);
    liveA.serverVersion = 99;
    liveA.draft.name = "Live vehicle A";
    liveA.draft.frame = {
      length_m: 9,
      diameter_m: 0.9,
      finenessRatio: 10,
      wallThicknessMm: 8,
      wingSet: null,
    };
    liveA.draft.aerodynamics = {
      enableHighMachCorrections: false,
      caMultiplier: 8,
    } as never;
    liveA.draft.thermal = {
      enableAblation: true,
      ablationMaterial: "cork",
      tpsThicknessMm: 30,
      noseRadiusM: 0.3,
    };

    const mission = useSimulationScenarioStore();
    mission.draft.vehicleId = PINNED_B_ID;
    const pinnedDraftB = freshVehicleDraft();
    pinnedDraftB.name = "Pinned vehicle B";
    pinnedDraftB.frame = {
      length_m: 4.219,
      diameter_m: 0.397,
      finenessRatio: 10.63,
      wallThicknessMm: 2,
      wingSet: null,
    };

    const getSpy = vi
      .spyOn(api, "get")
      .mockResolvedValue(mockExecutionAuthority(PINNED_B_ID, 7, pinnedDraftB));
    const response = mockEmptyRunResponse();
    response.data.run_snapshot.vehicle_id = PINNED_B_ID;
    const postSpy = vi.spyOn(api, "post").mockResolvedValue(response);

    const sim = useSimStore();
    await sim.startMockRun();

    expect(getSpy).toHaveBeenCalledWith(
      `/vehicles/${PINNED_B_ID}/execution-authority`,
    );
    expect(
      (postSpy.mock.calls[0]?.[1] as Record<string, unknown>).vehicle_id,
    ).toBe(PINNED_B_ID);
    const submitted = postSpy.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(submitted.vehicle_draft_version).toBe(7);
    expect(submitted.preset_source).toBe("signed-vehicle");
    expect(submitted.geometry_override).toBeNull();
    expect(submitted.mass_override).toBeNull();
    expect(submitted.stages_override).toBeNull();
    expect(submitted.propulsion_override).toBeNull();
    expect(submitted.aero_override).toBeNull();
    expect(submitted.aero_table_overrides).toBeNull();
    expect(submitted.ca_multiplier).toBe(1);
    expect(submitted.enable_high_mach_corrections).toBe(true);
    expect(submitted.enable_ablation).toBe(false);
    expect(submitted.vehicle_family).toBeNull();
    expect(submitted.vehicle_mission_class).toBeNull();
    expect(sim.lastRunSnapshot?.vehicleDraftAtRun?.name).toBe(
      "Pinned vehicle B",
    );
    expect(sim.lastRunSnapshot?.vehicleDraftAtRun?.frame?.length_m).toBe(4.219);
    expect(sim.lastRunSnapshot?.vehicleDraftAtRun?.name).not.toBe(
      liveA.draft.name,
    );
  });

  it("fails loudly and does not submit when a differing mission pin cannot resolve", async () => {
    const liveA = useVehicleStore();
    liveA.serverId = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa";
    liveA.signedAt = "2026-07-28T00:00:00.000Z";
    liveA.draft.name = "Live vehicle A";
    useSimulationScenarioStore().draft.vehicleId = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb";

    vi.spyOn(api, "get").mockRejectedValue(new Error("record B offline"));
    const postSpy = vi.spyOn(api, "post");

    const sim = useSimStore();
    await sim.startMockRun();

    expect(postSpy).not.toHaveBeenCalled();
    expect(sim.draft.verdict?.status).toBe("fail");
    expect(sim.draft.verdict?.error).toContain("Pinned mission vehicle");
    expect(sim.draft.verdict?.error).toContain("record B offline");
    expect(sim.lastRunSnapshot).toBeNull();
  });

  it("captures lastRunSnapshot.schedulerRatesAtRun from the response echo", async () => {
    const response = mockEmptyRunResponse();
    response.data.run_snapshot.scheduler_rates = {
      nav_rate_hz: 1000,
      guidance_rate_hz: 150,
      control_rate_hz: 250,
      telemetry_rate_hz: 50,
      health_rate_hz: 10,
    };
    vi.spyOn(api, "post").mockResolvedValue(response);

    const sim = useSimStore();
    await sim.startMockRun();

    expect(sim.lastRunSnapshot?.schedulerRatesAtRun).toEqual(
      response.data.run_snapshot.scheduler_rates,
    );
    expect(sim.lastRunSnapshot?.schedulerRatesAtRun?.guidance_rate_hz).toBe(
      150,
    );
  });

  it("runVehicleProvenance='sandbox' when the echo is null (legacy path)", async () => {
    vi.spyOn(api, "post").mockResolvedValue(mockEmptyRunResponse());
    const sim = useSimStore();
    await sim.startMockRun();

    expect(sim.lastRunSnapshot?.vehicleIdAtRun).toBeNull();
    expect(sim.runVehicleProvenance).toBe("sandbox");
  });

  it("runVehicleProvenance='none' before any run executes", () => {
    const sim = useSimStore();
    expect(sim.lastRunSnapshot).toBeNull();
    expect(sim.runVehicleProvenance).toBe("none");
  });
});
