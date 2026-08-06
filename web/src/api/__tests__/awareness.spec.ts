/**
 * Vitest unit tests for the /api/awareness client (R5.14).
 *
 * Covers the HTTP surface (fetchRecommendations / fetchImpactPrediction
 * / dominantSeverity / tone tables) plus the WS surface
 * (`connectAwarenessWs`) — auth-token query string, send-while-
 * connecting queue, frame dispatch, error frame handling, and the
 * close-disables-reconnect semantics.
 *
 * @req SR-AWARE-001
 * @req SR-AWARE-WS-001
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import * as client from "../client";
import {
  fetchRecommendations,
  fetchImpactPrediction,
  dominantSeverity,
  SEVERITY_TONE,
  SEVERITY_BAR_TONE,
  connectAwarenessWs,
  type AwarenessWsError,
  type ImpactPrediction,
  type MissionContext,
  type Recommendation,
  type RecommendationsResponse,
  type RecommendationsStreamFrame,
} from "../awareness";

beforeEach(() => {
  vi.restoreAllMocks();
});

function _ctx(): MissionContext {
  return {
    state: {
      pos_ned_m: { x: 0, y: 0, z: -10000 },
      vel_ned_mps: { x: 200, y: 0, z: -50 },
      altitude_m: 10000,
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

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

describe("awareness — POST /awareness/recommend", () => {
  it("forwards the context body to the server", async () => {
    const body: RecommendationsResponse = { recommendations: [] };
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: body } as never);
    const ctx = _ctx();
    const out = await fetchRecommendations(ctx);
    expect(spy).toHaveBeenCalledWith("/awareness/recommend", ctx);
    expect(out.recommendations).toEqual([]);
  });
});

describe("awareness — POST /awareness/impact", () => {
  it("forwards state + overrides + target", async () => {
    const fake: ImpactPrediction = {
      predicted_impact_pos_ned_m: { x: 50000, y: 0, z: 0 },
      time_to_impact_s: 90.0,
      horizontal_range_m: 50000,
      miss_distance_m: 0,
      integration_steps: 1800,
      converged: true,
    };
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: fake } as never);
    const out = await fetchImpactPrediction({
      state: _ctx().state,
      target_pos_ned_m: { x: 50000, y: 0, z: 0 },
      drag_coeff: 0.3,
    });
    expect(spy).toHaveBeenCalledWith(
      "/awareness/impact",
      expect.objectContaining({
        state: _ctx().state,
        target_pos_ned_m: { x: 50000, y: 0, z: 0 },
        drag_coeff: 0.3,
      }),
    );
    expect(out.converged).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Pure UI helpers
// ---------------------------------------------------------------------------

describe("awareness — dominantSeverity", () => {
  it("picks critical when present", () => {
    expect(dominantSeverity([_rec("warning"), _rec("critical")])).toBe(
      "critical",
    );
  });

  it("falls back to warning, then info, then null", () => {
    expect(dominantSeverity([_rec("info"), _rec("warning")])).toBe("warning");
    expect(dominantSeverity([_rec("info")])).toBe("info");
    expect(dominantSeverity([])).toBe(null);
  });
});

describe("awareness — tone tables", () => {
  it("SEVERITY_TONE has all 3 severities", () => {
    expect(Object.keys(SEVERITY_TONE).sort()).toEqual([
      "critical",
      "info",
      "warning",
    ]);
  });

  it("SEVERITY_BAR_TONE has all 3 severities", () => {
    expect(Object.keys(SEVERITY_BAR_TONE).sort()).toEqual([
      "critical",
      "info",
      "warning",
    ]);
  });
});

// ---------------------------------------------------------------------------
// WebSocket — connectAwarenessWs
// ---------------------------------------------------------------------------

/**
 * Minimal in-memory WebSocket stub. Mirrors the parts of the
 * browser WebSocket API that connectAwarenessWs touches:
 *   - addEventListener('open' | 'message' | 'close' | 'error')
 *   - readyState (CONNECTING | OPEN | CLOSED)
 *   - send() / close()
 *
 * Test helpers (`pushOpen`, `pushMessage`, `pushClose`) let each
 * test drive the connector through its lifecycle deterministically.
 */
class FakeWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  readyState = FakeWebSocket.CONNECTING;
  url: string;
  sent: string[] = [];
  closedWith: number | null = null;
  private listeners = new Map<string, Array<(ev: unknown) => void>>();

  constructor(url: string) {
    this.url = url;
  }

  addEventListener(type: string, fn: (ev: unknown) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type)!.push(fn);
  }

  send(payload: string) {
    if (this.readyState !== FakeWebSocket.OPEN) {
      throw new Error("not open");
    }
    this.sent.push(payload);
  }

  close(code = 1000) {
    if (this.readyState === FakeWebSocket.CLOSED) return;
    this.readyState = FakeWebSocket.CLOSED;
    this.closedWith = code;
    this.dispatch("close", { code });
  }

  // Test helpers ───────────────────────────────────────────────────
  pushOpen() {
    this.readyState = FakeWebSocket.OPEN;
    this.dispatch("open", {});
  }

  pushMessage(payload: unknown) {
    this.dispatch("message", { data: JSON.stringify(payload) });
  }

  pushRawMessage(raw: string) {
    this.dispatch("message", { data: raw });
  }

  pushClose(code: number) {
    this.readyState = FakeWebSocket.CLOSED;
    this.closedWith = code;
    this.dispatch("close", { code });
  }

  pushError() {
    this.dispatch("error", {});
  }

  private dispatch(type: string, ev: unknown) {
    const handlers = this.listeners.get(type) ?? [];
    for (const fn of handlers) fn(ev);
  }
}

interface WsScope {
  sockets: FakeWebSocket[];
  restore: () => void;
}

function installFakeWebSocket(): WsScope {
  const sockets: FakeWebSocket[] = [];
  const realWs = globalThis.WebSocket;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (globalThis as any).WebSocket = function (url: string) {
    const s = new FakeWebSocket(url);
    sockets.push(s);
    return s;
  };
  (globalThis.WebSocket as unknown as { CONNECTING: number }).CONNECTING =
    FakeWebSocket.CONNECTING;
  (globalThis.WebSocket as unknown as { OPEN: number }).OPEN =
    FakeWebSocket.OPEN;
  (globalThis.WebSocket as unknown as { CLOSED: number }).CLOSED =
    FakeWebSocket.CLOSED;
  return {
    sockets,
    restore() {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      (globalThis as any).WebSocket = realWs;
    },
  };
}

function _ctxCritical(): MissionContext {
  return {
    state: _ctx().state,
    envelope: { altitude_max_m: 80_000 },
  };
}

describe("connectAwarenessWs — connection + auth", () => {
  let scope: WsScope;
  beforeEach(() => {
    scope = installFakeWebSocket();
    vi.spyOn(client, "getAuthToken").mockReturnValue("mock-bearer");
    vi.spyOn(client, "wsUrl").mockImplementation(
      (p: string) => `ws://test.invalid${p}`,
    );
    vi.useFakeTimers();
  });
  afterEach(() => {
    scope.restore();
    vi.useRealTimers();
  });

  it("appends the bearer token as ?token= query parameter", () => {
    const h = connectAwarenessWs({ onFrame: () => {} });
    expect(scope.sockets.length).toBe(1);
    expect(scope.sockets[0].url).toContain("/api/awareness/ws");
    expect(scope.sockets[0].url).toContain("token=mock-bearer");
    h.close();
  });

  it("fires onOpen when the socket opens", () => {
    const onOpen = vi.fn();
    const h = connectAwarenessWs({ onFrame: () => {}, onOpen });
    scope.sockets[0].pushOpen();
    expect(onOpen).toHaveBeenCalledTimes(1);
    h.close();
  });
});

describe("connectAwarenessWs — frame dispatch", () => {
  let scope: WsScope;
  beforeEach(() => {
    scope = installFakeWebSocket();
    vi.spyOn(client, "getAuthToken").mockReturnValue("mock-bearer");
    vi.spyOn(client, "wsUrl").mockImplementation((p) => `ws://x${p}`);
    vi.useFakeTimers();
  });
  afterEach(() => {
    scope.restore();
    vi.useRealTimers();
  });

  it("forwards recommendations frames to onFrame", () => {
    const onFrame = vi.fn();
    const h = connectAwarenessWs({ onFrame });
    scope.sockets[0].pushOpen();
    const frame: RecommendationsStreamFrame = {
      type: "recommendations",
      recommendations: [
        {
          rule_id: "R-001",
          severity: "critical",
          title: "t",
          rationale: "r",
          action: "record_violation",
        },
      ],
      overall_severity: "critical",
      tick: 1,
    };
    scope.sockets[0].pushMessage(frame);
    expect(onFrame).toHaveBeenCalledTimes(1);
    expect(onFrame).toHaveBeenCalledWith(frame);
    h.close();
  });

  it("forwards error frames to onError, not onFrame", () => {
    const onFrame = vi.fn();
    const onError = vi.fn();
    const h = connectAwarenessWs({ onFrame, onError });
    scope.sockets[0].pushOpen();
    const err: AwarenessWsError = {
      type: "error",
      detail: "Field required",
      loc: ["state"],
      tick: 1,
    };
    scope.sockets[0].pushMessage(err);
    expect(onFrame).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledWith(err);
    h.close();
  });

  it("silently ignores malformed JSON", () => {
    const onFrame = vi.fn();
    const h = connectAwarenessWs({ onFrame });
    scope.sockets[0].pushOpen();
    expect(() => scope.sockets[0].pushRawMessage("not-json")).not.toThrow();
    expect(onFrame).not.toHaveBeenCalled();
    h.close();
  });
});

