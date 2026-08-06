// @vitest-environment jsdom
/**
 * useWorkspaceStore — explicit save/discard lifecycle (J-WORKSPACE-LIFECYCLE).
 *
 * Locks the dirty signal (content fingerprint vs saved baseline), the discard
 * reset, and the leave-guard state the router guard + dialog consume.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #22 Rule #36
 */
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";

import { useWorkspaceStore } from "@/stores/useWorkspaceStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useSimStore } from "@/stores/useSimStore";
import { useGncStore } from "@/stores/useGncStore";
import { freshVehicleDraft } from "@/types/vehicle";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshGncDraft, type SensorSelectionSpec } from "@/types/gnc";
import { freshSimDraft } from "@/types/sim";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
});

describe("useWorkspaceStore — dirty signal", () => {
  it("a fresh workspace is clean (baseline anchored to current state)", () => {
    const ws = useWorkspaceStore();
    expect(ws.isDirty).toBe(false);
  });

  it("editing a draft flips isDirty true; captureBaseline re-anchors clean", () => {
    const ws = useWorkspaceStore();
    const vehicle = useVehicleStore();

    vehicle.draft.name = "Edited Rocket";
    expect(ws.isDirty).toBe(true);

    ws.captureBaseline();
    expect(ws.isDirty).toBe(false);
  });

  it("edit-then-undo back to the baseline reads clean (diff, not a sticky flag)", () => {
    const ws = useWorkspaceStore();
    const vehicle = useVehicleStore();
    const original = vehicle.draft.name;

    vehicle.draft.name = "Temporary";
    expect(ws.isDirty).toBe(true);

    vehicle.draft.name = original;
    expect(ws.isDirty).toBe(false);
  });

  it("a run result (sim verdict) does NOT read as an unsaved authoring change", () => {
    const ws = useWorkspaceStore();
    // Touch a sim field that is run OUTPUT / view state, not authored spec.
    // The fingerprint only includes config + runOverrides, so this stays clean.
    const sim = useSimDraftAny();
    sim.verdict = { status: "success" };
    expect(ws.isDirty).toBe(false);
  });

  it("migrates a legacy v2 baseline through GNC sensor densify so an auto-normalized reload stays clean", () => {
    const vehicle = { ...freshVehicleDraft(), name: "Qabthah1 clone" };
    const mission = freshSimulationScenarioDraft();
    const gnc = {
      ...freshGncDraft(),
      sensors: partialLegacySensorSpec(),
    };
    const sim = freshSimDraft();

    seedDraftStorage({ vehicle, mission, gnc, sim });
    localStorage.setItem(
      "jihad.workspace.baseline.v2",
      JSON.stringify({
        vehicle,
        mission,
        gnc,
        sim: {
          config: sim.config ?? null,
          runOverrides: sim.runOverrides ?? null,
        },
      }),
    );

    const ws = useWorkspaceStore();

    expect(useGncStoreAny().draft.sensors.noiseMultipliers.gps).toBe(1);
    expect(useGncStoreAny().draft.sensors.baro.chipRef).toBe("bmp388");
    expect(useGncStoreAny().draft.sensors.mag.chipRef).toBe("bmm150");
    expect(ws.isDirty).toBe(false);
    expect(localStorage.getItem("jihad.workspace.baseline.v2")).toBeNull();
    expect(localStorage.getItem("jihad.workspace.baseline.v3")).toContain(
      "2026-07-01.gnc-sensor-densify",
    );
  });

  it("does not hide a real operator edit while migrating a legacy v2 baseline", () => {
    const baselineVehicle = { ...freshVehicleDraft(), name: "Qabthah1 clean" };
    const liveVehicle = { ...baselineVehicle, name: "Qabthah1 edited" };
    const mission = freshSimulationScenarioDraft();
    const gnc = {
      ...freshGncDraft(),
      sensors: partialLegacySensorSpec(),
    };
    const sim = freshSimDraft();

    seedDraftStorage({ vehicle: liveVehicle, mission, gnc, sim });
    localStorage.setItem(
      "jihad.workspace.baseline.v2",
      JSON.stringify({
        vehicle: baselineVehicle,
        mission,
        gnc,
        sim: {
          config: sim.config ?? null,
          runOverrides: sim.runOverrides ?? null,
        },
      }),
    );

    const ws = useWorkspaceStore();

    expect(ws.isDirty).toBe(true);
  });
});

