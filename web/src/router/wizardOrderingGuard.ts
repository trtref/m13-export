/**
 * Wizard page-ordering guard (J-R7-GUARD-GAP).
 *
 * WizardNav enforces step ordering by DISABLING out-of-order pills, but a
 * direct URL (`/stage/mission/launch-setup` typed into the address bar)
 * bypasses the nav entirely. This guard mirrors each wizard nav's
 * `isAccessible` policy at the ROUTER level so the URL door is closed too.
 *
 * Founding state: only the Vehicle stage had this router guard (an inline
 * `router.beforeEach` in `router/index.ts`). Mission carried the SAME
 * BASICS-first policy in `MissionWizardNav.isAccessible`, but ONLY at the
 * button level — so `/stage/mission/<page>` was reachable out of sequence via
 * direct URL while the nav buttons were disabled (GUARD-GAP). Rather than
 * COPY the vehicle guard for mission (a second body that drifts), this module
 * extracts the shared ordering ALGORITHM once (Rule #15 root-cause, Rule #23
 * reuse) and drives it from a per-stage policy table. Vehicle + Mission are
 * registered today; a future stage closes its own URL door by appending one
 * policy entry in `policyForStage` — no algorithm copy.
 *
 * Stages without an ordering policy (GNC live-lab, Simulate cinema, Verify,
 * Hardware) keep their pre-existing behaviour: the guard returns `true` for
 * them, exactly as the old vehicle-only guard did via its early `!== "vehicle"`
 * bail.
 *
 * @req SR-LAUNCH-UI-001 Rule #15 Rule #23
 */
import type { RouteLocationNormalized, RouteLocationRaw } from "vue-router";

import { WIZARD_PAGES } from "@/types/vehicle";
import { SIMULATION_SCENARIO_PAGES } from "@/types/simulationScenario";
import { BURN_PAGES } from "@/types/burn";
import { useVehicleStore } from "@/stores/useVehicleStore";
import { useSimulationScenarioStore } from "@/stores/useSimulationScenarioStore";
import { useScenarioStore } from "@/stores/useScenarioStore";

export interface WizardOrderingPage {
  slug: string;
  routeName: string;
  /** True when the page can be reached without prior pages (always page 1). */
  alwaysAccessible?: boolean;
}

export interface StageOrderingPolicy {
  /** Ordered wizard pages (the stage's SSOT page array). */
  pages: readonly WizardOrderingPage[];
  /** The "basics" subset that gates every later (non-basic) page. */
  basics: readonly string[];
  /**
   * Pages that consume every page before them. Reaching one requires every
   * preceding page in `pages` to be complete, not merely the basic subset.
   */
  requiresAllPrior?: readonly string[];
  /** True when the page identified by `slug` has its authored data. */
  isCompleted: (slug: string) => boolean;
  /** True when the wizard is signed / catalog-locked → browse freely. */
  isReadOnly: () => boolean;
}

/**
 * Pure ordering resolver. Given a stage policy + the target slug, returns
 * `true` to allow the navigation, or a `{ name }` redirect to the first page
 * that must be completed first. The algorithm is IDENTICAL for every stage
 * (Rule #23) and bit-for-bit equivalent to the original inline vehicle guard:
 *
 *   1. Unknown slug → allow (let vue-router 404 if the route is bogus).
 *   2. `alwaysAccessible` (page 1) → allow.
 *   3. Signed / catalog-locked → allow (read-only browse of any page).
 *   4. A BASIC page requires every PRIOR page complete; redirect to the first
 *      incomplete one.
 *   5. A page listed in `requiresAllPrior` requires every PRIOR page complete;
 *      redirect to the first incomplete input page.
 *   6. Any other NON-basic page requires ALL basics complete; else redirect
 *      to page 1.
 */
