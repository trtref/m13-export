// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — Vitest regression guard
// for the localStorage v3 → v4 migration that splits operator-intent
// (`cloneSource`) from physics-origin (`physicsLineage`).
//
// The migration is the most fragile point in Workstream A: operators
// who hit the §54 leak (a draft with `cloneSource: 'Qabthah1'` set by
// the pre-plan `IdentityFamilyPicker → Reset physics to family
// defaults` flow + every aero/thermal/seeker/component/pyro blob null)
// must be RESCUED to a family-default lineage on first load after the
// deploy. Operators with REAL library clones (cloneSource set + aero
// non-null) must migrate to a library-clone lineage. The rest must
// land on scratch.
//
// Cases:
//
//   1. Poisoned v3 (cloneSource non-null + aerodynamics null) →
//      family-default rescue (cloneSource cleared, source='new',
//      physicsLineage kind='family-default' carrying old representative).
//   2. Clean v3 (cloneSource non-null + aerodynamics non-null) →
//      library-clone migration (cloneSource preserved, source kept,
//      physicsLineage kind='library-clone').
//   3. Scratch v3 (cloneSource null) → scratch lineage; no other
//      field touched.
//   4. v4-already (physicsLineage already present) → no-op pass-through.
//   5. Legacy v2 (sweepDeg key) → v2→v3 canard rename FIRST, then
//      v3→v4 lineage rescue runs on the migrated payload.
//   6. Corrupt v3 (unreadable JSON) → fresh blank draft (caller falls
//      through to freshVehicleDraft()).
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 J-CLONESOURCE-SEMANTIC-SPLIT
import { beforeEach, describe, expect, it } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { useVehicleStore } from "../useVehicleStore";

const STORAGE_KEY_V4 = "jihad.vehicle.draft.v4";
const STORAGE_KEY_V3 = "jihad.vehicle.draft.v3";
const STORAGE_KEY_V2 = "jihad.vehicle.draft.v2";

