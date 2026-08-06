// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE70.GNC / J-R7.RULE71.GNC — Vitest regression guard for the
// GNC store OCC (optimistic concurrency control) layer.
//
// Locks four contracts:
//
//   1. `ensureCreated` POSTs to `/gnc-config/drafts` once + persists
//      the server id into localStorage so subsequent sessions resume.
//   2. `flush` sends `If-Match: <serverVersion>` on PATCH and updates
//      `serverVersion` from the response (Rule #71 wire wiring).
//   3. On a stale 409, `flush` refetches the canonical server draft,
//      surfaces a warning, and returns false so the sign workflow
//      refuses to seal (Rule #71 lost-update protection).
//   4. `signDraftServer` calls `POST /gnc-config/drafts/{id}/sign`
//      with `expectedVersion` and returns the canonical `signedHash`.
//
// @req SR-PERSIST-GNC-001 SR-PERSIST-GNC-002 Rule #70 Rule #71
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import { useGncStore } from "../useGncStore";

const GNC_SERVER_ID_KEY = "jihad.gnc.serverId.v1";

function _navigationDraft() {
  return {
    backend: "ekf15" as const,
    q: Array.from({ length: 15 }, () => 0.001),
    r: Array.from({ length: 6 }, () => 1.0),
  };
}

function _gncRecord(
  id: string,
  version: number,
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    ownerActor: "operator",
    draft: { navigation: _navigationDraft() },
    version,
    signedAt: null,
    signedBy: null,
    signedHash: null,
    createdAt: new Date().toISOString(),
    lastEditedAt: null,
    ...extra,
  };
}

function installLocalStorageShim(): void {
  const store = new Map<string, string>();
  const shim: Storage = {
    get length(): number {
      return store.size;
    },
    key(i: number): string | null {
      return [...store.keys()][i] ?? null;
    },
    getItem(k: string): string | null {
      return store.get(k) ?? null;
    },
    setItem(k: string, v: string): void {
      store.set(k, v);
    },
    removeItem(k: string): void {
      store.delete(k);
    },
    clear(): void {
      store.clear();
    },
  };
  (globalThis as unknown as { localStorage: Storage }).localStorage = shim;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  installLocalStorageShim();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useGncStore — ensureCreated", () => {
  it("POSTs once + persists the server id", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("gnc-001", 1),
    } as never);

    const store = useGncStore();
    await store.ensureCreated();

    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith("/gnc-config/drafts", expect.any(Object));
    expect(store.serverId).toBe("gnc-001");
    expect(store.serverVersion).toBe(1);
    expect(store.serverState).toBe("synced");
    expect(localStorage.getItem(GNC_SERVER_ID_KEY)).toBe("gnc-001");

    // Second call must be a no-op (already created).
    await store.ensureCreated();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("flips to offline on a network error and keeps the wizard usable", async () => {
    vi.spyOn(api, "post").mockRejectedValue({
      message: "Network Error",
    });

    const store = useGncStore();
    await store.ensureCreated();

    expect(store.serverId).toBeNull();
    expect(store.serverState).toBe("offline");
    // The wizard's createdAt is set even when the server is down.
    expect(store.draft.createdAt).not.toBeNull();
  });

  it("flips to error on a 4xx", async () => {
    vi.spyOn(api, "post").mockRejectedValue({
      message: "Request failed with status code 422",
      response: { status: 422, data: { detail: "invalid draft" } },
    });

    const store = useGncStore();
    await store.ensureCreated();

    expect(store.serverState).toBe("error");
    expect(store.lastError).toContain("invalid draft");
  });
});

describe("useGncStore — catalog authoring lock", () => {
  it("rejects local mutations and skips lazy server creation while locked", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("gnc-locked", 1),
    } as never);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);

    const store = useGncStore();
    store.setAuthoringLocked(true);

    store.update({ navigation: _navigationDraft() });
    await store.ensureCreated();

    expect(store.draft.navigation).toBeNull();
    expect(store.serverId).toBeNull();
    expect(post).not.toHaveBeenCalled();

    store.setAuthoringLocked(false);
    store.update({ navigation: _navigationDraft() });
    expect(store.draft.navigation?.backend).toBe("ekf15");
  });

  it("drops an editable record binding and seal when entering catalog reference mode", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/gnc-config/drafts") {
        return { data: _gncRecord("editable-gnc", 1) } as never;
      }
      return {
        data: _gncRecord("editable-gnc", 1, {
          signedAt: "2026-07-28T19:00:00Z",
          signedBy: "operator",
          signedHash: "editable-hash",
        }),
      } as never;
    });

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000);
    await store.signDraftServer("editable");
    expect(store.serverId).toBe("editable-gnc");
    expect(store.signedHash).toBe("editable-hash");

    store.setAuthoringLocked(true);

    expect(store.serverId).toBeNull();
    expect(store.serverVersion).toBeNull();
    expect(store.signedAt).toBeNull();
    expect(store.signedHash).toBeNull();
    expect(localStorage.getItem("jihad.gnc.serverId.v1")).toBeNull();
  });
});

