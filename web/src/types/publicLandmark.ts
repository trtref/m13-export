export const PUBLIC_LANDMARK_COUNTRY_CODES = [
  "YE",
  "OM",
  "SA",
  "AE",
  "BH",
] as const;
export type PublicLandmarkCountryCode =
  (typeof PUBLIC_LANDMARK_COUNTRY_CODES)[number];

export const PUBLIC_LANDMARK_DOMAINS = [
  "civilian_public",
  "infrastructure",
  "security_public",
] as const;
export type PublicLandmarkDomain = (typeof PUBLIC_LANDMARK_DOMAINS)[number];

export const PUBLIC_LANDMARK_CATEGORIES = [
  "public_administration",
  "town_hall",
  "government_service_office",
  "university",
  "hospital",
  "school",
  "museum",
  "public_library",
  "transport_station",
  "port",
  "airport",
  "utility_service_center",
  "petroleum_company",
  "petroleum_facility",
  "oil_refinery",
  "petroleum_terminal",
  "petroleum_storage_facility",
  "petroleum_well",
  "offshore_petroleum_platform",
  "petroleum_pumping_station",
  "petroleum_pipeline",
  "power_plant",
  "power_substation",
  "military_installation",
  "military_camp",
  "military_base",
  "military_training_area",
  "military_airfield",
  "military_naval_base",
  "security_checkpoint",
  "military_logistics_facility",
  "military_danger_area",
] as const;
export type PublicLandmarkCategory =
  (typeof PUBLIC_LANDMARK_CATEGORIES)[number];

export type LandmarkVerificationState =
  | "unverified_user_entry"
  | "community_sourced"
  | "cross_source_matched"
  | "official_source"
  | "human_reviewed"
  | "conflict";
export type LandmarkPublicationState =
  | "draft"
  | "reviewed"
  | "published"
  | "archived";
export type LandmarkVisibility = "private" | "team" | "public";
export type LandmarkOperationalStatus =
  | "active"
  | "temporarily_closed"
  | "closed"
  | "unknown";

export interface LandmarkGeometry {
  type:
    | "Point"
    | "LineString"
    | "MultiLineString"
    | "Polygon"
    | "MultiPolygon";
  coordinates: unknown;
}

export interface LandmarkSourceInput {
  sourceId: string;
  externalId?: string | null;
  sourceUrl: string;
  sourceUpdatedAt?: string | null;
  attributes: Record<string, unknown>;
}

export interface LandmarkSourceAssertion extends LandmarkSourceInput {
  id: string;
  poiId: string;
  retrievedAt: string;
  rawPayloadHash: string;
  licenseName: string;
}

export interface PublicLandmark {
  id: string;
  category: PublicLandmarkCategory;
  domain: PublicLandmarkDomain;
  referenceOnly: true;
  subtype?: string | null;
  nameAr: string;
  nameEn?: string | null;
  alternateNames: string[];
  description?: string | null;
  countryCode: PublicLandmarkCountryCode;
  admin1Code?: string | null;
  admin2Code?: string | null;
  locality?: string | null;
  geometry: LandmarkGeometry;
  centroidLat: number;
  centroidLon: number;
  locationAccuracyM: number;
  confidence: number;
  verificationState: LandmarkVerificationState;
  visibility: LandmarkVisibility;
  publicationState: LandmarkPublicationState;
  publicAccess?: boolean | null;
  status: LandmarkOperationalStatus;
  tags: string[];
  createdBy: string;
  createdAt: string;
  updatedAt: string;
  version: number;
  archivedAt?: string | null;
  sources: LandmarkSourceAssertion[];
}

export interface PublicLandmarkCreate {
  category: PublicLandmarkCategory;
  subtype?: string | null;
  nameAr: string;
  nameEn?: string | null;
  alternateNames: string[];
  description?: string | null;
  countryCode: PublicLandmarkCountryCode;
  admin1Code?: string | null;
  admin2Code?: string | null;
  locality?: string | null;
  geometry: LandmarkGeometry;
  locationAccuracyM: number;
  confidence: number;
  verificationState: LandmarkVerificationState;
  visibility: LandmarkVisibility;
  publicationState: Exclude<LandmarkPublicationState, "archived">;
  publicAccess?: boolean | null;
  status: LandmarkOperationalStatus;
  tags: string[];
  source: LandmarkSourceInput;
  changeNote: string;
}

export type PublicLandmarkPatch = Partial<
  Omit<PublicLandmarkCreate, "changeNote">
> & {
  expectedVersion: number;
  changeNote: string;
};

export interface PublicLandmarkListResponse {
  items: PublicLandmark[];
  total: number;
}

export interface LandmarkSourceSummary {
  id: string;
  name: string;
  jurisdiction: string;
  sourceTier: number;
  baseUrl: string;
  licenseName: string;
  licenseUrl?: string | null;
  attribution: string;
  enabled: boolean;
}

export interface LandmarkCountrySummary {
  nameAr: string;
  nameEn: string;
}

export interface PublicLandmarkMeta {
  countries: Record<PublicLandmarkCountryCode, LandmarkCountrySummary>;
  categories: PublicLandmarkCategory[];
  domains: PublicLandmarkDomain[];
  categoryDomains: Record<PublicLandmarkCategory, PublicLandmarkDomain>;
  verificationStates: LandmarkVerificationState[];
  publicationStates: LandmarkPublicationState[];
  sources: LandmarkSourceSummary[];
}

export interface LandmarkBbox {
  minLon: number;
  minLat: number;
  maxLon: number;
  maxLat: number;
}

export interface PublicLandmarkQuery {
  q?: string;
  countryCode?: PublicLandmarkCountryCode | "";
  category?: PublicLandmarkCategory | "";
  domain?: PublicLandmarkDomain | "";
  publicationState?: LandmarkPublicationState | "";
  includeArchived?: boolean;
  bbox?: LandmarkBbox | null;
  limit?: number;
  offset?: number;
}

export interface DuplicateCheckRequest {
  name: string;
  category: PublicLandmarkCategory;
  lat: number;
  lon: number;
  radiusM?: number;
}

export interface DuplicateCandidate {
  poi: PublicLandmark;
  distanceM: number;
  nameMatch: boolean;
  categoryMatch: boolean;
}

export interface LandmarkRevision {
  version: number;
  changedBy: string;
  changeNote: string;
  createdAt: string;
  snapshotSha256: string;
}

export interface PublicLandmarkOsmImportRequest {
  countryCode: PublicLandmarkCountryCode;
  minLon: number;
  minLat: number;
  maxLon: number;
  maxLat: number;
  publicationState: "reviewed" | "published";
}

export interface PublicLandmarkImportResponse {
  jobId: string;
  created: number;
  updated: number;
  skipped: number;
  errors: string[];
}

export class PublicLandmarkVersionConflictError extends Error {
  constructor(public readonly currentVersion?: number) {
    super("public-landmark-version-conflict");
    this.name = "PublicLandmarkVersionConflictError";
  }
}
