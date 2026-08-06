// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";

import type { RunResponse } from "@/api/sim";
import { generateMockTelemetry } from "@/lib/mock-telemetry";
import { SOURCE_TAG } from "@/lib/runSourceTag";
import { useSimStore } from "@/stores/useSimStore";
import { freshVehicleDraft } from "@/types/vehicle";

const missionLaunchSite = {
  lat_deg: 15.3694,
  lon_deg: 44.191,
  alt_m: 2250,
};

const currentVisual = () => ({
  source: "current" as const,
  id: "vehicle-current",
  label: "Current vehicle",
  identityMatch: false,
  axisConvention: "ned-frd" as const,
  draft: freshVehicleDraft(),
});

function validExternalRun(warnings: unknown = []): RunResponse {
  return {
    preset: "external-recording",
    duration: 1,
    steps: 2,
    final_time: 1,
    max_altitude: 100,
    flight_phase_final: 2,
    history: [
      {
        t: 0,
        pos_ned: [0, 0, 0],
        vel_ned: [0, 0, 0],
        quat: [1, 0, 0, 0],
        altitude: 0,
        dynamic_pressure: 0,
        thrust: 20,
        flight_phase: 0,
      },
      {
        t: 1,
        pos_ned: [10, 0, -100],
        vel_ned: [10, 0, -5],
        quat: [1, 0, 0, 0],
        altitude: 100,
        dynamic_pressure: 12,
        thrust: 0,
        flight_phase: 2,
      },
    ],
    warnings,
  } as unknown as RunResponse;
}

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
});

