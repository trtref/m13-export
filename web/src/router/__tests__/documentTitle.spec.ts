import { afterEach, describe, expect, it } from "vitest";
import { useI18n } from "@/i18n/useI18n";
import { localizedDocumentTitle } from "@/router/documentTitle";

describe("localizedDocumentTitle", () => {
  const { setLocale } = useI18n();

  afterEach(() => setLocale("en"));

  it("localizes the Stage 1 page and section in Arabic", () => {
    setLocale("ar");

    expect(
      localizedDocumentTitle({
        title: "Vehicle · Frame",
        titleKey: "stage1.pages.frame.title",
        titlePrefixKey: "stage1.sidebarTitle",
      }),
    ).toBe("المركبة · الهيكل — JIHAD");
  });

  it("preserves the English title and section", () => {
    expect(
      localizedDocumentTitle({
        title: "Vehicle · Frame",
        titleKey: "stage1.pages.frame.title",
        titlePrefixKey: "stage1.sidebarTitle",
      }),
    ).toBe("Vehicle · Frame — JIHAD");
  });

  it("keeps legacy route titles when no localization key is declared", () => {
    setLocale("ar");
    expect(localizedDocumentTitle({ title: "Compliance" })).toBe(
      "Compliance — JIHAD",
    );
  });
});
