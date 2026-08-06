/**
 * Vitest unit tests for ``useVerifyStore`` — Phase 13 J-13.4.
 *
 * Covers the contract Stage 5 relies on:
 *
 *   * Migration: pre-J-13.4 drafts with the old ``tsan`` suite key
 *     load into the new ``sanitizer`` slot without losing counters.
 *   * ``runSuites`` eagerly flips the targeted suites to ``running``
 *     before the POST roundtrip so the UI shows immediate feedback.
 *   * Transport errors are captured into ``lastError`` + flip the
 *     suites to ``error`` status rather than silently leaving them
 *     in ``running``.
 *   * The golden-picker state is still reachable (preserved API).
 *
 * The WebSocket streaming path is exercised end-to-end via the Python
 * backend tests; here we assert the store's own state projection.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import * as verifyApi from "../../api/verify";
import { useVerifyStore } from "../useVerifyStore";
import { useVehicleStore } from "../useVehicleStore";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import { useGncStore } from "../useGncStore";
import { freshSuiteResult } from "../../types/verify";

/**
 * Minimal in-memory localStorage shim. Vitest's default node env doesn't
 * provide one and we don't want to pull in jsdom/happy-dom just for this
 * spec. Anything that exercises the `Storage` interface is good enough
 * for the migration + persistence tests.
 */
function installLocalStorageShim(): void {
  const store = new Map<string, string>();
  const shim: Storage = {
    get length(): number {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k);
    },
    setItem: (k: string, v: string) => {
      store.set(k, String(v));
    },
  };
  (globalThis as any).localStorage = shim;
}

function makeSuiteReport(
  suite: verifyApi.SuiteId,
  status: verifyApi.SuiteStatus = "pass",
): verifyApi.SuiteReport {
  return {
    suite,
    status,
    duration_s: 0.25,
    cases_total: 1,
    cases_passed: status === "pass" ? 1 : 0,
    cases_failed: status === "fail" || status === "error" ? 1 : 0,
    cases_skipped: status === "skip" ? 1 : 0,
    issues: [],
    metrics: {},
    summary: `${suite}:${status}`,
  };
}

function makeVerifyReport(
  jobId: string,
  suites: verifyApi.SuiteId[],
): verifyApi.VerifyJobReport {
  return {
    job_id: jobId,
    overall_status: "pass",
    started_at: 1717000000,
    finished_at: 1717000001,
    duration_s: 1,
    vehicle_id: "vehicle-1",
    vehicle_signed_hash: "b".repeat(64),
    simulation_scenario_id: "mission-1",
    rocket_id: "rocket-1",
    gnc_id: "gnc-1",
    request_hash: "a".repeat(64),
    gnc_acceptance: null,
    fleet_acceptance: null,
    suites: suites.map((suite) => makeSuiteReport(suite)),
    audit_id: "audit-1",
    signed_at: null,
    signed_by: null,
    signed_hash: null,
    signature: null,
    signed_hash_algorithm_version: 3,
    signing_public_key_b64: null,
    sign_audit_id: null,
  };
}

class ControlledWebSocket {
  static readonly CLOSED = 3;
  static instances: ControlledWebSocket[] = [];

  readyState = 1;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;

  constructor() {
    ControlledWebSocket.instances.push(this);
  }

  close(): void {
    this.readyState = ControlledWebSocket.CLOSED;
  }

  open(): void {
    this.onopen?.(new Event("open"));
  }

  fail(): void {
    this.onerror?.(new Event("error"));
  }

  message(data: unknown): void {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent);
  }
}

beforeEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  ControlledWebSocket.instances = [];
  setActivePinia(createPinia());
  installLocalStorageShim();
  localStorage.removeItem("jihad.verify.draft.v1");
});