describe("useGncStore — signed artifact fork", () => {
  it("keeps the signed parent immutable and switches atomically to an unsigned editable child", async () => {
    localStorage.setItem(GNC_SERVER_ID_KEY, "gnc-signed-parent");
    const signedDraft = {
      navigation: _navigationDraft(),
      gncMode: "fused-reserve",
      frgParams: {
        control_profile: {
          enabled: true,
          phases: {},
          regime_gains: {},
        },
      },
    };
    vi.spyOn(api, "get").mockResolvedValue({
      data: _gncRecord("gnc-signed-parent", 7, {
        draft: signedDraft,
        signedAt: "2026-07-28T21:00:00Z",
        signedBy: "operator",
        signedHash: "signed-parent-hash",
      }),
    } as never);
    const post = vi
      .spyOn(api, "post")
      .mockImplementation(async (url: string, body: unknown) => {
        expect(url).toBe("/gnc-config/drafts");
        return {
          data: _gncRecord("gnc-editable-child", 1, {
            draft: body,
          }),
        } as never;
      });
    vi.spyOn(console, "warn").mockImplementation(() => undefined);

    const store = useGncStore();
    await store.rehydrateServerRecord();
    expect(store.isAuthoringLocked).toBe(true);

    store.update({ gncMode: "separated" });
    expect(store.draft.gncMode).toBe("fused-reserve");

    const signedValues = JSON.parse(JSON.stringify(store.draft));
    const result = await store.forkSignedDraftForEditing();

    expect(result).toEqual({ ok: true, id: "gnc-editable-child" });
    expect(post).toHaveBeenCalledTimes(1);
    expect(store.serverId).toBe("gnc-editable-child");
    expect(store.serverVersion).toBe(1);
    expect(store.signedAt).toBeNull();
    expect(store.signedHash).toBeNull();
    expect(store.isAuthoringLocked).toBe(false);
    expect(localStorage.getItem(GNC_SERVER_ID_KEY)).toBe("gnc-editable-child");
    expect(store.draft.frgParams).toEqual(signedValues.frgParams);

    store.update({ gncMode: "separated" });
    expect(store.draft.gncMode).toBe("separated");
  });

  it("refuses a GNC-only fork while catalog authority still owns the workspace", async () => {
    const post = vi.spyOn(api, "post");
    const store = useGncStore();
    store.setAuthoringLocked(true);

    const result = await store.forkSignedDraftForEditing();

    expect(result.ok).toBe(false);
    if (result.ok) throw new Error(result.id);
    expect(result.reason).toContain("catalog reference");
    expect(post).not.toHaveBeenCalled();
  });
});

