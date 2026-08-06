import { isAxiosError } from "axios";
import { api } from "./client";
import type {
  DuplicateCandidate,
  DuplicateCheckRequest,
  LandmarkRevision,
  PublicLandmark,
  PublicLandmarkCreate,
  PublicLandmarkListResponse,
  PublicLandmarkMeta,
  PublicLandmarkOsmImportRequest,
  PublicLandmarkImportResponse,
  PublicLandmarkPatch,
  PublicLandmarkQuery,
} from "@/types/publicLandmark";
import { PublicLandmarkVersionConflictError } from "@/types/publicLandmark";

export async function getPublicLandmarkMeta(): Promise<PublicLandmarkMeta> {
  return (await api.get<PublicLandmarkMeta>("/public-pois/meta")).data;
}

export async function listPublicLandmarks(
  query: PublicLandmarkQuery,
): Promise<PublicLandmarkListResponse> {
  const params: Record<string, string | number | boolean> = {
    limit: query.limit ?? 200,
    offset: query.offset ?? 0,
  };
  if (query.q?.trim()) params.q = query.q.trim();
  if (query.countryCode) params.country_code = query.countryCode;
  if (query.category) params.category = query.category;
  if (query.domain) params.domain = query.domain;
  if (query.publicationState) params.publication_state = query.publicationState;
  if (query.includeArchived) params.include_archived = true;
  if (query.bbox) {
    params.min_lon = query.bbox.minLon;
    params.min_lat = query.bbox.minLat;
    params.max_lon = query.bbox.maxLon;
    params.max_lat = query.bbox.maxLat;
  }
  return (await api.get<PublicLandmarkListResponse>("/public-pois", { params }))
    .data;
}

export async function getPublicLandmark(id: string): Promise<PublicLandmark> {
  return (
    await api.get<PublicLandmark>(`/public-pois/${encodeURIComponent(id)}`)
  ).data;
}

export async function checkPublicLandmarkDuplicates(
  body: DuplicateCheckRequest,
): Promise<DuplicateCandidate[]> {
  return (await api.post<DuplicateCandidate[]>("/public-pois/duplicates", body))
    .data;
}

export async function createPublicLandmark(
  body: PublicLandmarkCreate,
): Promise<PublicLandmark> {
  return (await api.post<PublicLandmark>("/public-pois", body)).data;
}

function rethrowConflict(error: unknown): never {
  if (isAxiosError(error) && error.response?.status === 409) {
    const detail = error.response.data?.detail;
    const currentVersion =
      typeof detail === "object" ? detail?.current_version : undefined;
    throw new PublicLandmarkVersionConflictError(currentVersion);
  }
  throw error;
}

export async function updatePublicLandmark(
  id: string,
  body: PublicLandmarkPatch,
): Promise<PublicLandmark> {
  try {
    return (
      await api.patch<PublicLandmark>(
        `/public-pois/${encodeURIComponent(id)}`,
        body,
      )
    ).data;
  } catch (error) {
    rethrowConflict(error);
  }
}

export async function archivePublicLandmark(
  id: string,
  expectedVersion: number,
): Promise<PublicLandmark> {
  try {
    return (
      await api.post<PublicLandmark>(
        `/public-pois/${encodeURIComponent(id)}/archive`,
        null,
        {
          params: { expected_version: expectedVersion },
        },
      )
    ).data;
  } catch (error) {
    rethrowConflict(error);
  }
}

export async function listPublicLandmarkRevisions(
  id: string,
): Promise<LandmarkRevision[]> {
  return (
    await api.get<LandmarkRevision[]>(
      `/public-pois/${encodeURIComponent(id)}/revisions`,
    )
  ).data;
}

export async function importPublicLandmarksFromOsm(
  body: PublicLandmarkOsmImportRequest,
): Promise<PublicLandmarkImportResponse> {
  return (
    await api.post<PublicLandmarkImportResponse>(
      "/public-pois/import/osm",
      body,
    )
  ).data;
}