describe("useVerifyStore — draft shape + migration", () => {
  it("starts with four idle suites and no aggregate metadata", () => {
    const store = useVerifyStore();
    expect(Object.keys(store.draft.suites).sort()).toEqual([
      "differential",
      "property",
      "sanitizer",
      "sentinel",
    ]);
    for (const s of Object.values(store.draft.suites)) {
      expect(s.status).toBe("idle");
      expect(s.metrics).toEqual({});
      expect(s.issues).toEqual([]);
    }
    expect(store.draft.lastAggregateJobId).toBeNull();
    expect(store.draft.lastOverallStatus).toBeNull();
    expect(store.draft.lastAuditId).toBeNull();
  });

  it('migrates a legacy draft that stored the suite as "tsan"', () => {
    const legacy = {
      createdAt: "2026-05-08T00:00:00Z",
      suites: {
        property: { ...freshSuiteResult(), status: "pass" },
        differential: freshSuiteResult(),
        sentinel: freshSuiteResult(),
        tsan: {
          ...freshSuiteResult(),
          status: "pass",
          note: "legacy tsan row",
        },
      },
    };
    localStorage.setItem("jihad.verify.draft.v1", JSON.stringify(legacy));

    const store = useVerifyStore();
    expect(store.draft.suites.sanitizer.status).toBe("pass");
    expect(store.draft.suites.sanitizer.note).toBe("legacy tsan row");
    // The old key must not leak — draft has exactly four suites.
    expect(Object.keys(store.draft.suites)).toHaveLength(4);
    expect("tsan" in store.draft.suites).toBe(false);
  });

  it("prefers a sanitizer entry over a tsan entry when both exist", () => {
    const legacy = {
      suites: {
        property: freshSuiteResult(),
        differential: freshSuiteResult(),
        sentinel: freshSuiteResult(),
        sanitizer: { ...freshSuiteResult(), status: "pass", note: "new" },
        tsan: { ...freshSuiteResult(), status: "fail", note: "old" },
      },
    };
    localStorage.setItem("jihad.verify.draft.v1", JSON.stringify(legacy));

    const store = useVerifyStore();
    expect(store.draft.suites.sanitizer.note).toBe("new");
  });
});

describe("useVerifyStore — runSuites backend wiring", () => {
  it("uses an authenticated one-use ticket for the Verify WebSocket URL", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: { ticket: "ticket+/with-sensitive-chars", expires_at: 1234 },
    } as never);

    const ticket = await verifyApi.requestVerifyStreamTicket("job/a");
    expect(post).toHaveBeenCalledWith("/verify/jobs/job%2Fa/stream-ticket", {});
    const previousWindow = (globalThis as any).window;
    (globalThis as any).window = {
      location: { protocol: "https:", host: "example.test" },
    };
    try {
      const url = verifyApi.verifyJobWsUrl("job/a", ticket.ticket);
      expect(url).toContain("/api/verify/jobs/job%2Fa/stream?ticket=");
      expect(url).toContain("ticket%2B%2Fwith-sensitive-chars");
      expect(url.toLowerCase()).not.toContain("bearer");
    } finally {
      if (previousWindow === undefined) delete (globalThis as any).window;
      else (globalThis as any).window = previousWindow;
    }
  });

  it("eagerly flips targeted suites to running and stamps job id on aggregate runs", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: { job_id: "job-abc", status: "queued", suites_total: 4 },
    } as never);

    // Force the WebSocket helper to fail so we don't hang — the store
    // falls through to polling which gives up after a timeout.
    const origWs = globalThis.WebSocket;
    (globalThis as any).WebSocket = class {
      constructor() {
        throw new Error("no ws in test env");
      }
    };

    const store = useVerifyStore();
    try {
      const p = store.runSuites([
        "property",
        "differential",
        "sentinel",
        "sanitizer",
      ]);
      // Before the promise settles the store should already show the
      // four suites as running (eager UI feedback).
      expect(store.draft.suites.property.status).toBe("running");
      expect(store.draft.suites.sanitizer.status).toBe("running");
      const jobId = await p;
      expect(jobId).toBe("job-abc");
      expect(store.draft.lastAggregateJobId).toBe("job-abc");
      expect(post).toHaveBeenCalledWith(
        "/verify/run",
        expect.objectContaining({
          suites: ["property", "differential", "sentinel", "sanitizer"],
        }),
      );
    } finally {
      (globalThis as any).WebSocket = origWs;
    }
  });

  it("captures enqueue failures without mutating the prior suite authority", async () => {
    vi.spyOn(api, "post").mockRejectedValue(new Error("network down"));
    const store = useVerifyStore();
    store.draft.suites.property = {
      ...freshSuiteResult(),
      status: "pass",
      jobId: "accepted-before-failure",
    };

    const jobId = await store.runSuites(["property"]);
    expect(jobId).toBeNull();
    expect(store.lastError).toContain("network down");
    expect(store.draft.suites.property.status).toBe("pass");
    expect(store.draft.suites.property.jobId).toBe("accepted-before-failure");
    // Aggregate fields must NOT be written on a failed enqueue.
    expect(store.draft.lastAggregateJobId).toBeNull();
  });

  it("offers durable completed-job archival only for retained-capacity failures", async () => {
    const post = vi
      .spyOn(api, "post")
      .mockRejectedValueOnce({
        response: {
          data: {
            detail: {
              message: "per-actor retained Verify job limit reached",
              reason: "verify_retained_capacity_limit",
            },
          },
        },
      })
      .mockResolvedValueOnce({ data: { jobs: [] } } as never);
    const store = useVerifyStore();

    expect(await store.runSuites(["sanitizer"])).toBeNull();
    expect(store.retainedCapacityReached).toBe(true);
    expect(store.lastError).toContain("retained Verify job limit");

    expect(await store.archiveCompletedJobs()).toBe(true);
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/verify/jobs/archive-completed",
      {},
    );
    expect(store.retainedCapacityReached).toBe(false);
    expect(store.lastError).toBeNull();
    expect(store.archiveCompletedJobsSucceeded).toBe(true);
  });

  it("does not offer archival for the concurrent active-job limit", async () => {
    vi.spyOn(api, "post").mockRejectedValueOnce({
      response: {
        data: {
          detail: {
            message: "per-actor active Verify job limit reached",
            reason: "verify_capacity_limit",
          },
        },
      },
    });
    const store = useVerifyStore();

    expect(await store.runSuites(["sanitizer"])).toBeNull();
    expect(store.retainedCapacityReached).toBe(false);
  });

  it("single-suite runs do not stamp the aggregate job id", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: { job_id: "solo", status: "queued", suites_total: 1 },
    } as never);
    const origWs = globalThis.WebSocket;
    (globalThis as any).WebSocket = class {
      constructor() {
        throw new Error("no ws");
      }
    };
    const store = useVerifyStore();
    try {
      await store.runSuites(["property"]);
      expect(store.activeJobId).toBe("solo");
      expect(store.draft.lastAggregateJobId).toBeNull();
    } finally {
      (globalThis as any).WebSocket = origWs;
    }
  });
});

