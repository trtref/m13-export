/**
 * J-R7-GUARD-GAP — wizard page-ordering guard.
 *
 * Two layers of coverage:
 *
 *   1. `resolveStageRedirect` (pure) — the shared ordering algorithm against
 *      synthetic policies, proving the BASICS-first redirect logic is correct
 *      and stage-agnostic (Rule #23).
 *   2. `wizardOrderingGuard` (Pinia-backed) — the live mission policy proving
 *      the closed GAP: `/stage/mission/launch-setup` reached by direct URL
 *      with no prior pages is redirected to page 1 instead of rendering an
 *      out-of-order form. The vehicle path keeps its pre-existing behaviour.
 *
 * @req SR-LAUNCH-UI-001 Rule #15 Rule #23
 */
import { beforeEach, describe, expect, it } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import type { RouteLocationNormalized } from "vue-router";

import {
  resolveStageRedirect,
  wizardOrderingGuard,
  type StageOrderingPolicy,
} from "../wizardOrderingGuard";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS, SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";

describe("mission wizard page order", () => {
  it("places trajectory after every authored input and immediately before review", () => {
    expect(SIMULATION_SCENARIO_PAGES.map(({ number, slug }) => [number, slug])).toEqual([
      ["2.1", "mission-type"],
      ["2.2", "launch-site"],
      ["2.3", "launch-setup"],
      ["2.4", "target-type"],
      ["2.5", "target-details"],
      ["2.6", "environment"],
      ["2.7", "constraints"],
      ["2.8", "success"],
      ["2.9", "trajectory"],
      ["2.10", "review"],
    ]);
    expect(SIMULATION_SCENARIO_AUTHORING_PAGE_SLUGS).toEqual(
      SIMULATION_SCENARIO_PAGES.slice(0, -1).map(({ slug }) => slug),
    );
  });
});

// ── Synthetic 4-page policy: basics = [a, b]; c, d are non-basic ──────────────
function makePolicy(
  completed: Record<string, boolean>,
  readOnly = false,
): StageOrderingPolicy {
  return {
    pages: [
      { slug: "a", routeName: "r.a", alwaysAccessible: true },
      { slug: "b", routeName: "r.b" },
      { slug: "c", routeName: "r.c" },
      { slug: "d", routeName: "r.d" },
    ],
    basics: ["a", "b"],
    isCompleted: (slug) => completed[slug] === true,
    isReadOnly: () => readOnly,
  };
}

describe("resolveStageRedirect — pure ordering algorithm", () => {
  it("allows the alwaysAccessible first page unconditionally", () => {
    expect(resolveStageRedirect(makePolicy({}), "a")).toBe(true);
  });

  it("allows an unknown slug (vue-router handles the 404)", () => {
    expect(resolveStageRedirect(makePolicy({}), "zzz")).toBe(true);
  });

  it("redirects a basic page to the first incomplete PRIOR page", () => {
    // 'b' is basic; 'a' not complete → redirect to 'a'.
    expect(resolveStageRedirect(makePolicy({ a: false }), "b")).toEqual({
      name: "r.a",
    });
  });

  it("allows a basic page once all prior pages are complete", () => {
    expect(resolveStageRedirect(makePolicy({ a: true }), "b")).toBe(true);
  });

  it("redirects a non-basic page to page 1 when basics are incomplete", () => {
    // 'c' non-basic; basics a,b not both complete → page 1.
    expect(
      resolveStageRedirect(makePolicy({ a: true, b: false }), "c"),
    ).toEqual({ name: "r.a" });
  });

  it("allows a non-basic page once every basic is complete", () => {
    expect(resolveStageRedirect(makePolicy({ a: true, b: true }), "d")).toBe(
      true,
    );
  });

  it("redirects a full-input consumer to its first incomplete prior page", () => {
    const policy = makePolicy({ a: true, b: true, c: false });
    policy.requiresAllPrior = ["d"];
    expect(resolveStageRedirect(policy, "d")).toEqual({ name: "r.c" });
  });

  it("allows a full-input consumer once every prior page is complete", () => {
    const policy = makePolicy({ a: true, b: true, c: true });
    policy.requiresAllPrior = ["d"];
    expect(resolveStageRedirect(policy, "d")).toBe(true);
  });

  it("allows any page when the wizard is read-only (signed / catalog-locked)", () => {
    // Even with nothing complete, read-only browse reaches any page.
    expect(resolveStageRedirect(makePolicy({}, true), "d")).toBe(true);
  });
});