describe("connectAwarenessWs — send queue", () => {
  let scope: WsScope;
  beforeEach(() => {
    scope = installFakeWebSocket();
    vi.spyOn(client, "getAuthToken").mockReturnValue("tok");
    vi.spyOn(client, "wsUrl").mockImplementation((p) => `ws://x${p}`);
    vi.useFakeTimers();
  });
  afterEach(() => {
    scope.restore();
    vi.useRealTimers();
  });

  it("queues sends that happen before the socket opens, flushes on open", () => {
    const h = connectAwarenessWs({ onFrame: () => {} });
    // Socket is CONNECTING — send should NOT throw.
    expect(() => h.send(_ctxCritical())).not.toThrow();
    expect(scope.sockets[0].sent).toEqual([]);
    // Open event flushes the queue.
    scope.sockets[0].pushOpen();
    expect(scope.sockets[0].sent.length).toBe(1);
    const parsed = JSON.parse(scope.sockets[0].sent[0]) as MissionContext;
    expect(parsed.state.altitude_m).toBe(10_000);
    h.close();
  });

  it("sends immediately when the socket is already open", () => {
    const h = connectAwarenessWs({ onFrame: () => {} });
    scope.sockets[0].pushOpen();
    h.send(_ctxCritical());
    expect(scope.sockets[0].sent.length).toBe(1);
    h.close();
  });
});

describe("connectAwarenessWs — close + reconnect", () => {
  let scope: WsScope;
  beforeEach(() => {
    scope = installFakeWebSocket();
    vi.spyOn(client, "getAuthToken").mockReturnValue("tok");
    vi.spyOn(client, "wsUrl").mockImplementation((p) => `ws://x${p}`);
    vi.useFakeTimers();
  });
  afterEach(() => {
    scope.restore();
    vi.useRealTimers();
  });

  it("reconnects with backoff when the server drops the connection", () => {
    const onClose = vi.fn();
    const h = connectAwarenessWs({ onFrame: () => {}, onClose });
    scope.sockets[0].pushOpen();
    scope.sockets[0].pushClose(1006); // abnormal close → backoff retry
    expect(onClose).toHaveBeenCalledWith(1006);
    expect(scope.sockets.length).toBe(1);
    vi.advanceTimersByTime(1500);
    expect(scope.sockets.length).toBe(2);
    h.close();
  });

  it("does NOT reconnect on auth failure (4401)", () => {
    const onClose = vi.fn();
    const h = connectAwarenessWs({ onFrame: () => {}, onClose });
    scope.sockets[0].pushClose(4401);
    vi.advanceTimersByTime(60_000);
    expect(scope.sockets.length).toBe(1);
    expect(h.closed).toBe(true);
  });

  it("manual close() disables future reconnects", () => {
    const h = connectAwarenessWs({ onFrame: () => {} });
    scope.sockets[0].pushOpen();
    h.close();
    scope.sockets[0].pushClose(1006);
    vi.advanceTimersByTime(60_000);
    expect(scope.sockets.length).toBe(1);
    expect(h.closed).toBe(true);
  });

  it("after close(), send() is a silent no-op", () => {
    const h = connectAwarenessWs({ onFrame: () => {} });
    scope.sockets[0].pushOpen();
    h.close();
    expect(() => h.send(_ctxCritical())).not.toThrow();
    // No additional sends were buffered — close clears the queue.
    expect(scope.sockets[0].sent).toEqual([]);
  });
});