describe("useWorkspaceStore — discard", () => {
  it("resets drafts, clears the scenario pointer, and re-anchors clean", () => {
    const ws = useWorkspaceStore();
    const vehicle = useVehicleStore();
    const scenario = useScenarioStore();

    vehicle.draft.name = "Soon gone";
    scenario.currentScenarioId = "scenario-123";
    expect(ws.isDirty).toBe(true);

    ws.discardWorkspace();

    expect(vehicle.draft.name).not.toBe("Soon gone");
    expect(scenario.currentScenarioId).toBeNull();
    expect(ws.isDirty).toBe(false);
  });
});

describe("useWorkspaceStore — leave-guard state", () => {
  it("requestLeave opens the prompt + stashes the route; takePendingRoute pops it", () => {
    const ws = useWorkspaceStore();

    ws.requestLeave({ name: "rocket-library" });
    expect(ws.promptOpen).toBe(true);

    const to = ws.takePendingRoute();
    expect(to).toEqual({ name: "rocket-library" });
    expect(ws.promptOpen).toBe(false);
    expect(ws.pendingRoute).toBeNull();
  });

  it("cancelLeave dismisses without a destination", () => {
    const ws = useWorkspaceStore();
    ws.requestLeave({ name: "rocket-library" });

    ws.cancelLeave();
    expect(ws.promptOpen).toBe(false);
    expect(ws.pendingRoute).toBeNull();
  });

  it("bypass is a consumable one-shot", () => {
    const ws = useWorkspaceStore();
    expect(ws.consumeBypass()).toBe(false);

    ws.bypassNextLeave();
    expect(ws.consumeBypass()).toBe(true);
    expect(ws.consumeBypass()).toBe(false);
  });
});

/** Narrow helper: the sim draft carries run-output/view fields that are not in
 *  the public authoring type — reach them via a loose view for the test. */
function useSimDraftAny(): Record<string, unknown> {
  return useSimStore().draft as unknown as Record<string, unknown>;
}

function useGncStoreAny(): {
  draft: {
    sensors: {
      noiseMultipliers: Record<string, number>;
      baro: { chipRef: string };
      mag: { chipRef: string };
    };
  };
} {
  return useGncStore() as unknown as {
    draft: {
      sensors: {
        noiseMultipliers: Record<string, number>;
        baro: { chipRef: string };
        mag: { chipRef: string };
      };
    };
  };
}

function partialLegacySensorSpec(): SensorSelectionSpec {
  return {
    mode: "library",
    noiseMultipliers: { imu: 1.0 },
    perPhase: {
      boost: { imu: true, gps: false, baro: true, mag: false },
      coast: { imu: true, gps: true, baro: true, mag: true },
      terminal: { imu: true, gps: true, baro: false, mag: false },
    },
    imu: { chipRef: "bmi088", overrides: null },
    baro: null,
    mag: null,
    gps: null,
    faults: null,
  } as unknown as SensorSelectionSpec;
}

function seedDraftStorage(payload: {
  vehicle: unknown;
  mission: unknown;
  gnc: unknown;
  sim: unknown;
}): void {
  localStorage.setItem(
    "jihad.vehicle.draft.v4",
    JSON.stringify(payload.vehicle),
  );
  localStorage.setItem(
    "jihad.simulationScenario.draft.v1",
    JSON.stringify(payload.mission),
  );
  localStorage.setItem("jihad.gnc.draft.v3", JSON.stringify(payload.gnc));
  localStorage.setItem("jihad.sim.draft.v1", JSON.stringify(payload.sim));
}
