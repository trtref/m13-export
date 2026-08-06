// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  captureWizardScrollSnapshot,
  isSameWizardStageNavigation,
  scrollProgressTargetTop,
  wizardScrollBehavior,
} from "../scrollBehavior";

function route(meta: Record<string, unknown>, hash = "") {
  return { hash, meta } as any;
}

beforeEach(() => {
  captureWizardScrollSnapshot(route({}));
});

afterEach(() => {
  vi.useRealTimers();
});

describe("wizardScrollBehavior", () => {
  it("does not force top when moving between pages of the same wizard stage without a captured snapshot", () => {
    const result = wizardScrollBehavior(
      route({ stageId: "vehicle", wizardSlug: "mission-class" }),
      route({ stageId: "vehicle", wizardSlug: "entry" }),
      null,
    );
    expect(result).toBe(false);
  });

  it("maps bottom-of-page progress to the bottom of the next wizard page", () => {
    expect(scrollProgressTargetTop(920, 1_000, 2_400)).toBe(2_400);
  });

  it("maps mid-page progress proportionally across different page heights", () => {
    expect(scrollProgressTargetTop(500, 1_000, 2_400)).toBe(1_200);
  });

  it("re-applies bottom restoration after the target page grows", async () => {
    vi.useFakeTimers();
    let scrollHeight = 1_800;
    let scrollTop = 950;

    Object.defineProperty(window, "innerHeight", {
      configurable: true,
      value: 800,
    });
    Object.defineProperty(window, "scrollY", {
      configurable: true,
      get: () => scrollTop,
    });
    Object.defineProperty(document.documentElement, "scrollHeight", {
      configurable: true,
      get: () => scrollHeight,
    });
    Object.defineProperty(document.body, "scrollHeight", {
      configurable: true,
      get: () => scrollHeight,
    });
    Object.defineProperty(document.documentElement, "scrollTop", {
      configurable: true,
      get: () => scrollTop,
      set: (value: number) => {
        scrollTop = value;
      },
    });
    Object.defineProperty(document.body, "scrollTop", {
      configurable: true,
      get: () => 0,
      set: () => {},
    });
    Object.defineProperty(window, "requestAnimationFrame", {
      configurable: true,
      value: (cb: FrameRequestCallback) => {
        cb(0);
        return 1;
      },
    });
    Object.defineProperty(window, "scrollTo", {
      configurable: true,
      value: (_left: number, top: number) => {
        scrollTop = top;
      },
    });

    captureWizardScrollSnapshot(
      route({ stageId: "mission", wizardSlug: "target-type" }),
    );
    scrollHeight = 900;

    const result = wizardScrollBehavior(
      route({ stageId: "mission", wizardSlug: "target-details" }),
      route({ stageId: "mission", wizardSlug: "target-type" }),
      null,
    );

    await expect(Promise.resolve(result)).resolves.toBe(false);
    expect(scrollTop).toBe(100);

    scrollHeight = 2_800;
    await vi.advanceTimersByTimeAsync(80);
    expect(scrollTop).toBe(2_000);
  });

  it("still restores browser back/forward saved positions", () => {
    const saved = { left: 0, top: 420 };
    const result = wizardScrollBehavior(
      route({ stageId: "vehicle", wizardSlug: "frame" }),
      route({ stageId: "vehicle", wizardSlug: "mass" }),
      saved,
    );
    expect(result).toBe(saved);
  });

  it("keeps hash links explicit even inside a wizard stage", () => {
    const result = wizardScrollBehavior(
      route({ stageId: "vehicle", wizardSlug: "frame" }, "#fins"),
      route({ stageId: "vehicle", wizardSlug: "entry" }),
      null,
    );
    expect(result).toEqual({ el: "#fins" });
  });

  it("scrolls to top outside same-stage wizard page transitions", () => {
    const result = wizardScrollBehavior(
      route({ stageId: "mission", wizardSlug: "launch-site" }),
      route({ stageId: "vehicle", wizardSlug: "review" }),
      null,
    );
    expect(result).toEqual({ top: 0 });
  });

  it("does not classify plain stage routes as same-wizard page transitions", () => {
    expect(
      isSameWizardStageNavigation(
        route({ stageId: "vehicle" }),
        route({ stageId: "vehicle", wizardSlug: "entry" }),
      ),
    ).toBe(false);
  });
});