describe("useVerifyStore — transport recovery and atomic run identity", () => {
  async function installAcceptedRun(jobId: string): Promise<void> {
    vi.spyOn(verifyApi, "startVerifyJob").mockResolvedValue({
      job_id: jobId,
      status: "queued",
      suites_total: 1,
    });
    vi.spyOn(verifyApi, "requestVerifyStreamTicket").mockResolvedValue({
      ticket: "stream-ticket",
      expires_at: Date.now() / 1000 + 30,
    });
    vi.spyOn(verifyApi, "verifyJobWsUrl").mockReturnValue(
      "ws://example.test/verify",
    );
    (globalThis as any).WebSocket = ControlledWebSocket;
  }

  it("falls back to polling when an opened WebSocket fails later", async () => {
    vi.useFakeTimers();
    const originalWebSocket = globalThis.WebSocket;
    try {
      await installAcceptedRun("job-ws-fallback");
      vi.spyOn(verifyApi, "getVerifyJob").mockResolvedValue({
        job_id: "job-ws-fallback",
        status: "done",
        suites_total: 1,
        suites_done: 1,
        started_at: 1,
        finished_at: 2,
        error: null,
      });
      vi.spyOn(verifyApi, "getVerifyReport").mockResolvedValue(
        makeVerifyReport("job-ws-fallback", ["property"]),
      );
      const store = useVerifyStore();
      const oldAggregate = makeVerifyReport("old-aggregate", [
        "property",
        "differential",
        "sentinel",
        "sanitizer",
      ]);
      store.lastReport = oldAggregate;

      await store.runSuites(["property"]);
      await vi.advanceTimersByTimeAsync(0);
      const socket = ControlledWebSocket.instances[0];
      expect(socket).toBeTruthy();
      socket.open();
      socket.fail();
      await vi.advanceTimersByTimeAsync(250);

      expect(verifyApi.getVerifyJob).toHaveBeenCalledWith("job-ws-fallback");
      expect(store.draft.suites.property).toMatchObject({
        status: "pass",
        jobId: "job-ws-fallback",
      });
      expect(store.activeJobId).toBeNull();
      expect(store.runInFlight).toBe(false);
      // A diagnostic single-suite report must not replace aggregate authority.
      expect(store.lastReport?.job_id).toBe("old-aggregate");
    } finally {
      (globalThis as any).WebSocket = originalWebSocket;
      vi.useRealTimers();
    }
  });

  it("detects WebSocket silence and completes the same aggregate via polling", async () => {
    vi.useFakeTimers();
    const originalWebSocket = globalThis.WebSocket;
    try {
      vi.spyOn(verifyApi, "startVerifyJob").mockResolvedValue({
        job_id: "job-silent",
        status: "queued",
        suites_total: 4,
      });
      vi.spyOn(verifyApi, "requestVerifyStreamTicket").mockResolvedValue({
        ticket: "stream-ticket",
        expires_at: Date.now() / 1000 + 30,
      });
      vi.spyOn(verifyApi, "verifyJobWsUrl").mockReturnValue(
        "ws://example.test/verify",
      );
      vi.spyOn(verifyApi, "getVerifyJob").mockResolvedValue({
        job_id: "job-silent",
        status: "done",
        suites_total: 4,
        suites_done: 4,
        started_at: 1,
        finished_at: 2,
        error: null,
      });
      vi.spyOn(verifyApi, "getVerifyReport").mockResolvedValue(
        makeVerifyReport("job-silent", [
          "property",
          "differential",
          "sentinel",
          "sanitizer",
        ]),
      );
      (globalThis as any).WebSocket = ControlledWebSocket;
      const store = useVerifyStore();
      await store.runSuites([
        "property",
        "differential",
        "sentinel",
        "sanitizer",
      ]);
      await vi.advanceTimersByTimeAsync(0);
      ControlledWebSocket.instances[0].open();

      await vi.advanceTimersByTimeAsync(15_250);

      expect(store.allPass).toBe(true);
      expect(store.passedCount).toBe(4);
      expect(store.lastReport?.job_id).toBe("job-silent");
      expect(store.runInFlight).toBe(false);
    } finally {
      (globalThis as any).WebSocket = originalWebSocket;
      vi.useRealTimers();
    }
  });

  it("turns the 120-second polling deadline into a visible terminal error", async () => {
    vi.useFakeTimers();
    const originalWebSocket = globalThis.WebSocket;
    try {
      vi.spyOn(verifyApi, "startVerifyJob").mockResolvedValue({
        job_id: "job-hung",
        status: "queued",
        suites_total: 1,
      });
      vi.spyOn(verifyApi, "requestVerifyStreamTicket").mockResolvedValue({
        ticket: "stream-ticket",
        expires_at: Date.now() / 1000 + 30,
      });
      vi.spyOn(verifyApi, "verifyJobWsUrl").mockReturnValue(
        "ws://example.test/verify",
      );
      vi.spyOn(verifyApi, "getVerifyJob").mockResolvedValue({
        job_id: "job-hung",
        status: "running",
        suites_total: 1,
        suites_done: 0,
        started_at: 1,
        finished_at: null,
        error: null,
      });
      (globalThis as any).WebSocket = class {
        constructor() {
          throw new Error("socket unavailable");
        }
      };
      const store = useVerifyStore();
      await store.runSuites(["property"]);
      await vi.advanceTimersByTimeAsync(120_000);

      expect(store.lastError).toContain(
        "did not reach a terminal state within 120 seconds",
      );
      expect(store.draft.suites.property.status).toBe("error");
      expect(store.draft.suites.property.note).toContain("120 seconds");
      expect(store.activeJobId).toBeNull();
      expect(store.runInFlight).toBe(false);
    } finally {
      (globalThis as any).WebSocket = originalWebSocket;
      vi.useRealTimers();
    }
  });

  it("serializes runs and invalidates signing only after enqueue acceptance", async () => {
    const originalWebSocket = globalThis.WebSocket;
    try {
      await installAcceptedRun("job-serialized");
      const store = useVerifyStore();
      store.draft.lastSignedAt = 1717000200;
      store.draft.lastSignedBy = "operator-x";
      store.draft.lastSignedHash = "a".repeat(64);

      expect(await store.runSuites(["property"])).toBe("job-serialized");
      expect(store.draft.lastSignedHash).toBeNull();
      expect(await store.runSuites(["differential"])).toBeNull();
      expect(verifyApi.startVerifyJob).toHaveBeenCalledTimes(1);
      expect(store.lastError).toContain("still running");

      await Promise.resolve();
      ControlledWebSocket.instances[0].message({
        type: "failed",
        error: "worker stopped",
      });
      expect(store.runInFlight).toBe(false);
    } finally {
      (globalThis as any).WebSocket = originalWebSocket;
    }
  });

  it("never treats four green suites from different jobs as one atomic PASS", () => {
    const store = useVerifyStore();
    const ids = ["property", "differential", "sentinel", "sanitizer"] as const;
    store.draft.lastAggregateJobId = "aggregate-1";
    store.draft.lastOverallStatus = "pass";
    store.lastReport = makeVerifyReport("aggregate-1", [...ids]);
    ids.forEach((id, index) => {
      store.draft.suites[id] = {
        ...freshSuiteResult(),
        status: "pass",
        jobId: index === 0 ? "aggregate-1" : `other-${index}`,
      };
    });

    expect(store.allPass).toBe(false);
    expect(store.aggregateReportCoherent).toBe(false);
    expect(store.passedCount).toBe(1);
  });

  it("keeps a multi-suite subset diagnostic and never stamps it as aggregate authority", async () => {
    const originalWebSocket = globalThis.WebSocket;
    try {
      await installAcceptedRun("job-two-suite-diagnostic");
      const store = useVerifyStore();
      await store.runSuites(["property", "sentinel"]);
      await vi.waitFor(() =>
        expect(ControlledWebSocket.instances).toHaveLength(1),
      );
      ControlledWebSocket.instances[0].message({
        type: "done",
        report: makeVerifyReport("job-two-suite-diagnostic", [
          "property",
          "sentinel",
        ]),
      });

      expect(store.draft.lastAggregateJobId).toBeNull();
      expect(store.lastReport).toBeNull();
      expect(store.allPass).toBe(false);
      expect(store.draft.suites.property.jobId).toBe(
        "job-two-suite-diagnostic",
      );
      expect(store.draft.suites.sentinel.jobId).toBe(
        "job-two-suite-diagnostic",
      );
    } finally {
      (globalThis as any).WebSocket = originalWebSocket;
    }
  });
});