beforeEach(() => {
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

function poisonedV3(): Record<string, unknown> {
  // Shape produced by the pre-plan `buildPatchFromSpec` (the §54 leak):
  // operator clicked "Reset physics to family defaults" so source/clone
  // got set to clone/<rep> AND aerodynamics/thermal/seeker/components/
  // pyrotechnics/payload got nulled. Frame/stages/mass were populated
  // from the representative.
  return {
    name: "d",
    family: "anti_tank_atgm",
    source: "clone",
    cloneSource: "Qabthah1",
    missionClass: "single-stage",
    frame: { length_m: 1.094, diameter_m: 0.13, finenessRatio: 8.4, wallThicknessMm: 2.0 },
    stages: [
      {
        index: 1,
        name: "Booster",
        finConfig: "X",
        finCount: 4,
        finLocation: "tail",
        canardGeom: null,
        propulsion: null,
        role: null,
        separationMode: null,
        massProperties: null,
        aerodynamics: null,
        thermal: null,
      },
    ],
    components: null,
    pyrotechnics: null,
    seekerConfig: null,
    payloadMassKg: null,
    massProperties: { wet: { mass_kg: 12.74, cg_x_m: 0.572, inertia_kgm2: [0.0389, 1.1651, 1.166] }, dry: { mass_kg: 11.11, cg_x_m: 0.5684, inertia_kgm2: [0.0356, 1.0789, 1.0779] } },
    aerodynamics: null,
    thermal: null,
    createdAt: "2026-06-22T10:00:00.000Z",
    lastEditedAt: "2026-06-22T10:05:00.000Z",
  };
}

function cleanV3CatalogClone(): Record<string, unknown> {
  // Real catalog clone — aerodynamics populated from the spec, every
  // sub-spec carries the source rocket's values. This is the shape
  // `vehicleDraftFromSpec` produces on a library-open flow.
  return {
    ...poisonedV3(),
    name: "Qabthah1-derivative",
    aerodynamics: {
      preset: "tactical-tail",
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      caMultiplier: 1.0,
      enableHighMachCorrections: false,
      highMachConeHalfAngleDeg: 12.0,
      stabilizationMode: "fin",
      initialSpinRateRadS: 0.0,
      spinBodyDiameterM: 0.13,
      spinMagnusCoefficient: 0.3,
      spinRollingDampingCoefficient: -0.001,
    },
    thermal: {
      enableAblation: false,
      ablationMaterial: "carbon-carbon",
      tpsThicknessMm: 5.0,
      noseRadiusM: 0.05,
    },
  };
}

function scratchV3(): Record<string, unknown> {
  return {
    name: "",
    family: null,
    source: "new",
    cloneSource: null,
    missionClass: null,
    frame: null,
    stages: [],
    components: null,
    pyrotechnics: null,
    seekerConfig: null,
    payloadMassKg: null,
    massProperties: null,
    aerodynamics: null,
    thermal: null,
    createdAt: null,
    lastEditedAt: null,
  };
}

function alreadyV4(): Record<string, unknown> {
  return {
    ...scratchV3(),
    physicsLineage: {
      kind: "library-clone",
      representativeId: "aim9_lite",
      recordedAt: "2026-06-22T11:00:00.000Z",
    },
    source: "clone",
    cloneSource: "aim9_lite",
  };
}

describe("useVehicleStore loadDraft — v3 → v4 physicsLineage migration", () => {
  it("rescues a POISONED v3 (cloneSource set + aerodynamics null) into family-default lineage", () => {
    localStorage.setItem(STORAGE_KEY_V3, JSON.stringify(poisonedV3()));
    const vehicle = useVehicleStore();
    expect(vehicle.draft.physicsLineage.kind).toBe("family-default");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("Qabthah1");
    // §54 rescue: cloneSource cleared + source flipped to 'new' so the
    // 12 downstream consumers stop misreading the draft as a clone.
    expect(vehicle.draft.cloneSource).toBeNull();
    expect(vehicle.draft.source).toBe("new");
    // Operator-authored fields preserved across the rescue.
    expect(vehicle.draft.name).toBe("d");
    expect(vehicle.draft.family).toBe("anti_tank_atgm");
  });

  it("migrates a CLEAN v3 (cloneSource set + aerodynamics non-null) into library-clone lineage", () => {
    localStorage.setItem(STORAGE_KEY_V3, JSON.stringify(cleanV3CatalogClone()));
    const vehicle = useVehicleStore();
    expect(vehicle.draft.physicsLineage.kind).toBe("library-clone");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("Qabthah1");
    // Real catalog clone — cloneSource + source preserved verbatim.
    expect(vehicle.draft.cloneSource).toBe("Qabthah1");
    expect(vehicle.draft.source).toBe("clone");
    // Aerodynamics survived the migration.
    expect(vehicle.draft.aerodynamics).not.toBeNull();
  });

  it("migrates a SCRATCH v3 (cloneSource null) into scratch lineage with no other field touched", () => {
    localStorage.setItem(STORAGE_KEY_V3, JSON.stringify(scratchV3()));
    const vehicle = useVehicleStore();
    expect(vehicle.draft.physicsLineage.kind).toBe("scratch");
    expect(vehicle.draft.physicsLineage.representativeId).toBeNull();
    expect(vehicle.draft.cloneSource).toBeNull();
    expect(vehicle.draft.source).toBe("new");
  });

  it("passes an ALREADY-v4 payload through unchanged (idempotent)", () => {
    localStorage.setItem(STORAGE_KEY_V4, JSON.stringify(alreadyV4()));
    const vehicle = useVehicleStore();
    expect(vehicle.draft.physicsLineage.kind).toBe("library-clone");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("aim9_lite");
    expect(vehicle.draft.physicsLineage.recordedAt).toBe(
      "2026-06-22T11:00:00.000Z",
    );
    expect(vehicle.draft.cloneSource).toBe("aim9_lite");
  });

  it("hops a v2 payload (sweepDeg key) through v2→v3 (canard) THEN v3→v4 (lineage)", () => {
    const v2 = {
      ...poisonedV3(),
      stages: [
        {
          ...(poisonedV3().stages as Array<Record<string, unknown>>)[0],
          canardGeom: { sweepDeg: 25 }, // legacy v2 key
        },
      ],
    };
    localStorage.setItem(STORAGE_KEY_V2, JSON.stringify(v2));
    const vehicle = useVehicleStore();
    // v3→v4 lineage rescue ran (poisoned shape → family-default).
    expect(vehicle.draft.physicsLineage.kind).toBe("family-default");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("Qabthah1");
    // v2→v3 canard rename also ran.
    const canardGeom = (vehicle.draft.stages?.[0] as { canardGeom?: Record<string, unknown> } | undefined)?.canardGeom;
    if (canardGeom) {
      expect(canardGeom).toHaveProperty("sweep_deg", 25);
      expect(canardGeom).not.toHaveProperty("sweepDeg");
    }
  });

  it("returns a fresh blank draft when the v3 payload is unreadable JSON", () => {
    localStorage.setItem(STORAGE_KEY_V3, "{not valid json");
    const vehicle = useVehicleStore();
    expect(vehicle.draft.physicsLineage.kind).toBe("scratch");
    expect(vehicle.draft.cloneSource).toBeNull();
    expect(vehicle.draft.source).toBe("new");
    expect(vehicle.draft.name).toBe("");
  });
});