export function resolveStageRedirect(
  policy: StageOrderingPolicy,
  slug: string,
): true | RouteLocationRaw {
  const page = policy.pages.find((p) => p.slug === slug);
  if (!page) return true;
  if (page.alwaysAccessible) return true;
  if (policy.isReadOnly()) return true;

  const idx = policy.pages.findIndex((p) => p.slug === slug);
  const isBasic = policy.basics.includes(slug);
  if (isBasic) {
    for (let i = 0; i < idx; i++) {
      if (!policy.isCompleted(policy.pages[i].slug)) {
        return { name: policy.pages[i].routeName };
      }
    }
    return true;
  }
  if (policy.requiresAllPrior?.includes(slug)) {
    for (let i = 0; i < idx; i++) {
      if (!policy.isCompleted(policy.pages[i].slug)) {
        return { name: policy.pages[i].routeName };
      }
    }
    return true;
  }
  if (!policy.basics.every((b) => policy.isCompleted(b))) {
    return { name: policy.pages[0].routeName };
  }
  return true;
}

const VEHICLE_BASICS = ["entry", "mission-class", "frame", "stages"] as const;
const MISSION_BASICS = ["mission-type", "launch-site", "target-type"] as const;

/**
 * Build the live ordering policy for a `stageId`, or `null` when the stage has
 * no wizard ordering (GNC / Simulate / Verify / Hardware — unchanged). Pinia
 * stores are resolved lazily INSIDE so the guard never touches a store before
 * Pinia is active (mirrors the original inline guard's lazy `useXStore()`).
 */
export function policyForStage(stageId: string): StageOrderingPolicy | null {
  if (stageId === "vehicle") {
    const v = useVehicleStore();
    const scenario = useScenarioStore();
    return {
      pages: WIZARD_PAGES,
      basics: VEHICLE_BASICS,
      isReadOnly: () =>
        v.signedAt !== null ||
        scenario.currentScenarioMode === "catalog-reference" ||
        scenario.currentScenarioMeta?.locked === true,
      isCompleted: (slug) => {
        switch (slug) {
          case "entry":
            return v.hasIdentity;
          case "mission-class":
            return v.hasMissionClass;
          case "frame":
            return v.hasFrame;
          case "stages":
            return v.hasAuthoredStages;
          default:
            return false;
        }
      },
    };
  }
  if (stageId === "mission") {
    const m = useSimulationScenarioStore();
    const scenario = useScenarioStore();
    return {
      pages: SIMULATION_SCENARIO_PAGES,
      basics: MISSION_BASICS,
      // Trajectory is authored from the complete mission input set. Review
      // then consumes that generated trajectory before signing.
      requiresAllPrior: ["trajectory", "review"],
      isReadOnly: () =>
        m.signedAt !== null ||
        scenario.currentScenarioMode === "catalog-reference" ||
        scenario.currentScenarioMeta?.locked === true,
      isCompleted: (slug) => {
        switch (slug) {
          case "mission-type":
            return m.hasMissionType;
          case "launch-site":
            return m.hasLaunchSite;
          case "launch-setup":
            return m.hasLaunchSetup;
          case "target-type":
            return m.hasTargetType;
          case "target-details":
            return m.hasTarget;
          case "trajectory":
            return m.draft.trajectory !== null;
          case "environment":
            return m.draft.environment !== null;
          case "constraints":
            return m.draft.constraints !== null;
          case "success":
            return m.draft.success !== null;
          case "review":
            return false;
          default:
            return false;
        }
      },
    };
  }
  if (stageId === "burn") {
    return {
      pages: BURN_PAGES,
      basics: [],
      // Containment pages are read-only disclosures, so direct URLs remain
      // inspectable without inventing completion state or browser authority.
      isReadOnly: () => true,
      isCompleted: () => false,
    };
  }
  return null;
}

/**
 * `router.beforeEach` guard: close the direct-URL ordering bypass for every
 * stage that declares a policy. Stages without a policy pass through.
 */
export function wizardOrderingGuard(
  to: RouteLocationNormalized,
): true | RouteLocationRaw {
  const stageId = to.meta?.stageId as string | undefined;
  if (!stageId) return true;
  const slug = to.meta?.wizardSlug as string | undefined;
  if (!slug) return true;
  const policy = policyForStage(stageId);
  if (!policy) return true;
  return resolveStageRedirect(policy, slug);
}