describe("useVerifyStore — retained golden picker", () => {
  it("selectGoldenScenario round-trips through selectedGoldenScenarioId", () => {
    const store = useVerifyStore();
    expect(store.selectedGoldenScenarioId).toBeNull();
    store.selectGoldenScenario("Qabthah1__pitch75");
    expect(store.selectedGoldenScenarioId).toBe("Qabthah1__pitch75");
    store.selectGoldenScenario(null);
    expect(store.selectedGoldenScenarioId).toBeNull();
  });
});

/**
 * J-PIPELINE.STAGE5-UI — Rule #75 verify link sign-action tests.
 *
 * Pre-fix the store had no `signReport` action — the backend
 * `POST /api/verify/jobs/{id}/sign` endpoint shipped in
 * J-PIPELINE.RULE75.VERIFY (2026-06-05) but was a Rule #49 orphan with
 * zero Vue callers (verified by `tools/check_ui_surface_reach.py`).
 * Without it no qualification authority or FlightRelease can bind verified
 * evidence.
 *
 * These tests cover the 4 outcomes the operator can hit (success +
 * 3 documented failure modes) plus the projection onto `draft.lastSigned*`
 * that the later qualification/release flow consumes as evidence.
 */
describe("useVerifyStore — exact signing preparation authority flow", () => {
  const canonicalJson = '{"label":"صاروخ 🚀","value":1}';
  const preparation = {
    preparation_id: "prep-1",
    job_id: "job-pass",
    canonical_json: canonicalJson,
    payload_sha256: "d".repeat(64),
    byte_length: new TextEncoder().encode(canonicalJson).byteLength,
    prepared_at: 1717000150,
    prepared_by: "operator-x",
    signed_hash_algorithm_version: 3,
  };

  it("signs only the exact reviewed preparation id + digest", async () => {
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValueOnce({ data: preparation } as never)
      .mockResolvedValueOnce({
        data: {
          job_id: "job-pass",
          overall_status: "pass",
          started_at: 1717000000,
          finished_at: 1717000100,
          duration_s: 100,
          vehicle_id: null,
          simulation_scenario_id: null,
          rocket_id: null,
          gnc_id: "gnc-1",
          request_hash: "b".repeat(64),
          gnc_acceptance: null,
          suites: [],
          audit_id: null,
          signed_at: 1717000200,
          signed_by: "operator-x",
          signed_hash: "a".repeat(64),
          signature: "sig",
          signed_hash_algorithm_version: 3,
          signing_public_key_b64: "public-key",
          sign_audit_id: "audit-sign",
        },
      } as never);
    const store = useVerifyStore();
    store.draft.lastAggregateJobId = "job-pass";
    expect((await store.prepareSigningPayload())?.canonical_json).toBe(
      preparation.canonical_json,
    );
    store.setSigningAcknowledged(true);
    expect(await store.signReport(undefined, "all green")).not.toBeNull();
    expect(post).toHaveBeenNthCalledWith(
      1,
      "/verify/jobs/job-pass/signing-payload",
      {},
    );
    expect(post).toHaveBeenNthCalledWith(2, "/verify/jobs/job-pass/sign", {
      preparation_id: "prep-1",
      expected_payload_sha256: "d".repeat(64),
      summary: "all green",
    });
    expect(store.draft.lastSignedHash).toBe("a".repeat(64));
  });

  it("signReport() with no arg + no lastAggregateJobId surfaces a guided error", async () => {
    const post = vi.spyOn(api, "post");
    const store = useVerifyStore();
    // No aggregate run has happened — the draft has no job id.
    expect(store.draft.lastAggregateJobId).toBeNull();

    const report = await store.signReport();
    expect(report).toBeNull();
    expect(post).not.toHaveBeenCalled();
    expect(store.signError).toMatch(/run all suites first/i);
    // The draft sign mirror stays clean — we didn't fabricate state.
    expect(store.draft.lastSignedHash).toBeNull();
  });

  it("requires preparation and explicit acknowledgement", async () => {
    const post = vi.spyOn(api, "post");
    const store = useVerifyStore();
    store.draft.lastAggregateJobId = "job-pass";
    expect(await store.signReport()).toBeNull();
    expect(store.signError).toMatch(/prepare and review/i);
    post.mockResolvedValueOnce({ data: preparation } as never);
    await store.prepareSigningPayload();
    expect(await store.signReport()).toBeNull();
    expect(store.signError).toMatch(/acknowledge/i);
  });

  it("preparation surfaces a transport failure", async () => {
    vi.spyOn(api, "post").mockRejectedValue(new Error("ECONNREFUSED"));
    const store = useVerifyStore();
    store.draft.lastAggregateJobId = "job-x";
    expect(await store.prepareSigningPayload()).toBeNull();
    expect(store.signError).toContain("ECONNREFUSED");
    expect(store.preparingSigningPayload).toBe(false);
  });

  it("a rejected run preserves the captured sign mirror transactionally", async () => {
    // Seed a previously-signed state.
    const store = useVerifyStore();
    store.draft.lastSignedAt = 1717000200;
    store.draft.lastSignedBy = "operator-x";
    store.draft.lastSignedHash = "a".repeat(64);

    vi.spyOn(api, "post").mockRejectedValue(new Error("skip ws"));
    await store.runSuites(["property"]);

    expect(store.draft.lastSignedAt).toBe(1717000200);
    expect(store.draft.lastSignedBy).toBe("operator-x");
    expect(store.draft.lastSignedHash).toBe("a".repeat(64));
  });

  it("never trusts a persisted sign mirror after a page reload", () => {
    const persisted = {
      createdAt: "2026-06-05T00:00:00Z",
      lastAggregateJobId: "job-keep",
      lastOverallStatus: "pass",
      lastSignedAt: 1717000300,
      lastSignedBy: "reload-actor",
      lastSignedHash: "b".repeat(64),
      suites: {
        property: { ...freshSuiteResult(), status: "pass" },
        differential: { ...freshSuiteResult(), status: "pass" },
        sentinel: { ...freshSuiteResult(), status: "pass" },
        sanitizer: { ...freshSuiteResult(), status: "pass" },
      },
    };
    localStorage.setItem("jihad.verify.draft.v1", JSON.stringify(persisted));

    const store = useVerifyStore();
    expect(store.draft.lastAggregateJobId).toBe("job-keep");
    expect(store.draft.lastSignedHash).toBeNull();
    expect(store.draft.lastSignedBy).toBeNull();
    expect(store.draft.lastSignedAt).toBeNull();
  });

  it("rehydrates signing authority only from a validated server report", async () => {
    localStorage.setItem(
      "jihad.verify.draft.v1",
      JSON.stringify({
        lastAggregateJobId: "job-server",
        lastSignedHash: "untrusted-local-value",
        suites: {},
      }),
    );
    vi.spyOn(api, "get").mockResolvedValue({
      data: {
        job_id: "job-server",
        overall_status: "pass",
        started_at: 1717000000,
        finished_at: 1717000100,
        duration_s: 100,
        vehicle_id: null,
        simulation_scenario_id: null,
        rocket_id: null,
        suites: [
          makeSuiteReport("property"),
          makeSuiteReport("differential"),
          makeSuiteReport("sentinel"),
          makeSuiteReport("sanitizer"),
        ],
        audit_id: "audit-000002",
        signed_at: 1717000200,
        signed_by: "server-actor",
        signed_hash: "c".repeat(64),
        signature: "valid-server-signature",
        signed_hash_algorithm_version: 2,
        signing_public_key_b64: "server-public-key",
        sign_audit_id: "audit-000003",
      },
    } as never);

    const store = useVerifyStore();
    expect(store.draft.lastSignedHash).toBeNull();
    await store.hydrateFromServer();
    expect(api.get).toHaveBeenCalledWith("/verify/jobs/job-server/report");
    expect(store.draft.lastSignedHash).toBe("c".repeat(64));
    expect(store.draft.lastSignedBy).toBe("server-actor");
  });
});

