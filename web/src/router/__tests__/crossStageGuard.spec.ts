// @vitest-environment jsdom
/**
 * GAP-29/46 closure — Cross-stage dependency guard tests.
 *
 * Proves the founding gap is closed: downstream stages (GNC, Flight Execution, Simulate,
 * Verify, Hardware, Validate, Burn, Calibration) are NOT reachable by
 * direct URL when their upstream dependencies haven't been approved.
 *
 * @req Rule #87 Rule #76 Rule #50
 */
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import type { RouteLocationNormalized } from "vue-router";

import { crossStageGuard } from "../crossStageGuard";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useScenarioStore } from "@/stores/useScenarioStore";

function makeRoute(stageId?: string): RouteLocationNormalized {
  return {
    path: `/stage/${stageId ?? "unknown"}`,
    name: `stage.${stageId ?? "unknown"}`,
    fullPath: `/stage/${stageId ?? "unknown"}`,
    hash: "",
    query: {},
    params: {},
    matched: [],
    redirectedFrom: undefined,
    meta: stageId ? { stageId } : {},
  };
}

describe("crossStageGuard — blocks downstream stages without upstream approvals", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    localStorage.clear();
  });

  it("allows vehicle (root stage, no upstream)", () => {
    expect(crossStageGuard(makeRoute("vehicle"))).toBe(true);
  });

  it("allows mission (root stage, no upstream)", () => {
    // Mission depends on vehicle, but mission is not in GATED_STAGES
    // because the wizardOrderingGuard already handles it differently.
    // Actually mission IS gated — let me check...
    // Looking at the guard: GATED_STAGES does not include vehicle/mission
    // since they only have intra-page ordering. But mission depends on
    // vehicle in the DAG. Let me verify the guard allows mission when
    // it's not in GATED_STAGES... Actually let me re-read the guard.
    // Mission is NOT in GATED_STAGES, so it passes through.
    expect(crossStageGuard(makeRoute("mission"))).toBe(true);
  });

  it("blocks GNC when vehicle is not approved", () => {
    const result = crossStageGuard(makeRoute("gnc"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.vehicle" });
  });

  it("blocks GNC when vehicle is approved but mission is not", () => {
    const deps = useDependenciesStore();
    deps.artifacts.vehicle.status = "approved";
    deps.artifacts.vehicle.contentHash = "abc123";

    const result = crossStageGuard(makeRoute("gnc"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.mission" });
  });

  it("allows GNC when vehicle AND mission are approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.vehicle.status = "approved";
    deps.artifacts.vehicle.contentHash = "abc123";
    deps.artifacts.mission.status = "approved";
    deps.artifacts.mission.contentHash = "def456";

    expect(crossStageGuard(makeRoute("gnc"))).toBe(true);
  });

  it("allows locked catalog-reference GNC analysis without fabricated approvals", () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-reference";

    expect(crossStageGuard(makeRoute("gnc"))).toBe(true);
    expect(useDependenciesStore().artifacts.vehicle.status).not.toBe(
      "approved",
    );
    expect(useDependenciesStore().artifacts.mission.status).not.toBe(
      "approved",
    );
  });

  it("does not let catalog-reference mode bypass the signed scenario authority", () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "catalog-reference";

    expect(crossStageGuard(makeRoute("simulate"))).toEqual({
      name: "stage.mission",
    });
  });

  it("still blocks unsigned GNC outside catalog-reference analysis mode", () => {
    const scenario = useScenarioStore();
    scenario.currentScenarioMode = "user-saved";

    expect(crossStageGuard(makeRoute("gnc"))).toEqual({
      name: "stage.vehicle",
    });
  });

  it("blocks Simulate when GNC is not approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.vehicle.status = "approved";
    deps.artifacts.vehicle.contentHash = "a";
    deps.artifacts.mission.status = "approved";
    deps.artifacts.mission.contentHash = "b";
    // gnc is NOT approved

    const result = crossStageGuard(makeRoute("simulate"));
    expect(result).not.toBe(true);
    // Scenario is approved, so the first remaining authority is signed GNC.
    expect(result).toEqual({ name: "stage.gnc" });
  });

  it("allows Simulate from signed scenario + GNC without execution v2", () => {
    const deps = useDependenciesStore();
    deps.artifacts.mission.status = "approved";
    deps.artifacts.mission.contentHash = "scenario-signed-hash";
    deps.artifacts.gnc.status = "approved";
    deps.artifacts.gnc.contentHash = "gnc-signed-hash";

    expect(deps.artifacts.execution.status).not.toBe("approved");
    expect(crossStageGuard(makeRoute("simulate"))).toBe(true);
  });

  it("ignores stale v1 execution approvals on a direct Simulate route", () => {
    localStorage.setItem(
      "jihad.deps.v1",
      JSON.stringify({
        execution: {
          status: "approved",
          contentHash: "retired-execution-v2",
          signature: "stale-local-signature",
        },
      }),
    );
    setActivePinia(createPinia());

    expect(useDependenciesStore().artifacts.execution.status).not.toBe(
      "approved",
    );
    expect(crossStageGuard(makeRoute("simulate"))).toEqual({
      name: "stage.mission",
    });
  });

  it("blocks Flight Execution until GNC is approved", () => {
    expect(crossStageGuard(makeRoute("execution"))).toEqual({
      name: "stage.gnc",
    });

    const deps = useDependenciesStore();
    deps.artifacts.gnc.status = "approved";
    deps.artifacts.gnc.contentHash = "gnc-signed-hash";
    expect(crossStageGuard(makeRoute("execution"))).toBe(true);
  });

  it("blocks Burn when validate is not approved", () => {
    // burn depends on validate
    const result = crossStageGuard(makeRoute("burn"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.validate" });
  });

  it("blocks Calibration when burn is not approved", () => {
    const result = crossStageGuard(makeRoute("calibration"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.burn" });
  });

  it("allows Burn when validate is approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.validate.status = "approved";
    deps.artifacts.validate.contentHash = "x";

    expect(crossStageGuard(makeRoute("burn"))).toBe(true);
  });

  it("allows Calibration when burn is approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.burn.status = "approved";
    deps.artifacts.burn.contentHash = "y";

    expect(crossStageGuard(makeRoute("calibration"))).toBe(true);
  });

  it("allows Hardware when vehicle is approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.vehicle.status = "approved";
    deps.artifacts.vehicle.contentHash = "v";

    expect(crossStageGuard(makeRoute("hardware"))).toBe(true);
  });

  it("blocks Hardware when vehicle is not approved", () => {
    const result = crossStageGuard(makeRoute("hardware"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.vehicle" });
  });

  it("passes through routes without stageId meta", () => {
    const route = makeRoute();
    route.meta = {};
    expect(crossStageGuard(route)).toBe(true);
  });

  it("blocks Validate when both verify and hardware are not approved", () => {
    // validate depends on [verify, hardware]
    const result = crossStageGuard(makeRoute("validate"));
    expect(result).not.toBe(true);
    // First unapproved in order: verify
    expect(result).toEqual({ name: "stage.verify" });
  });

  it("blocks Validate when verify is approved but hardware is not", () => {
    const deps = useDependenciesStore();
    deps.artifacts.verify.status = "approved";
    deps.artifacts.verify.contentHash = "vr";
    // hardware NOT approved

    const result = crossStageGuard(makeRoute("validate"));
    expect(result).not.toBe(true);
    expect(result).toEqual({ name: "stage.hardware" });
  });

  it("allows Validate when both verify and hardware are approved", () => {
    const deps = useDependenciesStore();
    deps.artifacts.verify.status = "approved";
    deps.artifacts.verify.contentHash = "vr";
    deps.artifacts.hardware.status = "approved";
    deps.artifacts.hardware.contentHash = "hw";

    expect(crossStageGuard(makeRoute("validate"))).toBe(true);
  });
});
