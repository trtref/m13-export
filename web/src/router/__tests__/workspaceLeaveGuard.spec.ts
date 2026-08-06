// @vitest-environment jsdom
/**
 * libraryLeaveGuard — unsaved-work interception (J-WORKSPACE-LIFECYCLE).
 *
 * Verifies the predicate the router's `beforeEach` registers: it holds a
 * library-bound navigation when the workspace is dirty (opening the prompt),
 * and lets every other case through.
 *
 * @req SR-DSN-SCENARIO-UI-007 Rule #22
 */
import { setActivePinia, createPinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import type { RouteLocationNormalized } from "vue-router";

import { libraryLeaveGuard } from "@/router/workspaceLeaveGuard";
import { useWorkspaceStore } from "@/stores/useWorkspaceStore";
import { useVehicleStore } from "@/stores/useVehicleStore";

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
});

/** Minimal route stub — only the fields the guard reads. */
function route(name: string): RouteLocationNormalized {
  return { name, params: {}, query: {} } as unknown as RouteLocationNormalized;
}

function makeDirty(): void {
  useVehicleStore().draft.name = "Edited";
}

describe("libraryLeaveGuard", () => {
  it("holds navigation to the library when dirty and opens the prompt", () => {
    const ws = useWorkspaceStore();
    makeDirty();

    const res = libraryLeaveGuard(
      route("rocket-library"),
      route("stage.vehicle.entry"),
    );

    expect(res).toBe(false);
    expect(ws.promptOpen).toBe(true);
    expect(ws.pendingRoute).toMatchObject({ name: "rocket-library" });
  });

  it("allows the navigation when the workspace is clean", () => {
    const ws = useWorkspaceStore();

    const res = libraryLeaveGuard(
      route("scenarios.library"),
      route("stage.vehicle.entry"),
    );

    expect(res).toBe(true);
    expect(ws.promptOpen).toBe(false);
  });

  it("never intercepts library→library moves (browsing rockets)", () => {
    const ws = useWorkspaceStore();
    makeDirty();

    const res = libraryLeaveGuard(
      route("library.product"),
      route("rocket-library"),
    );

    expect(res).toBe(true);
    expect(ws.promptOpen).toBe(false);
  });

  it("never intercepts navigation to a non-library route", () => {
    makeDirty();

    const res = libraryLeaveGuard(
      route("stage.mission.mission-type"),
      route("stage.vehicle.entry"),
    );

    expect(res).toBe(true);
  });

  it("honours a one-shot bypass (the re-issued nav after save/discard)", () => {
    const ws = useWorkspaceStore();
    makeDirty();
    ws.bypassNextLeave();

    const res = libraryLeaveGuard(
      route("rocket-library"),
      route("stage.vehicle.entry"),
    );

    expect(res).toBe(true);
    expect(ws.promptOpen).toBe(false);
  });
});
