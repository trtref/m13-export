import type {
  RouteLocationNormalized,
  RouteLocationNormalizedLoaded,
  RouterScrollBehavior,
} from "vue-router";

type RouteWithMeta = Pick<RouteLocationNormalized, "hash" | "meta"> |
  Pick<RouteLocationNormalizedLoaded, "hash" | "meta">;
export type { RouteWithMeta };

function metaString(
  route: RouteWithMeta,
  key: "stageId" | "wizardSlug",
): string | null {
  const value = route.meta[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

export function isSameWizardStageNavigation(
  to: RouteWithMeta,
  from: RouteWithMeta,
): boolean {
  const toStage = metaString(to, "stageId");
  const fromStage = metaString(from, "stageId");
  const toSlug = metaString(to, "wizardSlug");
  const fromSlug = metaString(from, "wizardSlug");
  return toStage !== null &&
    toStage === fromStage &&
    toSlug !== null &&
    fromSlug !== null;
}

interface WizardScrollSnapshot {
  stageId: string;
  wizardSlug: string;
  top: number;
  maxTop: number;
}

let wizardScrollSnapshot: WizardScrollSnapshot | null = null;

function viewportScrollTop(): number {
  if (typeof window === "undefined") return 0;
  return window.scrollY ||
    document.documentElement.scrollTop ||
    document.body.scrollTop ||
    0;
}

function viewportMaxScrollTop(): number {
  if (typeof window === "undefined") return 0;
  const doc = document.documentElement;
  const body = document.body;
  const scrollHeight = Math.max(doc.scrollHeight, body.scrollHeight);
  return Math.max(0, scrollHeight - window.innerHeight);
}

function setViewportScrollTop(top: number): void {
  if (typeof window === "undefined") return;
  const doc = document.documentElement;
  const previousScrollBehavior = doc.style.scrollBehavior;
  doc.style.scrollBehavior = "auto";
  window.scrollTo(0, top);
  doc.scrollTop = top;
  document.body.scrollTop = top;
  doc.style.scrollBehavior = previousScrollBehavior;
}

function afterNextPaint<T>(fn: () => T): Promise<T> {
  if (typeof window === "undefined" || !window.requestAnimationFrame) {
    return Promise.resolve(fn());
  }
  return new Promise((resolve) => {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => resolve(fn()));
    });
  });
}

export function scrollProgressTargetTop(
  sourceTop: number,
  sourceMaxTop: number,
  targetMaxTop: number,
): number {
  if (sourceMaxTop <= 0 || targetMaxTop <= 0) return 0;
  const nearBottomPx = 96;
  if (sourceTop >= sourceMaxTop - nearBottomPx) return targetMaxTop;
  const ratio = Math.min(1, Math.max(0, sourceTop / sourceMaxTop));
  return Math.round(targetMaxTop * ratio);
}

export function captureWizardScrollSnapshot(route: RouteWithMeta): void {
  const stageId = metaString(route, "stageId");
  const wizardSlug = metaString(route, "wizardSlug");
  if (stageId === null || wizardSlug === null) {
    wizardScrollSnapshot = null;
    return;
  }
  wizardScrollSnapshot = {
    stageId,
    wizardSlug,
    top: viewportScrollTop(),
    maxTop: viewportMaxScrollTop(),
  };
}

function restoreWizardScrollProgress(
  snapshot: WizardScrollSnapshot,
): Promise<false> {
  return afterNextPaint(() => {
    let lastAppliedTop: number | null = null;
    const apply = () => {
      const currentTop = viewportScrollTop();
      if (
        lastAppliedTop !== null &&
        Math.abs(currentTop - lastAppliedTop) > 48
      ) {
        return;
      }
      const targetTop = scrollProgressTargetTop(
        snapshot.top,
        snapshot.maxTop,
        viewportMaxScrollTop(),
      );
      setViewportScrollTop(targetTop);
      lastAppliedTop = targetTop;
    };

    apply();
    for (const delayMs of [80, 220, 420, 700]) {
      window.setTimeout(apply, delayMs);
    }
    return false;
  });
}

export const wizardScrollBehavior: RouterScrollBehavior = (
  to,
  from,
  savedPosition,
) => {
  if (savedPosition) return savedPosition;
  if (to.hash) return { el: to.hash };
  if (isSameWizardStageNavigation(to, from)) {
    const fromStage = metaString(from, "stageId");
    const fromSlug = metaString(from, "wizardSlug");
    const snapshot = wizardScrollSnapshot;
    if (
      snapshot === null ||
      snapshot.stageId !== fromStage ||
      snapshot.wizardSlug !== fromSlug
    ) {
      return false;
    }
    return restoreWizardScrollProgress(snapshot);
  }
  return { top: 0 };
};
