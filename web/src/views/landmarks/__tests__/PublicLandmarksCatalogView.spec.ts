// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import PublicLandmarksCatalogView from "@/views/landmarks/PublicLandmarksCatalogView.vue";
import type {
  PublicLandmark,
  PublicLandmarkMeta,
} from "@/types/publicLandmark";

vi.mock("@/api/publicLandmarks", () => ({
  getPublicLandmarkMeta: vi.fn(),
  listPublicLandmarks: vi.fn(),
  createPublicLandmark: vi.fn(),
  updatePublicLandmark: vi.fn(),
  archivePublicLandmark: vi.fn(),
  checkPublicLandmarkDuplicates: vi.fn(),
  importPublicLandmarksFromOsm: vi.fn(),
}));
import * as api from "@/api/publicLandmarks";

const meta: PublicLandmarkMeta = {
  countries: {
    YE: { nameAr: "اليمن", nameEn: "Yemen" },
    OM: { nameAr: "عُمان", nameEn: "Oman" },
    SA: { nameAr: "السعودية", nameEn: "Saudi Arabia" },
    AE: { nameAr: "الإمارات", nameEn: "UAE" },
    BH: { nameAr: "البحرين", nameEn: "Bahrain" },
  },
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
  } as PublicLandmarkMeta["categoryDomains"],
  verificationStates: ["official_source"],
  publicationStates: ["draft", "reviewed", "published", "archived"],
  sources: [
    {
      id: "official",
      name: "Official portal",
      jurisdiction: "YE",
      sourceTier: 1,
      baseUrl: "https://example.test",
      licenseName: "Open",
      attribution: "Gov",
      enabled: true,
    },
  ],
};

const item: PublicLandmark = {
  id: "poi-1",
  category: "town_hall",
  domain: "civilian_public",
  referenceOnly: true,
  nameAr: "بلدية صنعاء",
  nameEn: "Sanaa Municipality",
  alternateNames: [],
  countryCode: "YE",
  locality: "صنعاء",
  geometry: { type: "Point", coordinates: [44.2, 15.3] },
  centroidLat: 15.3,
  centroidLon: 44.2,
  locationAccuracyM: 10,
  confidence: 0.95,
  verificationState: "official_source",
  visibility: "public",
  publicationState: "published",
  status: "active",
  tags: [],
  createdBy: "engineer",
  createdAt: "2026-07-14T00:00:00Z",
  updatedAt: "2026-07-14T00:00:00Z",
  version: 2,
  sources: [
    {
      id: "s1",
      poiId: "poi-1",
      sourceId: "official",
      sourceUrl: "https://example.test/poi-1",
      retrievedAt: "2026-07-14T00:00:00Z",
      rawPayloadHash: "1234567890abcdef",
      licenseName: "Open",
      attributes: {},
    },
  ],
};

function mountView() {
  return mount(PublicLandmarksCatalogView, {
    global: {
      plugins: [createPinia()],
      stubs: {
        PublicLandmarksMap: {
          props: ["items", "selectedId", "placementMode"],
          emits: ["select", "bbox", "place"],
          template:
            '<div data-testid="map-stub"><button data-testid="place-stub" @click="$emit(\'place\', {lat: 15.3, lon: 44.2})">place</button><button data-testid="bbox-stub" @click="$emit(\'bbox\', {minLon: 44.1, minLat: 15.2, maxLon: 44.3, maxLat: 15.4})">extent</button></div>',
        },
        LandmarkEditorDrawer: {
          props: ["open"],
          emits: ["close", "save"],
          template: '<div v-if="open" data-testid="editor-stub" />',
        },
      },
    },
  });
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.resetAllMocks();
  vi.mocked(api.getPublicLandmarkMeta).mockResolvedValue(meta);
});

