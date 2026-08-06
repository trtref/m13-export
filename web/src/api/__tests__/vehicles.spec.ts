// SPDX-License-Identifier: Apache-2.0
// Vehicle client authority-boundary tests (Rules #14, #67, #82).
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import {
  createVehicle,
  getCatalogVehicleDraftSeed,
  patchVehicleDraft,
  recordVehiclePageVisit,
  verifyVehicleProvenance,
} from "../vehicles";

beforeEach(() => vi.restoreAllMocks());

describe("vehicle page-visit authority", () => {
  it("never forwards cached visitedPages in a create payload", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: {} } as never);
    await createVehicle({ visitedPages: ["entry", "frame"], name: "V" });
    expect(post).toHaveBeenCalledWith("/vehicles", { name: "V" });
  });

  it("never forwards cached visitedPages through the generic draft PATCH", async () => {
    const patch = vi.spyOn(api, "patch").mockResolvedValue({ data: {} } as never);
    await patchVehicleDraft(
      "vehicle/one",
      { visitedPages: ["entry"], name: "V2" },
      7,
    );
    expect(patch).toHaveBeenCalledWith(
      "/vehicles/vehicle%2Fone/draft",
      { name: "V2" },
      { headers: { "If-Match": "7" } },
    );
  });

  it("records one visit through the dedicated encoded endpoint", async () => {
    const receipt = {
      vehicleId: "vehicle/one",
      pageSlug: "mission-class" as const,
      visitedAt: "2026-07-31T00:00:00Z",
      visitedPages: ["mission-class" as const],
    };
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: receipt } as never);
    await expect(
      recordVehiclePageVisit("vehicle/one", "mission-class"),
    ).resolves.toEqual(receipt);
    expect(post).toHaveBeenCalledWith(
      "/vehicles/vehicle%2Fone/visits/mission-class",
    );
  });
});

describe("vehicle provenance identity", () => {
  it("returns the server-bound identity tuple unchanged", async () => {
    const result = {
      artifactId: "veh-1",
      artifactVersion: 4,
      artifactHash: "hash-4",
      ok: true,
      reason: null,
      catalogId: "alpha",
      capturedRootSha256: "a".repeat(64),
      currentRootSha256: "a".repeat(64),
      drift: [],
    };
    vi.spyOn(api, "get").mockResolvedValue({ data: result } as never);
    await expect(verifyVehicleProvenance("veh-1")).resolves.toEqual(result);
  });
});

describe("catalog vehicle draft seed", () => {
  it("reads the canonical endpoint and preserves an exact authored wing", async () => {
    const wing = {
      count: 4,
      root_chord_m: 0.151,
      tip_chord_m: 0.14,
      span_m: 0.231,
      sweep_deg: 0,
      position_from_nose_m: 0.5,
      incidence_deg: 0,
      aero_active: false,
    };
    const get = vi.spyOn(api, "get").mockResolvedValue({
      data: {
        name: "Qabthah1",
        source: "clone",
        cloneSource: "Qabthah1",
        frame: {
          lengthM: 1.094,
          diameterM: 0.13,
          finenessRatio: 1.094 / 0.13,
          wallThicknessMm: 2,
          wingSet: wing,
        },
      },
    } as never);

    const draft = await getCatalogVehicleDraftSeed("Qabthah1/verified");

    expect(get).toHaveBeenCalledWith(
      "/vehicles/catalog/Qabthah1%2Fverified/draft-seed",
    );
    expect(draft.frame?.wingSet).toEqual(wing);
  });
});
