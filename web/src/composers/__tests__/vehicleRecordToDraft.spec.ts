import { afterEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";

import { api } from "@/api/client";
import { patchVehicleDraft } from "@/api/vehicles";
import { vehicleRecordToDraft } from "@/composers/vehicleRecordToDraft";
import { buildSharedRunContext } from "@/composers/buildSharedRunContext";
import { buildStagesOverride } from "@/composers/buildStagesOverride";
import { useDraftDiff } from "@/composables/useDraftDiff";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { buildDefaultAerodynamics, freshWingSet } from "@/types/vehicle";
import type { VehicleDraft } from "@/types/vehicle";

afterEach(() => vi.restoreAllMocks());

function wireRecord() {
  return {
    id: "veh-wire",
    ownerActor: "operator",
    version: 4,
    signedAt: null,
    signedBy: null,
    signedHash: null,
    draft: {
      name: "Qabthah1",
      family: "anti_tank_atgm",
      source: "clone",
      cloneSource: "Qabthah1",
      missionClass: "single_stage_tactical",
      frame: {
        lengthM: 1.094,
        diameterM: 0.13,
        finenessRatio: 8.415,
        wallThicknessMm: 2,
        wingSet: {
          count: 2,
          rootChordM: 0.2,
          tipChordM: 0.1,
          spanM: 0.3,
        sweepDeg: 25,
        positionFromNoseM: 0.5,
        incidenceDeg: 0,
        aeroActive: false,
      },
      },
      stages: [
        {
          index: 1,
          name: "Booster",
          finConfig: "X",
          finCount: 4,
          finLocation: "tail",
          lengthM: 1.094,
          canardGeom: {
            rootChordM: 0.12,
            tipChordM: 0.06,
            spanM: 0.11,
            sweepDeg: 30,
            thicknessM: 0.004,
            positionFromTailM: 0.65,
          },
          massProperties: {
            wet: { massKg: 12.74, cgXM: 0.5721, inertiaKgm2: [3, 3, 3] },
            dry: { massKg: 11.11, cgXM: 0.5684, inertiaKgm2: [3, 3, 3] },
          },
          aerodynamics: {
            preset: "tactical-tail",
            csvFilename: null,
            csvGrid: null,
            aeroTableOverrides: null,
            caMultiplier: 1,
            enableHighMachCorrections: true,
            highMachConeHalfAngleDeg: 14,
            stabilizationMode: "spin",
            initialSpinRateRadS: 80,
            spinBodyDiameterM: 0.13,
            spinMagnusCoefficient: 0.3,
            spinRollingDampingCoefficient: -0.001,
          },
          thermal: {
            enableAblation: true,
            ablationMaterial: "pica",
            tpsThicknessMm: 4,
            noseRadiusM: 0.04,
          },
        },
      ],
      payloadMassKg: 2,
      massProperties: {
        wet: { massKg: 12.74, cgXM: 0.5721, inertiaKgm2: [3, 3, 3] },
        dry: { massKg: 11.11, cgXM: 0.5684, inertiaKgm2: [3, 3, 3] },
      },
      aerodynamics: {
        preset: "tactical-tail",
        csvFilename: null,
        csvGrid: null,
        aeroTableOverrides: null,
        caMultiplier: 1,
        enableHighMachCorrections: false,
        highMachConeHalfAngleDeg: 12,
        stabilizationMode: "fin",
        initialSpinRateRadS: 0,
        spinBodyDiameterM: 0.13,
        spinMagnusCoefficient: 0.3,
        spinRollingDampingCoefficient: -0.001,
      },
      thermal: {
        enableAblation: false,
        ablationMaterial: "carbon-carbon",
        tpsThicknessMm: 5,
        noseRadiusM: 0.05,
      },
      visitedPages: ["thermal", "entry", "frame", "frame", "bogus"],
      createdAt: "2026-06-09T00:00:00Z",
      lastEditedAt: "2026-06-09T00:00:00Z",
    },
  };
}

describe("vehicleRecordToDraft", () => {
  it("normalizes backend alias keys into the Stage-1 draft shape", () => {
    const draft = vehicleRecordToDraft(wireRecord());

    expect(draft.frame?.diameter_m).toBe(0.13);
    expect(draft.frame?.length_m).toBe(1.094);
    expect(
      (draft.frame as unknown as Record<string, unknown>).diameterM,
    ).toBeUndefined();
    expect(draft.frame?.wingSet?.root_chord_m).toBe(0.2);
    expect(draft.frame?.wingSet?.aero_active).toBe(false);
    expect(
      (draft.frame?.wingSet as unknown as Record<string, unknown>).rootChordM,
    ).toBeUndefined();
    expect(
      (draft.frame?.wingSet as unknown as Record<string, unknown>).aeroActive,
    ).toBeUndefined();

    expect(draft.massProperties?.wet.mass_kg).toBe(12.74);
    expect(draft.massProperties?.wet.cg_x_m).toBe(0.5721);
    expect(
      (draft.massProperties?.wet as unknown as Record<string, unknown>).massKg,
    ).toBeUndefined();

    const stage = draft.stages[0]!;
    expect(stage.length_m).toBe(1.094);
    expect(
      (stage as unknown as Record<string, unknown>).lengthM,
    ).toBeUndefined();
    expect(stage.canardGeom?.sweep_deg).toBe(30);
    expect(stage.massProperties?.dry.mass_kg).toBe(11.11);
    expect(stage.aerodynamics?.enableHighMachCorrections).toBe(true);
    expect(stage.thermal?.ablationMaterial).toBe("pica");
    expect(draft.visitedPages).toEqual(["entry", "frame", "thermal"]);
  });

  it("preserves every fresh WingSetSpec key across server rehydration", () => {
    const draft = vehicleRecordToDraft(wireRecord());
    const wing = draft.frame?.wingSet as unknown as Record<string, unknown>;
    const expected = freshWingSet({
      length_m: 1.094,
      diameter_m: 0.13,
      finenessRatio: 8.415,
      wallThicknessMm: 2,
    });

    expect(Object.keys(wing).sort()).toEqual(Object.keys(expected).sort());
    expect(wing.aero_active).toBe(false);
  });

  it("preserves snake_case wing aero_active from signed records", () => {
    const record = wireRecord();
    const wing = record.draft.frame.wingSet as Record<string, unknown>;
    delete wing.aeroActive;
    wing.aero_active = false;

    const draft = vehicleRecordToDraft(record);

    expect(draft.frame?.wingSet?.aero_active).toBe(false);
  });

  it("preserves snake_case visited_pages from backend records", () => {
    const draft = vehicleRecordToDraft({
      draft: {
        name: "Visited snake",
        visited_pages: ["mission-class", "entry"],
      },
    });

    expect(draft.visitedPages).toEqual(["entry", "mission-class"]);
  });

  it("preserves aerodynamic reference diameter and damping units from reload through save and run assembly", async () => {
    const record = wireRecord();
    const rootAero = record.draft.aerodynamics as unknown as Record<
      string,
      unknown
    >;
    rootAero.referenceDiameterM = 0.222;
    rootAero.referenceAreaM2 = 0.123;
    rootAero.dampingUnits = "per_degree";
    rootAero.aeroTableOverrides = [
      {
        kind: "damping_coeffs",
        header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
        rows: [[1.5, 0, -8, 0.08, -0.25]],
        sourceFilename: "root-damping.csv",
      },
    ];

    const stageAero = record.draft.stages[0]!
      .aerodynamics as unknown as Record<string, unknown>;
    (record.draft.stages[0] as unknown as Record<string, unknown>).propulsion = {
      kind: "coast",
      propulsion_mode: "manual",
      dry_mass_kg: 10,
      propellant_mass_kg: 0,
    };
    stageAero.reference_diameter_m = 0.111;
    stageAero.reference_area_m2 = 0.045;
    stageAero.damping_units = "per_degree";
    delete stageAero.aeroTableOverrides;
    stageAero.aero_table_overrides = [
      {
        kind: "damping_coeffs",
        header: ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
        rows: [[2.0, 0, -6, 0.06, -0.2]],
        source_filename: "stage-damping.csv",
      },
    ];

    const draft = vehicleRecordToDraft(record);

    expect(draft.aerodynamics?.referenceDiameterM).toBe(0.222);
    expect(draft.aerodynamics?.referenceAreaM2).toBe(0.123);
    expect(draft.aerodynamics?.dampingUnits).toBe("per_degree");
    expect(draft.stages[0]?.aerodynamics?.referenceDiameterM).toBe(0.111);
    expect(draft.stages[0]?.aerodynamics?.referenceAreaM2).toBe(0.045);
    expect(draft.stages[0]?.aerodynamics?.dampingUnits).toBe("per_degree");
    expect(Object.keys(draft.aerodynamics!).sort()).toEqual(
      Object.keys(buildDefaultAerodynamics()).sort(),
    );

    const patch = vi
      .spyOn(api, "patch")
      .mockResolvedValue({ data: { version: 5 } } as never);
    await patchVehicleDraft("veh-wire", draft, 4);
    const savedDraft = patch.mock.calls[0]?.[1] as VehicleDraft;
    expect(savedDraft.aerodynamics?.referenceDiameterM).toBe(0.222);
    expect(savedDraft.aerodynamics?.referenceAreaM2).toBe(0.123);
    expect(savedDraft.aerodynamics?.dampingUnits).toBe("per_degree");
    expect(savedDraft.stages[0]?.aerodynamics?.referenceDiameterM).toBe(0.111);
    expect(savedDraft.stages[0]?.aerodynamics?.referenceAreaM2).toBe(0.045);
    expect(savedDraft.stages[0]?.aerodynamics?.dampingUnits).toBe("per_degree");

    const sharedRun = buildSharedRunContext({
      vehicleDraft: draft,
      signedVehicleId: null,
      missionDraft: freshSimulationScenarioDraft(),
    });
    expect(sharedRun.reference_diameter_m).toBe(0.222);
    expect(sharedRun.aero_damping_units).toBe("per_degree");

    const stageRun = buildStagesOverride(draft);
    expect(stageRun?.[0]?.reference_diameter_m).toBe(0.111);
    expect(stageRun?.[0]?.aero_damping_units).toBe("per_degree");
  });

  it("does not create phantom Sandbox diffs against the equivalent local draft", () => {
    const live = vehicleRecordToDraft(wireRecord());
    const baseline = vehicleRecordToDraft(wireRecord());
    const handle = useDraftDiff(ref(live), ref(baseline as VehicleDraft));

    expect([...handle.modifiedPaths.value]).toEqual([]);
    expect(handle.count.value).toBe(0);
  });

  it("normalizes sparse stage records to the canonical null shape", () => {
    const draft = vehicleRecordToDraft({
      draft: {
        name: "Sparse clone",
        source: "clone",
        cloneSource: "Qabthah1",
        stages: [
          {
            index: 1,
            name: "Booster",
            finConfig: "X",
            finCount: 4,
            finLocation: "tail",
          },
        ],
      },
    });

    const stage = draft.stages[0]!;
    expect(stage.canardGeom).toBeNull();
    expect(stage.propulsion).toBeNull();
    expect(stage.massProperties).toBeNull();
    expect(stage.aerodynamics).toBeNull();
    expect(stage.thermal).toBeNull();
    expect(stage.length_m).toBeNull();
    expect(stage).not.toHaveProperty("separationTimeS");
  });

  it("rescues inconsistent clone records whose explicit lineage still says scratch", () => {
    const draft = vehicleRecordToDraft({
      draft: {
        name: "Catalog reference fixture",
        source: "clone",
        cloneSource: "Qabthah1",
        physicsLineage: {
          kind: "scratch",
          representativeId: null,
          recordedAt: "2026-06-29T00:00:00Z",
        },
      },
    });

    expect(draft.physicsLineage).toEqual({
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-29T00:00:00Z",
    });
  });

  it("preserves an operator/catalog wing even when it equals generated dimensions", () => {
    const frame = {
      lengthM: 1.2,
      diameterM: 0.155,
      finenessRatio: 1.2 / 0.155,
      wallThicknessMm: 17.7,
    };
    const wing = freshWingSet({
      length_m: frame.lengthM,
      diameter_m: frame.diameterM,
      finenessRatio: frame.finenessRatio,
      wallThicknessMm: frame.wallThicknessMm,
    });

    const draft = vehicleRecordToDraft({
      draft: {
        name: "Qabthah1 variant",
        source: "clone",
        cloneSource: "Qabthah1",
        frame: {
          ...frame,
          wingSet: wing,
        },
      },
    });

    expect(draft.frame?.wingSet).toEqual(wing);
    expect(draft.frame?.wingRemoved).toBeNull();
  });

  it("preserves a wing-removal tombstone and drops stale mixed geometry", () => {
    const draft = vehicleRecordToDraft({
      draft: {
        name: "Deleted catalog wing",
        source: "clone",
        cloneSource: "lrasm_lite",
        frame: {
          lengthM: 4.27,
          diameterM: 0.55,
          finenessRatio: 4.27 / 0.55,
          wallThicknessMm: 3,
          wingRemoved: true,
          wingSet: {
            count: 2,
            root_chord_m: 1,
            tip_chord_m: 0.5,
            span_m: 2.4,
            sweep_deg: 30,
            position_from_nose_m: 1.9,
            incidence_deg: 0,
          },
        },
      },
    });

    expect(draft.frame?.wingSet).toBeNull();
    expect(draft.frame?.wingRemoved).toBe(true);
  });
});
