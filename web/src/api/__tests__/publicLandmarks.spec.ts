import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import {
  archivePublicLandmark,
  checkPublicLandmarkDuplicates,
  createPublicLandmark,
  importPublicLandmarksFromOsm,
  listPublicLandmarks,
  updatePublicLandmark,
} from "@/api/publicLandmarks";
import type { PublicLandmarkCreate } from "@/types/publicLandmark";

const createBody: PublicLandmarkCreate = {
  category: "museum",
  nameAr: "متحف",
  nameEn: "Museum",
  alternateNames: [],
  description: null,
  countryCode: "OM",
  admin1Code: null,
  admin2Code: null,
  locality: "Muscat",
  geometry: { type: "Point", coordinates: [58.405, 23.589] },
  locationAccuracyM: 12.5,
  confidence: 0.86,
  verificationState: "official_source",
  visibility: "public",
  publicationState: "reviewed",
  publicAccess: true,
  status: "active",
  tags: ["culture"],
  source: {
    sourceId: "om_open_data",
    externalId: "M-7",
    sourceUrl: "https://example.test/m/7",
    sourceUpdatedAt: null,
    attributes: {},
  },
  changeNote: "official import review",
};

beforeEach(() => vi.restoreAllMocks());

describe("public landmarks API contract", () => {
  it("serialises map bbox and filters using backend query names", async () => {
    const spy = vi
      .spyOn(api, "get")
      .mockResolvedValue({ data: { items: [], total: 0 } } as never);
    await listPublicLandmarks({
      q: " museum ",
      countryCode: "OM",
      category: "oil_refinery",
      domain: "infrastructure",
      publicationState: "reviewed",
      bbox: { minLon: 57, minLat: 22, maxLon: 59, maxLat: 24 },
    });
    expect(spy).toHaveBeenCalledWith("/public-pois", {
      params: {
        limit: 200,
        offset: 0,
        q: "museum",
        country_code: "OM",
        category: "oil_refinery",
        domain: "infrastructure",
        publication_state: "reviewed",
        min_lon: 57,
        min_lat: 22,
        max_lon: 59,
        max_lat: 24,
      },
    });
  });

  it("passes the camelCase create and optimistic-version patch payloads unchanged", async () => {
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: { id: "p1" } } as never);
    const patch = vi
      .spyOn(api, "patch")
      .mockResolvedValue({ data: { id: "p1", version: 2 } } as never);
    await createPublicLandmark(createBody);
    await updatePublicLandmark("p1", {
      ...createBody,
      expectedVersion: 1,
      changeNote: "name corrected",
    });
    expect(post).toHaveBeenCalledWith("/public-pois", createBody);
    expect(patch).toHaveBeenCalledWith(
      "/public-pois/p1",
      expect.objectContaining({ expectedVersion: 1, locationAccuracyM: 12.5 }),
    );
  });

  it("checks duplicates and archives by query-bound expected_version", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({ data: [] } as never);
    await checkPublicLandmarkDuplicates({
      name: "متحف",
      category: "museum",
      lat: 23.5,
      lon: 58.4,
      radiusM: 250,
    });
    expect(post).toHaveBeenNthCalledWith(
      1,
      "/public-pois/duplicates",
      expect.objectContaining({ radiusM: 250 }),
    );
    await archivePublicLandmark("a/b", 7);
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/public-pois/a%2Fb/archive",
      null,
      { params: { expected_version: 7 } },
    );
  });

  it("imports the selected bounded map extent through the backend", async () => {
    const response = {
      jobId: "job-1",
      created: 3,
      updated: 1,
      skipped: 2,
      errors: [],
    };
    const post = vi
      .spyOn(api, "post")
      .mockResolvedValue({ data: response } as never);
    await expect(
      importPublicLandmarksFromOsm({
        countryCode: "BH",
        minLon: 50.5,
        minLat: 26.0,
        maxLon: 50.7,
        maxLat: 26.2,
        publicationState: "reviewed",
      }),
    ).resolves.toEqual(response);
    expect(post).toHaveBeenCalledWith("/public-pois/import/osm", {
      countryCode: "BH",
      minLon: 50.5,
      minLat: 26.0,
      maxLon: 50.7,
      maxLat: 26.2,
      publicationState: "reviewed",
    });
  });
});
