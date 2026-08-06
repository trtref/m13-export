import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import { createScenarioFromCatalog } from "../scenarios";

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("scenarios api — catalog mode gate", () => {
  it("posts mode + trimmed name to /scenarios/from-catalog/{rocketId}", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: { id: "sc-1" } } as never);

    await createScenarioFromCatalog(
      "agm88_lite",
      "reference",
      "  AGM Reference  ",
    );

    expect(spy).toHaveBeenCalledWith("/scenarios/from-catalog/agm88_lite", {
      mode: "reference",
      name: "AGM Reference",
    });
  });

  it("omits blank name and URL-encodes the rocket id", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: { id: "sc-2" } } as never);

    await createScenarioFromCatalog("rocket with space", "customize", "   ");

    expect(spy).toHaveBeenCalledWith(
      "/scenarios/from-catalog/rocket%20with%20space",
      {
        mode: "customize",
      },
    );
  });
});
