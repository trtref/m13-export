// SPDX-License-Identifier: Apache-2.0
// Rule #64/#99 — the browser's synchronous catalog mirror must equal the
// generated sealed atmosphere index field-for-field.
import { describe, expect, it } from "vitest";

import atmosphereIndex from "../../../../public/data/atmosphere_profiles/index.json";
import {
  ATMOSPHERE_PROFILE_IDS,
  ATMOSPHERE_PROFILE_META,
} from "@/lib/atmosphere/defaults";

describe("atmosphere profile browser mirror ↔ generated catalog", () => {
  it("matches every runtime-relevant generation/provenance field", () => {
    expect(atmosphereIndex.version).toBe(2);
    expect(atmosphereIndex.profiles.map((profile) => profile.id)).toEqual([
      ...ATMOSPHERE_PROFILE_IDS,
    ]);

    for (const catalog of atmosphereIndex.profiles) {
      const id = catalog.id as keyof typeof ATMOSPHERE_PROFILE_META;
      const browser = ATMOSPHERE_PROFILE_META[id];
      expect(browser, `missing browser metadata for ${catalog.id}`).toBeDefined();
      expect(
        {
          model: browser.model,
          wind_model: browser.windModel,
          wind_is_estimate: browser.windIsEstimate,
          f107: browser.f107,
          f107a: browser.f107a,
          ap: browser.ap,
          alt_max_m: browser.altMaxM,
          bundle_sha256: browser.bundleSha256,
        },
        `browser metadata drift for ${catalog.id}`,
      ).toEqual({
        model: catalog.model,
        wind_model: catalog.wind_model,
        wind_is_estimate: catalog.wind_is_estimate,
        f107: catalog.f107,
        f107a: catalog.f107a,
        ap: catalog.ap,
        alt_max_m: catalog.alt_max_m,
        bundle_sha256: catalog.bundle_sha256,
      });
    }
  });
});
