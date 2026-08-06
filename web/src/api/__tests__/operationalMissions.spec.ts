import { readFileSync } from "node:fs";

import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import { listOperationalMissions } from "../operationalMissions";

beforeEach(() => vi.restoreAllMocks());

describe("Operational Mission historical API wire", () => {
  it("exposes the read-only durable history endpoint", async () => {
    const spy = vi.spyOn(api, "get").mockResolvedValue({ data: [] } as never);

    await expect(listOperationalMissions()).resolves.toEqual([]);
    expect(spy).toHaveBeenCalledWith("/gcs/operational-missions");
  });

  it("does not retain a forward-create request DTO", () => {
    const source = readFileSync(
      new URL("../operationalMissions.ts", import.meta.url),
      "utf8",
    );

    expect(source).not.toContain("CreateOperationalMissionRequest");
    expect(source).not.toContain("createOperationalMission");
  });
});