// ── Live mission policy — the GAP that this fix closes ────────────────────────
function missionTo(slug: string): RouteLocationNormalized {
  return {
    meta: { stageId: "mission", wizardSlug: slug },
  } as unknown as RouteLocationNormalized;
}

describe("wizardOrderingGuard — mission direct-URL gap (J-R7-GUARD-GAP)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    try {
      localStorage.clear();
    } catch {
      /* jsdom noop */
    }
  });

  it("redirects /stage/mission/launch-setup to page 1 on a fresh draft", () => {
    // A fresh mission draft has no mission-type/launch-site/target-type, so the
    // non-basic launch-setup page must NOT render out of order.
    const result = wizardOrderingGuard(missionTo("launch-setup"));
    expect(result).toEqual({ name: "stage.mission.mission-type" });
  });

  it("always allows the mission-type entry page (alwaysAccessible)", () => {
    expect(wizardOrderingGuard(missionTo("mission-type"))).toBe(true);
  });

  it("allows launch-setup once the three basics are complete", () => {
    const m = useSimulationScenarioStore();
    m.draft.missionType = "ballistic" as never;
    m.draft.launchSite = { lat_deg: 0, lon_deg: 0, alt_m: 0 } as never;
    m.draft.targetType = "stationary" as never;
    expect(m.hasMissionType).toBe(true);
    expect(m.hasLaunchSite).toBe(true);
    expect(m.hasTargetType).toBe(true);

    expect(wizardOrderingGuard(missionTo("launch-setup"))).toBe(true);
  });

  it("keeps trajectory behind every mission input page, in page order", () => {
    const m = useSimulationScenarioStore();
    m.draft.missionType = "ballistic" as never;
    m.draft.launchSite = { lat_deg: 0, lon_deg: 0, alt_m: 0 } as never;
    m.draft.launchSetup = { mode: "ground" } as never;
    m.draft.targetType = "stationary" as never;
    m.draft.target = { type: "stationary" } as never;

    expect(wizardOrderingGuard(missionTo("trajectory"))).toEqual({
      name: "stage.mission.environment",
    });

    m.draft.environment = {} as never;
    expect(wizardOrderingGuard(missionTo("trajectory"))).toEqual({
      name: "stage.mission.constraints",
    });

    m.draft.constraints = {} as never;
    expect(wizardOrderingGuard(missionTo("trajectory"))).toEqual({
      name: "stage.mission.success",
    });

    m.draft.success = {} as never;
    expect(wizardOrderingGuard(missionTo("trajectory"))).toBe(true);
  });

  it("keeps review behind the generated trajectory", () => {
    const m = useSimulationScenarioStore();
    m.draft.missionType = "ballistic" as never;
    m.draft.launchSite = { lat_deg: 0, lon_deg: 0, alt_m: 0 } as never;
    m.draft.launchSetup = { mode: "ground" } as never;
    m.draft.targetType = "stationary" as never;
    m.draft.target = { type: "stationary" } as never;
    m.draft.environment = {} as never;
    m.draft.constraints = {} as never;
    m.draft.success = {} as never;

    expect(wizardOrderingGuard(missionTo("review"))).toEqual({
      name: "stage.mission.trajectory",
    });
    m.draft.trajectory = {} as never;
    expect(wizardOrderingGuard(missionTo("review"))).toBe(true);
  });

  it("passes through stages that declare no ordering policy", () => {
    const gncTo = {
      meta: { stageId: "gnc", wizardSlug: "sensors" },
    } as unknown as RouteLocationNormalized;
    expect(wizardOrderingGuard(gncTo)).toBe(true);
  });

  it("passes through a route with no stageId / wizardSlug", () => {
    const plain = { meta: {} } as unknown as RouteLocationNormalized;
    expect(wizardOrderingGuard(plain)).toBe(true);
  });
});

function burnTo(slug: string): RouteLocationNormalized {
  return {
    meta: { stageId: "burn", wizardSlug: slug },
  } as unknown as RouteLocationNormalized;
}

describe("wizardOrderingGuard — contained Burn direct-URL interlock", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    try {
      localStorage.clear();
    } catch {
      /* jsdom noop */
    }
  });

  it("allows every contained page by direct URL without completion state", () => {
    for (const slug of ["target", "build", "sign", "upload", "cert"]) {
      expect(wizardOrderingGuard(burnTo(slug))).toBe(true);
    }
  });
});
