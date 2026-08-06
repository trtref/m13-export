import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../client";
import { fetchPropulsionStatus } from "../rockets";

function axios404(detail: unknown) {
  return {
    isAxiosError: true,
    message: "Request failed with status code 404",
    response: { status: 404, data: { detail } },
  };
}

describe("fetchPropulsionStatus stage identity", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("passes the selected stage and preserves the typed response", async () => {
    const payload = {
      rocket_id: "rocket_canard_warhead_raj",
      stage_id: "booster",
      stage_index: 0,
      nozzle_exit_pressure_pa: 74700,
      nozzle_exit_pressure_source: "catalog",
      nozzle_exit_station_from_nose_m: 4.188,
      nozzle_exit_station_source: "catalog",
    };
    const get = vi.spyOn(api, "get").mockResolvedValue({ data: payload });

    await expect(fetchPropulsionStatus(payload.rocket_id, 0)).resolves.toEqual(
      payload,
    );
    expect(get).toHaveBeenCalledWith(
      "/rockets/rocket_canard_warhead_raj/propulsion-status",
      { params: { stage_index: 0 } },
    );
  });

  it("maps only a typed unknown rocket to null", async () => {
    vi.spyOn(api, "get").mockRejectedValue(
      axios404({ reason: "unknown_rocket", message: "unknown rocket" }),
    );
    await expect(fetchPropulsionStatus("__missing__")).resolves.toBeNull();
  });

  it("propagates an invalid stage response", async () => {
    const error = axios404({
      reason: "invalid_stage_index",
      stage_index: 9,
      available_stage_count: 2,
    });
    vi.spyOn(api, "get").mockRejectedValue(error);
    await expect(
      fetchPropulsionStatus("rocket_canard_warhead_raj", 9),
    ).rejects.toBe(error);
  });
});