describe("PublicLandmarksCatalogView states", () => {
  it("renders loading and then empty state", async () => {
    let resolve!: (value: { items: PublicLandmark[]; total: number }) => void;
    vi.mocked(api.listPublicLandmarks).mockReturnValue(
      new Promise((done) => {
        resolve = done;
      }),
    );
    const wrapper = mountView();
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-testid="landmark-loading"]').exists()).toBe(
      true,
    );
    resolve({ items: [], total: 0 });
    await flushPromises();
    expect(wrapper.find('[data-testid="landmark-empty"]').exists()).toBe(true);
  });

  it("renders results, detail evidence, editor placement, and archive confirmation", async () => {
    vi.mocked(api.listPublicLandmarks).mockResolvedValue({
      items: [item],
      total: 1,
    });
    const wrapper = mountView();
    await flushPromises();
    expect(wrapper.find('[data-testid="landmark-row-poi-1"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="landmark-domain-filter"]').exists(),
    ).toBe(true);
    expect(wrapper.find('option[value="military_camp"]').exists()).toBe(true);
    expect(wrapper.find('option[value="port"]').text()).toBe("Port / harbour");
    expect(wrapper.find('option[value="airport"]').text()).toBe(
      "Airport / aerodrome",
    );
    expect(wrapper.find('option[value="petroleum_company"]').text()).toBe(
      "Petroleum company",
    );
    expect(wrapper.find('option[value="oil_refinery"]').text()).toBe(
      "Oil refinery",
    );
    expect(wrapper.find('option[value="power_plant"]').text()).toBe(
      "Power plant / generating station",
    );
    expect(wrapper.find('option[value="petroleum_pipeline"]').text()).toBe(
      "Petroleum pipeline",
    );
    expect(
      wrapper.find('[data-testid="landmark-domain-badge-poi-1"]').text(),
    ).toContain("Civilian public");
    await wrapper.find('[data-testid="landmark-row-poi-1"]').trigger("click");
    expect(wrapper.find('[data-testid="landmark-details"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('[data-testid="landmark-evidence-rail"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-testid="landmark-reference-only"]').text(),
    ).toContain("Reference only");
    await wrapper.find('[data-testid="landmark-archive"]').trigger("click");
    expect(wrapper.find('[data-testid="archive-confirmation"]').exists()).toBe(
      true,
    );
    await wrapper.find('[data-testid="add-landmark"]').trigger("click");
    await wrapper.find('[data-testid="place-stub"]').trigger("click");
    expect(wrapper.find('[data-testid="editor-stub"]').exists()).toBe(true);
  });

  it("surfaces list errors with retry affordance", async () => {
    vi.mocked(api.listPublicLandmarks).mockRejectedValue(
      new Error("regional catalogue unavailable"),
    );
    const wrapper = mountView();
    await flushPromises();
    expect(wrapper.find('[data-testid="landmark-error"]').exists()).toBe(true);
    expect(wrapper.text()).toContain("regional catalogue unavailable");
  });

  it("scans the selected bounded map area and refreshes the catalogue", async () => {
    vi.mocked(api.listPublicLandmarks).mockResolvedValue({
      items: [],
      total: 0,
    });
    vi.mocked(api.importPublicLandmarksFromOsm).mockResolvedValue({
      jobId: "scan-1",
      created: 2,
      updated: 1,
      skipped: 0,
      errors: [],
    });
    const wrapper = mountView();
    await flushPromises();
    await wrapper
      .find('[data-testid="landmark-country-filter"]')
      .setValue("YE");
    await wrapper.find('[data-testid="bbox-stub"]').trigger("click");
    await wrapper.vm.$nextTick();
    await wrapper
      .find('[data-testid="scan-public-landmarks-area"]')
      .trigger("click");
    await flushPromises();
    expect(api.importPublicLandmarksFromOsm).toHaveBeenCalledWith({
      countryCode: "YE",
      minLon: 44.1,
      minLat: 15.2,
      maxLon: 44.3,
      maxLat: 15.4,
      publicationState: "reviewed",
    });
    expect(
      wrapper.find('[data-testid="landmark-scan-result"]').text(),
    ).toContain("2");
  });

});