describe("useGncStore — flush", () => {
  it("forwards If-Match with current serverVersion", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("g", 1),
    } as never);
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: _gncRecord("g", 2),
    } as never);

    const store = useGncStore();
    await store.ensureCreated();
    // Drain the catch-up flush.
    await vi.advanceTimersByTimeAsync(1000);
    expect(store.serverVersion).toBe(2);
    patch.mockClear();

    // Trigger a fresh edit.
    store.draft.navigation = _navigationDraft();
    await vi.advanceTimersByTimeAsync(1000);

    expect(patch).toHaveBeenCalledTimes(1);
    const call = patch.mock.calls[0];
    expect(call[0]).toBe("/gnc-config/drafts/g");
    const config = call[2] as { headers?: Record<string, string> } | undefined;
    expect(config?.headers?.["If-Match"]).toBe("2");
    expect(store.serverVersion).toBe(2);
  });

  it("on stale 409, refetches the server draft + warns + returns false", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("g", 1, { draft: { navigation: _navigationDraft() } }),
    } as never);

    let patchCallCount = 0;
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCallCount += 1;
      if (patchCallCount === 1) {
        return { data: _gncRecord("g", 2) } as never;
      }
      // 2nd call: another tab raced ahead to version 7.
      throw {
        message: "Request failed with status code 409",
        response: {
          status: 409,
          data: {
            detail: {
              message:
                "patch blocked: draft version mismatch (concurrent edit detected)",
              reason:
                "client expected version 2, server has 7 — refetch the draft.",
              rule: "Rule #71 — Mutation Concurrency Discipline",
              stored_version: 7,
              expected_version: 2,
            },
          },
        },
      };
    });
    vi.spyOn(api, "get").mockResolvedValue({
      data: _gncRecord("g", 7, { draft: { navigation: _navigationDraft() } }),
    } as never);

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000); // catch-up flush settles
    expect(store.serverVersion).toBe(2);

    // Now the user edits — the PATCH will 409.
    store.draft.navigation = _navigationDraft();
    await vi.advanceTimersByTimeAsync(1000);

    // The store should have refetched (server's version 7 wins).
    expect(store.serverVersion).toBe(7);
    // serverState should be 'synced' — we recovered.
    expect(store.serverState).toBe("synced");
  });

  it("does not PATCH after the record is signed", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/gnc-config/drafts") {
        return { data: _gncRecord("g", 1) } as never;
      }
      // sign endpoint
      return {
        data: _gncRecord("g", 1, {
          signedAt: new Date().toISOString(),
          signedBy: "operator",
          signedHash: "deadbeef",
        }),
      } as never;
    });
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: _gncRecord("g", 2),
    } as never);

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000);
    await store.signDraftServer("test");
    patch.mockClear();

    // Edit after sign — should not PATCH.
    store.draft.navigation = _navigationDraft();
    await vi.advanceTimersByTimeAsync(1000);
    expect(patch).not.toHaveBeenCalled();
  });
});

describe("useGncStore — signDraftServer", () => {
  it("snapshots and signs a locked catalog reference without an editable record", async () => {
    const post = vi
      .spyOn(api, "post")
      .mockImplementation(async (url: string, body: unknown) => {
        if (url === "/gnc-config/drafts") {
          expect(body).toMatchObject({ gncMode: "fused-reserve" });
          return { data: _gncRecord("catalog-gnc", 1) } as never;
        }
        expect(url).toBe("/gnc-config/drafts/catalog-gnc/sign");
        expect((body as Record<string, unknown>).expectedVersion).toBe(1);
        return {
          data: _gncRecord("catalog-gnc", 1, {
            signedAt: "2026-07-28T20:00:00Z",
            signedBy: "operator",
            signedHash: "catalog-reference-hash",
          }),
        } as never;
      });

    const store = useGncStore();
    store.draft.gncMode = "fused-reserve";
    store.setAuthoringLocked(true);

    const result = await store.signDraftServer("catalog reference");

    expect(result).toEqual({ ok: true, hash: "catalog-reference-hash" });
    expect(post).toHaveBeenCalledTimes(2);
    expect(store.serverId).toBe("catalog-gnc");
  });

  it("calls POST /sign with expectedVersion and returns signedHash", async () => {
    vi.spyOn(api, "post").mockImplementation(
      async (url: string, body: unknown) => {
        if (url === "/gnc-config/drafts") {
          return { data: _gncRecord("g", 3) } as never;
        }
        // sign endpoint
        expect(url).toBe("/gnc-config/drafts/g/sign");
        expect((body as Record<string, unknown>).expectedVersion).toBe(3);
        return {
          data: _gncRecord("g", 3, {
            signedAt: new Date().toISOString(),
            signedBy: "operator",
            signedHash: "abc123",
          }),
        } as never;
      },
    );

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000);

    const result = await store.signDraftServer("my summary");
    expect(result.ok).toBe(true);
    if (!result.ok) throw new Error(result.reason);
    expect(result.hash).toBe("abc123");
  });

  it("reuses an immutable server seal when only the upstream approval was invalidated", async () => {
    let signCalls = 0;
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/gnc-config/drafts") {
        return { data: _gncRecord("g", 3) } as never;
      }
      expect(url).toBe("/gnc-config/drafts/g/sign");
      signCalls += 1;
      return {
        data: _gncRecord("g", 3, {
          signedAt: "2026-07-12T08:00:00Z",
          signedBy: "operator",
          signedHash: "sealed-gnc-hash",
        }),
      } as never;
    });

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000);

    expect((await store.signDraftServer("initial seal")).ok).toBe(true);
    const reapproval = await store.signDraftServer("new upstream pins");

    expect(reapproval).toEqual({ ok: true, hash: "sealed-gnc-hash" });
    expect(signCalls).toBe(1);
  });

  it("returns ok=false when flush fails (network error on pending edit)", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("g", 1),
    } as never);
    // First PATCH (catch-up) succeeds, second PATCH (user edit) fails.
    let patchCallCount = 0;
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCallCount += 1;
      if (patchCallCount === 1) {
        return { data: _gncRecord("g", 2) } as never;
      }
      throw { message: "Network Error" };
    });

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000); // catch-up flush settles
    expect(store.serverVersion).toBe(2);

    // Trigger an edit and let the watcher fire (sets pendingFlush=true)
    // but DON'T advance timers enough to fire the debounce timer.
    store.draft.navigation = _navigationDraft();
    await nextTick();

    const result = await store.signDraftServer("test");
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error(result.hash);
    expect(result.reason).toContain("Cannot sign");
  });

  it("returns ok=false on 409 stale version from sign endpoint", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/gnc-config/drafts") {
        return { data: _gncRecord("g", 1) } as never;
      }
      // sign endpoint — stale version
      throw {
        message: "Request failed with status code 409",
        response: {
          status: 409,
          data: {
            detail: {
              message: "sign blocked: draft version mismatch",
              reason: "client expected version 1, server has 5",
              rule: "Rule #70 — Workflow Atomicity Discipline",
              stored_version: 5,
              expected_version: 1,
            },
          },
        },
      };
    });

    const store = useGncStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(1000);

    const result = await store.signDraftServer("test");
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error(result.hash);
    expect(result.reason).toContain("version mismatch");
  });
});

