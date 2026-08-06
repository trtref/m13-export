/**
 * R5.14 — Vitest unit tests for `useAwarenessStore`.
 *
 * Covers:
 *   - default state (idle, empty recs, null severity, tick=-1)
 *   - subscribe() opens exactly one WS handle, refcount semantics
 *   - frame application: recommendations, overall_severity, tick
 *   - out-of-order frames are dropped (tick monotonicity)
 *   - errors populate lastError but keep the recommendation list
 *   - pushContext() forwards to the WS handle, returns false before
 *     subscribe
 *   - unsubscribe() decrements refcount; only the last unsubscribe
 *     tears down the socket
 *   - reset() clears local cache without disrupting the socket
 *   - counts derived signal mirrors the live list
 *
 * Strategy: mock `connectAwarenessWs` to surface a controllable
 * handle so we can drive the store through every lifecycle path
 * deterministically.
 *
 * @req SR-AWARE-WS-001
 * @req SR-AWARE-WS-002
 */
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
  type Mock,
} from "vitest";
import { setActivePinia, createPinia } from "pinia";

import {
  type AwarenessWsError,
  type AwarenessWsHandle,
  type AwarenessWsHandlers,
  type MissionContext,
  type Recommendation,
  type RecommendationsStreamFrame,
} from "@/api/awareness";

// Mock BEFORE importing the store so the store sees our stub.
vi.mock("@/api/awareness", async (orig) => {
  const real = (await orig()) as Record<string, unknown>;
  return {
    ...real,
    connectAwarenessWs: vi.fn(),
  };
});

import * as awarenessApi from "@/api/awareness";
import { useAwarenessStore } from "../useAwarenessStore";

const connectMock = awarenessApi.connectAwarenessWs as unknown as Mock;

interface Driver {
  handlers: AwarenessWsHandlers;
  handle: {
    send: Mock;
    close: Mock;
    closed: boolean;
  };
}

function _ctx(): MissionContext {
  return {
    state: {
      pos_ned_m: { x: 0, y: 0, z: -10_000 },
      vel_ned_mps: { x: 200, y: 0, z: -50 },
      altitude_m: 10_000,
      mach: 1.5,
      speed_mps: 500,
      accel_body_g: 3.0,
      mass_kg: 50.0,
      fuel_remaining_pct: 60.0,
    },
  };
}

function _rec(
  severity: Recommendation["severity"],
  rule_id = "R-XXX",
): Recommendation {
  return {
    rule_id,
    severity,
    title: `${rule_id} title`,
    rationale: "because",
    action: "record_violation",
  };
}

function _frame(
  recs: Recommendation[],
  overall: RecommendationsStreamFrame["overall_severity"],
  tick: number,
): RecommendationsStreamFrame {
  return {
    type: "recommendations",
    recommendations: recs,
    overall_severity: overall,
    tick,
  };
}

let lastDriver: Driver | null = null;

beforeEach(() => {
  setActivePinia(createPinia());
  lastDriver = null;
  connectMock.mockReset();
  connectMock.mockImplementation(
    (handlers: AwarenessWsHandlers): AwarenessWsHandle => {
      const driver: Driver = {
        handlers,
        handle: {
          send: vi.fn(),
          close: vi.fn(),
          closed: false,
        },
      };
      lastDriver = driver;
      // The real `closed` getter; vitest mocks satisfy the structural type.
      return {
        send: driver.handle.send as unknown as AwarenessWsHandle["send"],
        close: () => {
          driver.handle.closed = true;
          driver.handle.close();
        },
        get closed() {
          return driver.handle.closed;
        },
      };
    },
  );
});

