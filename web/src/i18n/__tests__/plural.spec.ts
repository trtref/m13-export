// SPDX-License-Identifier: Apache-2.0
/**
 * CLDR plural-category selection. Guards the class of bug this helper exists to
 * kill: a flat `"{count} runs"` string rendering "1 runs".
 *
 * @req Rule #23 Rule #56 Rule #59
 */
import { describe, expect, it } from "vitest";

import { pluralCategory, pluralKey } from "@/i18n/plural";

describe("pluralCategory — English", () => {
  it("uses the singular form only for exactly one", () => {
    expect(pluralCategory("en", 1)).toBe("one");
    expect(pluralCategory("en", 0)).toBe("other");
    expect(pluralCategory("en", 2)).toBe("other");
    expect(pluralCategory("en", 21)).toBe("other");
  });
});

describe("pluralCategory — Arabic", () => {
  it("distinguishes zero, singular and dual", () => {
    expect(pluralCategory("ar", 0)).toBe("zero");
    expect(pluralCategory("ar", 1)).toBe("one");
    expect(pluralCategory("ar", 2)).toBe("two");
  });

  it("uses the paucal form for 3..10 in each hundred", () => {
    for (const count of [3, 10, 103, 110, 1003]) {
      expect(pluralCategory("ar", count)).toBe("few");
    }
  });

  it("uses the many form for 11..99 in each hundred", () => {
    for (const count of [11, 25, 99, 111, 199]) {
      expect(pluralCategory("ar", count)).toBe("many");
    }
  });

  it("falls back to other for hundreds and 00..02 remainders above two", () => {
    for (const count of [100, 101, 102, 200]) {
      expect(pluralCategory("ar", count)).toBe("other");
    }
  });

  it("is stable for negative counts (mod uses magnitude)", () => {
    expect(pluralCategory("ar", -5)).toBe("few");
    expect(pluralCategory("ar", -25)).toBe("many");
  });
});

describe("pluralKey", () => {
  it("appends the resolved category to the base key", () => {
    expect(pluralKey("gncLiveLab.runCount", "en", 1)).toBe(
      "gncLiveLab.runCount.one",
    );
    expect(pluralKey("gncLiveLab.runCount", "en", 4)).toBe(
      "gncLiveLab.runCount.other",
    );
    expect(pluralKey("gncLiveLab.runCount", "ar", 2)).toBe(
      "gncLiveLab.runCount.two",
    );
  });
});
