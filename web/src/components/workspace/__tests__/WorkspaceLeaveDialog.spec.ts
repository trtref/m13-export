// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-WORKSPACE-LIFECYCLE — Vitest mount suite for `WorkspaceLeaveDialog.vue`.
//
// Contracts pinned:
//   1. Hidden while the leave prompt is closed.
//   2. Open → Save / Discard / Keep-editing all render.
//   3. Keep editing → dismisses, no navigation.
//   4. Discard → resets the workspace + navigates to the stashed route.
//   5. Save (fresh workspace) → empty name blocks with an error; a typed name
//      calls `saveCurrent` and then navigates.
//
// @req SR-DSN-SCENARIO-UI-007 Rule #29
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

const pushMock = vi.fn();
vi.mock("vue-router", async (orig) => {
  const actual = (await orig()) as Record<string, unknown>;
  return { ...actual, useRouter: () => ({ push: pushMock }) };
});

import WorkspaceLeaveDialog from "@/components/workspace/WorkspaceLeaveDialog.vue";
import { useWorkspaceStore } from "@/stores/useWorkspaceStore";
import { useScenarioStore } from "@/stores/useScenarioStore";
import { useVehicleStore } from "@/stores/useVehicleStore";
import type { Scenario } from "@/types/scenario";

function makeScenario(): Scenario {
  return {
    id: "sc-new",
    name: "saved",
    notes: "",
    createdAt: "2026-06-20T00:00:00Z",
    updatedAt: "2026-06-20T00:00:00Z",
    lastRunId: null,
    vehicleDraft: {} as Scenario["vehicleDraft"],
    missionDraft: {} as Scenario["missionDraft"],
    gncDraft: {} as Scenario["gncDraft"],
  } as Scenario;
}

let wrapper: VueWrapper | null = null;

beforeEach(() => {
  localStorage.clear();
  setActivePinia(createPinia());
  pushMock.mockReset();
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
  vi.restoreAllMocks();
});

describe("WorkspaceLeaveDialog", () => {
  it("test #1: hidden while the leave prompt is closed", () => {
    wrapper = mount(WorkspaceLeaveDialog);
    expect(
      wrapper.find('[data-testid="workspace-leave-dialog"]').exists(),
    ).toBe(false);
  });

  it("test #2: open → Save / Discard / Keep-editing all render", () => {
    const ws = useWorkspaceStore();
    ws.requestLeave({ name: "rocket-library" });
    wrapper = mount(WorkspaceLeaveDialog);

    expect(
      wrapper.find('[data-testid="workspace-leave-dialog"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="workspace-leave-save"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="workspace-leave-discard"]').exists(),
    ).toBe(true);
    expect(wrapper.find('[data-testid="workspace-leave-keep"]').exists()).toBe(
      true,
    );
  });

  it("test #3: Keep editing dismisses without navigating", async () => {
    const ws = useWorkspaceStore();
    ws.requestLeave({ name: "rocket-library" });
    wrapper = mount(WorkspaceLeaveDialog);

    await wrapper.find('[data-testid="workspace-leave-keep"]').trigger("click");

    expect(ws.promptOpen).toBe(false);
    expect(pushMock).not.toHaveBeenCalled();
  });

  it("test #4: Discard resets the workspace and navigates to the stashed route", async () => {
    const ws = useWorkspaceStore();
    const vehicle = useVehicleStore();
    vehicle.draft.name = "Soon gone";
    ws.requestLeave({ name: "rocket-library" });
    wrapper = mount(WorkspaceLeaveDialog);

    await wrapper
      .find('[data-testid="workspace-leave-discard"]')
      .trigger("click");
    await flushPromises();

    expect(vehicle.draft.name).not.toBe("Soon gone");
    expect(pushMock).toHaveBeenCalledWith({ name: "rocket-library" });
  });

  it("test #5: Save on a fresh workspace requires a name, then saves + navigates", async () => {
    const ws = useWorkspaceStore();
    const scenario = useScenarioStore();
    const saveSpy = vi
      .spyOn(scenario, "saveCurrent")
      .mockResolvedValue(makeScenario());

    ws.requestLeave({ name: "scenarios.library" });
    wrapper = mount(WorkspaceLeaveDialog);

    // Fresh workspace (no current scenario) → inline name field is shown.
    expect(
      wrapper.find('[data-testid="workspace-leave-name-field"]').exists(),
    ).toBe(true);

    // Empty name → inline error, no save.
    await wrapper.find('[data-testid="workspace-leave-save"]').trigger("click");
    await flushPromises();
    expect(saveSpy).not.toHaveBeenCalled();
    expect(wrapper.find('[data-testid="workspace-leave-error"]').exists()).toBe(
      true,
    );

    // Typed name → saveCurrent(name) + navigate.
    await wrapper
      .find('[data-testid="workspace-leave-name"]')
      .setValue("My run");
    await wrapper.find('[data-testid="workspace-leave-save"]').trigger("click");
    await flushPromises();

    expect(saveSpy).toHaveBeenCalledWith("My run");
    expect(pushMock).toHaveBeenCalledWith({ name: "scenarios.library" });
  });
});