/**
 * C6 (G3) — run-identity wiring. Pre-fix `runSuite`/`runAllSuites`
 * called `runSuites([...])` with NO extra body, so the backend never
 * received `vehicle_id` / `simulation_scenario_id` / `rocket_id` and the property +
 * differential suites always certified the default Qabthah1 preset
 * regardless of the operator's design. These tests pin the wire: the
 * store reads the live vehicle/mission Pinia state, restores incomplete
 * server signature state after reload, and forwards a complete identity.
 * Identity-bound suites fail locally before POST when any authority is
 * absent; sanitizer remains independently runnable.
 *
 * The post body is captured off the `api.post` spy — `objectContaining`
 * is deliberately NOT used so an accidentally-forwarded id (or a missing
 * one) is caught exactly.
 */
describe("useVerifyStore — C6 run-identity wiring", () => {
  function spyPost() {
    return vi.spyOn(api, "post").mockResolvedValue({
      data: { job_id: "job-id", status: "queued", suites_total: 1 },
    } as never);
  }
  function killWebSocket(): () => void {
    const orig = globalThis.WebSocket;
    (globalThis as any).WebSocket = class {
      constructor() {
        throw new Error("no ws in test env");
      }
    };
    return () => {
      (globalThis as any).WebSocket = orig;
    };
  }
  function lastPostBody(
    post: ReturnType<typeof spyPost>,
  ): Record<string, unknown> {
    const call = post.mock.calls.find((c) => c[0] === "/verify/run");
    expect(call, "expected a POST /verify/run call").toBeTruthy();
    return (call![1] ?? {}) as Record<string, unknown>;
  }

  it("rejects an identity-bound suite before POST for a fresh sandbox", async () => {
    const post = spyPost();
    const store = useVerifyStore();
    expect(await store.runSuite("property")).toBeNull();
    expect(post.mock.calls.some((call) => call[0] === "/verify/run")).toBe(
      false,
    );
    expect(store.lastError).toMatch(/catalog-backed rocket/i);
  });

  it("runs sanitizer without vehicle, mission, or rocket authority", async () => {
    const post = spyPost();
    const restore = killWebSocket();
    try {
      const store = useVerifyStore();
      await store.runSuite("sanitizer");
      expect(lastPostBody(post)).toEqual({ suites: ["sanitizer"] });
    } finally {
      restore();
    }
  });

  it("rejects a catalog clone while its vehicle and mission remain unsigned", async () => {
    const post = spyPost();
    const vehicle = useVehicleStore();
    vehicle.draft.cloneSource = "Qabthah1";
    vehicle.draft.physicsLineage = {
      kind: "library-clone",
      representativeId: "Qabthah1",
      recordedAt: "2026-06-22T00:00:00Z",
    };
    const store = useVerifyStore();
    expect(await store.runSuite("property")).toBeNull();
    expect(post.mock.calls.some((call) => call[0] === "/verify/run")).toBe(
      false,
    );
    expect(store.lastError).toMatch(/signed Vehicle, signed Mission/i);
  });

  it("rehydrates signed vehicle and mission identity before the Verify POST", async () => {
    const post = spyPost();
    const restore = killWebSocket();
    try {
      const vehicle = useVehicleStore();
      const mission = useSimulationScenarioStore();
      vehicle.serverId = "veh-hydrated";
      mission.serverId = "msn-hydrated";
      vehicle.draft.cloneSource = "Qabthah1";
      vehicle.draft.physicsLineage = {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-22T00:00:00Z",
      };
      const refreshOrder: string[] = [];
      vi.spyOn(vehicle, "rehydrateServerRecord").mockImplementation(
        async () => {
          refreshOrder.push("vehicle");
          vehicle.signedAt = "2026-08-02T00:00:00Z";
          vehicle.signedHash = "a".repeat(64);
          return true;
        },
      );
      vi.spyOn(mission, "rehydrateServerRecord").mockImplementation(
        async () => {
          refreshOrder.push("mission");
          mission.signedAt = "2026-08-02T00:00:00Z";
          mission.signedHash = "b".repeat(64);
          return true;
        },
      );

      const store = useVerifyStore();
      await store.runSuite("differential");

      expect(refreshOrder.sort()).toEqual(["mission", "vehicle"]);
      expect(lastPostBody(post)).toEqual({
        vehicle_id: "veh-hydrated",
        simulation_scenario_id: "msn-hydrated",
        rocket_id: "Qabthah1",
        suites: ["differential"],
      });
    } finally {
      restore();
    }
  });

  it("forwards vehicle_id + simulation_scenario_id only once signed, plus rocket_id", async () => {
    const post = spyPost();
    const restore = killWebSocket();
    try {
      const vehicle = useVehicleStore();
      const mission = useSimulationScenarioStore();
      const gnc = useGncStore();
      vehicle.draft.cloneSource = "Qabthah1";
      vehicle.draft.physicsLineage = {
        kind: "library-clone",
        representativeId: "Qabthah1",
        recordedAt: "2026-06-22T00:00:00Z",
      };
      vehicle.serverId = "veh-1";
      vehicle.signedAt = "2026-06-29T00:00:00Z";
      vehicle.signedHash = "a".repeat(64);
      mission.serverId = "msn-1";
      mission.signedAt = "2026-06-29T00:00:00Z";
      mission.signedHash = "b".repeat(64);
      gnc.serverId = "gnc-1";
      gnc.signedAt = "2026-06-29T00:00:00Z";
      gnc.signedHash = "c".repeat(64);

      const store = useVerifyStore();
      store.draft.acceptanceTargets = {
        riseTimeMaxS: 0.7,
        settlingTimeMaxS: 2.4,
        commandToMotionLagMaxMs: 35,
      };
      store.draft.fleetAcceptance = {
        jobId: "fleet-1",
        status: "pass",
        failedCells: 0,
        error: null,
      };
      await store.runAllSuites();
      const body = lastPostBody(post);
      expect(body.vehicle_id).toBe("veh-1");
      expect(body.simulation_scenario_id).toBe("msn-1");
      expect(body.rocket_id).toBe("Qabthah1");
      expect(body.gnc_id).toBe("gnc-1");
      expect(body.fleet_job_id).toBe("fleet-1");
      expect(body.acceptance_targets).toEqual({
        rise_time_max_s: 0.7,
        settling_time_max_s: 2.4,
        command_to_motion_lag_max_ms: 35,
      });
      expect(body.suites).toEqual([
        "property",
        "differential",
        "sentinel",
        "sanitizer",
      ]);
    } finally {
      restore();
    }
  });

  it("rejects a signed from-scratch design that has no catalog rocket lineage", async () => {
    const post = spyPost();
    const vehicle = useVehicleStore();
    const mission = useSimulationScenarioStore();
    vehicle.serverId = "veh-2";
    vehicle.signedAt = "2026-06-29T00:00:00Z";
    vehicle.signedHash = "a".repeat(64);
    mission.serverId = "msn-2";
    mission.signedAt = "2026-06-29T00:00:00Z";
    mission.signedHash = "b".repeat(64);
    const store = useVerifyStore();
    expect(await store.runSuite("property")).toBeNull();
    expect(post.mock.calls.some((call) => call[0] === "/verify/run")).toBe(
      false,
    );
    expect(store.lastError).toMatch(/catalog rocket lineage/i);
  });
});
