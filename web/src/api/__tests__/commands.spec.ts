import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import {
  FORWARD_STAGES,
  TERMINAL_FAILURE_STAGES,
  getCommand,
  isTerminal,
  isTerminalFailure,
  isTerminalSuccess,
  listCommands,
  type CommandSnapshot,
} from "../commands";

beforeEach(() => vi.restoreAllMocks());

function snapshot(overrides: Partial<CommandSnapshot> = {}): CommandSnapshot {
  return {
    seq_id: 1,
    kind: "historical",
    stage: "Loaded",
    payload: {},
    timeouts_ms: {
      uplink_to_ack_ms: 500,
      ack_to_executing_ms: 1000,
      executing_to_done_ms: 30000,
    },
    last_transition_us: 0,
    last_event: null,
    is_terminal: false,
    is_terminal_success: false,
    is_terminal_failure: false,
    created_at: "2026-01-01T00:00:00Z",
    created_by: "archive",
    ...overrides,
  };
}

describe("commands — stage predicates", () => {
  it("keeps the recorded forward and failure stages ordered", () => {
    expect(FORWARD_STAGES).toEqual([
      "Loaded",
      "Uplinked",
      "AckedByFc",
      "Executing",
      "Completed",
    ]);
    expect(TERMINAL_FAILURE_STAGES).toEqual([
      "Timeout",
      "Nack",
      "Rejected",
      "Failed",
    ]);
    expect(isTerminalSuccess("Completed")).toBe(true);
    expect(isTerminalFailure("Nack")).toBe(true);
    expect(isTerminal("Loaded")).toBe(false);
  });
});

describe("commands — read-only REST endpoints", () => {
  it("lists historical commands with GET only", async () => {
    const get = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: { commands: [snapshot()] } } as never);
    const post = vi.spyOn(api, "post");

    const result = await listCommands();

    expect(get).toHaveBeenCalledWith("/commands");
    expect(result.commands).toHaveLength(1);
    expect(post).not.toHaveBeenCalled();
  });

  it("reads one historical command with GET only", async () => {
    const get = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: snapshot({ seq_id: 42 }) } as never);
    const post = vi.spyOn(api, "post");

    const result = await getCommand(42);

    expect(get).toHaveBeenCalledWith("/commands/42");
    expect(result.seq_id).toBe(42);
    expect(post).not.toHaveBeenCalled();
  });
});
