/**
 * Unsaved-work leave guard (J-WORKSPACE-LIFECYCLE).
 *
 * Extracted from `router/index.ts` so the predicate is unit-testable without
 * booting the whole route table. Registered there as a `router.beforeEach`.
 *
 * Behaviour: when the operator navigates BACK TO THE LIBRARY with unsaved
 * authoring work, hold the navigation and open the Save / Discard / Keep
 * dialog (`WorkspaceLeaveDialog`) instead of silently abandoning or keeping the
 * draft. Library→library moves (browsing rockets) never prompt. The dialog
 * re-issues the navigation through `bypassNextLeave()`, which this guard
 * consumes on the second pass.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #13 Rule #22
 */
import type { RouteLocationNormalized, RouteLocationRaw } from "vue-router";

import { useWorkspaceStore } from "@/stores/useWorkspaceStore";

/** Library destinations that trigger the save-or-discard prompt. */
export const LIBRARY_ROUTES = new Set([
  "rocket-library",
  "scenarios.library",
  "library.product",
]);

export function libraryLeaveGuard(
  to: RouteLocationNormalized,
  from: RouteLocationNormalized,
): boolean | RouteLocationRaw {
  if (!LIBRARY_ROUTES.has(String(to.name))) return true;
  if (LIBRARY_ROUTES.has(String(from.name))) return true; // moving within the library
  const workspace = useWorkspaceStore();
  if (workspace.consumeBypass()) return true; // re-issued after save/discard
  if (!workspace.isDirty) return true;
  workspace.requestLeave({
    name: to.name as string,
    params: to.params,
    query: to.query,
  });
  return false; // hold here; the dialog drives what happens next.
}
