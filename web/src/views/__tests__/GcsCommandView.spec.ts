// @vitest-environment jsdom
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import type { CommandSnapshot } from "@/api/commands";
import * as commandsApi from "@/api/commands";
import GcsCommandView from "@/views/GcsCommandView.vue";

vi.mock("@/i18n/useI18n", () => ({
  t: (key: string) => key,
}));

let wrapper: VueWrapper | null = null;

const snapshot: CommandSnapshot = {
  seq_id: 17,
  kind: "launch",
  stage: "Completed",
  payload: { target: "historical" },
  timeouts_ms: {
    uplink_to_ack_ms: 500,
    ack_to_executing_ms: 1000,
    executing_to_done_ms: 30000,
  },
  last_transition_us: 10,
  last_event: null,
  is_terminal: true,
  is_terminal_success: true,
  is_terminal_failure: false,
  created_at: "2026-06-06T00:00:00Z",
  created_by: "archive",
};

beforeEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

afterEach(() => {
  wrapper?.unmount();
  wrapper = null;
});

describe("GcsCommandView — Phase 0B containment", () => {
  it("renders command history with no authoring or transition controls", async () => {
    vi.spyOn(commandsApi, "listCommands").mockResolvedValue({
      commands: [snapshot],
    });
    const post = vi.spyOn(api, "post");

    wrapper = mount(GcsCommandView);
    await flushPromises();

    expect(wrapper.find('[data-test="command-history-record"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("flight_execution_v2_contained");
    expect(wrapper.find("form").exists()).toBe(false);
    expect(wrapper.find("select").exists()).toBe(false);
    expect(wrapper.find("textarea").exists()).toBe(false);
    expect(post).not.toHaveBeenCalled();
  });

  it("does not restore forward authority from stale browser state", async () => {
    localStorage.setItem(
      "jihad.deps.v1",
      JSON.stringify({ execution: { status: "approved" } }),
    );
    vi.spyOn(commandsApi, "listCommands").mockResolvedValue({ commands: [] });
    const post = vi.spyOn(api, "post");

    wrapper = mount(GcsCommandView);
    await flushPromises();

    expect(wrapper.find('[data-test="command-history-empty"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("flight_execution_v2_contained");
    expect(post).not.toHaveBeenCalled();
  });
});