afterEach(() => {
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Defaults
// ---------------------------------------------------------------------------

describe("useAwarenessStore — defaults", () => {
  it("starts idle with empty recommendations + null severity + tick=-1", () => {
    const s = useAwarenessStore();
    expect(s.recommendations).toEqual([]);
    expect(s.overallSeverity).toBeNull();
    expect(s.lastTick).toBe(-1);
    expect(s.lastError).toBeNull();
    expect(s.connState).toBe("idle");
    expect(s.isLive).toBe(false);
  });

  it("counts is zero across every severity initially", () => {
    const s = useAwarenessStore();
    expect(s.counts).toEqual({ critical: 0, warning: 0, info: 0 });
  });

  it("pushContext returns false before subscribe", () => {
    const s = useAwarenessStore();
    expect(s.pushContext(_ctx())).toBe(false);
    expect(connectMock).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Subscribe / unsubscribe + refcount
// ---------------------------------------------------------------------------

describe("useAwarenessStore — subscribe/unsubscribe", () => {
  it("subscribe opens exactly one WS handle", () => {
    const s = useAwarenessStore();
    s.subscribe();
    expect(connectMock).toHaveBeenCalledTimes(1);
    expect(s.connState).toBe("connecting");
    expect(s._refCount()).toBe(1);
  });

  it("subscribing twice does NOT open a second socket", () => {
    const s = useAwarenessStore();
    s.subscribe();
    s.subscribe();
    expect(connectMock).toHaveBeenCalledTimes(1);
    expect(s._refCount()).toBe(2);
  });

  it("unsubscribe decrements the refcount; only the last tears down", () => {
    const s = useAwarenessStore();
    s.subscribe();
    s.subscribe();
    s.unsubscribe();
    expect(lastDriver!.handle.close).not.toHaveBeenCalled();
    expect(s._refCount()).toBe(1);
    s.unsubscribe();
    expect(lastDriver!.handle.close).toHaveBeenCalledTimes(1);
    expect(s._refCount()).toBe(0);
    expect(s.connState).toBe("idle");
  });

  it("unsubscribe on a non-subscribed store is a no-op", () => {
    const s = useAwarenessStore();
    expect(() => s.unsubscribe()).not.toThrow();
    expect(s._refCount()).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// Frame application
// ---------------------------------------------------------------------------

describe("useAwarenessStore — frame application", () => {
  it("applies a recommendations frame to state", () => {
    const s = useAwarenessStore();
    s.subscribe();
    const recs = [_rec("critical", "R-001"), _rec("info", "R-004")];
    lastDriver!.handlers.onFrame(_frame(recs, "critical", 1));
    expect(s.recommendations).toEqual(recs);
    expect(s.overallSeverity).toBe("critical");
    expect(s.lastTick).toBe(1);
    expect(s.connState).toBe("open");
    expect(s.isLive).toBe(true);
  });

  it("counts mirror the recommendation list", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(
      _frame(
        [
          _rec("critical", "R-001"),
          _rec("warning", "R-006"),
          _rec("warning", "R-007"),
          _rec("info", "R-004"),
        ],
        "critical",
        2,
      ),
    );
    expect(s.counts).toEqual({ critical: 1, warning: 2, info: 1 });
  });

  it("drops out-of-order frames (tick monotonicity)", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(
      _frame([_rec("warning", "R-006")], "warning", 5),
    );
    expect(s.lastTick).toBe(5);
    // Late-arriving older frame is ignored.
    lastDriver!.handlers.onFrame(_frame([_rec("info", "R-004")], "info", 3));
    expect(s.lastTick).toBe(5);
    expect(s.overallSeverity).toBe("warning");
  });

  it("a fresh empty frame resets severity to null", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(
      _frame([_rec("critical", "R-001")], "critical", 1),
    );
    expect(s.overallSeverity).toBe("critical");
    lastDriver!.handlers.onFrame(_frame([], null, 2));
    expect(s.recommendations).toEqual([]);
    expect(s.overallSeverity).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Error frames
// ---------------------------------------------------------------------------

describe("useAwarenessStore — error frames", () => {
  it("error frame populates lastError, does NOT clear the rec list", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(
      _frame([_rec("critical", "R-001")], "critical", 1),
    );
    const err: AwarenessWsError = {
      type: "error",
      detail: "Field required",
      loc: ["state"],
      tick: 2,
    };
    lastDriver!.handlers.onError?.(err);
    expect(s.lastError).toEqual(err);
    // List is preserved — last good state stays visible.
    expect(s.recommendations.length).toBe(1);
    expect(s.overallSeverity).toBe("critical");
  });

  it("next valid frame clears lastError", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onError?.({
      type: "error",
      detail: "x",
      loc: [],
      tick: 1,
    });
    expect(s.lastError).not.toBeNull();
    lastDriver!.handlers.onFrame(_frame([], null, 2));
    expect(s.lastError).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// pushContext
// ---------------------------------------------------------------------------

describe("useAwarenessStore — pushContext", () => {
  it("forwards a context to the underlying handle when subscribed", () => {
    const s = useAwarenessStore();
    s.subscribe();
    const ctx = _ctx();
    const sent = s.pushContext(ctx);
    expect(sent).toBe(true);
    expect(lastDriver!.handle.send).toHaveBeenCalledWith(ctx);
  });
});

// ---------------------------------------------------------------------------
// reset()
// ---------------------------------------------------------------------------

describe("useAwarenessStore — reset", () => {
  it("clears local cache without tearing down the socket", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(
      _frame([_rec("warning", "R-006")], "warning", 7),
    );
    s.reset();
    expect(s.recommendations).toEqual([]);
    expect(s.overallSeverity).toBeNull();
    expect(s.lastTick).toBe(-1);
    expect(s.lastError).toBeNull();
    expect(lastDriver!.handle.close).not.toHaveBeenCalled();
    expect(s._refCount()).toBe(1);
  });
});

// ---------------------------------------------------------------------------
// Connection state transitions
// ---------------------------------------------------------------------------

describe("useAwarenessStore — connection state", () => {
  it("transitions idle → connecting → open on first frame", () => {
    const s = useAwarenessStore();
    expect(s.connState).toBe("idle");
    s.subscribe();
    expect(s.connState).toBe("connecting");
    lastDriver!.handlers.onFrame(_frame([], null, 0));
    expect(s.connState).toBe("open");
  });

  it("transitions open → closed on onClose, idle after last unsubscribe", () => {
    const s = useAwarenessStore();
    s.subscribe();
    lastDriver!.handlers.onFrame(_frame([], null, 0));
    expect(s.connState).toBe("open");
    lastDriver!.handlers.onClose?.(1006);
    expect(s.connState).toBe("closed");
    s.unsubscribe();
    expect(s.connState).toBe("idle");
  });
});