describe("useSimStore external replay imports", () => {
  it("keeps a GNC design replay reviewable but never flight-workflow eligible", () => {
    const sim = useSimStore();
    const run = validExternalRun();
    run.run_snapshot = {
      request_hash: "d".repeat(64),
      vehicle_draft_version: null,
      mission_draft_version: null,
      captured_at: "2026-07-15T12:00:00Z",
      ground_surface_kind: "flat_ned_pad_plane",
      operator_choices: {},
      gnc_execution: {
        closed_loop: false,
        mode: "open_loop",
        derived_from_mission_type: false,
        navigation_backend: null,
        navigation_chain_stages: null,
        guidance_source: "none",
        guidance_laws: [],
        control_backend: null,
        allocation_backend: null,
      },
      vehicle_id: null,
      launch_mode_at_run: null,
      scheduler_rates: null,
      preset_source: null,
      run_purpose: "gnc_design",
      design_case: {
        case_id: "pitch-34",
        label: "Pitch 34",
        launch_pitch_deg: 34,
      },
      design_case_hash: "e".repeat(64),
      flight_workflow_eligible: false,
    };

    sim.loadFromResponseFile(
      run,
      "Pitch 34",
      missionLaunchSite,
      currentVisual(),
      "gnc-design",
    );

    expect(sim.externalReplaySource?.kind).toBe("gnc-design");
    expect(sim.hasResult).toBe(true);
    expect(sim.hasVerdict).toBe(false);
    expect(sim.lastRunSnapshot?.flightWorkflowEligibleAtRun).toBe(false);
    expect(sim.lastRunSnapshot?.designCaseHashAtRun).toBe("e".repeat(64));
  });

  it("commits a validated TelemetryDataset to the canonical replay with an external stamp", () => {
    const sim = useSimStore();
    const dataset = generateMockTelemetry({ dt: 0.05, seed: 42 });
    const visual = currentVisual();

    sim.loadExternalTelemetryDataset(
      dataset,
      "range-flight-07.csv",
      "recorded",
      visual,
    );

    expect(sim.telemetry).toStrictEqual(dataset);
    expect(sim.draft.verdict?.status).toBe("pass");
    expect(sim.draft.verdict?.kpis.source).toBe(SOURCE_TAG.EXTERNAL_REPLAY);
    expect(sim.externalReplaySource).toEqual({
      kind: "telemetry-archive",
      label: "range-flight-07.csv",
      hasRunSnapshot: false,
      hasVehicleIdentity: false,
      geodeticOrigin: "recorded",
      visualSelection: visual,
    });
    expect(sim.lastRunResponse).toBeNull();
    expect(sim.lastRunSnapshot).toBeNull();
  });

  it("marks a saved response with a snapshot but no vehicle id for fallback rendering", () => {
    const sim = useSimStore();
    const run = {
      preset: "external-recording",
      duration: 1,
      steps: 2,
      final_time: 1,
      max_altitude: 100,
      flight_phase_final: 2,
      history: [
        {
          t: 0,
          pos_ned: [0, 0, 0],
          vel_ned: [0, 0, 0],
          quat: [1, 0, 0, 0],
          altitude: 0,
          dynamic_pressure: 0,
          thrust: 20,
          flight_phase: 0,
        },
        {
          t: 1,
          pos_ned: [10, 0, -100],
          vel_ned: [10, 0, -5],
          quat: [1, 0, 0, 0],
          altitude: 100,
          dynamic_pressure: 12,
          thrust: 0,
          flight_phase: 2,
        },
      ],
      run_snapshot: {
        request_hash: "external-hash",
        vehicle_draft_version: null,
        mission_draft_version: null,
        captured_at: "2026-07-13T12:00:00Z",
        vehicle_id: null,
      },
      warnings: [],
    } as unknown as RunResponse;

    sim.loadFromResponseFile(
      run,
      "flight-without-vehicle.json",
      missionLaunchSite,
      currentVisual(),
    );

    expect(sim.draft.verdict?.kpis.source).toBe(SOURCE_TAG.EXTERNAL_REPLAY);
    expect(sim.externalReplaySource).toMatchObject({
      kind: "run-response",
      hasRunSnapshot: true,
      hasVehicleIdentity: false,
      geodeticOrigin: "mission-rebased",
    });
    expect(sim.lastRunSnapshot?.requestHash).toBe("external-hash");
    expect(sim.lastRunResponse).toBeNull();
    expect(sim.telemetry?.meta.launchSite).toEqual({
      lat: missionLaunchSite.lat_deg,
      lon: missionLaunchSite.lon_deg,
      alt: missionLaunchSite.alt_m,
    });
  });

  it("preserves every active replay field when a saved RunResponse fails validation", () => {
    const sim = useSimStore();
    sim.loadExternalTelemetryDataset(
      generateMockTelemetry({ dt: 0.05, seed: 42 }),
      "known-good.jsonl",
      "recorded",
      currentVisual(),
    );
    sim.setScrubberT(1.25);

    const sentinelResponse = { preset: "sentinel" } as RunResponse;
    const sentinelSnapshot = {
      requestHash: "sentinel-hash",
      vehicleVersionAtRun: 8,
      missionVersionAtRun: 13,
      capturedAt: "2026-07-13T12:00:00Z",
      vehicleIdAtRun: "vehicle-sentinel",
    };
    const sentinelExternal = {
      kind: "telemetry-archive" as const,
      label: "known-good.jsonl",
      hasRunSnapshot: false,
      hasVehicleIdentity: false,
      geodeticOrigin: "recorded" as const,
      visualSelection: currentVisual(),
    };
    sim.lastRunResponse = sentinelResponse;
    sim.lastRunSnapshot = sentinelSnapshot;
    sim.externalReplaySource = sentinelExternal;

    const telemetryBefore = sim.telemetry;
    const verdictBefore = sim.draft.verdict;
    const scrubberBefore = sim.scrubberT;
    const snapshotBefore = sim.lastRunSnapshot;
    const responseBefore = sim.lastRunResponse;
    const externalBefore = sim.externalReplaySource;

    const invalid = {
      preset: "broken",
      final_time: 0,
      max_altitude: 0,
      history: [],
    } as unknown as RunResponse;

    expect(() =>
      sim.loadFromResponseFile(invalid, "broken.json", missionLaunchSite, currentVisual()),
    ).toThrow(
      /at least one telemetry sample/i,
    );
    expect(sim.telemetry).toBe(telemetryBefore);
    expect(sim.scrubberT).toBe(scrubberBefore);
    expect(sim.draft.verdict).toBe(verdictBefore);
    expect(sim.lastRunSnapshot).toBe(snapshotBefore);
    expect(sim.lastRunResponse).toBe(responseBefore);
    expect(sim.externalReplaySource).toBe(externalBefore);
  });

  it("rejects malformed external TelemetryDataset without replacing the replay", () => {
    const sim = useSimStore();
    sim.runMockPreview();
    const before = sim.telemetry;

    const malformed = generateMockTelemetry({ dt: 0.05, seed: 42 });
    malformed.samples[0].lat = Number.NaN;

    expect(() =>
      sim.loadExternalTelemetryDataset(malformed, "bad.csv", "recorded", currentVisual()),
    ).toThrow(/sample #1.*lat/i);
    expect(sim.telemetry).toBe(before);
    expect(sim.draft.verdict?.kpis.source).toBe(SOURCE_TAG.MOCK_PREVIEW);
    expect(sim.externalReplaySource).toBeNull();
  });

  it("preserves every active reference when post-telemetry warnings are malformed", () => {
    const sim = useSimStore();
    sim.loadExternalTelemetryDataset(
      generateMockTelemetry({ dt: 0.05, seed: 42 }),
      "active.csv",
      "recorded",
      currentVisual(),
    );
    sim.setScrubberT(0.75);
    const before = {
      telemetry: sim.telemetry,
      verdict: sim.draft.verdict,
      scrubber: sim.scrubberT,
      response: sim.lastRunResponse,
      snapshot: sim.lastRunSnapshot,
      source: sim.externalReplaySource,
    };

    expect(() =>
      sim.loadFromResponseFile(
        validExternalRun({ malformed: true }),
        "malformed-warnings.json",
        missionLaunchSite,
        currentVisual(),
      ),
    ).toThrow(/warnings must be an array of RunWarning objects/i);
    expect(sim.telemetry).toBe(before.telemetry);
    expect(sim.draft.verdict).toBe(before.verdict);
    expect(sim.scrubberT).toBe(before.scrubber);
    expect(sim.lastRunResponse).toBe(before.response);
    expect(sim.lastRunSnapshot).toBe(before.snapshot);
    expect(sim.externalReplaySource).toBe(before.source);
  });

  it("clones and freezes visual selection at the store boundary", () => {
    const sim = useSimStore();
    const visual = currentVisual();
    visual.draft.name = "Committed display vehicle";
    sim.loadExternalTelemetryDataset(
      generateMockTelemetry({ dt: 0.05, seed: 42 }),
      "immutable.csv",
      "recorded",
      visual,
    );

    visual.label = "caller changed";
    visual.draft.name = "caller changed";
    expect(sim.externalReplaySource?.visualSelection.label).toBe("Current vehicle");
    expect(sim.externalReplaySource?.visualSelection.draft.name).toBe(
      "Committed display vehicle",
    );
    expect(Object.isFrozen(sim.externalReplaySource?.visualSelection)).toBe(true);
    expect(Object.isFrozen(sim.externalReplaySource?.visualSelection.draft)).toBe(true);
  });
});
