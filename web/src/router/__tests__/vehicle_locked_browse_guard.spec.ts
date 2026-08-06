// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
//
// Catalog-reference scenarios are read-only snapshots. The route-order guard
// should still protect editable drafts from skipping required authoring, but it
// must not trap locked references on the first missing field: gaps are evidence
// to inspect, not inputs the operator can fill.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";

vi.mock("@/api/client", () => ({
  getAuthToken: () => "test-token",
}));

async function loadRouterAndStores() {
  vi.resetModules();
  setActivePinia(createPinia());
  const [{ default: router }, { useScenarioStore }, { useVehicleStore }] =
    await Promise.all([
      import("../index"),
      import("@/stores/useScenarioStore"),
      import("@/stores/useVehicleStore"),
    ]);
  return {
    router,
    scenario: useScenarioStore(),
    vehicle: useVehicleStore(),
  };
}

describe("vehicle route guard — locked catalog browsing", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    window.scrollTo = vi.fn();
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("still redirects incomplete editable drafts to the first missing basic page", async () => {
    const { router, vehicle } = await loadRouterAndStores();
    vehicle.draft.name = "Qabthah1";
    vehicle.draft.family = "anti_radiation_missile";
    vehicle.draft.missionClass = null;

    await router.push("/stage/vehicle/frame");

    expect(router.currentRoute.value.name).toBe("stage.vehicle.mission-class");
  });

  it("allows locked catalog references to browse pages with missing authoring fields", async () => {
    const { router, scenario, vehicle } = await loadRouterAndStores();
    vehicle.draft.name = "Qabthah1";
    vehicle.draft.family = "anti_radiation_missile";
    vehicle.draft.missionClass = null;
    scenario.currentScenarioMode = "catalog-reference";
    scenario.currentScenarioMeta = {
      id: "sc-qabthah1",
      name: "Qabthah1 catalog reference",
      notes: "",
      createdAt: "2026-06-10T00:00:00Z",
      updatedAt: "2026-06-10T00:00:00Z",
      lastRunId: null,
      kind: "catalog-reference",
      sourceRocketId: "Qabthah1",
      sourceVehicleId: null,
      parentScenarioId: null,
      locked: true,
      catalogCompleteness: { ok: false, gaps: [] },
    };

    await router.push("/stage/vehicle/frame");

    expect(router.currentRoute.value.name).toBe("stage.vehicle.frame");
  });
});
