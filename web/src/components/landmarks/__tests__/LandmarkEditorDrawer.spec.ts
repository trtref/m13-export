// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { checkPublicLandmarkDuplicates } from "@/api/publicLandmarks";
import LandmarkEditorDrawer from "@/components/landmarks/LandmarkEditorDrawer.vue";
import { t, useI18n } from "@/i18n/useI18n";
import type { PublicLandmarkMeta } from "@/types/publicLandmark";

vi.mock("@/api/publicLandmarks", () => ({
  checkPublicLandmarkDuplicates: vi.fn().mockResolvedValue([]),
}));

const meta = {
  countries: { SA: { nameAr: "السعودية", nameEn: "Saudi Arabia" } },
  categories: [
    "town_hall",
    "port",
    "airport",
    "petroleum_company",
    "oil_refinery",
    "petroleum_pipeline",
    "power_plant",
    "military_camp",
  ],
  domains: ["civilian_public", "infrastructure", "security_public"],
  categoryDomains: {
    town_hall: "civilian_public",
    port: "infrastructure",
    airport: "infrastructure",
    petroleum_company: "infrastructure",
    oil_refinery: "infrastructure",
    petroleum_pipeline: "infrastructure",
    power_plant: "infrastructure",
    military_camp: "security_public",
  },
  verificationStates: ["unverified_user_entry"],
  publicationStates: ["draft", "reviewed", "published", "archived"],
  sources: [
    {
      id: "user",
      name: "User submissions",
      jurisdiction: "regional",
      sourceTier: 4,
      baseUrl: "local://user",
      licenseName: "Internal",
      attribution: "User supplied",
      enabled: true,
    },
  ],
} as PublicLandmarkMeta;

describe("LandmarkEditorDrawer security category", () => {
  beforeEach(() => {
    vi.mocked(checkPublicLandmarkDuplicates).mockClear();
  });

  it("groups categories from backend metadata and emits the closed security literal", async () => {
    const wrapper = mount(LandmarkEditorDrawer, {
      props: { open: true, meta },
    });
    const groups = wrapper.findAll("optgroup");
    expect(groups.map((group) => group.attributes("label"))).toContain(
      "Publicly documented security",
    );
    await wrapper
      .get('[data-testid="landmark-editor-category"]')
      .setValue("military_camp");
    expect(
      wrapper.get('[data-testid="landmark-editor-domain"]').text(),
    ).toContain("Publicly documented security");
    await wrapper
      .get('[data-testid="landmark-name-ar"]')
      .setValue("معسكر موثق");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.emitted("save")?.[0]?.[0]).toMatchObject({
      category: "military_camp",
      nameAr: "معسكر موثق",
    });
  });

  it("publishes the added infrastructure categories in both operator locales", () => {
    const i18n = useI18n();
    i18n.setLocale("en");
    expect(t("landmarks.categories.port")).toBe("Port / harbour");
    expect(t("landmarks.categories.airport")).toBe("Airport / aerodrome");
    expect(t("landmarks.categories.petroleum_company")).toBe(
      "Petroleum company",
    );
    i18n.setLocale("ar");
    expect(t("landmarks.categories.port")).toBe("ميناء أو مرفأ");
    expect(t("landmarks.categories.airport")).toBe("مطار");
    expect(t("landmarks.categories.petroleum_company")).toBe("شركة نفط");
    i18n.setLocale("en");
  });

  it("renders petroleum and power options under Infrastructure", async () => {
    const wrapper = mount(LandmarkEditorDrawer, {
      props: { open: true, meta },
    });
    const infrastructure = wrapper
      .findAll("optgroup")
      .find((group) => group.attributes("label") === "Infrastructure");
    expect(infrastructure?.text()).toContain("Port / harbour");
    expect(infrastructure?.text()).toContain("Airport / aerodrome");
    expect(infrastructure?.text()).toContain("Petroleum company");
    expect(infrastructure?.text()).toContain("Oil refinery");
    expect(infrastructure?.text()).toContain(
      "Power plant / generating station",
    );
    expect(infrastructure?.text()).toContain("Petroleum pipeline");
    await wrapper
      .get('[data-testid="landmark-editor-category"]')
      .setValue("oil_refinery");
    expect(
      wrapper.get('[data-testid="landmark-editor-domain"]').text(),
    ).toContain("Infrastructure");
  });

  it("changes the neutral coordinate example with each non-point geometry type", async () => {
    const wrapper = mount(LandmarkEditorDrawer, {
      props: { open: true, meta },
    });
    const examples = {
      LineString: "[[44,15],[44.2,15.2]]",
      MultiLineString:
        "[[[44,15],[44.2,15.2]],[[44.4,15.4],[44.6,15.6]]]",
      Polygon:
        "[[[46.67,24.71],[46.68,24.71],[46.68,24.72],[46.67,24.71]]]",
      MultiPolygon:
        "[[[[46.67,24.71],[46.68,24.71],[46.68,24.72],[46.67,24.71]]]]",
    } as const;
    for (const [geometryType, example] of Object.entries(examples)) {
      await wrapper
        .get('[data-testid="landmark-geometry-mode"]')
        .setValue(geometryType);
      expect(
        wrapper
          .get('[data-testid="landmark-geometry-coordinates-json"]')
          .attributes("placeholder"),
      ).toBe(example);
      expect(
        wrapper
          .get('[data-testid="landmark-geometry-coordinates-example"]')
          .text(),
      ).toBe(example);
    }
  });

  it("saves neutral line coordinates and computes their duplicate centroid", async () => {
    const wrapper = mount(LandmarkEditorDrawer, {
      props: { open: true, meta },
    });
    await wrapper
      .get('[data-testid="landmark-geometry-mode"]')
      .setValue("LineString");
    await wrapper
      .get('[data-testid="landmark-geometry-coordinates-json"]')
      .setValue("[[44,15],[44.2,15.2],[44.4,15.4]]");
    await wrapper
      .get('[data-testid="landmark-editor-category"]')
      .setValue("petroleum_pipeline");
    await wrapper
      .get('[data-testid="landmark-name-ar"]')
      .setValue("خط أنابيب موثق");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(checkPublicLandmarkDuplicates).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "خط أنابيب موثق",
        category: "petroleum_pipeline",
        radiusM: 250,
      }),
    );
    const duplicateRequest = vi.mocked(checkPublicLandmarkDuplicates).mock
      .calls[0][0];
    expect(duplicateRequest.lat).toBeCloseTo(15.2, 12);
    expect(duplicateRequest.lon).toBeCloseTo(44.2, 12);
    expect(wrapper.emitted("save")?.[0]?.[0]).toMatchObject({
      category: "petroleum_pipeline",
      geometry: {
        type: "LineString",
        coordinates: [
          [44, 15],
          [44.2, 15.2],
          [44.4, 15.4],
        ],
      },
    });
  });
});
