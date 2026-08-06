import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { usePublicLandmarksStore } from "@/stores/usePublicLandmarksStore";
import type { PublicLandmark } from "@/types/publicLandmark";

vi.mock("@/api/publicLandmarks", () => ({
  getPublicLandmarkMeta: vi.fn(),
  listPublicLandmarks: vi.fn(),
  createPublicLandmark: vi.fn(),
  updatePublicLandmark: vi.fn(),
  archivePublicLandmark: vi.fn(),
  importPublicLandmarksFromOsm: vi.fn(),
}));
import * as api from "@/api/publicLandmarks";

function landmark(id: string, version = 1): PublicLandmark {
  return {
    id,
    category: "town_hall",
    domain: "civilian_public",
    referenceOnly: true,
    nameAr: `بلدية ${id}`,
    nameEn: `Hall ${id}`,
    alternateNames: [],
    countryCode: "YE",
    geometry: { type: "Point", coordinates: [44.2, 15.3] },
    centroidLat: 15.3,
    centroidLon: 44.2,
    locationAccuracyM: 20,
    confidence: 0.7,
    verificationState: "community_sourced",
    visibility: "team",
    publicationState: "reviewed",
    status: "active",
    tags: [],
    createdBy: "tester",
    createdAt: "2026-07-14T00:00:00Z",
    updatedAt: "2026-07-14T00:00:00Z",
    version,
    sources: [],
  };
}

beforeEach(() => {
  setActivePinia(createPinia());
  vi.resetAllMocks();
});

describe("usePublicLandmarksStore", () => {
  it("suppresses stale search responses", async () => {
    let resolveOld!: (value: {
      items: PublicLandmark[];
      total: number;
    }) => void;
    const old = new Promise<{ items: PublicLandmark[]; total: number }>(
      (resolve) => {
        resolveOld = resolve;
      },
    );
    vi.mocked(api.listPublicLandmarks)
      .mockReturnValueOnce(old)
      .mockResolvedValueOnce({ items: [landmark("new")], total: 1 });
    const store = usePublicLandmarksStore();
    const first = store.search();
    store.query = "new";
    const second = store.search();
    await second;
    resolveOld({ items: [landmark("old")], total: 1 });
    await first;
    expect(store.items.map((item) => item.id)).toEqual(["new"]);
    expect(store.loading).toBe(false);
  });

  it("passes the domain filter, protects it from stale responses, and resets it", async () => {
    let resolveOld!: (value: {
      items: PublicLandmark[];
      total: number;
    }) => void;
    vi.mocked(api.listPublicLandmarks)
      .mockReturnValueOnce(new Promise((resolve) => (resolveOld = resolve)))
      .mockResolvedValueOnce({
        items: [
          {
            ...landmark("refinery"),
            category: "oil_refinery",
            domain: "infrastructure",
          },
        ],
        total: 1,
      });
    const store = usePublicLandmarksStore();
    store.domain = "civilian_public";
    const oldSearch = store.search();
    store.domain = "infrastructure";
    store.category = "oil_refinery";
    const securitySearch = store.search();
    await securitySearch;
    resolveOld({ items: [landmark("old")], total: 1 });
    await oldSearch;
    expect(api.listPublicLandmarks).toHaveBeenLastCalledWith(
      expect.objectContaining({
        domain: "infrastructure",
        category: "oil_refinery",
      }),
    );
    expect(store.items[0]?.id).toBe("refinery");
    store.resetFilters();
    expect(store.domain).toBe("");
  });

  it("refreshes from the server after create, update, and archive", async () => {
    const p1 = landmark("p1");
    vi.mocked(api.listPublicLandmarks).mockResolvedValue({
      items: [p1],
      total: 1,
    });
    vi.mocked(api.createPublicLandmark).mockResolvedValue(p1);
    vi.mocked(api.updatePublicLandmark).mockResolvedValue(landmark("p1", 2));
    vi.mocked(api.archivePublicLandmark).mockResolvedValue({
      ...landmark("p1", 3),
      publicationState: "archived",
    });
    const store = usePublicLandmarksStore();
    const body = {
      category: "town_hall" as const,
      nameAr: "بلدية",
      nameEn: null,
      alternateNames: [],
      description: null,
      countryCode: "YE" as const,
      admin1Code: null,
      admin2Code: null,
      locality: null,
      geometry: { type: "Point" as const, coordinates: [44.2, 15.3] },
      locationAccuracyM: 20,
      confidence: 0.7,
      verificationState: "community_sourced" as const,
      visibility: "team" as const,
      publicationState: "reviewed" as const,
      publicAccess: null,
      status: "active" as const,
      tags: [],
      source: {
        sourceId: "osm",
        externalId: null,
        sourceUrl: "https://osm.test/1",
        sourceUpdatedAt: null,
        attributes: {},
      },
      changeNote: "create",
    };
    await store.create(body);
    await store.update("p1", {
      expectedVersion: 1,
      changeNote: "update",
      nameAr: "بلدية جديدة",
    });
    await store.archive("p1", 2);
    expect(api.createPublicLandmark).toHaveBeenCalledWith(body);
    expect(api.updatePublicLandmark).toHaveBeenCalledWith(
      "p1",
      expect.objectContaining({ expectedVersion: 1 }),
    );
    expect(api.archivePublicLandmark).toHaveBeenCalledWith("p1", 2);
    expect(api.listPublicLandmarks).toHaveBeenCalledTimes(3);
    expect(store.selectedId).toBeNull();
  });

  it("surfaces request errors and always clears loading", async () => {
    vi.mocked(api.listPublicLandmarks).mockRejectedValue(
      new Error("catalogue unavailable"),
    );
    const store = usePublicLandmarksStore();
    await store.search();
    expect(store.error).toBe("catalogue unavailable");
    expect(store.loading).toBe(false);
  });

  it("imports the current bounded extent and refreshes durable results", async () => {
    vi.mocked(api.importPublicLandmarksFromOsm).mockResolvedValue({
      jobId: "job-2",
      created: 4,
      updated: 0,
      skipped: 1,
      errors: [],
    });
    vi.mocked(api.listPublicLandmarks).mockResolvedValue({
      items: [landmark("imported")],
      total: 1,
    });
    const store = usePublicLandmarksStore();
    store.countryCode = "YE";
    store.setBbox({ minLon: 44.1, minLat: 15.2, maxLon: 44.3, maxLat: 15.4 });
    await store.scanCurrentArea();
    expect(api.importPublicLandmarksFromOsm).toHaveBeenCalledWith({
      countryCode: "YE",
      minLon: 44.1,
      minLat: 15.2,
      maxLon: 44.3,
      maxLat: 15.4,
      publicationState: "reviewed",
    });
    expect(store.scanResult?.created).toBe(4);
    expect(store.items[0]?.id).toBe("imported");
    expect(store.scanning).toBe(false);
  });
});
