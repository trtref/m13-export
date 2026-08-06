import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/api/client";
import { fetchRecommendedGnc } from "@/api/rockets";
import type { RecommendedGnc } from "@/types/gnc";

beforeEach(() => vi.restoreAllMocks());

describe("recommended GNC response wire", () => {
  it("preserves fused_reserve and nullable separated fields from the API", async () => {
    const payload: RecommendedGnc = {
      derived: true,
      derived_by: "emit_m397_frg_gains.py",
      status: "pending",
      gnc_mode: "fused_reserve",
      navigation: "ekf15",
      control: null,
      allocation: null,
      guidance: null,
      engagement: null,
    };
    const get = vi.spyOn(api, "get").mockResolvedValue({ data: payload });

    const result = await fetchRecommendedGnc("rocket canard/m397");

    expect(get).toHaveBeenCalledWith(
      "/rockets/rocket%20canard%2Fm397/recommended-gnc",
    );
    expect(result).toStrictEqual(payload);
  });
});
