import type { RouteLocationRaw, Router } from "vue-router";
import {
  captureWizardScrollSnapshot,
  type RouteWithMeta,
} from "@/router/scrollBehavior";

type PushableRouter = Pick<Router, "push">;

export function pushWizardRoute(
  router: PushableRouter,
  currentRoute: RouteWithMeta,
  target: RouteLocationRaw,
): ReturnType<Router["push"]> {
  captureWizardScrollSnapshot(currentRoute);
  return router.push(target);
}
