/**
 * Vitest unit suite for `useScenarioStore` — J-R7.34.8 Wave B.
 *
 * Ten contracts pinned (see SANDBOX_MODE_PLAN.md §9 J-R7.34.8):
 *
 *   1. `refresh()` calls `listScenarios` once and populates `list`.
 *   2. `save()` calls `createScenario` with the live drafts and
 *      appends the projected list entry up front.
 *   3. `open(id)` resets the sibling stores then `Object.assign`s the
 *      scenario drafts onto them.
 *   4. `duplicate(id)` calls create with name + " (copy)" suffix.
 *   5. `remove(id)` calls delete and filters the list.
 *   6. `removeAll()` deletes every list id and clears the local list.
 *   7. `update(id, patch)` calls update and replaces the list entry.
 *   8. `run(id)` forwards to `runScenario` and returns the response.
 *   9. Any API failure populates `error` and re-throws.
 *  10. `loading` is true while `refresh()` is mid-flight.
 *  11. `saving` is true while `save()` is mid-flight.
 *
 * The `@/api/scenarios` module is mocked end-to-end so each test
 * controls a single round-trip. The sibling stores
 * (`useVehicleStore`, `useSimulationScenarioStore`, `useGncStore`) are real so
 * test #3 verifies the rehydrate pattern at the same boundary the
 * production code crosses.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #14 Rule #16
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import * as scenariosApi from "@/api/scenarios";
import * as vehiclesApi from "@/api/vehicles";
import * as simulationScenariosApi from "@/api/simulationScenarios";
import { useScenarioStore } from "../useScenarioStore";
import { useVehicleStore } from "../useVehicleStore";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
// `useGncStore` is read indirectly inside `save()` (the store reads
// `gnc.draft` to assemble the payload) and mutated by `open()` via
// `applyScenarioToWizard`. The J-GNC-FP §13.1 migration test below holds a
// direct handle to assert the legacy `guidance.perPhase` is migrated to a
// program on load.
import { useGncStore } from "../useGncStore";
import { useWorkspaceStore } from "../useWorkspaceStore";
import { useDependenciesStore } from "../useDependenciesStore";
import {
  buildDefaultAerodynamics,
  buildDefaultThermal,
  freshVehicleDraft,
  makeFreshStage,
} from "@/types/vehicle";
import { freshLaunchModeSpec, freshSimulationScenarioDraft } from "@/types/simulationScenario";
import { freshGncDraft } from "@/types/gnc";
import type {
  Scenario,
  ScenarioListEntry,
  ScenarioRunResponse,
} from "@/types/scenario";

// ─────────────────────────────────────────────────────────────────────
// Module mocks — every `@/api/scenarios` export is a vi.fn() so each
// test seats the round-trip result it needs.
// ─────────────────────────────────────────────────────────────────────
vi.mock("@/api/scenarios", () => ({
  createScenario: vi.fn(),
  createScenarioFromCatalog: vi.fn(),
  listScenarios: vi.fn(),
  getScenario: vi.fn(),
  updateScenario: vi.fn(),
  deleteScenario: vi.fn(),
  runScenario: vi.fn(),
  loadTemplate: vi.fn(),
}));
vi.mock("@/api/vehicles", () => ({
  forkVehicle: vi.fn(),
  getVehicle: vi.fn(),
}));
vi.mock("@/api/simulationScenarios", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/simulationScenarios")>()),
  getSimulationScenario: vi.fn(),
}));

const mockedCreate = scenariosApi.createScenario as ReturnType<typeof vi.fn>;
const mockedCreateFromCatalog =
  scenariosApi.createScenarioFromCatalog as ReturnType<typeof vi.fn>;
const mockedList = scenariosApi.listScenarios as ReturnType<typeof vi.fn>;
const mockedGet = scenariosApi.getScenario as ReturnType<typeof vi.fn>;
const mockedUpdate = scenariosApi.updateScenario as ReturnType<typeof vi.fn>;
const mockedDelete = scenariosApi.deleteScenario as ReturnType<typeof vi.fn>;
const mockedRun = scenariosApi.runScenario as ReturnType<typeof vi.fn>;
const mockedForkVehicle = vehiclesApi.forkVehicle as ReturnType<typeof vi.fn>;
const mockedGetVehicle = vehiclesApi.getVehicle as ReturnType<typeof vi.fn>;
const mockedGetMission = simulationScenariosApi.getSimulationScenario as ReturnType<typeof vi.fn>;

// ─────────────────────────────────────────────────────────────────────
// Test fixtures
// ─────────────────────────────────────────────────────────────────────

function installLocalStorageShim(): void {
  const store = new Map<string, string>();
  const shim: Storage = {
    get length(): number {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k);
    },
    setItem: (k: string, v: string) => {
      store.set(k, String(v));
    },
  };

  (globalThis as any).localStorage = shim;
}

function makeScenario(overrides: Partial<Scenario> = {}): Scenario {
  return {
    id: "sc-001",
    name: "baseline",
    notes: "",
    createdAt: "2026-05-24T12:00:00Z",
    updatedAt: "2026-05-24T12:00:00Z",
    lastRunId: null,
    vehicleDraft: {
      ...freshVehicleDraft(),
      name: "Vehicle A",
      cloneSource: "Qabthah1",
    },
    missionDraft: freshSimulationScenarioDraft(),
    gncDraft: freshGncDraft(),
    ...overrides,
  };
}

function makeListEntry(
  overrides: Partial<ScenarioListEntry> = {},
): ScenarioListEntry {
  return {
    id: "sc-001",
    name: "baseline",
    notes: "",
    createdAt: "2026-05-24T12:00:00Z",
    updatedAt: "2026-05-24T12:00:00Z",
    lastRunId: null,
    vehicleName: "Qabthah1",
    family: null,
    missionClass: null,
    ...overrides,
  };
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle
// ─────────────────────────────────────────────────────────────────────

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  installLocalStorageShim();
  mockedCreate.mockReset();
  mockedCreateFromCatalog.mockReset();
  mockedList.mockReset();
  mockedGet.mockReset();
  mockedUpdate.mockReset();
  mockedDelete.mockReset();
  mockedRun.mockReset();
  mockedForkVehicle.mockReset();
  mockedGetVehicle.mockReset();
  mockedGetMission.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

describe("useScenarioStore — refresh", () => {
  it("test #1: calls listScenarios once and populates list", async () => {
    const entries = [makeListEntry({ id: "a" }), makeListEntry({ id: "b" })];
    mockedList.mockResolvedValue(entries);
    const store = useScenarioStore();
    expect(store.count).toBe(0);
    await store.refresh();
    expect(mockedList).toHaveBeenCalledTimes(1);
    expect(store.list).toHaveLength(2);
    expect(store.count).toBe(2);
    expect(store.error).toBeNull();
  });
});

describe("useScenarioStore — save", () => {
  it("test #2: createScenario receives the live drafts and result is appended", async () => {
    const created = makeScenario({ id: "new-001", name: "fresh" });
    mockedCreate.mockResolvedValue(created);

    // Seed the sibling stores with non-default content so the save
    // body reflects what the operator actually authored.
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Qabthah-edit";
    vehicle.draft.cloneSource = "Qabthah1";
    const mission = useSimulationScenarioStore();
    mission.draft.missionType = "ballistic";

    const store = useScenarioStore();
    const result = await store.save("fresh", "  trim me  ");
    expect(mockedCreate).toHaveBeenCalledTimes(1);
    const body = mockedCreate.mock.calls[0][0] as {
      name: string;
      notes: string;
      vehicleDraft: { name: string };
    };
    expect(body.name).toBe("fresh");
    expect(body.notes).toBe("trim me"); // trimmed
    expect(body.vehicleDraft.name).toBe("Qabthah-edit");
    expect(result.id).toBe("new-001");
    // List append — newest-first.
    expect(store.list).toHaveLength(1);
    expect(store.list[0].id).toBe("new-001");
    expect(store.list[0].vehicleName).toBe("Qabthah1"); // cloneSource preferred
    expect(store.saving).toBe(false);
  });

  it("persists the signed vehicle and mission identities with the draft snapshot", async () => {
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.serverId = "veh-signed";
    vehicle.signedAt = "2026-07-17T10:00:00Z";
    mission.serverId = "mis-signed";
    mission.signedAt = "2026-07-17T10:01:00Z";
    mockedCreate.mockResolvedValue(
      makeScenario({
        sourceVehicleId: "veh-signed",
        sourceMissionId: "mis-signed",
      }),
    );

    await useScenarioStore().save("signed chain");

    expect(mockedCreate).toHaveBeenCalledWith(
      expect.objectContaining({
        sourceVehicleId: "veh-signed",
        sourceMissionId: "mis-signed",
      }),
    );
  });

  it("catalog-customized save stays on the scenario endpoint, not vehicle fork", async () => {
    mockedCreate.mockResolvedValue(
      makeScenario({ id: "custom-saved", kind: "catalog-customized" }),
    );

    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-customized";
    store.currentScenarioMeta = {
      id: "cat-custom",
      name: "Editable catalog scenario",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: "agm88_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    await store.save("editable scenario", "");

    expect(mockedCreate).toHaveBeenCalledTimes(1);
    expect(mockedForkVehicle).not.toHaveBeenCalled();
  });
});

describe("useScenarioStore — saveVehicleVariant", () => {
  it("forks a catalog-derived physical draft without sending lineage fields in draftPatch", async () => {
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Live long-body edit";
    vehicle.draft.source = "clone";
    vehicle.draft.cloneSource = "agm88_lite";
    vehicle.draft.createdAt = "2026-06-10T01:00:00Z";
    vehicle.draft.lastEditedAt = "2026-06-10T02:00:00Z";
    // Simulate a stale pre-fix browser draft. A single-stage vehicle has no
    // physical stage transition, so the fork serializer must omit the key.
    vehicle.draft.stages = [makeFreshStage(1)];

    mockedForkVehicle.mockResolvedValue({
      id: "veh-variant",
      ownerActor: "alice",
      draft: {
        ...freshVehicleDraft(),
        name: "Saved physical variant",
        source: "clone",
        cloneSource: "agm88_lite",
      },
      version: 1,
      parentVehicleId: null,
      variantOfRocketId: "agm88_lite",
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    const store = useScenarioStore();
    store.currentScenarioId = "cat-custom";
    store.currentScenarioMode = "catalog-customized";
    store.currentScenarioMeta = {
      id: "cat-custom",
      name: "Editable catalog scenario",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: "agm88_lite",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    const record = await store.saveVehicleVariant("  Saved physical variant  ");

    expect(mockedForkVehicle).toHaveBeenCalledTimes(1);
    // J-CAT-FORK-COMMIT — an ALREADY-EDITABLE source (catalog-customized,
    // locked=false) keeps the operator's edits: no catalog re-seed.
    expect(mockedCreateFromCatalog).not.toHaveBeenCalled();
    const request = mockedForkVehicle.mock.calls[0][0] as {
      sourceType: string;
      rocketId: string;
      name: string;
      draftPatch: Record<string, unknown>;
    };
    expect(request.sourceType).toBe("catalog-rocket");
    expect(request.rocketId).toBe("agm88_lite");
    expect(request.name).toBe("Saved physical variant");
    expect(request.draftPatch.name).toBe("Live long-body edit");
    expect(request.draftPatch.source).toBeUndefined();
    expect(request.draftPatch.cloneSource).toBeUndefined();
    expect(request.draftPatch.physicsLineage).toBeUndefined();
    expect(request.draftPatch.createdAt).toBeUndefined();
    expect(request.draftPatch.lastEditedAt).toBeUndefined();
    expect(record.id).toBe("veh-variant");
    expect(vehicle.serverId).toBe("veh-variant");
    expect(vehicle.draft.cloneSource).toBe("agm88_lite");
    expect(store.currentScenarioId).toBeNull();
    expect(store.currentScenarioMode).toBeNull();
    expect(store.currentScenarioMeta).toBeNull();
  });

  // ───────────────────────────────────────────────────────────────────
  // J-CAT-FORK-COMMIT (2026-07-03) — fork #2 contract (the ONLY fork
  // entry left after the library-card / product-page direct fork was
  // removed). Forking OUT of a LOCKED catalog reference must:
  //
  //   1. re-seed ALL THREE drafts from the SERVER catalog projection
  //      (customize mode) — never from store-retention luck,
  //   2. fork the VehicleRecord for lineage (variant_of_rocket_id),
  //   3. detach the active workspace from catalog mode after the
  //      VehicleRecord exists. Catalog lineage remains internal provenance,
  //      not a UI mode or lock.
  // ───────────────────────────────────────────────────────────────────
  it("J-CAT-FORK-COMMIT: fork from a LOCKED catalog reference re-seeds the drafts from the catalog projection and stays editable", async () => {
    const customized = makeScenario({
      id: "sc-customized",
      name: "Qabthah1 variant",
      kind: "catalog-customized",
      sourceRocketId: "Qabthah1",
      locked: false,
      catalogCompleteness: { ok: true, gaps: [] },
      vehicleDraft: {
        ...freshVehicleDraft(),
        name: "Qabthah1 catalog projection",
        source: "clone",
        cloneSource: "Qabthah1",
        aerodynamics: buildDefaultAerodynamics("tactical-tail", 0.13),
        thermal: buildDefaultThermal(),
      },
      missionDraft: {
        ...freshSimulationScenarioDraft(),
        missionType: "ballistic",
        targetPose: {
          position_ned: [3500, 0, 0],
          velocity_ned: [0, 0, 0],
          acceleration_ned: [0, 0, 0],
          moving: false,
        },
      },
      gncDraft: {
        ...freshGncDraft(),
        // Real Qabthah1 customize-projection shape: catalog_scenarios puts
        // control_tuning on the flat wire bag. The fork loader must promote
        // the operator-facing altitude-hold fields without changing their
        // authored values (J-CAT-FORK-CONTROL-PARITY / Rule #31 L0).
        control: {
          backend: "pid-cascade",
          gains: { kp: 1.5, ki: 0.05, kd: 0.4 },
          params: {
            alt_hold_kp_per_qbar: 0.2,
            alt_hold_cmd_limit_rad: 0.087,
            alt_hold_direct_fin_output: true,
          },
        } as never,
      },
    });
    mockedCreateFromCatalog.mockResolvedValue(customized);
    mockedForkVehicle.mockResolvedValue({
      id: "veh-cat-fork",
      ownerActor: "alice",
      draft: {
        ...freshVehicleDraft(),
        name: "Qabthah1 variant",
        source: "clone",
        cloneSource: "Qabthah1",
        aerodynamics: buildDefaultAerodynamics("tactical-tail", 0.13),
        thermal: buildDefaultThermal(),
      },
      version: 1,
      parentVehicleId: null,
      variantOfRocketId: "Qabthah1",
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    // Pre-pollute the mission store with STALE content (pre-fix, a fork
    // silently carried whatever a previously-opened rocket left behind).
    const mission = useSimulationScenarioStore();
    mission.draft.missionType = null;

    const store = useScenarioStore();
    store.currentScenarioId = "sc-ref";
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "sc-ref",
      name: "Qabthah1 catalog reference",
      notes: "",
      createdAt: "2026-07-03T00:00:00Z",
      updatedAt: "2026-07-03T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    const record = await store.saveVehicleVariant("Qabthah1 variant");

    // 1. Server-side catalog projection requested in CUSTOMIZE mode.
    expect(mockedCreateFromCatalog).toHaveBeenCalledTimes(1);
    expect(mockedCreateFromCatalog).toHaveBeenCalledWith(
      "Qabthah1",
      "customize",
      "Qabthah1 variant",
    );
    // 2. The stale mission draft was REPLACED by the catalog projection.
    expect(mission.draft.missionType).toBe("ballistic");
    expect(mission.draft.targetPose?.position_ned).toEqual([3500, 0, 0]);
    // The GNC projection is normalized at the same boundary. Before the
    // fix, the flat bool stayed in control.params while GncControlCard read
    // control.altHold.directFinOutput ?? false, so forking visibly and
    // operationally disabled the catalog-authored direct-fin route.
    const gnc = useGncStore();
    expect(gnc.draft.control?.altHold).toMatchObject({
      kpPerQbar: 0.2,
      cmdLimitRad: 0.087,
      directFinOutput: true,
    });
    // 3. A locked catalog reference carries no operator-authored vehicle
    //    delta. The fork endpoint owns the physical seed, so the UI must not
    //    replay a second full catalog projection as a patch.
    expect(mockedForkVehicle).toHaveBeenCalledTimes(1);
    const request = mockedForkVehicle.mock.calls[0][0] as {
      sourceType: string;
      rocketId: string;
      name: string;
      draftPatch: Record<string, unknown>;
    };
    expect(request.sourceType).toBe("catalog-rocket");
    expect(request.rocketId).toBe("Qabthah1");
    expect(request.name).toBe("Qabthah1 variant");
    expect(request.draftPatch).toEqual({});
    expect(record.id).toBe("veh-cat-fork");
    expect(useVehicleStore().serverId).toBe("veh-cat-fork");
    expect(useVehicleStore().draft.aerodynamics).not.toBeNull();
    // 4. Scenario pointer CLEARED: after fork the operator owns a
    //    VehicleRecord, not a catalog mode. Nothing in the active UI should
    //    still say catalog or inherit catalog-reference locking.
    expect(store.currentScenarioId).toBeNull();
    expect(store.currentScenarioMode).toBeNull();
    expect(store.currentScenarioMeta).toBeNull();

    // The fork is editable: catalog true is the starting point, not a lock.
    gnc.update({
      control: {
        ...gnc.draft.control!,
        altHold: {
          ...gnc.draft.control!.altHold,
          directFinOutput: false,
        },
      },
    });
    expect(gnc.draft.control?.altHold?.directFinOutput).toBe(false);
  });

  it("J-CAT-SIGNED-LINEAGE: clone-to-edit after signing forks from the signed VehicleRecord, not the catalog rocket", async () => {
    const vehicle = useVehicleStore();
    vehicle.serverId = "veh-signed-fork";
    vehicle.signedAt = "2026-07-05T00:00:00Z";
    vehicle.signedHash = "deadbeef";
    vehicle.draft.name = "Qabthah1 signed fork";
    vehicle.draft.source = "clone";
    vehicle.draft.cloneSource = "Qabthah1";

    const store = useScenarioStore();
    store.currentScenarioId = "sc-customized";
    store.currentScenarioMode = "catalog-customized";
    store.currentScenarioMeta = {
      id: "sc-customized",
      name: "Qabthah1 catalog scenario",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    mockedForkVehicle.mockResolvedValue({
      id: "veh-editable-child",
      ownerActor: "alice",
      draft: {
        ...freshVehicleDraft(),
        name: "Qabthah1 editable child",
        source: "clone",
        cloneSource: "Qabthah1",
      },
      version: 1,
      parentVehicleId: "veh-signed-fork",
      variantOfRocketId: "Qabthah1",
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    const record = await store.saveVehicleVariant("Qabthah1 editable child");

    expect(mockedCreateFromCatalog).not.toHaveBeenCalled();
    expect(mockedForkVehicle).toHaveBeenCalledTimes(1);
    const request = mockedForkVehicle.mock.calls[0][0] as {
      sourceType: string;
      rocketId?: string | null;
      vehicleId?: string | null;
      name: string;
    };
    expect(request.sourceType).toBe("signed-vehicle");
    expect(request.vehicleId).toBe("veh-signed-fork");
    expect(request.rocketId).toBeUndefined();
    expect(record.parentVehicleId).toBe("veh-signed-fork");
    expect(useVehicleStore().serverId).toBe("veh-editable-child");
    expect(useVehicleStore().signedAt).toBeNull();
    expect(store.currentScenarioId).toBeNull();
    expect(store.currentScenarioMode).toBeNull();
    expect(store.currentScenarioMeta).toBeNull();
  });

  it("J-CAT-SIGNED-BINDING: signing a catalog fork rebinds the active pointer to the signed VehicleRecord", () => {
    const store = useScenarioStore();
    store.currentScenarioId = "sc-customized";
    store.currentScenarioMode = "catalog-customized";
    store.currentScenarioMeta = {
      id: "sc-customized",
      name: "Qabthah1 catalog scenario",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-customized",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: false,
      catalogCompleteness: {
        ok: false,
        gaps: ["missing-catalog-input: recommended_mission.launch.site"],
      },
    };

    store.bindCurrentScenarioToSignedVehicle("veh-signed-fork");

    expect(store.currentScenarioMode).toBe("user-saved");
    expect(store.currentScenarioMeta?.kind).toBe("user-saved");
    expect(store.currentScenarioMeta?.sourceVehicleId).toBe("veh-signed-fork");
    expect(store.currentScenarioMeta?.sourceRocketId).toBeNull();
    expect(store.currentScenarioMeta?.locked).toBe(false);
    expect(store.currentScenarioMeta?.catalogCompleteness).toBeNull();

    setActivePinia(createPinia());
    const restored = useScenarioStore();
    expect(restored.currentScenarioId).toBe("sc-customized");
    expect(restored.currentScenarioMeta?.sourceVehicleId).toBe(
      "veh-signed-fork",
    );
    expect(restored.currentScenarioMeta?.sourceRocketId).toBeNull();
  });

  it("J-CAT-DETACH-LEGACY: clears stale catalog mode once a VehicleRecord owns the workspace", () => {
    const store = useScenarioStore();
    store.currentScenarioId = "sc-stale-reference";
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "sc-stale-reference",
      name: "Qabthah1 stale catalog pointer",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    expect(store.detachCatalogPointerForVehicleRecord()).toBe(true);
    expect(store.currentScenarioId).toBeNull();
    expect(store.currentScenarioMode).toBeNull();
    expect(store.currentScenarioMeta).toBeNull();
  });

  it("J-CAT-FORK-SOLE-GATE: does NOT re-open a signed-but-not-forked vehicle (no fork ⇒ stays locked)", () => {
    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "sc-ref",
      name: "Qabthah1 catalog reference",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    // Signed + has a serverId + catalog provenance in the draft, but NO fork
    // lineage markers → the operator never forked.
    const vehicle = useVehicleStore();
    vehicle.signedAt = "2026-07-05T01:00:00Z";
    vehicle.serverId = "veh-signed-no-fork";
    vehicle.parentVehicleId = null;
    vehicle.variantOfRocketId = null;
    vehicle.draft.cloneSource = "Qabthah1";
    expect(vehicle.isForkWorkspace).toBe(false);

    expect(store.returnToActiveSignedVehicleForCatalog("Qabthah1")).toBe(false);
    // The catalog-reference lock is untouched — the chain stays locked.
    expect(store.currentScenarioMode).toBe("catalog-reference");
    expect(store.currentScenarioMeta?.locked).toBe(true);
  });

  it("J-CAT-FORK-SOLE-GATE: re-opens a signed FORK of the catalog rocket as the unlocked workspace", () => {
    const store = useScenarioStore();
    store.currentScenarioMode = "catalog-reference";
    store.currentScenarioMeta = {
      id: "sc-ref",
      name: "Qabthah1 catalog reference",
      notes: "",
      createdAt: "2026-07-05T00:00:00Z",
      updatedAt: "2026-07-05T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: true, gaps: [] },
    };

    const vehicle = useVehicleStore();
    vehicle.signedAt = "2026-07-05T01:00:00Z";
    vehicle.serverId = "veh-signed-fork";
    vehicle.variantOfRocketId = "Qabthah1"; // explicit catalog fork
    vehicle.draft.cloneSource = "Qabthah1";
    expect(vehicle.isForkWorkspace).toBe(true);

    expect(store.returnToActiveSignedVehicleForCatalog("Qabthah1")).toBe(true);
    // The signed fork owns the workspace, unlocked.
    expect(store.currentScenarioMode).toBe("user-saved");
    expect(store.currentScenarioMeta?.sourceVehicleId).toBe("veh-signed-fork");
    expect(store.currentScenarioMeta?.locked).toBe(false);
  });

  it("J-WORKSPACE-LIFECYCLE — re-anchors the dirty baseline so a freshly-forked vehicle reads CLEAN", async () => {
    const workspace = useWorkspaceStore();
    expect(workspace.isDirty).toBe(false);

    const vehicle = useVehicleStore();
    vehicle.draft.name = "edited before fork";
    vehicle.draft.cloneSource = "agm88_lite";
    expect(workspace.isDirty).toBe(true);

    mockedForkVehicle.mockResolvedValue({
      id: "veh-forked",
      ownerActor: "alice",
      draft: {
        ...freshVehicleDraft(),
        name: "Forked variant",
        source: "clone",
        cloneSource: "agm88_lite",
      },
      version: 1,
      parentVehicleId: null,
      variantOfRocketId: "agm88_lite",
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      signedManifest: null,
    });

    const store = useScenarioStore();
    await store.saveVehicleVariant("Forked variant");

    // The fork is the new clean starting point — the guard must NOT fire.
    expect(useVehicleStore().draft.name).toBe("Forked variant");
    expect(workspace.isDirty).toBe(false);
  });

  it("fails before the API call when no catalog or signed source exists", async () => {
    const store = useScenarioStore();

    await expect(store.saveVehicleVariant("orphan variant")).rejects.toThrow(
      "Vehicle variant save requires a catalog rocket or signed vehicle source",
    );

    expect(mockedForkVehicle).not.toHaveBeenCalled();
    expect(store.error).toContain("Vehicle variant save requires");
  });
});

describe("useScenarioStore — open (rehydrate sibling stores)", () => {
  it("restores signed identities and the vehicle→mission dependency approvals atomically", async () => {
    const vehicleDraft = {
      ...freshVehicleDraft(),
      name: "Signed Qabthah1",
    };
    const missionDraft = {
      ...freshSimulationScenarioDraft(),
      vehicleId: "veh-signed",
    };
    mockedGet.mockResolvedValue(
      makeScenario({
        id: "sc-signed-chain",
        sourceVehicleId: "veh-signed",
        sourceMissionId: "mis-signed",
        vehicleDraft,
        missionDraft,
      }),
    );
    mockedGetVehicle.mockResolvedValue({
      id: "veh-signed",
      ownerActor: "operator",
      draft: vehicleDraft,
      version: 3,
      parentVehicleId: null,
      variantOfRocketId: "Qabthah1",
      signedAt: "2026-07-17T10:00:00Z",
      signedBy: "operator",
      signedHash: "vehicle-signed-hash",
      signedHashAlgorithmVersion: 2,
      signedManifest: {},
    });
    mockedGetMission.mockResolvedValue({
      id: "mis-signed",
      ownerActor: "operator",
      draft: missionDraft,
      version: 4,
      signedAt: "2026-07-17T10:01:00Z",
      signedBy: "operator",
      signedHash: "mission-signed-hash",
      signedHashAlgorithmVersion: 2,
      signedManifest: {},
      lockedAt: null,
      lockedBy: null,
      lockHash: null,
      lockSignature: null,
      lockedSelection: null,
    });

    await useScenarioStore().open("sc-signed-chain");

    expect(useVehicleStore().serverId).toBe("veh-signed");
    expect(useSimulationScenarioStore().serverId).toBe("mis-signed");
    const deps = useDependenciesStore();
    expect(deps.get("vehicle").status).toBe("approved");
    expect(deps.get("mission").status).toBe("approved");
    expect(deps.isAccessible("gnc")).toBe(true);
  });

  it("test #3: resets siblings then Object.assigns the scenario drafts", async () => {
    const sc = makeScenario({
      id: "sc-open",
      vehicleDraft: {
        ...freshVehicleDraft(),
        name: "Loaded vehicle",
        cloneSource: "aim9_lite",
      },
      missionDraft: {
        ...freshSimulationScenarioDraft(),
        missionType: "ballistic",
        // Mixed-case sub-specs: snake `lat_deg` / `alt_m` + camel `siteName`,
        // and the air-launch `carrier_altitude_m`. These exercise the
        // J-R7.59.9 scenario-open contract (the store must NOT drop or re-case
        // the snake fields the run-wire reads).
        launchSite: {
          country: "US",
          siteName: "Pad-A",
          lat_deg: 28.6,
          lon_deg: -80.6,
          alt_m: 5,
        },
        launchMode: {
          ...freshLaunchModeSpec(),
          mode: "air",
          carrier_altitude_m: 9000,
        },
      },
      gncDraft: {
        ...freshGncDraft(),
      },
    });
    mockedGet.mockResolvedValue(sc);

    // Pre-pollute the sibling stores so we can prove the open() path
    // actually mutates them.
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.draft.name = "pre-existing";
    mission.draft.missionType = null;

    const store = useScenarioStore();
    const returned = await store.open("sc-open");
    expect(mockedGet).toHaveBeenCalledWith("sc-open");
    expect(returned.id).toBe("sc-open");
    expect(vehicle.draft.name).toBe("Loaded vehicle");
    expect(vehicle.draft.cloneSource).toBe("aim9_lite");
    expect(mission.draft.missionType).toBe("ballistic");
    // Nested mixed-case draft fields survive the Object.assign rehydrate
    // verbatim — the TS half of the J-R7.59.9 scenario-open fix (the Python
    // serialization half is pinned in test_scenarios.py::
    // test_mixed_case_draft_fields_round_trip_for_frontend). A regression that
    // deep-merges or re-cases keys here would silently lose pad coordinates.
    expect(mission.draft.launchSite?.lat_deg).toBe(28.6);
    expect(mission.draft.launchSite?.alt_m).toBe(5);
    expect(mission.draft.launchSite?.siteName).toBe("Pad-A");
    expect(mission.draft.launchMode?.carrier_altitude_m).toBe(9000);
  });

  it("Rule #115: repairs stale launcher and target pairs at scenario hydration", async () => {
    const sc = makeScenario({
      id: "sc-stale-discriminators",
      missionDraft: {
        ...freshSimulationScenarioDraft(),
        launchMode: {
          ...freshLaunchModeSpec(),
          launcher_type: "free_body",
          launcher_config: {
            rail_length_m: 7,
            bore_diameter_m: 0.15,
            tube_friction_coefficient: 0.2,
            erection_time_s: 5,
          },
        } as never,
        targetType: "moving",
        target: {
          type: "stationary",
          lat_deg: 15.3,
          lon_deg: 44.2,
          alt_m: 0,
          facility: "stale aim point",
          radius_m: 5,
          cep_m: 5,
          tot_s: null,
        } as never,
      },
    });
    mockedGet.mockResolvedValue(sc);

    const mission = useSimulationScenarioStore();
    const store = useScenarioStore();
    await store.open("sc-stale-discriminators");

    expect(mission.draft.launchMode?.launcher_type).toBe("free_body");
    expect(mission.draft.launchMode).not.toHaveProperty("launcher_config");
    expect(mission.draft.targetType).toBe("moving");
    expect(mission.draft.target).toBeNull();
  });

  it("applies the ECEF system default to a scenario with no catalog-authored frame", async () => {
    const missionDraft = {
      ...freshSimulationScenarioDraft(),
      missionType: "ballistic" as const,
    } as Partial<ReturnType<typeof freshSimulationScenarioDraft>>;
    delete missionDraft.integrationFrame;
    mockedGet.mockResolvedValue(
      makeScenario({
        id: "sc-system-earth-default",
        missionDraft: missionDraft as never,
      }),
    );

    const mission = useSimulationScenarioStore();
    mission.draft.integrationFrame = "flat_ned";
    await useScenarioStore().open("sc-system-earth-default");

    expect(mission.draft.integrationFrame).toBe("ecef");
  });

  it("J-CAT-GEODETIC-SEED-DATUM — keeps map coordinates but restores the authored relative target altitude", async () => {
    const sc = makeScenario({
      id: "sc-catalog-long-range",
      missionDraft: {
        ...freshSimulationScenarioDraft(),
        missionType: "ballistic",
        targetType: "stationary",
        launchSite: {
          siteName: "BL5",
          country: "YE",
          lat_deg: 16.457392,
          lon_deg: 44.115439,
          alt_m: 1_807,
        },
        target: {
          type: "stationary",
          lat_deg: 21.5453,
          lon_deg: 44.1154,
          // WGS84 display seed for the long-range legacy NED point. This is
          // not the operator-authored MSL altitude and exceeds the typed
          // StationaryTargetSpec envelope.
          alt_m: 28_679.112,
          facility: "BL5T1",
          radius_m: 100,
          cep_m: 0,
          tot_s: null,
        },
        // Scenario-only legacy firing-frame authority. It is intentionally
        // stripped before SimulationScenarioDraft persistence after its datum is used.
        targetRelative: {
          range_m: 565_000.014,
          cross_m: 0,
          altitude_m: -1_767,
        },
      } as never,
    });
    mockedGet.mockResolvedValue(sc);

    await useScenarioStore().open("sc-catalog-long-range");

    const target = useSimulationScenarioStore().draft.target;
    expect(target?.type).toBe("stationary");
    if (target?.type !== "stationary") {
      throw new Error("expected stationary target");
    }
    expect(target.lat_deg).toBeCloseTo(21.5453, 6);
    expect(target.lon_deg).toBeCloseTo(44.1154, 6);
    expect(target.alt_m).toBe(40);
    expect(
      (useSimulationScenarioStore().draft as unknown as Record<string, unknown>)
        .targetRelative,
    ).toBeUndefined();
  });

  it("J-WORKSPACE-LIFECYCLE — re-anchors the dirty baseline so an opened scenario reads CLEAN (no spurious 'Unsaved changes' guard)", async () => {
    const sc = makeScenario({
      id: "sc-clean",
      vehicleDraft: {
        ...freshVehicleDraft(),
        name: "Opened from library",
        cloneSource: "Qabthah1",
      },
    });
    mockedGet.mockResolvedValue(sc);

    // Anchor a clean (blank) baseline first, exactly like the app boot.
    const workspace = useWorkspaceStore();
    expect(workspace.isDirty).toBe(false);

    const store = useScenarioStore();
    await store.open("sc-clean");

    // The drafts now hold the loaded rocket, but loading is a NEW clean
    // starting point — NOT unsaved authoring work — so the guard must NOT fire.
    expect(useVehicleStore().draft.name).toBe("Opened from library");
    expect(workspace.isDirty).toBe(false);
  });

  it("J-CAT-SIGN-422 — strips the catalogScenarioMode marker from vehicle.draft so POST /api/vehicles does not 422 at the sign gate", async () => {
    const sc = makeScenario({
      id: "sc-catalog-ref",
      vehicleDraft: {
        ...freshVehicleDraft(),
        name: "Qabthah1",
        // Backend stamps this UI-only marker on a catalog scenario's
        // vehicleDraft (catalog_scenarios.py::_vehicle_draft). It is NOT a
        // VehicleDraft field; leaking it makes the sign-gate POST 422.
        catalogScenarioMode: "reference",
      } as never,
    });
    mockedGet.mockResolvedValue(sc);

    const vehicle = useVehicleStore();
    const store = useScenarioStore();
    await store.open("sc-catalog-ref");

    expect(vehicle.draft.name).toBe("Qabthah1");
    expect(
      (vehicle.draft as Record<string, unknown>).catalogScenarioMode,
    ).toBeUndefined();
  });

  it("J-GNC-FP §13.1 — migrates a saved gncDraft.guidance.perPhase into a program, not silently loaded", async () => {
    const sc = makeScenario({
      id: "sc-legacy-gnc",
      gncDraft: {
        ...freshGncDraft(),
        // Legacy boost/coast/terminal schedule persisted before J-GNC-FP.
        guidance: {
          perPhase: {
            boost: "pitch-program",
            coast: "passthrough",
            terminal: "pn",
          },
          pnGain: 4,
        } as never,
      },
    });
    mockedGet.mockResolvedValue(sc);

    const gnc = useGncStore();
    const store = useScenarioStore();
    await store.open("sc-legacy-gnc");

    const guidance = gnc.draft.guidance as Record<string, unknown> | null;
    // The legacy field is GONE (no silent parallel decision path) ...
    expect(guidance && "perPhase" in guidance).toBe(false);
    // ... replaced by an explicit, ordered guidance program.
    expect((guidance as { program?: unknown[] }).program).toEqual([
      { lawId: "pitch-program", guard: "burnout", guardValue: null },
      { lawId: "passthrough", guard: "flight_phase_reached", guardValue: 11 },
      { lawId: "pn", guard: "manual", guardValue: null },
    ]);
  });

  it("J-GNC-SENSOR-DENSIFY — densifies a partial gncDraft.sensors on open (Qabthah1 imu-only noise)", async () => {
    const sc = makeScenario({
      id: "sc-partial-sensors",
      gncDraft: {
        ...freshGncDraft(),
        // The exact partial shape a catalog reference projects when its
        // YAML authored only `noise_multipliers: { imu: 1.0 }` — before the
        // fix this reached the wire verbatim and 422'd `/api/gnc/compare`.
        sensors: {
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
        } as never,
      },
    });
    mockedGet.mockResolvedValue(sc);

    const gnc = useGncStore();
    const store = useScenarioStore();
    await store.open("sc-partial-sensors");

    const sensors = gnc.draft.sensors as {
      noiseMultipliers: Record<string, number>;
      perPhase: Record<string, Record<string, boolean>>;
      baro?: { chipRef?: string | null } | null;
      mag?: { chipRef?: string | null } | null;
      gps?: { chipRef?: string | null } | null;
    } | null;
    expect(sensors).not.toBeNull();
    // Every canonical kind present in the noise map — the run-wire is valid.
    expect(Object.keys(sensors!.noiseMultipliers).sort()).toEqual(
      ["baro", "gps", "imu", "mag"].sort(),
    );
    expect(sensors!.noiseMultipliers.gps).toBeCloseTo(1.0, 6);
    expect(sensors!.baro?.chipRef).toBe("bmp388");
    expect(sensors!.mag?.chipRef).toBe("bmm150");
    expect(sensors!.gps?.chipRef).toBe("ublox-zed-f9p");
    // Every phase row complete.
    for (const phase of ["boost", "coast", "terminal"]) {
      expect(Object.keys(sensors!.perPhase[phase]).sort()).toEqual(
        ["baro", "gps", "imu", "mag"].sort(),
      );
    }
  });
});

describe("useScenarioStore — createFromCatalog mode gate", () => {
  it("calls backend from-catalog endpoint, rehydrates drafts, and records locked reference meta", async () => {
    const sc = makeScenario({
      id: "cat-ref",
      name: "AGM reference",
      kind: "catalog-reference",
      sourceRocketId: "agm88_lite",
      locked: true,
      catalogCompleteness: {
        ok: false,
        gaps: ["recommended_gnc.status is partial"],
      },
      vehicleDraft: {
        ...freshVehicleDraft(),
        name: "AGM-88 Lite",
        source: "clone",
        cloneSource: "agm88_lite",
      },
    });
    mockedCreateFromCatalog.mockResolvedValue(sc);

    const store = useScenarioStore();
    const vehicle = useVehicleStore();
    const result = await store.createFromCatalog(
      "agm88_lite",
      "reference",
      "AGM reference",
    );

    expect(mockedCreateFromCatalog).toHaveBeenCalledWith(
      "agm88_lite",
      "reference",
      "AGM reference",
    );
    expect(result.id).toBe("cat-ref");
    expect(vehicle.draft.cloneSource).toBe("agm88_lite");
    expect(vehicle.draft.physicsLineage.kind).toBe("library-clone");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("agm88_lite");
    expect(store.currentScenarioId).toBe("cat-ref");
    expect(store.currentScenarioMode).toBe("catalog-reference");
    expect(store.currentScenarioMeta?.locked).toBe(true);
    expect(store.currentScenarioMeta?.sourceRocketId).toBe("agm88_lite");
    expect(store.currentScenarioMeta?.catalogCompleteness?.gaps).toEqual([
      "recommended_gnc.status is partial",
    ]);
    expect(store.list[0].kind).toBe("catalog-reference");
    expect(store.list[0].locked).toBe(true);
  });

  it("legacy catalog-reference drafts without physicsLineage still hydrate as library-clone for catalog data panels", async () => {
    // Pre-J-CLONESOURCE-SEMANTIC-SPLIT snapshots stored a partial draft
    // without `physicsLineage`. The store must still hydrate these as
    // library-clone for the catalog-data panels. We cast through
    // `unknown` because the field is intentionally absent here (legacy
    // on-disk shape).
    const sc = makeScenario({
      id: "cat-ref",
      name: "Qabthah reference",
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      locked: true,
      vehicleDraft: {
        name: "Qabthah1",
        source: "clone",
        cloneSource: "Qabthah1",
        family: "anti_tank_atgm",
        missionClass: "single-stage",
        stages: [],
      } as unknown as Scenario["vehicleDraft"],
    });
    mockedCreateFromCatalog.mockResolvedValue(sc);

    const store = useScenarioStore();
    const vehicle = useVehicleStore();
    await store.createFromCatalog("Qabthah1", "reference", "Qabthah reference");

    expect(vehicle.draft.cloneSource).toBe("Qabthah1");
    expect(vehicle.draft.physicsLineage.kind).toBe("library-clone");
    expect(vehicle.draft.physicsLineage.representativeId).toBe("Qabthah1");
    expect(store.currentScenarioMode).toBe("catalog-reference");
    expect(store.currentScenarioMeta?.locked).toBe(true);
  });

  it("J-CAT-LOCK-PERSIST — a locked catalog reference survives a page refresh", async () => {
    const sc = makeScenario({
      id: "cat-ref",
      kind: "catalog-reference",
      sourceRocketId: "agm88_lite",
      locked: true,
    });
    mockedCreateFromCatalog.mockResolvedValue(sc);

    const store = useScenarioStore();
    await store.createFromCatalog("agm88_lite", "reference", "AGM reference");
    expect(store.currentScenarioMode).toBe("catalog-reference");

    // Simulate a page refresh: a fresh Pinia drops in-memory state, but the
    // SAME localStorage shim persists — the new store must rehydrate the lock.
    setActivePinia(createPinia());
    const restored = useScenarioStore();
    expect(restored.currentScenarioId).toBe("cat-ref");
    expect(restored.currentScenarioMode).toBe("catalog-reference");
    expect(restored.currentScenarioMeta?.locked).toBe(true);
  });

  it("J-CAT-LOCK-PERSIST — clearCurrentScenario wipes the persisted pointer", async () => {
    const sc = makeScenario({
      id: "cat-ref",
      kind: "catalog-reference",
      locked: true,
    });
    mockedCreateFromCatalog.mockResolvedValue(sc);
    const store = useScenarioStore();
    await store.createFromCatalog("agm88_lite", "reference");
    store.clearCurrentScenario();

    setActivePinia(createPinia());
    const restored = useScenarioStore();
    expect(restored.currentScenarioId).toBeNull();
    expect(restored.currentScenarioMode).toBeNull();
  });

  it("customize mode opens an editable catalog-customized scenario", async () => {
    mockedCreateFromCatalog.mockResolvedValue(
      makeScenario({
        id: "cat-custom",
        kind: "catalog-customized",
        sourceRocketId: "agm88_lite",
        locked: false,
      }),
    );

    const store = useScenarioStore();
    await store.createFromCatalog("agm88_lite", "customize");

    expect(mockedCreateFromCatalog).toHaveBeenCalledWith(
      "agm88_lite",
      "customize",
      undefined,
    );
    expect(store.currentScenarioMode).toBe("catalog-customized");
    expect(store.currentScenarioMeta?.locked).toBe(false);
  });

  it("surfaces structured backend errors from catalog mode creation", async () => {
    mockedCreateFromCatalog.mockRejectedValue({
      response: {
        data: {
          detail: {
            reason: "rocket_not_found",
            id: "missing_rocket",
          },
        },
      },
    });

    const store = useScenarioStore();
    await expect(
      store.createFromCatalog("missing_rocket", "reference"),
    ).rejects.toBeDefined();
    expect(store.error).toBe("rocket_not_found: missing_rocket");
  });
});

describe("useScenarioStore — duplicate", () => {
  it('test #4: creates a copy whose name has " (copy)" appended', async () => {
    const src = makeScenario({ id: "src", name: "Original" });
    const copy = makeScenario({ id: "copy", name: "Original (copy)" });
    mockedGet.mockResolvedValue(src);
    mockedCreate.mockResolvedValue(copy);

    const store = useScenarioStore();
    const result = await store.duplicate("src");
    expect(mockedGet).toHaveBeenCalledWith("src");
    expect(mockedCreate).toHaveBeenCalledTimes(1);
    const body = mockedCreate.mock.calls[0][0] as { name: string };
    expect(body.name).toBe("Original (copy)");
    expect(result.id).toBe("copy");
    expect(store.list).toHaveLength(1);
    expect(store.list[0].name).toBe("Original (copy)");
  });

  it("deep-clones the source drafts so later edits on the copy don't bleed back", async () => {
    const src = makeScenario({
      id: "src",
      vehicleDraft: { ...freshVehicleDraft(), name: "src-name" },
    });
    let capturedBody: { vehicleDraft: { name: string } } | undefined;
    mockedGet.mockResolvedValue(src);
    mockedCreate.mockImplementation(async (body) => {
      capturedBody = body as { vehicleDraft: { name: string } };
      return makeScenario({ id: "copy", name: "src-name (copy)" });
    });
    const store = useScenarioStore();
    await store.duplicate("src");
    // Mutate the captured body's draft — must not affect src.vehicleDraft.
    expect(capturedBody).toBeDefined();
    capturedBody!.vehicleDraft.name = "mutated-after-clone";
    expect(src.vehicleDraft.name).toBe("src-name");
  });
});

describe("useScenarioStore — remove", () => {
  it("test #5: calls deleteScenario and filters the local list", async () => {
    mockedList.mockResolvedValue([
      makeListEntry({ id: "a" }),
      makeListEntry({ id: "b" }),
      makeListEntry({ id: "c" }),
    ]);
    mockedDelete.mockResolvedValue(undefined);

    const store = useScenarioStore();
    await store.refresh();
    expect(store.count).toBe(3);
    await store.remove("b");
    expect(mockedDelete).toHaveBeenCalledWith("b");
    expect(store.list.map((s) => s.id)).toEqual(["a", "c"]);
  });

  it("removeAll deletes every scenario in the current list", async () => {
    mockedList.mockResolvedValue([
      makeListEntry({ id: "a" }),
      makeListEntry({ id: "b" }),
      makeListEntry({ id: "c" }),
    ]);
    mockedDelete.mockResolvedValue(undefined);

    const store = useScenarioStore();
    await store.refresh();
    store.currentScenarioId = "b";
    const deleted = await store.removeAll();

    expect(deleted).toBe(3);
    expect(mockedDelete).toHaveBeenCalledTimes(3);
    expect(mockedDelete).toHaveBeenCalledWith("a");
    expect(mockedDelete).toHaveBeenCalledWith("b");
    expect(mockedDelete).toHaveBeenCalledWith("c");
    expect(store.list).toEqual([]);
    expect(store.currentScenarioId).toBeNull();
  });
});

describe("useScenarioStore — update", () => {
  it("test #6: calls updateScenario and replaces the list entry", async () => {
    mockedList.mockResolvedValue([
      makeListEntry({ id: "a", name: "old name" }),
    ]);
    mockedUpdate.mockResolvedValue(
      makeScenario({
        id: "a",
        name: "new name",
        updatedAt: "2026-05-24T13:00:00Z",
      }),
    );

    const store = useScenarioStore();
    await store.refresh();
    const result = await store.update("a", { name: "new name" });
    expect(mockedUpdate).toHaveBeenCalledWith("a", { name: "new name" });
    expect(result.name).toBe("new name");
    expect(store.list[0].name).toBe("new name");
    expect(store.list[0].updatedAt).toBe("2026-05-24T13:00:00Z");
  });

  it("inserts the entry up front if the id is unknown locally", async () => {
    mockedUpdate.mockResolvedValue(
      makeScenario({ id: "unknown", name: "fresh" }),
    );
    const store = useScenarioStore();
    const r = await store.update("unknown", {});
    expect(r.name).toBe("fresh");
    expect(store.list).toHaveLength(1);
    expect(store.list[0].id).toBe("unknown");
  });
});

describe("useScenarioStore — run", () => {
  it("test #7: forwards to runScenario and returns the response", async () => {
    const resp: ScenarioRunResponse = {
      scenarioId: "sc-run",
      status: "dispatched",
      deferredTo: null,
      runId: "run-sc-run",
      runResponse: {
        preset: "Qabthah1",
        duration: 1,
        steps: 0,
        final_time: 1,
        max_altitude: 0,
        flight_phase_final: 5,
        history: [],
      },
    };
    mockedRun.mockResolvedValue(resp);
    const store = useScenarioStore();
    const result = await store.run("sc-run");
    expect(mockedRun).toHaveBeenCalledWith("sc-run", {});
    expect(result.scenarioId).toBe("sc-run");
    expect(result.runId).toBe("run-sc-run");
    expect(result.runResponse?.preset).toBe("Qabthah1");
  });

  it("forwards a non-default ECEF gravity law without persisting it", async () => {
    mockedRun.mockResolvedValue({
      scenarioId: "sc-run",
      status: "dispatched",
    });
    const store = useScenarioStore();
    await store.run("sc-run", {
      roundEarthGravityModel: "wgs84_j2",
    });
    expect(mockedRun).toHaveBeenCalledWith("sc-run", {
      roundEarthGravityModel: "wgs84_j2",
    });
  });
});

describe("useScenarioStore — error handling", () => {
  it("test #8: API failure populates error and re-throws", async () => {
    mockedList.mockRejectedValue(new Error("network down"));
    const store = useScenarioStore();
    await expect(store.refresh()).rejects.toThrow("network down");
    expect(store.error).toBe("network down");
    expect(store.list).toHaveLength(0);
  });

  it("extracts FastAPI 422 detail string when present", async () => {
    mockedCreate.mockRejectedValue({
      response: { data: { detail: "name must be non-empty" } },
    });
    const store = useScenarioStore();
    await expect(store.save("", "")).rejects.toBeDefined();
    expect(store.error).toBe("name must be non-empty");
  });

  it("extracts FastAPI 422 array detail (first field error)", async () => {
    mockedCreate.mockRejectedValue({
      response: {
        data: {
          detail: [
            { loc: ["body", "name"], msg: "too long", type: "value_error" },
          ],
        },
      },
    });
    const store = useScenarioStore();
    await expect(store.save("x", "")).rejects.toBeDefined();
    expect(store.error).toBe("name: too long");
  });
});

describe("useScenarioStore — loading + saving flags", () => {
  it("test #9: loading flips true → false across refresh()", async () => {
    let resolve!: (v: ScenarioListEntry[]) => void;
    const pending = new Promise<ScenarioListEntry[]>((r) => {
      resolve = r;
    });
    mockedList.mockReturnValue(pending);
    const store = useScenarioStore();
    expect(store.loading).toBe(false);
    const p = store.refresh();
    expect(store.loading).toBe(true);
    resolve([]);
    await p;
    expect(store.loading).toBe(false);
  });

  it("test #10: saving flips true → false across save()", async () => {
    let resolve!: (v: Scenario) => void;
    const pending = new Promise<Scenario>((r) => {
      resolve = r;
    });
    mockedCreate.mockReturnValue(pending);
    const store = useScenarioStore();
    expect(store.saving).toBe(false);
    const p = store.save("x", "");
    expect(store.saving).toBe(true);
    resolve(makeScenario({ id: "x" }));
    await p;
    expect(store.saving).toBe(false);
  });
});

// ─────────────────────────────────────────────────────────────────────
// J-R7.34.SIM-DRAFT-PERSIST — "Finding #4" closure tests (2026-06-04)
//
// Stage 4 sim authoring (`config` + `runOverrides`) must round-trip
// through scenario save/load. Pre-fix the scenario triplet didn't carry
// simDraft, so saving lost everything Stage 4 authored. The tests below
// pin:
//   1. save() captures useSimStore.draft into ScenarioCreate.simDraft
//      with verdict / charts / map / cinema / timestamps zeroed (Rule
//      #36 — the saved scenario is a re-runnable spec, not a snapshot
//      of one operator's screen state).
//   2. open() restores the saved simDraft into useSimStore.draft, with
//      verdict cleared (Rule #36 — the verdict belongs to the run that
//      produced it, not the scenario that defined it).
//   3. duplicate() deep-clones the simDraft so a later edit on the
//      copy does not retroactively mutate the source.
//   4. Backward compat — scenarios with simDraft=null open without
//      mutating useSimStore.draft (Rule #20 bit-exact pre-fix).
//
// @req SR-DSN-SCENARIO-PERSIST-006 Rule #36 Rule #41 Rule #20 Rule #29
// ─────────────────────────────────────────────────────────────────────

import { useSimStore } from "../useSimStore";
import { freshSimDraft, type SimDraft } from "@/types/sim";

describe("useScenarioStore — Stage 4 simDraft round-trip (J-R7.34.SIM-DRAFT-PERSIST)", () => {
  function _sampleConfig(): NonNullable<SimDraft["config"]> {
    return {
      preset: "baseline",
      integrator: "rk4",
      dt_s: 0.005,
      end_time_s: 60.0,
      monteCarloCount: 200,
      seed: 42,
      injectNoise: true,
      mcDispersions: {
        windSigmaMps: 3.5,
        launchPitchSigmaDeg: 0.5,
        launchHeadingSigmaDeg: 1.0,
        massSigmaPct: 2.0,
        cgSigmaM: 0.01,
        aeroDragPct: 5.0,
      },
    };
  }

  function _sampleOverrides(): NonNullable<SimDraft["runOverrides"]> {
    return {
      gLoadMax: 25.0,
      successRadiusM: 3.0,
      successTofS: 120.0,
      strictPhysicsCheck: true,
    };
  }

  it("save() captures useSimStore.draft into ScenarioCreate.simDraft", async () => {
    // Seed the sim store with Stage 4 authoring.
    const sim = useSimStore();
    sim.update({
      config: _sampleConfig(),
      runOverrides: _sampleOverrides(),
    });

    mockedCreate.mockResolvedValue(makeScenario({ id: "with-sim" }));
    const store = useScenarioStore();
    await store.save("alpha", "");

    const body = mockedCreate.mock.calls[0][0];
    expect(body.simDraft).toBeDefined();
    // Re-runnable spec round-trips verbatim.
    expect(body.simDraft?.config).toEqual(_sampleConfig());
    expect(body.simDraft?.runOverrides).toEqual(_sampleOverrides());
    // Past-run state + UI view state are cleared — Rule #36 (the
    // saved scenario is a re-runnable spec, not a snapshot of one
    // operator's screen state).
    expect(body.simDraft?.verdict).toBeNull();
    expect(body.simDraft?.charts).toBeNull();
    expect(body.simDraft?.map).toBeNull();
    expect(body.simDraft?.cinema).toBeNull();
    expect(body.simDraft?.createdAt).toBeNull();
    expect(body.simDraft?.lastEditedAt).toBeNull();
  });

  it("open() restores config + runOverrides into useSimStore.draft (Rule #41 handoff)", async () => {
    const savedSim: SimDraft = {
      ...freshSimDraft(),
      config: _sampleConfig(),
      runOverrides: _sampleOverrides(),
    };
    mockedGet.mockResolvedValue(makeScenario({ simDraft: savedSim }));

    const store = useScenarioStore();
    await store.open("sc-001");

    const sim = useSimStore();
    expect(sim.draft.config).toEqual(_sampleConfig());
    expect(sim.draft.runOverrides).toEqual(_sampleOverrides());
    // Verdict + visual-mode state must be cleared on open — the saved
    // verdict belongs to the run that produced it, not the scenario
    // (Rule #36 output provenance preserved on re-open).
    expect(sim.draft.verdict).toBeNull();
    expect(sim.draft.charts).toBeNull();
    expect(sim.draft.map).toBeNull();
    expect(sim.draft.cinema).toBeNull();
  });

  it("open() with simDraft=null leaves useSimStore.draft alone (Rule #20 backward compat)", async () => {
    // Seed sim store with a known state.
    const sim = useSimStore();
    sim.update({ config: _sampleConfig() });
    const beforeConfig = sim.draft.config;

    // Pre-fix scenario: no simDraft field (simulated via explicit null).
    mockedGet.mockResolvedValue(makeScenario({ simDraft: null }));

    const store = useScenarioStore();
    await store.open("sc-001");

    // Sim store config UNCHANGED — bit-exact pre-fix behaviour.
    expect(sim.draft.config).toEqual(beforeConfig);
  });

  it("duplicate() deep-clones the simDraft so the copy does not alias the source", async () => {
    const savedSim: SimDraft = {
      ...freshSimDraft(),
      config: _sampleConfig(),
      runOverrides: _sampleOverrides(),
    };
    mockedGet.mockResolvedValue(
      makeScenario({ id: "src", simDraft: savedSim }),
    );
    mockedCreate.mockImplementation(async (body) =>
      makeScenario({
        id: "copy",
        name: body.name,
        simDraft: body.simDraft as SimDraft,
      }),
    );

    const store = useScenarioStore();
    const copy = await store.duplicate("src");

    expect(copy.simDraft).toBeDefined();
    expect(copy.simDraft?.config).toEqual(_sampleConfig());
    // Aliasing guard: mutating the copy must NOT mutate the source.
    const body = mockedCreate.mock.calls[0][0];
    expect(body.simDraft).not.toBe(savedSim);
    expect(body.simDraft?.config).not.toBe(savedSim.config);
  });

  it("save() with no Stage 4 authoring forwards an empty-spec simDraft (not undefined)", async () => {
    // useSimStore starts at freshSimDraft() — null config + null overrides.
    mockedCreate.mockResolvedValue(makeScenario({ id: "empty" }));
    const store = useScenarioStore();
    await store.save("empty-stage4", "");

    const body = mockedCreate.mock.calls[0][0];
    expect(body.simDraft).toBeDefined();
    expect(body.simDraft?.config).toBeNull();
    expect(body.simDraft?.runOverrides).toBeNull();
    // Server-side: null config + null overrides means "Stage 4 not
    // authored, server defaults win" — consumer treats it identically
    // to a pre-fix scenario with simDraft=null (Rule #20 honest).
  });
});
