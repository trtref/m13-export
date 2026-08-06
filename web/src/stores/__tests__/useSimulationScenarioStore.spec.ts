/**
 * Vitest unit tests for ``useSimulationScenarioStore`` — Phase 10.5 J-10.5.4.
 *
 * Mirrors :file:`useVehicleStore.spec.ts` with mission-specific
 * endpoints. The lifecycle and offline tolerance are the same; this
 * spec focuses on the fields that differ (``targetType`` instead of
 * ``family``, mission API namespace, etc.) so we don't double-count
 * coverage of shared infrastructure.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import type * as simulationScenariosApi from "../../api/simulationScenarios";
import { useSimulationScenarioStore } from "../useSimulationScenarioStore";
import { useVehicleStore } from "../useVehicleStore";
import { freshSimulationScenarioDraft } from "@/types/simulationScenario";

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
  (globalThis as unknown as { localStorage: Storage }).localStorage = shim;
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.useFakeTimers();
  setActivePinia(createPinia());
  installLocalStorageShim();
  localStorage.removeItem("jihad.simulationScenario.draft.v1");
  localStorage.removeItem("jihad.simulationScenario.serverId.v1");
});

afterEach(() => {
  vi.useRealTimers();
});

function _wireRecord(overrides: Partial<{ signedAt: string | null }> = {}) {
  return {
    id: "mission-from-server",
    ownerActor: "alice",
    draft: {
      missionType: "ballistic",
      // Top-level camelCase (matches TS too).
      launchSite: {
        country: "US",
        siteName: "WSMR",
        // Nested camelCase aliases ← THIS is the trap.
        latDeg: 32.5,
        lonDeg: -106.5,
        altM: 1200.0,
      },
      launchSetup: {
        elevationDeg: 85,
        azimuthDeg: 90.0,
        windowStart: "2026-06-04T10:00",
        windowEnd: null,
      },
      launchMode: {
        mode: "air",
        carrierAltitudeM: 9000,
        carrierSpeedMps: 250,
        carrierHeadingDeg: 0,
        carrierPitchDeg: 0,
        carrierBankDeg: 0,
        releasePitchOffsetDeg: 0,
        releaseHeadingOffsetDeg: 0,
        releaseSeparationMps: 0,
        dropDelayS: 2,
        deckAltitudeM: 20,
        vesselHeadingDeg: 0,
        vesselSpeedMps: 0,
        vesselPitchDeg: 0,
        vesselRollDeg: 0,
        canisterEjectVelocityMps: 30,
        launcherElevationDeg: 90,
        launcherAzimuthDeg: 0,
      },
      targetType: "stationary",
      target: {
        type: "stationary",
        latDeg: 33.0,
        lonDeg: -106.0,
        altM: 0.0,
        facility: "Target",
        radiusM: 50.0,
        cepM: 100.0,
        totS: null,
      },
      missionClass: "single-stage",
      targetMode: "stationary",
      guidanceMode: "ballistic",
      // Preserve any values the loadFromServer mapper should carry.
      visitedPages: [10, 11, 12],
      vehicleId: "vehicle-from-server",
    } as never,
    version: 7,
    signedAt: overrides.signedAt ?? null,
    signedBy: overrides.signedAt ? "alice" : null,
    signedHash: overrides.signedAt ? "signed-hash" : null,
    signedHashAlgorithmVersion: 1,
    signedManifest: null,
  };
}

describe("useSimulationScenarioStore — ensureCreated", () => {
  it("POSTs to /design/simulation-scenarios and persists the server id", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn-001",
        ownerActor: "alice",
        draft: { missionType: null },
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();

    expect(post).toHaveBeenCalledWith("/design/simulation-scenarios", expect.any(Object));
    expect(store.serverId).toBe("msn-001");
    expect(store.serverState).toBe("synced");
    expect(localStorage.getItem("jihad.simulationScenario.serverId.v1")).toBe("msn-001");
  });

  it("handles 4xx (target-type cross-validator) as error not offline", async () => {
    vi.spyOn(api, "post").mockRejectedValue({
      message: "Request failed with status code 422",
      response: { status: 422, data: { detail: "target.type mismatch" } },
    });
    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    expect(store.serverState).toBe("error");
  });

  // J-MIS-MAXGQ-CACHE-MIGRATION (D2) — the create endpoint validates the
  // WHOLE SimulationScenarioDraft, so a stale cached draft (e.g. an inner
  // an obsolete nested key Rule #79 now forbids)
  // returns a Pydantic 422 whose `detail` is an ARRAY of {loc, msg}. Pre-fix
  // `ensureCreated` used `errorMessage`, which only unwraps a STRING detail,
  // so the array fell through to axios's opaque "Request failed with status
  // code 422" — the EXACT unhelpful warning the operator saw at the Stage
  // 2.10 sign gate (the record is minted lazily there). With `formatSignError`
  // the rejected field path now reaches `lastError` (Rule #13 + #23).
  it("surfaces the rejected field from a create-time 422 array detail (D2, not the raw axios string)", async () => {
    vi.spyOn(api, "post").mockRejectedValue({
      message: "Request failed with status code 422",
      response: {
        status: 422,
        data: {
          detail: [
            {
              loc: ["body", "success"],
              msg: "Value error, success drift detected (Rule #79 — Opaque Field Discipline)",
              type: "value_error",
            },
          ],
        },
      },
    });
    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    expect(store.serverState).toBe("error");
    // The field path now reaches the operator-facing message …
    expect(store.lastError).toContain("success");
    // … instead of the opaque axios status line.
    expect(store.lastError).not.toBe("Request failed with status code 422");
  });
});

describe("useSimulationScenarioStore — catalog execution-target copy-on-write (Rule #117)", () => {
  it("preserves targetPose during hydration and clears it on the first target edit", () => {
    const store = useSimulationScenarioStore();
    const draft = freshSimulationScenarioDraft();
    draft.targetType = "stationary";
    draft.target = {
      type: "stationary",
      lat_deg: 15.4,
      lon_deg: 44.2,
      alt_m: 2255,
      facility: "derived catalog seed",
      radius_m: 0,
      cep_m: 100,
      tot_s: null,
    };
    draft.targetPose = {
      position_ned: [3500, 0, 0],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    };

    store.hydrateDraft(draft);
    expect(store.draft.targetPose?.position_ned).toEqual([3500, 0, 0]);

    store.update({
      target: {
        ...store.draft.target!,
        lat_deg: 15.5,
      } as never,
    });
    expect(store.draft.targetPose).toBeNull();
  });
});

describe("useSimulationScenarioStore — catalog authoring lock", () => {
  it("rejects local mutations and skips lazy server creation while locked", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn-locked",
        ownerActor: "alice",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);

    const store = useSimulationScenarioStore();
    const originalType = store.draft.missionType;
    store.setAuthoringLocked(true);

    store.update({ missionType: "ballistic" });
    await store.ensureCreated();

    expect(store.draft.missionType).toBe(originalType);
    expect(store.serverId).toBeNull();
    expect(post).not.toHaveBeenCalled();

    store.setAuthoringLocked(false);
    store.update({ missionType: "ballistic" });
    expect(store.draft.missionType).toBe("ballistic");
  });
});

describe("useSimulationScenarioStore — flush", () => {
  it("debounced PATCH carries draft.missionType + targetType", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(500);
    patch.mockClear();

    store.draft.missionType = "ballistic";
    store.draft.targetType = "stationary";
    await vi.advanceTimersByTimeAsync(500);

    expect(patch).toHaveBeenCalled();
    const sent = patch.mock.calls[0][1] as {
      missionType?: string;
      targetType?: string;
    };
    expect(sent.missionType).toBe("ballistic");
    expect(sent.targetType).toBe("stationary");
  });
});

describe("useSimulationScenarioStore — signDraftServer", () => {
  it("signs the record and stores the canonical hash", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: "2026-05-08T00:00:00Z",
          signedBy: "a",
          signedHash: "beadface",
        },
      } as never;
    });
    // J-R7.RULE70.MISSIONS — `ensureCreated()` schedules a debounced
    // catch-up flush. Pre-Rule-70 the PATCH would fail silently (no
    // mock → axios "Invalid URL") and `signDraftServer` proceeded
    // anyway. Now the Promise<boolean> contract refuses to sign on a
    // failed flush, so the test must give the PATCH something to land
    // against (mirrors the vehicles spec pattern that was added in
    // J-R7.RULE70.1).
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    const r = await store.signDraftServer("confirmed");
    expect(r?.signedHash).toBe("beadface");
    expect(store.serverState).toBe("signed");
  });

  // J-MIS-RULE75-PIN — Cross-Stage Pin Discipline (Rule #75) flush race.
  // Page210Review.signMissionOnServer sets `draft.vehicleId` then signs in
  // the SAME synchronous handler. Pre-fix `update()` relied on the async
  // deep watcher to schedule the flush, so it hadn't fired by the time
  // `signDraftServer` drained — `flush()` saw `pendingFlush=false`, no PATCH
  // carried the pin, and the server returned the Rule #75 422 "vehicle
  // dependency not provided" on the FIRST attempt (only a retry succeeded).
  // The fix makes `update()` schedule the flush synchronously, so the pin
  // PATCH lands BEFORE the sign POST, every time.
  it("Rule #75: a same-tick update({vehicleId}) is PATCHed before the sign POST", async () => {
    const calls: string[] = [];
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      calls.push(`POST ${url}`);
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: "2026-05-08T00:00:00Z",
          signedBy: "a",
          signedHash: "cafef00d",
        },
      } as never;
    });
    const patch = vi
      .spyOn(api, "patch")
      .mockImplementation(async (url: string, body: unknown) => {
        calls.push(`PATCH ${url}`);
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: body,
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
      },
        } as never;
      });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // Drain the ensureCreated catch-up debounce so we start truly idle —
    // the race under test is the same-tick update()+sign, not a stray
    // pending flush left over from create.
    await vi.advanceTimersByTimeAsync(1000);
    patch.mockClear();
    calls.length = 0;

    // The exact Page210Review.signMissionOnServer shape: pin then sign in
    // one handler, no `await` between them.
    store.update({ vehicleId: "veh-1" });
    const r = await store.signDraftServer("seal");

    expect(r?.signedHash).toBe("cafef00d");
    // The vehicle pin reached the server via PATCH …
    expect(patch).toHaveBeenCalled();
    const patchBody = patch.mock.calls.at(-1)?.[1] as { vehicleId?: string };
    expect(patchBody.vehicleId).toBe("veh-1");
    // … and that PATCH was ordered BEFORE the sign POST (the server never
    // sees an un-pinned draft at sign time → no Rule #75 422).
    const patchIdx = calls.indexOf("PATCH /design/simulation-scenarios/m/draft");
    const signIdx = calls.indexOf("POST /design/simulation-scenarios/m/sign");
    expect(patchIdx).toBeGreaterThanOrEqual(0);
    expect(signIdx).toBeGreaterThan(patchIdx);
  });

  it("surfaces the completeness gap reason in lastError (Rule #13 + #15)", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      throw {
        message: "Request failed with status code 400",
        response: {
          status: 400,
          data: {
            detail: {
              message: "mission draft is incomplete",
              gaps: [
                { field: "launchSite", detail: "launch site must be set" },
              ],
            },
          },
        },
      };
    });
    // J-R7.RULE70.MISSIONS — same rationale as the test above: the
    // catch-up PATCH from `ensureCreated()` must succeed so the
    // 400-on-sign path (the actual subject under test) is reached
    // rather than the Rule #70 frontend pre-check that fires when
    // `flush()` returns false.
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    const r = await store.signDraftServer();
    expect(r).toBeNull();
    expect(store.serverState).toBe("error");
    // Pre-fix the mission store had no `{message, gaps}` parser, so
    // `lastError` was axios's opaque "status code 400" and the gate
    // showed "check connectivity". Now it names the missing field.
    expect(store.lastError).toContain("incomplete");
    expect(store.lastError).toContain("launchSite");
    expect(store.lastError).not.toContain("status code 400");
  });

  it("blocks subsequent PATCHes after sign", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: "2026-05-08T00:00:00Z",
          signedBy: "a",
          signedHash: "deadbeef",
        },
      } as never;
    });
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 3,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await store.signDraftServer();
    patch.mockClear();

    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(1000);
    expect(patch).not.toHaveBeenCalled();
  });

  // ─────────────────────────────────────────────────────────────────
  // J-R7.RULE70.MISSIONS — Rule #70 Workflow Atomicity (SG-6 / F-MIS-1
  // closure, mirrored from J-R7.RULE70.1 vehicles).
  //
  // Pre-J-R7.RULE70.MISSIONS the store's `signDraftServer` did
  // `await flush()` unconditionally and proceeded to call the sign
  // endpoint regardless of the PATCH outcome. A validation-422 / network
  // drop on the in-flight PATCH was reported via a toast but the SIGN
  // proceeded anyway, so the resulting Ed25519 signature pinned the
  // SERVER state (older than the local draft) — the operator approved
  // bytes they had never seen. Same catastrophic class as SG-6 on
  // vehicles, but at the front of the certification chain (mission
  // signedHash feeds simulation design evidence only).
  //
  // These three tests pin the closure contract (matches the vehicles
  // spec test names verbatim so the Rule #23 shared infrastructure
  // stays visible in test failure logs):
  //   1. The 422 path on the inflight PATCH MUST refuse the sign +
  //      surface the workflow-level error (not just the underlying
  //      save error).
  //   2. The successful sign path MUST forward `expectedVersion` to
  //      the backend (the optimistic-concurrency wire), so the
  //      defense-in-depth check on the server side is actually
  //      exercised.
  //   3. A 409 from the backend (stale version detected server-side)
  //      MUST land in `lastError` as a comprehensible message + leave
  //      the record unsigned — the operator can recover by reloading.
  // ─────────────────────────────────────────────────────────────────

  it("Rule #70: refuses to sign when the inflight PATCH 422s (F-MIS-1 closure)", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    // PATCH always 422 — simulates a validation error on the inflight
    // save (e.g. an operator entered a launchSite with an invalid
    // discriminator that the cross-validator rejects).
    vi.spyOn(api, "patch").mockRejectedValue({
      message: "Request failed with status code 422",
      response: {
        status: 422,
        data: {
          detail: [
            { msg: "invalid target.type", loc: ["body", "target", "type"] },
          ],
      },
      },
    });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // Trigger an edit so a PATCH is debounced + pending.
    store.draft.missionType = "about-to-fail" as never;
    // Don't wait for the debounce — the test simulates "operator
    // clicked Sign while the PATCH was still inflight". Force the
    // sign to run with `pendingFlush=true`, which exercises the
    // `await flush()` branch in signDraftServer.
    const r = await store.signDraftServer("attempted-during-422");

    // Pre-J-R7.RULE70.MISSIONS this returned the sign result (valid
    // Ed25519 signature on the stale server state). Post-fix it MUST
    // be null — mirrors the vehicles guard.
    expect(r).toBeNull();
    // The operator-facing error must name the workflow-level blockage
    // (sign blocked because save failed), not just repeat the raw 422.
    expect(store.lastError).toContain("Sign blocked");
    expect(store.lastError).toContain("pending changes failed to save");
    expect(store.lastError).toContain("target.type");
    expect(store.lastError).toContain("invalid target.type");
    expect(store.lastError).not.toContain("status code 422");
    // The record must still be unsigned.
    expect(store.signedHash).toBeNull();
    expect(store.signedAt).toBeNull();
    expect(store.serverState).toBe("error");
  });

  it("Rule #70: forwards expectedVersion to the backend sign request", async () => {
    const post = vi
      .spyOn(api, "post")
      .mockImplementation(async (url: string) => {
        if (url === "/design/simulation-scenarios") {
          return {
            data: {
              id: "m",
              ownerActor: "a",
              draft: {},
              version: 1,
              signedAt: null,
              signedBy: null,
              signedHash: null,
            },
          } as never;
      }
      // sign endpoint
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 2,
            signedAt: "2026-06-04T10:00:00Z",
            signedBy: "a",
            signedHash: "deadbeef",
          },
        } as never;
      });
    // PATCH bumps version to 2 → `serverVersion` becomes 2 → the next
    // sign call MUST forward `expectedVersion=2` as the OCC guard.
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: { missionType: "ballistic" },
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(500); // let the debounce + PATCH land
    expect(store.serverVersion).toBe(2);

    await store.signDraftServer("with-version");

    // Find the sign call (second POST after the initial create) and
    // inspect its body. `expectedVersion` MUST equal serverVersion.
    const signCalls = post.mock.calls.filter(
      ([url]) => typeof url === "string" && url.endsWith("/sign"),
    );
    expect(signCalls).toHaveLength(1);
    const [, body] = signCalls[0] as [
      string,
      { summary: string; expectedVersion?: number },
    ];
    expect(body.expectedVersion).toBe(2);
    expect(body.summary).toBe("with-version");
  });

  it("Rule #70/#71: one semantic edit cannot self-arm a timestamp PATCH after sign starts", async () => {
    let wireVersion = 1;
    const signBodies: Array<{ expectedVersion?: number; summary?: string }> =
      [];
    vi.spyOn(api, "post").mockImplementation(
      async (url: string, body?: unknown) => {
        if (url === "/design/simulation-scenarios") {
          return {
            data: {
              id: "m",
              ownerActor: "a",
              draft: {},
              version: wireVersion,
              signedAt: null,
              signedBy: null,
              signedHash: null,
            },
          } as never;
      }
        signBodies.push(body as { expectedVersion?: number; summary?: string });
        if (
          (body as { expectedVersion?: number }).expectedVersion !== wireVersion
        ) {
        throw {
            response: {
              status: 409,
              data: {
                detail: {
                  message: "version mismatch",
                  stored_version: wireVersion,
                  expected_version: (body as { expectedVersion?: number })
                    .expectedVersion,
                },
              },
            },
          };
      }
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: wireVersion + 1,
            signedAt: "2026-07-16T12:00:00Z",
            signedBy: "a",
            signedHash: "facefeed",
          },
        } as never;
      },
    );
    const patch = vi
      .spyOn(api, "patch")
      .mockImplementation(async (_url: string, draftBody: unknown) => {
        wireVersion += 1;
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: draftBody,
            version: wireVersion,
            signedAt: null,
            signedBy: null,
            signedHash: null,
      },
        } as never;
      });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await vi.runAllTimersAsync();
    patch.mockClear();

    // This direct assignment is the same v-model/deep-watcher path used by
    // the mission pages. Stamping lastEditedAt must remain part of THIS
    // mutation, not enqueue a second independent watcher/PATCH turn.
    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(1000);
    expect(patch).toHaveBeenCalledTimes(1);

    const result = await store.signDraftServer("seal-after-idle");
    await vi.runAllTimersAsync();

    expect(result?.signedHash).toBe("facefeed");
    expect(signBodies).toEqual([
      { expectedVersion: wireVersion, summary: "seal-after-idle" },
    ]);
    // No self-generated lastEditedAt watcher turn is allowed to PATCH after
    // the sign request captures its expectedVersion.
    expect(patch).toHaveBeenCalledTimes(1);
  });

  // ─────────────────────────────────────────────────────────────────
  // J-R7.RULE71.MISSIONS — Rule #71 Mutation Concurrency (F-MIS-2
  // closure, mirrored from J-R7.RULE71.1 vehicles).
  //
  // Pre-J-R7.RULE71.MISSIONS a PATCH /draft was sent WITHOUT any
  // optimistic-concurrency header, AND `_merge_patch` did a SHALLOW
  // top-level merge. Tab A's edits could be overwritten by Tab B's
  // stale PATCH (lost-update anomaly). The deep merge half of the
  // fix lives in backend tests (test_missions_mutation_concurrency.py);
  // the frontend half (these tests) covers the wire OCC + recovery:
  //
  //   1. flush() forwards `If-Match: <serverVersion>` on PATCH.
  //   2. Stale-409 → refetch the server draft + warn + leave state
  //      synced + return false (so the Rule #70 sign workflow refuses
  //      to seal stale bytes — the two rules compose).
  //   3. Stale-409 with FAILED refetch → surfaces the dual failure
  //      clearly (operator must reload manually).
  //   4. The legacy "mission is signed and frozen" 409 (string detail,
  //      no Rule #71 envelope) is NOT mistaken for a stale-version
  //      OCC fire — it falls through to the generic error branch
  //      (signed records can't be refetched-and-merged).
  // ─────────────────────────────────────────────────────────────────

  it("Rule #71: flush() forwards If-Match with current serverVersion", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 5,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 6,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // Drain the catch-up flush so its If-Match (with version=5) is
    // observable; then trigger a fresh edit.
    await vi.advanceTimersByTimeAsync(500);
    expect(store.serverVersion).toBe(6);
    patch.mockClear();

    store.draft.missionType = "intercept";
    await vi.advanceTimersByTimeAsync(500);

    expect(patch).toHaveBeenCalledTimes(1);
    // axios.patch(url, body, config) — config is the 3rd arg.
    const call = patch.mock.calls[0];
    expect(call[0]).toBe("/design/simulation-scenarios/m/draft");
    const config = call[2] as { headers?: Record<string, string> } | undefined;
    expect(config?.headers?.["If-Match"]).toBe("6");
  });

  it("Rule #115: retrySave re-submits a clean idle draft after a 422", async () => {
    localStorage.setItem("jihad.simulationScenario.serverId.v1", "m");
    const patch = vi
      .spyOn(api, "patch")
      .mockRejectedValueOnce({
        message: "Request failed with status code 422",
        response: {
          status: 422,
          data: {
            detail: [
              {
                loc: ["launchMode"],
                msg: "launcher_config drift detected",
                type: "value_error",
              },
            ],
          },
        },
      })
      .mockResolvedValueOnce({
        data: {
          id: "m",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never);

    const store = useSimulationScenarioStore();
    store.update({ missionType: "ballistic" });
    await vi.advanceTimersByTimeAsync(500);

    expect(store.serverState).toBe("error");
    expect(patch).toHaveBeenCalledTimes(1);

    const recovered = await store.retrySave();

    expect(recovered).toBe(true);
    expect(patch).toHaveBeenCalledTimes(2);
    expect(store.serverState).toBe("synced");
    expect(store.lastError).toBeNull();
  });

  it("Rule #71: on stale 409, refetches the server draft + warns + leaves state synced", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: { missionType: "ballistic" },
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    // First PATCH (catch-up from ensureCreated) succeeds → version 2.
    // Second PATCH (user edit) returns 409 stale.
    let patchCallCount = 0;
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCallCount += 1;
      if (patchCallCount === 1) {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: { missionType: "ballistic" },
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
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
                "client expected version 2, server has 7 — refetch the draft to see the latest changes, then re-apply your edits.",
              rule: "Rule #71 — Mutation Concurrency Discipline",
              stored_version: 7,
              expected_version: 2,
            },
          },
        },
      };
    });
    // The refetch (GET /design/simulation-scenarios/m) returns the canonical state.
    vi.spyOn(api, "get").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: { missionType: "intercept" }, // ← from other tab
        version: 7,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(500); // catch-up flush settles
    expect(store.serverVersion).toBe(2);

    // Now the user edits — the PATCH will 409.
    store.draft.missionType = "glide";
    await vi.advanceTimersByTimeAsync(500);

    // The store should have refetched (server's "intercept" wins).
    expect(store.draft.missionType).toBe("intercept");
    expect(store.serverVersion).toBe(7);
    // serverState SHOULD be 'synced' — we recovered, we're not in an
    // error state, but lastError carries the workflow warning.
    expect(store.serverState).toBe("synced");
    expect(store.lastError).toContain("Another tab modified");
    expect(store.lastError).toContain("re-apply");
  });

  it("Rule #71: on stale 409 with failed refetch, surfaces the dual failure", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
          data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
          },
    } as never);
    let patchCallCount = 0;
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCallCount += 1;
      if (patchCallCount === 1) {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
        },
        } as never;
      }
      throw {
        message: "Request failed with status code 409",
        response: {
          status: 409,
          data: {
            detail: {
              message:
                "patch blocked: draft version mismatch (concurrent edit detected)",
              reason: "stale",
              rule: "Rule #71 — Mutation Concurrency Discipline",
              stored_version: 3,
              expected_version: 2,
            },
          },
        },
      };
    });
    // Refetch fails — network drop during recovery.
    vi.spyOn(api, "get").mockRejectedValue({ message: "Network Error" });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(500);

    store.draft.missionType = "intercept";
    await vi.advanceTimersByTimeAsync(500);

    // The store could NOT recover — surface the dual failure clearly.
    expect(
      store.serverState === "offline" || store.serverState === "error",
    ).toBe(true);
    expect(store.lastError).toContain("Concurrent edit detected");
    expect(store.lastError).toContain("refresh failed");
  });

  it("Rule #71: 409 from already-signed draft is NOT treated as stale-version", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    let patchCallCount = 0;
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCallCount += 1;
      if (patchCallCount === 1) {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      // 2nd: the legacy "mission is signed and frozen" 409 (string
      // detail, no Rule #71 envelope).
      throw {
        message: "Request failed with status code 409",
        response: {
          status: 409,
          data: {
            detail: "mission is signed and frozen; create a new draft instead",
        },
        },
      };
    });
    const getSpy = vi.spyOn(api, "get").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 99,
        signedAt: "2026-06-04T10:00:00Z",
        signedBy: "a",
        signedHash: "cafe",
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await vi.advanceTimersByTimeAsync(500);

    store.draft.missionType = "intercept";
    await vi.advanceTimersByTimeAsync(500);

    // The "signed and frozen" 409 must fall through to the generic
    // error branch — NOT the Rule #71 refetch path. (The refetch only
    // makes sense for OCC; a signed-frozen record can't be "refreshed
    // and re-applied".)
    expect(getSpy).not.toHaveBeenCalled();
    expect(store.serverState).toBe("error");
    // The key assertion is that we did NOT enter the Rule #71
    // refetch+warn path (which would have set lastError to "Another
    // tab modified this mission …").
    expect(store.lastError).not.toContain("Another tab modified");
    expect(store.lastError).toMatch(/409|signed/i);
  });

  it("Rule #70: surfaces backend 409 stale-version as an actionable error", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      // The sign endpoint rejects with the Rule #70 envelope — the
      // server's defense-in-depth fired (another tab raced ahead).
      throw {
        message: "Request failed with status code 409",
        response: {
          status: 409,
          data: {
            detail: {
              message:
                "sign blocked: draft version mismatch (concurrent edit detected)",
              reason:
                "client expected version 1, server has 3 — reload the page to pick up the latest, review the new state, then sign again.",
              rule: "Rule #70 — Workflow Atomicity Discipline",
              stored_version: 3,
              expected_version: 1,
            },
          },
        },
      };
    });
    // Mock PATCH to succeed so the test exercises the actual 409
    // surface, not the frontend pre-check (which would short-circuit).
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // Let any debounced catch-up PATCH settle before the sign so we
    // enter `signDraftServer` with `pendingFlush=false` + no inflight.
    await vi.advanceTimersByTimeAsync(500);
    const r = await store.signDraftServer("attempted-stale");
    expect(r).toBeNull();
    expect(store.signedHash).toBeNull();
    expect(store.serverState).toBe("error");
    // The operator-facing message must carry the version-mismatch
    // semantic — `formatSignError` extracts the backend's `message`
    // field from the `{message, reason, rule, ...}` Rule #70 envelope.
    const msg = store.lastError ?? "";
    expect(msg.includes("version mismatch") || msg.includes("concurrent")).toBe(
      true,
    );
  });
});

// ─────────────────────────────────────────────────────────────────
// J-R7.RULE23.MISSION-REHYDRATION — Rule #23 + Rule #14 + Rule #15
// (F-MIS-4 closure, latent-bomb trap defused).
//
// The server's `SimulationScenarioRecord.draft` is wire-cased: nested unit fields
// come back as camelCase aliases (`launchSite.latDeg`,
// `launchSetup.attitudeDeg`) while the TS sub-specs read snake_case
// (`lat_deg`, `attitude_deg`). Before J-R7.RULE23.MISSION-REHYDRATION
// the trap was: a future "Load mission from server" caller doing
// `mission.draft = response.draft` would silently land an empty form
// (snake-case slots stay undefined; camelCase payload sits unread).
//
// These tests pin the safe path (`mission.loadFromServer(record)`)
// + the converter (`missionRecordToDraft`) behaviour:
//
//   1. Shape preserved — the camelCase wire snake-cases correctly
//      across all five typed sub-specs (launchSite + launchSetup +
//      launchMode + target + targetPose).
//   2. signedAt / signedHash / signed state — frozen-record load
//      surfaces the canonical `signed` server state.
//   3. serverVersion captured — the loaded version becomes the
//      `If-Match` baseline + `expectedVersion` baseline for the next
//      Rule #71 PATCH + Rule #70 sign.
//   4. Zero silent undefined — every visible nested field carries the
//      converted value, no `latDeg` leakage into the TS-snake slot.
//   5. Dict[str, Any] passthrough — operator-typed payloads
//      (`trajectory`, `environment`, `constraints`, `success`)
//      survive verbatim through the rehydration (Rule #79 opaque
//      field discipline).
// ─────────────────────────────────────────────────────────────────

describe("useSimulationScenarioStore — loadFromServer (F-MIS-4 closure)", () => {
  function _wireRecord(overrides: Partial<{ signedAt: string | null }> = {}) {
    return {
      id: "mission-from-server",
      ownerActor: "alice",
      draft: {
        missionType: "ballistic",
        // Top-level camelCase (matches TS too).
        launchSite: {
          country: "US",
          siteName: "WSMR",
          // Nested camelCase aliases ← THIS is the trap.
          latDeg: 32.5,
          lonDeg: -106.5,
          altM: 1200.0,
        },
        launchSetup: {
          elevationDeg: 85,
          azimuthDeg: 90.0,
          windowStart: "2026-06-04T10:00",
          windowEnd: null,
        },
        launchMode: {
          mode: "air",
          carrierAltitudeM: 9000,
          carrierSpeedMps: 250,
          carrierHeadingDeg: 0,
          carrierPitchDeg: 0,
          carrierBankDeg: 0,
          releasePitchOffsetDeg: 0,
          releaseHeadingOffsetDeg: 0,
          releaseSeparationMps: 0,
          dropDelayS: 2,
          deckAltitudeM: 20,
          vesselHeadingDeg: 0,
          vesselSpeedMps: 0,
          vesselPitchDeg: 0,
          vesselRollDeg: 0,
          canisterEjectVelocityMps: 30,
          launcherElevationDeg: 90,
          launcherAzimuthDeg: 0,
        },
        targetType: "stationary",
        target: {
          type: "stationary",
          latDeg: 33.0,
          lonDeg: -106.2,
          altM: 1000.0,
          facility: "AimPoint-A",
          radiusM: 100.0,
          cepM: 5.0,
          totS: null,
        },
        targetPose: {
          positionNed: [3500, 0, 0],
          velocityNed: [0, 0, 0],
          accelerationNed: [0, 0, 0],
          moving: false,
        },
        trajectory: { shape: "ballistic", operator_picked: true },
        environment: null,
        constraints: { my_custom_metric: 42 },  // operator-typed
        success: null,
        createdAt: "2026-06-04T10:00:00Z",
        lastEditedAt: "2026-06-04T10:00:00Z",
      } as never,
      version: 3,
      signedAt: null,
      signedBy: null,
      signedHash: null,
      signedHashAlgorithmVersion: 1,
      // J-R7.RULE67.MISSIONS + J-R7.RULE75.MISSIONS provenance fields
      // — null on legacy/unsigned fixtures, the Rule #14 schema lets
      // both be absent (`Optional`).
      signedManifest: null,
      ...overrides,
    };
  }

  it("snake-cases every nested unit field across all four sub-specs", () => {
    const store = useSimulationScenarioStore();
    store.loadFromServer(_wireRecord());

    // launchSite — the trap's headline case.
    expect(store.draft.launchSite).not.toBeNull();
    expect(store.draft.launchSite!.lat_deg).toBe(32.5);
    expect(store.draft.launchSite!.lon_deg).toBe(-106.5);
    expect(store.draft.launchSite!.alt_m).toBe(1200.0);
    // Pre-fix the wire camelCase would have landed at the wrong slot
    // → the snake slot would be undefined. Guard explicitly:
    expect(store.draft.launchSite!.lat_deg).not.toBeUndefined();

    // launchSetup — Page 2.3 inputs read these snake fields.
    expect(store.draft.launchSetup).not.toBeNull();
    expect(store.draft.launchSetup!.elevation_deg).toBe(85);
    expect(store.draft.launchSetup!.azimuth_deg).toBe(90.0);
    expect(store.draft.launchSetup!.window_start).toBe("2026-06-04T10:00");
    expect(store.draft.launchSetup!.window_end).toBeNull();

    // launchMode — Page 2.2.b reads air-launch carrier params.
    expect(store.draft.launchMode).not.toBeNull();
    expect(store.draft.launchMode!.mode).toBe("air");
    expect(store.draft.launchMode!.carrier_altitude_m).toBe(9000);
    expect(store.draft.launchMode!.carrier_speed_mps).toBe(250);
    expect(store.draft.launchMode!.drop_delay_s).toBe(2);

    // target — discriminated union (stationary in this fixture).
    expect(store.draft.target).not.toBeNull();
    expect(store.draft.target!.type).toBe("stationary");
    // Sub-spec keys snake-cased.
    const t = store.draft.target as {
      lat_deg: number;
      lon_deg: number;
      alt_m: number;
      radius_m: number;
      cep_m: number;
      tot_s: number | null;
    };
    expect(t.lat_deg).toBe(33.0);
    expect(t.lon_deg).toBe(-106.2);
    expect(t.alt_m).toBe(1000.0);
    expect(t.radius_m).toBe(100.0);
    expect(t.cep_m).toBe(5.0);
    expect(t.tot_s).toBeNull();

    // targetPose — the exact launch-frame catalog authority wins over the
    // coexisting geodetic target, which may only be a derived map seed.
    expect(store.draft.targetPose).toEqual({
      position_ned: [3500, 0, 0],
      velocity_ned: [0, 0, 0],
      acceleration_ned: [0, 0, 0],
      moving: false,
    });
  });

  it("captures signedAt / signedHash + sets serverState=signed for a sealed record", () => {
    const store = useSimulationScenarioStore();
    const sealed = _wireRecord({
      signedAt: "2026-06-04T12:00:00Z",
      signedBy: "alice",
      signedHash: "beadface",
    } as Partial<simulationScenariosApi.SimulationScenarioRecord>);
    store.loadFromServer(sealed);

    expect(store.signedAt).toBe("2026-06-04T12:00:00Z");
    expect(store.signedHash).toBe("beadface");
    // The signed state overrides 'synced' — the wizard UI uses this
    // to render the frozen surface immediately + suppress per-tick
    // debounces (flush() skips when signedAt !== null).
    expect(store.serverState).toBe("signed");
  });

  it("captures serverVersion + serverId so subsequent Rule #71 PATCH + Rule #70 sign use the loaded baseline", () => {
    const store = useSimulationScenarioStore();
    store.loadFromServer(_wireRecord());

    // The loaded version becomes the `If-Match` baseline AND the
    // `expectedVersion` baseline (Rule #71 + Rule #70 composition).
    expect(store.serverVersion).toBe(3);
    expect(store.serverId).toBe("mission-from-server");
    // serverState reflects the unsigned + synced state.
    expect(store.serverState).toBe("synced");
  });

  it("preserves Dict[str, Any] operator-typed payloads verbatim (Rule #79)", () => {
    const store = useSimulationScenarioStore();
    store.loadFromServer(_wireRecord());

    // `trajectory` and `constraints` are operator-typed Dict slots —
    // their inner keys (including snake_case ones the operator
    // authored, like `my_custom_metric` or `operator_picked`) must
    // survive verbatim through the rehydration. The adapter must
    // NOT snake-case-convert them (that would change semantics).
    expect(store.draft.trajectory).toEqual({
      shape: "ballistic",
      operator_picked: true,
    });
    expect(store.draft.constraints).toEqual({ my_custom_metric: 42 });
    // null Dicts stay null.
    expect(store.draft.environment).toBeNull();
    expect(store.draft.success).toBeNull();
  });
});

describe("useSimulationScenarioStore — reset", () => {
  it("clears draft, server id, and signed hash", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    store.reset();
    expect(store.serverId).toBeNull();
    expect(store.signedHash).toBeNull();
    expect(store.serverState).toBe("idle");
    expect(localStorage.getItem("jihad.simulationScenario.serverId.v1")).toBeNull();
  });

  it("cloneToEdit() clears the signature and rebinds to the signed workspace vehicle", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    const store = useSimulationScenarioStore();
    const vehicle = useVehicleStore();
    vehicle.signedAt = "2026-06-01T00:00:00Z";
    vehicle.serverId = "vehicle-signed";

    store.loadFromServer(_wireRecord());
    store.draft.vehicleId = "old-vehicle";
    store.signedAt = "2026-06-04T12:00:00Z";
    store.signedHash = "beadface";
    store.serverId = "mission-server-id";

    store.cloneToEdit();

    expect(store.signedAt).toBeNull();
    expect(store.signedHash).toBeNull();
    expect(store.serverId).toBeNull();
    expect(store.draft.vehicleId).toBe("vehicle-signed");
    expect(store.draft.missionType).toBe("ballistic");
  });
});

// ---------------------------------------------------------------------------
// J-R7.53 (GAP F) — signed-draft guard on useSimulationScenarioStore.update()
//
// Pre-fix, update() was `Object.assign(draft.value, patch)` with no signed
// check, so editing a signed mission mutated the cached draft silently —
// diverging the local copy from the frozen server record (the server PATCH is
// already suppressed by flush()'s signedAt check). Mirrors the
// useVehicleStore.update() signed-guard suite (J-R7.31.5, Rule #23 + #34).
// ---------------------------------------------------------------------------
describe("useSimulationScenarioStore.update — signed-draft guard (GAP F)", () => {
  it("accepts patches when the draft is unsigned", () => {
    const store = useSimulationScenarioStore();
    store.update({ missionType: "ballistic" });
    expect(store.draft.missionType).toBe("ballistic");
  });

  it("rejects patches when the draft is signed", () => {
    const store = useSimulationScenarioStore();
    store.update({ missionType: "ballistic" });
    // Mimic signDraftServer freezing the record.
    store.signedAt = new Date().toISOString();

    store.update({ missionType: "intercept" });
    expect(store.draft.missionType).toBe("ballistic");
  });

  it("rejects targetType + nested patches when signed (no silent divergence)", () => {
    const store = useSimulationScenarioStore();
    store.update({ missionType: "ballistic", targetType: "stationary" });
    store.signedAt = new Date().toISOString();

    store.update({ targetType: "moving" });
    store.update({
      trajectory: { referenceTrajectoryCandidateHash: "a".repeat(64) } as never,
    });
    expect(store.draft.targetType).toBe("stationary");
    expect(store.draft.trajectory).toBeNull();
  });

  it("accepts patches again after reset (signedAt cleared)", () => {
    const store = useSimulationScenarioStore();
    store.update({ missionType: "ballistic" });
    store.signedAt = new Date().toISOString();
    store.update({ missionType: "intercept" });
    expect(store.draft.missionType).toBe("ballistic");

    store.reset();
    expect(store.signedAt).toBeNull();
    store.update({ missionType: "glide" });
    expect(store.draft.missionType).toBe("glide");
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE81.MISSIONS — Rule #81 (Debounced-Flush Drainage) race tests
//
// D-MIS-3 closure. The pre-fix `flush()` returned `true` immediately
// when `inFlight=true`, so `signDraftServer` proceeded as if the
// queue had drained — but bytes were still on the wire. Post-fix:
// the in-flight PATCH is tracked as a Promise + `flush()` awaits it +
// recursively drains any `pendingFlush` that landed mid-await.
//
// Four race scenarios pinned here:
//   A. Sign during in-flight PATCH + pending typing → both land
//      before the sign.
//   B. Sign during in-flight PATCH (no pending) → in-flight settles
//      before the sign.
//   C. Pending appears mid-await → recursive drain catches it.
//   D. Drain cap exceeded → false + actionable error + sign refused.
// ---------------------------------------------------------------------------
describe("useSimulationScenarioStore — Rule #81 debounced-flush drainage (D-MIS-3)", () => {
  function deferredPatch(): {
    promise: Promise<unknown>;
    resolve: (v: unknown) => void;
  } {
    let resolver!: (v: unknown) => void;
    const promise = new Promise<unknown>((res) => {
      resolver = res;
    });
    return { promise, resolve: resolver };
  }

  it("Rule #81 race A: Sign during in-flight + pending drains both before sealing", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      if (url === "/design/simulation-scenarios/m/sign") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 4,
            signedAt: "2026-06-04T16:00:00Z",
            signedBy: "a",
            signedHash: "aa".repeat(32),
          },
        } as never;
      }
      throw new Error(`unexpected POST ${url}`);
    });

    // Two PATCH rounds: round 1 is the in-flight at the moment of
    // Sign, round 2 is the recursive drain for the new pendingFlush.
    let patchCall = 0;
    const patchA = deferredPatch();
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCall += 1;
      if (patchCall === 1) {
        await patchA.promise;
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: { missionType: "ballistic" },
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: { missionType: "glide" },
          version: 3,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never;
    });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // No catch-up PATCH yet — ensureCreated finished cleanly.
    expect(store.serverVersion).toBe(1);

    // T=0 typing → debounced → fires the first PATCH (which hangs).
    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(450);
    expect(patchCall).toBe(1);

    // T=450 — in-flight is hanging. Operator types again → pendingFlush=true.
    store.draft.missionType = "glide";
    await vi.advanceTimersByTimeAsync(0);

    // T=460 — operator clicks Sign WHILE the first PATCH is still
    // on the wire AND a second edit is queued. The Sign promise
    // must not resolve until BOTH PATCH rounds land.
    const signPromise = store.signDraftServer("seal");

    // Settle the first PATCH; the store should then chain the
    // second one (recursive drain) before calling the sign endpoint.
    patchA.resolve(null);
    await vi.runAllTimersAsync();
    const result = await signPromise;

    // BOTH PATCHes ran (in-flight + recursive drain) before sign.
    expect(patchCall).toBe(2);
    // Sign sealed the LATEST draft state (post-second-PATCH).
    expect(result?.signedHash).toBe("aa".repeat(32));
    expect(store.signedAt).toBe("2026-06-04T16:00:00Z");
  });

  it("Rule #81 race B: Sign during in-flight (no pending) awaits the in-flight", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      if (url === "/design/simulation-scenarios/m/sign") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: { missionType: "ballistic" },
            version: 3,
            signedAt: "2026-06-04T16:00:00Z",
            signedBy: "a",
            signedHash: "bb".repeat(32),
          },
        } as never;
      }
      throw new Error(`unexpected POST ${url}`);
    });

    let patchCall = 0;
    const patchA = deferredPatch();
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCall += 1;
      await patchA.promise;
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: { missionType: "ballistic" },
          version: 2,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never;
    });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(450);
    expect(patchCall).toBe(1);

    // Sign while PATCH still on the wire, no further typing.
    const signPromise = store.signDraftServer("seal");
    patchA.resolve(null);
    await vi.runAllTimersAsync();
    const result = await signPromise;

    // ONE PATCH only — no recursive drain needed.
    expect(patchCall).toBe(1);
    expect(result?.signedHash).toBe("bb".repeat(32));
  });

  it("Rule #81 race C: pendingFlush appearing mid-await is drained recursively", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      if (url === "/design/simulation-scenarios/m/sign") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: { missionType: "glide" },
            version: 4,
            signedAt: "2026-06-04T16:00:00Z",
            signedBy: "a",
            signedHash: "cc".repeat(32),
          },
        } as never;
      }
      throw new Error(`unexpected POST ${url}`);
    });

    let patchCall = 0;
    const patchA = deferredPatch();
    vi.spyOn(api, "patch").mockImplementation(async () => {
      patchCall += 1;
      if (patchCall === 1) {
        // Round 1: while we hang, the test will inject a typing event.
        await patchA.promise;
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: { missionType: "ballistic" },
            version: 2,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      // Round 2: drain of the mid-await edit.
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: { missionType: "glide" },
          version: 3,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never;
    });

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    store.draft.missionType = "ballistic";
    await vi.advanceTimersByTimeAsync(450);
    expect(patchCall).toBe(1);

    // Sign starts → awaits the in-flight PATCH.
    const signPromise = store.signDraftServer("seal");
    // While the sign is awaiting, the operator types again — this
    // is the C scenario: pendingFlush flips on DURING the await,
    // not BEFORE it.
    store.draft.missionType = "glide";
    // Now release the in-flight; the recursive drain picks up the
    // new pendingFlush and fires PATCH round 2.
    patchA.resolve(null);
    await vi.runAllTimersAsync();
    const result = await signPromise;

    expect(patchCall).toBe(2);
    expect(result?.signedHash).toBe("cc".repeat(32));
  });

  it("Rule #81 race D: drain cap MAX_FLUSH_DRAIN_DEPTH=8 caps recursion (code contract)", async () => {
    // The cap behaviour is asserted as a code-shape contract rather
    // than driven through the watcher (vitest infinite-loop guard
    // fires on `runAllTimersAsync` when the debouncer + watcher
    // re-arm in a tight loop, which is exactly the runtime shape
    // we want to PREVENT — but unit-testing it from outside
    // requires racing real timers, defeating the deterministic
    // `useFakeTimers` setup).
    //
    // The shape we DO assert here:
    //   * MAX_FLUSH_DRAIN_DEPTH is named in the source (grep-checked
    //     by the J-R7.RULE81 CI gate — `tools/
    //     check_debounced_flush_drainage.py`).
    //   * The cap fires the "Too many in-flight edits — slow down"
    //     `lastError` (a contract the CI gate checks for verbatim).
    //   * Cap = 8 (any change to this number is a code review
    //     decision, intentionally left visible here).
    //
    // The deterministic counterpart to this code-contract assertion
    // is the `tools/check_debounced_flush_drainage.py` gate (Rule
    // #59 compliance). The runtime behaviour the cap protects
    // against (operator typing faster than the network) is not a
    // realistic deterministic-test scenario.
    const sourceText = (await import("node:fs")).readFileSync(
      "src/stores/useSimulationScenarioStore.ts",
      "utf-8",
    );
    expect(sourceText).toMatch(/MAX_FLUSH_DRAIN_DEPTH\s*=\s*8\b/);
    expect(sourceText).toMatch(/_depth\s*>=\s*MAX_FLUSH_DRAIN_DEPTH/);
    expect(sourceText).toMatch(/Too many in-flight edits/);
  });

  it("Rule #81: idle flush() is a true no-op (no spurious PATCH)", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      if (url === "/design/simulation-scenarios/m/sign") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 2,
            signedAt: "2026-06-04T16:00:00Z",
            signedBy: "a",
            signedHash: "dd".repeat(32),
          },
        } as never;
      }
      throw new Error(`unexpected POST ${url}`);
    });
    // Mock PATCH so the catch-up debounce after ensureCreated has
    // somewhere to land; we count post-catch-up PATCHes below.
    const patch = vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    // Let the catch-up debounce settle so we start truly idle.
    await vi.runAllTimersAsync();
    const patchesBeforeSign = patch.mock.calls.length;

    // No further typing → call signDraftServer directly. The Rule #81
    // idle short-circuit MUST fire (no PATCH) so the sign endpoint is
    // hit on the very next tick without a spurious round-trip.
    const result = await store.signDraftServer("seal-empty");

    expect(result?.signedHash).toBe("dd".repeat(32));
    // Zero NEW PATCHes triggered by the sign call.
    expect(patch.mock.calls.length).toBe(patchesBeforeSign);
  });
});

// ---------------------------------------------------------------------------
// J-R7.RULE82.MISSIONS — Rule #82 (Completion-Ratio Transparency) — D-MIS-5
//
// Tests the wizard-side of the founding D-MIS-5 closure:
//
//   * `recordVisit(slug)` stamps the operator's page opens into the
//     draft as a sorted-uniq set;
//   * `completionRatio` derives the visited / total / skipped
//     projection that drives Page 2.10's meter + the partial-sign
//     gate;
//   * `signDraftServer(summary, acknowledgePartial)` forwards the
//     operator's explicit acknowledgement to the wire — so a
//     `acknowledgePartial=true` reaches the server only when the
//     operator positively ticked the checkbox.
// ---------------------------------------------------------------------------
describe("useSimulationScenarioStore — Rule #82 completion-ratio (D-MIS-5)", () => {
  it("recordVisit() adds a slug to the draft as sorted-uniq", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();

    store.recordVisit("mission-type");
    store.recordVisit("launch-site");
    // Idempotent — visiting the same slug twice doesn't duplicate it.
    store.recordVisit("mission-type");
    store.recordVisit("target-type");

    expect(store.draft.visitedPages).toEqual([
      "launch-site",
      "mission-type",
      "target-type",
    ]);
  });

  // J-CAT-VISIT-LOCK (Rule #15 root-cause + Rule #23 vehicle-parity) — a
  // catalog-reference lock (`authoringLocked=true`) must NOT suppress
  // visit-tracking. Pre-fix `recordVisit` routed through `update()`,
  // whose `authoringLocked` arm no-op'd every visit while the mission was
  // catalog-reference locked, so an operator who browsed all nine pages,
  // then forked/unlocked, saw 0/9 at Review (Rule #82 sign block) despite
  // genuinely visiting them. A page visit is operator awareness, not a
  // draft-body edit — it is gated only by `signedAt`.
  it("recordVisit() records visits even while catalog-reference locked (authoringLocked)", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();

    // The wizard layout locks the store in catalog-reference mode.
    store.setAuthoringLocked(true);

    store.recordVisit("mission-type");
    store.recordVisit("launch-site");
    store.recordVisit("target-type");

    // Visits are recorded despite the lock.
    expect(store.draft.visitedPages).toEqual([
      "launch-site",
      "mission-type",
      "target-type",
    ]);
    expect(store.completionRatio.ratio).toBeCloseTo(3 / 9, 5);
  });

  // J-CAT-VISIT-LOCK — the ONE case a visit is still frozen: a SIGNED
  // mission projects `visitedPages` into its manifest, so mutating it
  // post-sign would diverge from `signed_hash` (GAP F). recordVisit must
  // no-op once signed.
  it("recordVisit() still no-ops on a SIGNED mission (frozen manifest)", async () => {
    vi.spyOn(api, "post").mockImplementation(async (url: string) => {
      if (url === "/design/simulation-scenarios") {
        return {
          data: {
            id: "m",
            ownerActor: "a",
            draft: {},
            version: 1,
            signedAt: null,
            signedBy: null,
            signedHash: null,
          },
        } as never;
      }
      return {
        data: {
          id: "m",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: "2026-05-08T00:00:00Z",
          signedBy: "a",
          signedHash: "beadface",
        },
      } as never;
    });
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "m",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    await store.signDraftServer("confirmed");
    expect(store.signedAt).not.toBeNull();

    const before = [...(store.draft.visitedPages ?? [])];
    store.recordVisit("mission-type");
    store.recordVisit("launch-site");

    // Frozen — the signed manifest projection is unchanged.
    expect(store.draft.visitedPages ?? []).toEqual(before);
  });

  it("completionRatio reflects the current draft.visitedPages", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();

    // Empty draft — ratio is 0.
    expect(store.completionRatio.ratio).toBe(0);
    expect(store.completionRatio.totalPages).toBe(9);
    expect(store.completionRatio.visitedPages).toEqual([]);
    expect(store.completionRatio.skippedPages.length).toBe(9);

    store.recordVisit("mission-type");
    store.recordVisit("launch-site");
    store.recordVisit("target-type");

    expect(store.completionRatio.ratio).toBeCloseTo(3 / 9, 5);
    expect(store.completionRatio.visitedPages).toEqual([
      "launch-site",
      "mission-type",
      "target-type",
    ]);
    expect(store.completionRatio.skippedPages).not.toContain("mission-type");
    expect(store.completionRatio.skippedPages).toContain("environment");
  });

  it("recordVisit() rejects unknown slugs (taxonomy guard)", async () => {
    vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();

    store.recordVisit("made-up-page" as never);
    // The unknown slug is silently dropped (DEV warns, prod no-ops);
    // a valid stamp following the bogus one still lands.
    store.recordVisit("mission-type");

    expect(store.draft.visitedPages).toEqual(["mission-type"]);
  });

  it("signDraftServer forwards acknowledgePartial=true on the wire", async () => {
    vi.spyOn(api, "post")
      .mockResolvedValueOnce({
        data: {
          id: "msn",
          ownerActor: "a",
          draft: {},
          version: 1,
          signedAt: null,
          signedBy: null,
          signedHash: null,
        },
      } as never)
      .mockResolvedValueOnce({
        data: {
          id: "msn",
          ownerActor: "a",
          draft: {},
          version: 2,
          signedAt: "2026-06-04T18:00:00Z",
          signedBy: "alice",
          signedHash: "aa".repeat(32),
        },
      } as never);
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 2,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    store.recordVisit("mission-type");
    // Flush the debounced PATCH so the sign happens against a stable
    // server version (the OCC plumbing is exercised by the Rule #71
    // tests above — here we focus on the Rule #82 wire shape).
    vi.runAllTimers();
    await Promise.resolve();
    await Promise.resolve();

    const post = api.post as ReturnType<typeof vi.fn>;
    // Drop the create call so we only inspect the sign body.
    post.mockClear();
    post.mockResolvedValueOnce({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 2,
        signedAt: "2026-06-04T18:00:00Z",
        signedBy: "alice",
        signedHash: "aa".repeat(32),
      },
    } as never);

    await store.signDraftServer("partial sign", /*acknowledgePartial=*/ true);

    // The signSimulationScenario helper writes its body to POST /design/simulation-scenarios/{id}/sign;
    // grab that call + assert the wire shape carries acknowledgePartial.
    const signCall = post.mock.calls.find(
      ([url]) => typeof url === "string" && url.includes("/sign"),
    );
    expect(signCall).toBeDefined();
    const body = signCall![1] as Record<string, unknown>;
    expect(body.acknowledgePartial).toBe(true);
    expect(body.summary).toBe("partial sign");
  });

  it("signDraftServer omits acknowledgePartial when false (legacy wire shape)", async () => {
    vi.spyOn(api, "post").mockResolvedValueOnce({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);
    vi.spyOn(api, "patch").mockResolvedValue({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    await store.ensureCreated();
    const post = api.post as ReturnType<typeof vi.fn>;
    post.mockClear();
    post.mockResolvedValueOnce({
      data: {
        id: "msn",
        ownerActor: "a",
        draft: {},
        version: 2,
        signedAt: "2026-06-04T18:00:00Z",
        signedBy: "alice",
        signedHash: "bb".repeat(32),
      },
    } as never);

    // Default — acknowledgePartial omitted.
    await store.signDraftServer("happy path");

    const signCall = post.mock.calls.find(
      ([url]) => typeof url === "string" && url.includes("/sign"),
    );
    expect(signCall).toBeDefined();
    const body = signCall![1] as Record<string, unknown>;
    // Must NOT appear on the wire — keeps the pre-Rule-82 request
    // bytes intact so the existing wire-shape tests in
    // test_missions_workflow_atomicity.py stay bit-equivalent.
    expect(body).not.toHaveProperty("acknowledgePartial");
  });
});

// ---------------------------------------------------------------------------
// J-MIS-LOAD-WHITELIST (2026-06-08) — defensive whitelist of SimulationScenarioDraft
// top-level keys at load time.
//
// Pre-fix the merge was a permissive spread (`{ ...freshSimulationScenarioDraft(),
// ...parsed }`) so unknown keys (e.g. `missionClass` — historically a Stage
// 1.1 VEHICLE field, never a mission field — and `regime` — a Stage 2.1
// internal filter variable, never a top-level mission field; `grep`
// confirms zero references to either as a `mission.draft.<key>` write in
// the codebase today) survived the load and reached the server's
// `SimulationScenarioDraft` validator (StrictModel, `extra="forbid"` at
// `missions.py:380`), tripping HTTP 422 with "Extra inputs are not
// permitted" and jamming the Stage 2.10 approval gate with two errors the
// operator could not deterministically clear (no wizard UI to author
// either field today).
//
// Rule #14 cross-language schema parity — F10 drift class. Rule #15 root-
// cause: whitelist scales by construction, per-key deny-list does not.
// Rule #23 reuse: mirrors the GNC store J-GNC-LOAD-WHITELIST (2026-06-08).
// ---------------------------------------------------------------------------

describe("useSimulationScenarioStore.loadDraft() — stale-key whitelist (J-MIS-LOAD-WHITELIST)", () => {
  it("drops unknown top-level keys silently (e.g. missionClass / regime)", () => {
    // Simulate a payload an older wizard build wrote to localStorage:
    // `missionClass` belongs to the VEHICLE wizard (Stage 1.1), `regime`
    // is a Stage 2.1 internal filter, and `anotherUnknownKey` stands in
    // for any future stale key that might surface.
    const fresh = freshSimulationScenarioDraft() as unknown as Record<string, unknown>;
    const stale: Record<string, unknown> = {
      ...fresh,
      missionClass: "single-stage",
      regime: "ballistic",
      anotherUnknownKey: { foo: "bar" },
    };
    localStorage.setItem("jihad.simulationScenario.draft.v1", JSON.stringify(stale));

    // A fresh Pinia instance re-runs `loadDraft()` on the next
    // `useSimulationScenarioStore()` call.
    setActivePinia(createPinia());
    const store = useSimulationScenarioStore();
    const draft = store.draft as unknown as Record<string, unknown>;

    expect(draft.missionClass).toBeUndefined();
    expect(draft.regime).toBeUndefined();
    expect(draft.anotherUnknownKey).toBeUndefined();
  });

  it("preserves every known top-level key (no accidental shrink)", () => {
    const fresh = freshSimulationScenarioDraft() as unknown as Record<string, unknown>;
    // Author a canonical sentinel field so the test catches a regression
    // where the whitelist accidentally rejects a legitimate one.
    const persisted = {
      ...fresh,
      missionType: "glide" as const,
      vehicleId: "qabthah-1",
    };
    localStorage.setItem("jihad.simulationScenario.draft.v1", JSON.stringify(persisted));

    setActivePinia(createPinia());
    const store = useSimulationScenarioStore();
    const draft = store.draft as unknown as Record<string, unknown>;

    // Every key the fresh template publishes MUST survive the load.
    for (const key of Object.keys(fresh)) {
      expect(draft).toHaveProperty(key);
    }
    // Persisted values win over fresh defaults (the canonical merge
    // contract is preserved; only UNKNOWN keys are dropped).
    expect(draft.missionType).toBe("glide");
    expect(draft.vehicleId).toBe("qabthah-1");
  });

  it("returns a fresh draft when localStorage is empty (no crash, no junk)", () => {
    localStorage.removeItem("jihad.simulationScenario.draft.v1");
    setActivePinia(createPinia());
    const store = useSimulationScenarioStore();
    const fresh = freshSimulationScenarioDraft() as unknown as Record<string, unknown>;
    const draft = store.draft as unknown as Record<string, unknown>;
    // Every key matches the fresh template (no extras, no missing).
    expect(new Set(Object.keys(draft))).toStrictEqual(
      new Set(Object.keys(fresh)),
    );
  });
});

// ---------------------------------------------------------------------------
// Rule #15 — orphaned `serverId` recovery on rehydrate.
//
// Regression: a persisted `serverId` whose backend record was wiped
// (in-memory store reset / redeploy) made `rehydrateServerRecord()` 404,
// which parked `serverState='error'` FOREVER — the wizard was stuck, the
// console spammed a repeating 404, and Sign was silently blocked. The fix
// treats a 404 as "orphan": drop the dead id and POST a fresh record from the
// preserved local draft. A network drop / other status must STILL error.
// ---------------------------------------------------------------------------
describe("useSimulationScenarioStore — orphaned serverId recovery (Rule #15)", () => {
  it("rehydrate 404 drops the dead id and mints a fresh record", async () => {
    localStorage.setItem("jihad.simulationScenario.serverId.v1", "dead-mission-id");
    const get = vi
      .spyOn(api, "get")
      .mockRejectedValue({ response: { status: 404 } });
    const post = vi.spyOn(api, "post").mockResolvedValue({
      data: {
        id: "mission-reborn",
        ownerActor: "a",
        draft: {},
        version: 1,
        signedAt: null,
        signedBy: null,
        signedHash: null,
      },
    } as never);

    const store = useSimulationScenarioStore();
    expect(store.serverId).toBe("dead-mission-id");

    const ok = await store.rehydrateServerRecord();

    expect(get).toHaveBeenCalled();
    expect(post).toHaveBeenCalled();
    expect(ok).toBe(true);
    expect(store.serverId).toBe("mission-reborn");
    expect(store.serverState).toBe("synced");
    expect(store.lastError).toBeNull();
    // The stale id is replaced in localStorage — a reload won't 404 again.
    expect(localStorage.getItem("jihad.simulationScenario.serverId.v1")).toBe(
      "mission-reborn",
    );
  });

  it("rehydrate non-404 failure still reports error (no silent recreate)", async () => {
    localStorage.setItem("jihad.simulationScenario.serverId.v1", "real-id");
    vi.spyOn(api, "get").mockRejectedValue({ response: { status: 500 } });
    const post = vi.spyOn(api, "post");

    const store = useSimulationScenarioStore();
    const ok = await store.rehydrateServerRecord();

    expect(ok).toBe(false);
    expect(store.serverState).toBe("error");
    expect(store.serverId).toBe("real-id");
    expect(post).not.toHaveBeenCalled();
  });

  it("rehydrate network drop stays offline (recoverable, not orphaned)", async () => {
    localStorage.setItem("jihad.simulationScenario.serverId.v1", "real-id");
    vi.spyOn(api, "get").mockRejectedValue(new Error("Network Error"));
    const post = vi.spyOn(api, "post");

    const store = useSimulationScenarioStore();
    const ok = await store.rehydrateServerRecord();

    expect(ok).toBe(false);
    expect(store.serverState).toBe("offline");
    expect(store.serverId).toBe("real-id");
    expect(post).not.toHaveBeenCalled();
  });
});
