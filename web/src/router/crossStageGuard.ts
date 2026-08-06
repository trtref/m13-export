/**
 * Cross-stage dependency guard (GAP 29/46 closure).
 *
 * The founding gap: every stage from Simulate through Calibration was
 * reachable via a direct URL even when upstream stages (vehicle, mission,
 * GNC) hadn't been signed. The only protection was the ApprovalGate
 * button-disable inside the page — pure UI theatre that a browser
 * address bar bypasses trivially.
 *
 * This guard mirrors the `useDependenciesStore.isAccessible` predicate at
 * the ROUTER level so the URL door is CLOSED, not just the button.
 *
 * Stages that have no upstream dependencies (vehicle) or that have ONLY
 * intra-stage page-ordering guards (vehicle, mission) pass through — those
 * are handled by `wizardOrderingGuard.ts`.
 *
 * When an upstream is not approved the guard redirects to the FIRST
 * unapproved upstream stage's wizard entry point — the operator sees
 * exactly which stage they must complete before proceeding.
 *
 * @req Rule #87 Rule #76 Rule #50 — Pipeline chain integrity at the routing boundary.
 */
import type { RouteLocationNormalized, RouteLocationRaw } from "vue-router";

import type { StageId } from "@/types/stages";
import { STAGE_BY_ID } from "@/types/stages";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useScenarioStore } from "@/stores/useScenarioStore";

/**
 * Stages subject to the cross-stage dependency gate. Vehicle and Mission
 * are excluded — they sit at the root of the DAG (no upstream) and use
 * only the intra-page ordering guard.
 */
const GATED_STAGES: ReadonlySet<StageId> = new Set([
  "gnc",
  "execution",
  "simulate",
  "verify",
  "hardware",
  "validate",
  "burn",
  "calibration",
]);

/**
 * Upstream DAG — mirrors useDependenciesStore's DEPENDS_ON but declared
 * locally to avoid import-time Pinia resolution issues (the store is
 * accessed lazily inside the guard body, not at module load).
 */
const DEPENDS_ON: Readonly<Record<StageId, readonly StageId[]>> = Object.freeze(
  {
    vehicle: [],
    mission: ["vehicle"],
    gnc: ["vehicle", "mission"],
    execution: ["gnc"],
    // Scenario (`mission`) and signed GNC are the simulation authorities.
    // FlightExecutionPackage v2 is contained history, never a route gate.
    simulate: ["mission", "gnc"],
    verify: ["simulate"],
    hardware: ["vehicle"],
    validate: ["verify", "hardware"],
    burn: ["validate"],
    calibration: ["burn"],
  },
);

/**
 * Find the first unapproved upstream for a stage and return a redirect
 * to that upstream's wizard entry. Returns `true` when all upstreams
 * are satisfied (navigation allowed).
 */
function resolveUpstreamRedirect(stageId: StageId): true | RouteLocationRaw {
  const deps = useDependenciesStore();
  const upstreams = DEPENDS_ON[stageId];

  for (const u of upstreams) {
    if (deps.get(u).status !== "approved") {
      // Redirect to the blocking upstream's entry page.
      const meta = STAGE_BY_ID[u];
      return { name: meta.routeName };
    }
  }
  return true;
}

/**
 * `router.beforeEach` guard: blocks direct-URL access to downstream stages
 * whose upstream dependencies haven't been approved.
 *
 * Stages not in `GATED_STAGES` pass through unchanged (vehicle + mission
 * are root stages with no upstream dependency requirement).
 */
export function crossStageGuard(
  to: RouteLocationNormalized,
): true | RouteLocationRaw {
  const stageId = to.meta?.stageId as StageId | undefined;
  if (!stageId) return true;
  if (!GATED_STAGES.has(stageId)) return true;

  // A catalog reference is deliberately inspectable but never executable:
  // the operator may open the locked GNC analysis surface to understand the
  // reference design, while Simulate and every later authority-bearing stage
  // continue to require the signed vehicle -> mission -> GNC chain.  Keeping
  // the exception here (instead of fabricating "approved" dependencies)
  // preserves the real authority state for every other consumer.
  if (
    stageId === "gnc" &&
    useScenarioStore().currentScenarioMode === "catalog-reference"
  ) {
    return true;
  }

  return resolveUpstreamRedirect(stageId);
}