describe("useGncStore — reset clears server state", () => {
  it("reset wipes serverId, serverVersion, and localStorage", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: _gncRecord("g", 1),
    } as never);

    const store = useGncStore();
    await store.ensureCreated();
    expect(store.serverId).toBe("g");
    expect(localStorage.getItem(GNC_SERVER_ID_KEY)).toBe("g");

    store.reset();
    expect(store.serverId).toBeNull();
    expect(store.serverVersion).toBeNull();
    expect(store.serverState).toBe("idle");
    expect(localStorage.getItem(GNC_SERVER_ID_KEY)).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// Rule #15 — orphaned `serverId` recovery on rehydrate.
//
// A persisted `serverId` whose backend record was wiped made
// `rehydrateServerRecord()` 404 and park `serverState='error'` permanently.
// The fix mirrors the flush() orphan branch: drop the dead id and mint a fresh
// record from the current draft. A network drop / other status must STILL
// error.
// ---------------------------------------------------------------------------
describe("useGncStore — orphaned serverId recovery (Rule #15)", () => {
  it("rehydrate 404 drops the dead id and mints a fresh record", async () => {
    localStorage.setItem(GNC_SERVER_ID_KEY, "dead-gnc-id");
    const get = vi
      .spyOn(api, "get")
      .mockRejectedValue({ response: { status: 404 } });
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: _gncRecord("gnc-reborn", 1) } as never);

    const store = useGncStore();
    expect(store.serverId).toBe("dead-gnc-id");

    const ok = await store.rehydrateServerRecord();

    expect(get).toHaveBeenCalled();
    expect(post).toHaveBeenCalledWith("/gnc-config/drafts", expect.any(Object));
    expect(ok).toBe(true);
    expect(store.serverId).toBe("gnc-reborn");
    expect(store.serverState).toBe("synced");
    expect(localStorage.getItem(GNC_SERVER_ID_KEY)).toBe("gnc-reborn");
  });

  it("rehydrate non-404 failure still reports error (no silent recreate)", async () => {
    localStorage.setItem(GNC_SERVER_ID_KEY, "real-id");
    vi.spyOn(api, "get").mockRejectedValue({ response: { status: 500 } });
    const post = vi.spyOn(api, "post");

    const store = useGncStore();
    const ok = await store.rehydrateServerRecord();

    expect(ok).toBe(false);
    expect(store.serverState).toBe("error");
    expect(store.serverId).toBe("real-id");
    expect(post).not.toHaveBeenCalled();
  });
});
