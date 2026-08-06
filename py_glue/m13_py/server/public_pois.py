"""Durable regional catalogue of publicly documented sourced landmarks.

The catalogue is deliberately separate from the mission target model.  It is a
reference-data surface for browsing civilian, infrastructure, and publicly
documented security places with provenance and map context;
no endpoint in this module mutates a mission or copies coordinates into a
mission draft.

Storage uses normalized SQLite tables plus an R*Tree bounding-box index so the
existing single-node deployment works without a new external service.  The
wire contract is GeoJSON-compatible and the schema maps directly to PostGIS if
the deployment later moves to PostgreSQL.

@req SR-POI-CATALOG-001 durable public-landmark CRUD + revision history
@req SR-POI-CATALOG-002 spatial/text search with provenance disclosure
@req SR-POI-CATALOG-003 GeoJSON/OSM ingestion with source attribution
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field, field_validator, model_validator

from . import auth
from ._aliasing import CamelAliasModel
from ._audience import audience


SUPPORTED_COUNTRIES: dict[str, dict[str, str]] = {
    "YE": {"name_ar": "اليمن", "name_en": "Yemen"},
    "OM": {"name_ar": "عُمان", "name_en": "Oman"},
    "SA": {"name_ar": "السعودية", "name_en": "Saudi Arabia"},
    "AE": {"name_ar": "الإمارات", "name_en": "United Arab Emirates"},
    "BH": {"name_ar": "البحرين", "name_en": "Bahrain"},
}

PoiDomain = Literal["civilian_public", "infrastructure", "security_public"]
POI_DOMAINS: tuple[str, ...] = (
    "civilian_public",
    "infrastructure",
    "security_public",
)

# Closed category taxonomy.  A record's domain is always derived from this
# exhaustive backend mapping; neither domain nor reference-only policy is
# persisted, so historical SQLite rows cannot drift from the current contract.
PoiCategory = Literal[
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
]
POI_CATEGORIES: tuple[str, ...] = (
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
)
CATEGORY_DOMAIN: dict[str, str] = {
    "public_administration": "civilian_public",
    "town_hall": "civilian_public",
    "government_service_office": "civilian_public",
    "university": "civilian_public",
    "hospital": "civilian_public",
    "school": "civilian_public",
    "museum": "civilian_public",
    "public_library": "civilian_public",
    "transport_station": "infrastructure",
    "port": "infrastructure",
    "airport": "infrastructure",
    "utility_service_center": "infrastructure",
    "petroleum_company": "infrastructure",
    "petroleum_facility": "infrastructure",
    "oil_refinery": "infrastructure",
    "petroleum_terminal": "infrastructure",
    "petroleum_storage_facility": "infrastructure",
    "petroleum_well": "infrastructure",
    "offshore_petroleum_platform": "infrastructure",
    "petroleum_pumping_station": "infrastructure",
    "petroleum_pipeline": "infrastructure",
    "power_plant": "infrastructure",
    "power_substation": "infrastructure",
    "military_installation": "security_public",
    "military_camp": "security_public",
    "military_base": "security_public",
    "military_training_area": "security_public",
    "military_airfield": "security_public",
    "military_naval_base": "security_public",
    "security_checkpoint": "security_public",
    "military_logistics_facility": "security_public",
    "military_danger_area": "security_public",
}
if set(CATEGORY_DOMAIN) != set(POI_CATEGORIES):
    raise RuntimeError("CATEGORY_DOMAIN must map every POI category exactly once")
if set(CATEGORY_DOMAIN.values()) != set(POI_DOMAINS):
    raise RuntimeError("CATEGORY_DOMAIN contains an unknown or unused domain")
VerificationState = Literal[
    "unverified_user_entry",
    "community_sourced",
    "cross_source_matched",
    "official_source",
    "human_reviewed",
    "conflict",
]
PublicationState = Literal["draft", "reviewed", "published", "archived"]
Visibility = Literal["private", "team", "public"]
GeometryType = Literal[
    "Point",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


class GeoJsonGeometry(CamelAliasModel):
    type: GeometryType = Field(..., **audience("operator"))
    coordinates: Any = Field(..., **audience("operator"))

    @model_validator(mode="after")
    def _validate_geometry(self) -> "GeoJsonGeometry":
        _geometry_stats(self.type, self.coordinates)
        return self


class SourceSummary(CamelAliasModel):
    id: str
    name: str
    jurisdiction: str
    source_tier: int
    base_url: str
    license_name: str
    license_url: Optional[str] = None
    attribution: str
    enabled: bool


class SourceAssertionInput(CamelAliasModel):
    source_id: str = Field(..., min_length=1, max_length=80, **audience("operator"))
    external_id: Optional[str] = Field(None, max_length=200, **audience("operator"))
    source_url: str = Field(..., min_length=1, max_length=1000, **audience("operator"))
    source_updated_at: Optional[str] = Field(None, max_length=80, **audience("operator"))
    attributes: dict[str, Any] = Field(default_factory=dict, **audience("expert"))


class SourceAssertion(SourceAssertionInput):
    id: str
    poi_id: str
    retrieved_at: str
    raw_payload_hash: str
    license_name: str


class PoiCreate(CamelAliasModel):
    category: PoiCategory = Field(..., **audience("operator"))
    subtype: Optional[str] = Field(None, max_length=120, **audience("operator"))
    name_ar: str = Field(..., min_length=1, max_length=240, **audience("operator"))
    name_en: Optional[str] = Field(None, max_length=240, **audience("operator"))
    alternate_names: list[str] = Field(default_factory=list, max_length=30, **audience("operator"))
    description: Optional[str] = Field(None, max_length=2000, **audience("operator"))
    country_code: str = Field(..., min_length=2, max_length=2, **audience("operator"))
    admin1_code: Optional[str] = Field(None, max_length=80, **audience("operator"))
    admin2_code: Optional[str] = Field(None, max_length=80, **audience("operator"))
    locality: Optional[str] = Field(None, max_length=160, **audience("operator"))
    geometry: GeoJsonGeometry = Field(..., **audience("operator"))
    location_accuracy_m: float = Field(..., ge=0.1, le=100_000.0, **audience("operator"))
    confidence: float = Field(0.5, ge=0.0, le=1.0, **audience("operator"))
    verification_state: VerificationState = Field("unverified_user_entry", **audience("operator"))
    visibility: Visibility = Field("team", **audience("operator"))
    publication_state: Literal["draft", "reviewed", "published"] = Field(
        "draft", **audience("operator")
    )
    public_access: Optional[bool] = Field(None, **audience("operator"))
    status: Literal["active", "temporarily_closed", "closed", "unknown"] = Field(
        "unknown", **audience("operator")
    )
    tags: list[str] = Field(default_factory=list, max_length=40, **audience("operator"))
    source: SourceAssertionInput = Field(..., **audience("operator"))
    change_note: str = Field("initial create", min_length=1, max_length=500, **audience("operator"))

    @field_validator("country_code")
    @classmethod
    def _country_supported(cls, value: str) -> str:
        code = value.upper()
        if code not in SUPPORTED_COUNTRIES:
            raise ValueError(
                f"country_code must be one of {sorted(SUPPORTED_COUNTRIES)}; got {value!r}"
            )
        return code

    @field_validator("alternate_names", "tags")
    @classmethod
    def _unique_non_empty(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in values:
            item = raw.strip()
            key = item.casefold()
            if item and key not in seen:
                cleaned.append(item)
                seen.add(key)
        return cleaned


class PoiPatch(CamelAliasModel):
    expected_version: int = Field(..., ge=1, **audience("operator"))
    category: Optional[PoiCategory] = Field(None, **audience("operator"))
    subtype: Optional[str] = Field(None, max_length=120, **audience("operator"))
    name_ar: Optional[str] = Field(None, min_length=1, max_length=240, **audience("operator"))
    name_en: Optional[str] = Field(None, max_length=240, **audience("operator"))
    alternate_names: Optional[list[str]] = Field(None, max_length=30, **audience("operator"))
    description: Optional[str] = Field(None, max_length=2000, **audience("operator"))
    country_code: Optional[str] = Field(None, min_length=2, max_length=2, **audience("operator"))
    admin1_code: Optional[str] = Field(None, max_length=80, **audience("operator"))
    admin2_code: Optional[str] = Field(None, max_length=80, **audience("operator"))
    locality: Optional[str] = Field(None, max_length=160, **audience("operator"))
    geometry: Optional[GeoJsonGeometry] = Field(None, **audience("operator"))
    location_accuracy_m: Optional[float] = Field(None, ge=0.1, le=100_000.0, **audience("operator"))
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0, **audience("operator"))
    verification_state: Optional[VerificationState] = Field(None, **audience("operator"))
    visibility: Optional[Visibility] = Field(None, **audience("operator"))
    publication_state: Optional[Literal["draft", "reviewed", "published"]] = Field(
        None, **audience("operator")
    )
    public_access: Optional[bool] = Field(None, **audience("operator"))
    status: Optional[Literal["active", "temporarily_closed", "closed", "unknown"]] = Field(
        None, **audience("operator")
    )
    tags: Optional[list[str]] = Field(None, max_length=40, **audience("operator"))
    source: Optional[SourceAssertionInput] = Field(None, **audience("operator"))
    change_note: str = Field(..., min_length=1, max_length=500, **audience("operator"))

    @field_validator("country_code")
    @classmethod
    def _country_supported(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        code = value.upper()
        if code not in SUPPORTED_COUNTRIES:
            raise ValueError(
                f"country_code must be one of {sorted(SUPPORTED_COUNTRIES)}; got {value!r}"
            )
        return code


class PoiRecord(CamelAliasModel):
    id: str
    category: PoiCategory
    domain: PoiDomain
    reference_only: Literal[True] = True
    subtype: Optional[str] = None
    name_ar: str
    name_en: Optional[str] = None
    alternate_names: list[str]
    description: Optional[str] = None
    country_code: str
    admin1_code: Optional[str] = None
    admin2_code: Optional[str] = None
    locality: Optional[str] = None
    geometry: GeoJsonGeometry
    centroid_lat: float
    centroid_lon: float
    location_accuracy_m: float
    confidence: float
    verification_state: VerificationState
    visibility: Visibility
    publication_state: PublicationState
    public_access: Optional[bool] = None
    status: str
    tags: list[str]
    created_by: str
    created_at: str
    updated_at: str
    version: int
    archived_at: Optional[str] = None
    sources: list[SourceAssertion]


class PoiListResponse(CamelAliasModel):
    items: list[PoiRecord]
    total: int


class DuplicateCandidate(CamelAliasModel):
    poi: PoiRecord
    distance_m: float
    name_match: bool
    category_match: bool


class DuplicateCheckRequest(CamelAliasModel):
    name: str = Field(..., min_length=1, max_length=240, **audience("operator"))
    category: PoiCategory = Field(..., **audience("operator"))
    lat: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    lon: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    radius_m: float = Field(250.0, ge=1.0, le=10_000.0, **audience("operator"))


class RevisionSummary(CamelAliasModel):
    version: int
    changed_by: str
    change_note: str
    created_at: str
    snapshot_sha256: str


class GeoJsonImportRequest(CamelAliasModel):
    source_id: str = Field(..., min_length=1, max_length=80, **audience("operator"))
    country_code: str = Field(..., min_length=2, max_length=2, **audience("operator"))
    feature_collection: dict[str, Any] = Field(..., **audience("expert"))
    default_category: PoiCategory = Field("public_administration", **audience("operator"))
    publication_state: Literal["reviewed", "published"] = Field("reviewed", **audience("operator"))
    visibility: Visibility = Field("public", **audience("operator"))

    @field_validator("country_code")
    @classmethod
    def _country_supported(cls, value: str) -> str:
        code = value.upper()
        if code not in SUPPORTED_COUNTRIES:
            raise ValueError(f"unsupported country_code {value!r}")
        return code


class OsmImportRequest(CamelAliasModel):
    country_code: str = Field(..., min_length=2, max_length=2, **audience("operator"))
    min_lon: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    min_lat: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    max_lon: float = Field(..., ge=-180.0, le=180.0, **audience("operator"))
    max_lat: float = Field(..., ge=-90.0, le=90.0, **audience("operator"))
    publication_state: Literal["reviewed", "published"] = Field("reviewed", **audience("operator"))

    @model_validator(mode="after")
    def _validate_bbox(self) -> "OsmImportRequest":
        self.country_code = self.country_code.upper()
        if self.country_code not in SUPPORTED_COUNTRIES:
            raise ValueError(f"unsupported country_code {self.country_code!r}")
        if self.min_lon >= self.max_lon or self.min_lat >= self.max_lat:
            raise ValueError("bbox minima must be smaller than maxima")
        # Bounded public-POI import: at most 1 degree² per request.
        if (self.max_lon - self.min_lon) * (self.max_lat - self.min_lat) > 1.0:
            raise ValueError("OSM import bbox area must not exceed 1 square degree")
        return self


class ImportResponse(CamelAliasModel):
    job_id: str
    created: int
    updated: int
    skipped: int
    errors: list[str]


class ImportJobSummary(CamelAliasModel):
    id: str
    source_id: str
    country_code: str
    import_kind: Literal["geojson", "osm"]
    status: Literal["running", "succeeded", "partial", "failed"]
    created_by: str
    started_at: str
    finished_at: Optional[str] = None
    created_count: int
    updated_count: int
    skipped_count: int
    errors: list[str]


class CountrySummary(CamelAliasModel):
    name_ar: str
    name_en: str


class CatalogueMeta(CamelAliasModel):
    countries: dict[str, CountrySummary]
    categories: list[str]
    domains: list[str]
    category_domains: dict[str, str]
    verification_states: list[str]
    publication_states: list[str]
    sources: list[SourceSummary]


def _geojson_position(value: Any, path: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise ValueError(f"{path} must be a GeoJSON position with longitude and latitude")
    if any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in value[:2]):
        raise ValueError(f"{path} longitude and latitude must be numeric")
    lon = float(value[0])
    lat = float(value[1])
    if not math.isfinite(lon) or not math.isfinite(lat):
        raise ValueError(f"{path} contains non-finite coordinates")
    if not -180.0 <= lon <= 180.0 or not -90.0 <= lat <= 90.0:
        raise ValueError(f"{path} coordinate outside WGS84 bounds: {(lon, lat)!r}")
    return lon, lat


def _geojson_line(value: Any, path: str) -> list[tuple[float, float]]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise ValueError(f"{path} must contain at least two positions")
    return [_geojson_position(position, f"{path}[{index}]") for index, position in enumerate(value)]


def _geojson_ring(value: Any, path: str) -> list[tuple[float, float]]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        raise ValueError(f"{path} must contain at least four positions")
    ring = [_geojson_position(position, f"{path}[{index}]") for index, position in enumerate(value)]
    if ring[0] != ring[-1]:
        raise ValueError(f"{path} must be closed (first position equals last position)")
    return ring


def _multiline_positions(coordinates: Any) -> list[tuple[float, float]]:
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        raise ValueError("MultiLineString.coordinates must contain at least one line")
    return [
        position
        for index, line in enumerate(coordinates)
        for position in _geojson_line(line, f"MultiLineString.coordinates[{index}]")
    ]


def _polygon_positions(coordinates: Any) -> list[tuple[float, float]]:
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        raise ValueError("Polygon.coordinates must contain at least one linear ring")
    return [
        position
        for index, ring in enumerate(coordinates)
        for position in _geojson_ring(ring, f"Polygon.coordinates[{index}]")
    ]


def _multipolygon_positions(coordinates: Any) -> list[tuple[float, float]]:
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        raise ValueError("MultiPolygon.coordinates must contain at least one polygon")
    points: list[tuple[float, float]] = []
    for polygon_index, polygon in enumerate(coordinates):
        if not isinstance(polygon, (list, tuple)) or not polygon:
            raise ValueError(
                f"MultiPolygon.coordinates[{polygon_index}] must contain at least one ring"
            )
        for ring_index, ring in enumerate(polygon):
            points.extend(
                _geojson_ring(
                    ring,
                    f"MultiPolygon.coordinates[{polygon_index}][{ring_index}]",
                )
            )
    return points


_GEOMETRY_POSITION_READERS = {
    "Point": lambda coordinates: [
        _geojson_position(coordinates, "Point.coordinates")
    ],
    "LineString": lambda coordinates: _geojson_line(
        coordinates, "LineString.coordinates"
    ),
    "MultiLineString": _multiline_positions,
    "Polygon": _polygon_positions,
    "MultiPolygon": _multipolygon_positions,
}


def _geometry_positions(kind: str, coordinates: Any) -> list[tuple[float, float]]:
    reader = _GEOMETRY_POSITION_READERS.get(kind)
    if reader is None:
        raise ValueError(f"unsupported GeoJSON geometry type {kind!r}")
    return reader(coordinates)


def _geometry_stats(kind: str, coordinates: Any) -> tuple[float, float, float, float, float, float]:
    points = _geometry_positions(kind, coordinates)
    lons = [p[0] for p in points]
    lats = [p[1] for p in points]
    min_lon, max_lon = min(lons), max(lons)
    min_lat, max_lat = min(lats), max(lats)
    centroid_lon = sum(lons) / len(lons)
    centroid_lat = sum(lats) / len(lats)
    return min_lon, max_lon, min_lat, max_lat, centroid_lon, centroid_lat


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_m = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = p2 - p1
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2.0) ** 2
    return radius_m * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


_DB_PATH = Path(
    os.environ.get(
        "JIHAD_PUBLIC_POI_DB",
        str(Path(__file__).resolve().parent / "public_pois.db"),
    )
)
_DB_LOCK = threading.RLock()
_DB_INITIALIZED = False


_SOURCE_SEEDS: tuple[tuple[Any, ...], ...] = (
    (
        "user",
        "User submissions",
        "regional",
        4,
        "local://user",
        "Internal catalogue terms",
        None,
        "User supplied; verification status is shown",
        1,
    ),
    (
        "osm",
        "OpenStreetMap",
        "regional",
        3,
        "https://www.openstreetmap.org",
        "ODbL 1.0",
        "https://www.openstreetmap.org/copyright",
        "© OpenStreetMap contributors",
        1,
    ),
    (
        "wikidata",
        "Wikidata",
        "regional",
        3,
        "https://www.wikidata.org",
        "CC0 1.0",
        "https://www.wikidata.org/wiki/Wikidata:Copyright",
        "Wikidata contributors",
        1,
    ),
    (
        "sa_data",
        "Saudi National Data Bank",
        "SA",
        1,
        "https://data.gov.sa/en",
        "Per-dataset open-data licence",
        None,
        "Saudi National Data Bank",
        1,
    ),
    (
        "sa_geosa",
        "GEOSA National Geospatial Platform",
        "SA",
        1,
        "https://www.geosa.gov.sa/en/Pages/nationalgeospatialplatform.aspx",
        "Per-layer publishing policy",
        None,
        "General Authority for Survey and Geospatial Information",
        1,
    ),
    (
        "ae_open_data",
        "UAE Open Government Data",
        "AE",
        1,
        "https://u.ae/en/about-the-uae/digital-uae/data/Open-government-data",
        "UAE Federal Open Data License / per dataset",
        None,
        "United Arab Emirates Government",
        1,
    ),
    (
        "om_open_data",
        "Oman National Open Data Portal",
        "OM",
        1,
        "https://opendata.gov.om/en",
        "Per-dataset open-data licence",
        None,
        "Sultanate of Oman National Open Data Portal",
        1,
    ),
    (
        "bh_open_data",
        "Bahrain Open Data Portal",
        "BH",
        1,
        "https://www.data.gov.bh/pages/homepage/",
        "Bahrain Open Data Policy / per dataset",
        None,
        "Bahrain Information & eGovernment Authority",
        1,
    ),
    (
        "ye_yrsgisc",
        "Yemen Remote Sensing and GIS Center",
        "YE",
        1,
        "https://yrsgisc.gov.ye",
        "Permission/per-dataset terms required",
        None,
        "Yemen Remote Sensing and GIS Center",
        1,
    ),
)


def _db_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _init_db() -> None:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _db_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS data_sources (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                jurisdiction TEXT NOT NULL,
                source_tier INTEGER NOT NULL CHECK(source_tier BETWEEN 1 AND 5),
                base_url TEXT NOT NULL,
                license_name TEXT NOT NULL,
                license_url TEXT,
                attribution TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pois (
                row_pk INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL,
                subtype TEXT,
                name_ar TEXT NOT NULL,
                name_en TEXT,
                alternate_names_json TEXT NOT NULL,
                description TEXT,
                country_code TEXT NOT NULL,
                admin1_code TEXT,
                admin2_code TEXT,
                locality TEXT,
                geometry_json TEXT NOT NULL,
                min_lon REAL NOT NULL,
                max_lon REAL NOT NULL,
                min_lat REAL NOT NULL,
                max_lat REAL NOT NULL,
                centroid_lon REAL NOT NULL,
                centroid_lat REAL NOT NULL,
                location_accuracy_m REAL NOT NULL,
                confidence REAL NOT NULL,
                verification_state TEXT NOT NULL,
                visibility TEXT NOT NULL,
                publication_state TEXT NOT NULL,
                public_access INTEGER,
                operational_status TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL,
                archived_at TEXT
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS poi_rtree USING rtree(
                row_pk, min_lon, max_lon, min_lat, max_lat
            );

            CREATE TABLE IF NOT EXISTS poi_source_assertions (
                id TEXT PRIMARY KEY,
                poi_id TEXT NOT NULL REFERENCES pois(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES data_sources(id),
                external_id TEXT,
                source_url TEXT NOT NULL,
                retrieved_at TEXT NOT NULL,
                source_updated_at TEXT,
                raw_payload_hash TEXT NOT NULL,
                geometry_json TEXT NOT NULL,
                attributes_json TEXT NOT NULL,
                license_name TEXT NOT NULL,
                UNIQUE(source_id, external_id)
            );

            CREATE TABLE IF NOT EXISTS poi_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                poi_id TEXT NOT NULL REFERENCES pois(id) ON DELETE CASCADE,
                version INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                snapshot_sha256 TEXT NOT NULL,
                changed_by TEXT NOT NULL,
                change_note TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(poi_id, version)
            );

            CREATE TABLE IF NOT EXISTS poi_import_jobs (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL REFERENCES data_sources(id),
                country_code TEXT NOT NULL,
                import_kind TEXT NOT NULL,
                status TEXT NOT NULL,
                created_by TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                created_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                skipped_count INTEGER NOT NULL DEFAULT 0,
                errors_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE INDEX IF NOT EXISTS idx_pois_country_category
                ON pois(country_code, category, publication_state);
            CREATE INDEX IF NOT EXISTS idx_pois_names
                ON pois(name_ar, name_en);
            CREATE INDEX IF NOT EXISTS idx_assertion_poi
                ON poi_source_assertions(poi_id);
            CREATE INDEX IF NOT EXISTS idx_import_jobs_started
                ON poi_import_jobs(started_at DESC);
            """
        )
        now = _utc_now()
        conn.executemany(
            """INSERT INTO data_sources(
                   id,name,jurisdiction,source_tier,base_url,license_name,
                   license_url,attribution,enabled,updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                   name=excluded.name, jurisdiction=excluded.jurisdiction,
                   source_tier=excluded.source_tier, base_url=excluded.base_url,
                   license_name=excluded.license_name,
                   license_url=excluded.license_url,
                   attribution=excluded.attribution, enabled=excluded.enabled,
                   updated_at=excluded.updated_at""",
            [(*seed, now) for seed in _SOURCE_SEEDS],
        )


def _ensure_db() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with _DB_LOCK:
        if not _DB_INITIALIZED:
            _init_db()
            _DB_INITIALIZED = True


def _source_row(conn: sqlite3.Connection, source_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM data_sources WHERE id=? AND enabled=1", (source_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=422, detail=f"unknown or disabled source_id {source_id!r}")
    return row


def _assertion_from_row(row: sqlite3.Row) -> SourceAssertion:
    return SourceAssertion(
        id=row["id"],
        poi_id=row["poi_id"],
        source_id=row["source_id"],
        external_id=row["external_id"],
        source_url=row["source_url"],
        source_updated_at=row["source_updated_at"],
        attributes=json.loads(row["attributes_json"]),
        retrieved_at=row["retrieved_at"],
        raw_payload_hash=row["raw_payload_hash"],
        license_name=row["license_name"],
    )


def _record_from_row(conn: sqlite3.Connection, row: sqlite3.Row) -> PoiRecord:
    assertions = conn.execute(
        "SELECT * FROM poi_source_assertions WHERE poi_id=? ORDER BY retrieved_at,id",
        (row["id"],),
    ).fetchall()
    return PoiRecord(
        id=row["id"],
        category=row["category"],
        domain=CATEGORY_DOMAIN[row["category"]],
        reference_only=True,
        subtype=row["subtype"],
        name_ar=row["name_ar"],
        name_en=row["name_en"],
        alternate_names=json.loads(row["alternate_names_json"]),
        description=row["description"],
        country_code=row["country_code"],
        admin1_code=row["admin1_code"],
        admin2_code=row["admin2_code"],
        locality=row["locality"],
        geometry=GeoJsonGeometry.model_validate_json(row["geometry_json"]),
        centroid_lat=row["centroid_lat"],
        centroid_lon=row["centroid_lon"],
        location_accuracy_m=row["location_accuracy_m"],
        confidence=row["confidence"],
        verification_state=row["verification_state"],
        visibility=row["visibility"],
        publication_state=row["publication_state"],
        public_access=None if row["public_access"] is None else bool(row["public_access"]),
        status=row["operational_status"],
        tags=json.loads(row["tags_json"]),
        created_by=row["created_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        version=row["version"],
        archived_at=row["archived_at"],
        sources=[_assertion_from_row(item) for item in assertions],
    )


def _snapshot_payload(record: PoiRecord) -> dict[str, Any]:
    return record.model_dump(by_alias=True, mode="json")


def _write_revision(
    conn: sqlite3.Connection,
    record: PoiRecord,
    actor: str,
    change_note: str,
) -> None:
    snapshot = _snapshot_payload(record)
    raw = _canonical_json(snapshot)
    conn.execute(
        """INSERT INTO poi_revisions(
               poi_id,version,snapshot_json,snapshot_sha256,changed_by,change_note,created_at
           ) VALUES(?,?,?,?,?,?,?)""",
        (
            record.id,
            record.version,
            raw,
            hashlib.sha256(raw.encode()).hexdigest(),
            actor,
            change_note,
            _utc_now(),
        ),
    )


def _upsert_assertion(
    conn: sqlite3.Connection,
    poi_id: str,
    source: SourceAssertionInput,
    geometry_json: str,
) -> None:
    source_row = _source_row(conn, source.source_id)
    payload = {
        "source_id": source.source_id,
        "external_id": source.external_id,
        "source_url": source.source_url,
        "source_updated_at": source.source_updated_at,
        "attributes": source.attributes,
        "geometry": json.loads(geometry_json),
    }
    assertion_id = uuid.uuid4().hex
    if source.external_id:
        existing = conn.execute(
            "SELECT id FROM poi_source_assertions WHERE source_id=? AND external_id=?",
            (source.source_id, source.external_id),
        ).fetchone()
        if existing is not None:
            assertion_id = existing["id"]
    conn.execute(
        """INSERT INTO poi_source_assertions(
               id,poi_id,source_id,external_id,source_url,retrieved_at,
               source_updated_at,raw_payload_hash,geometry_json,attributes_json,license_name
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
               poi_id=excluded.poi_id, source_url=excluded.source_url,
               retrieved_at=excluded.retrieved_at,
               source_updated_at=excluded.source_updated_at,
               raw_payload_hash=excluded.raw_payload_hash,
               geometry_json=excluded.geometry_json,
               attributes_json=excluded.attributes_json,
               license_name=excluded.license_name""",
        (
            assertion_id,
            poi_id,
            source.source_id,
            source.external_id,
            source.source_url,
            _utc_now(),
            source.source_updated_at,
            _sha256_json(payload),
            geometry_json,
            _canonical_json(source.attributes),
            source_row["license_name"],
        ),
    )


def _create_poi(req: PoiCreate, actor: str) -> PoiRecord:
    _ensure_db()
    geometry_json = req.geometry.model_dump_json(by_alias=True)
    min_lon, max_lon, min_lat, max_lat, centroid_lon, centroid_lat = _geometry_stats(
        req.geometry.type, req.geometry.coordinates
    )
    poi_id = uuid.uuid4().hex
    now = _utc_now()
    with _DB_LOCK, _db_conn() as conn:
        _source_row(conn, req.source.source_id)
        cursor = conn.execute(
            """INSERT INTO pois(
                   id,category,subtype,name_ar,name_en,alternate_names_json,description,
                   country_code,admin1_code,admin2_code,locality,geometry_json,
                   min_lon,max_lon,min_lat,max_lat,centroid_lon,centroid_lat,
                   location_accuracy_m,confidence,verification_state,visibility,
                   publication_state,public_access,operational_status,tags_json,
                   created_by,created_at,updated_at,version,archived_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                poi_id,
                req.category,
                req.subtype,
                req.name_ar.strip(),
                req.name_en.strip() if req.name_en else None,
                _canonical_json(req.alternate_names),
                req.description,
                req.country_code,
                req.admin1_code,
                req.admin2_code,
                req.locality,
                geometry_json,
                min_lon,
                max_lon,
                min_lat,
                max_lat,
                centroid_lon,
                centroid_lat,
                req.location_accuracy_m,
                req.confidence,
                req.verification_state,
                req.visibility,
                req.publication_state,
                None if req.public_access is None else int(req.public_access),
                req.status,
                _canonical_json(req.tags),
                actor,
                now,
                now,
                1,
                None,
            ),
        )
        row_pk = int(cursor.lastrowid)
        conn.execute(
            "INSERT INTO poi_rtree(row_pk,min_lon,max_lon,min_lat,max_lat) VALUES(?,?,?,?,?)",
            (row_pk, min_lon, max_lon, min_lat, max_lat),
        )
        _upsert_assertion(conn, poi_id, req.source, geometry_json)
        row = conn.execute("SELECT * FROM pois WHERE id=?", (poi_id,)).fetchone()
        assert row is not None
        record = _record_from_row(conn, row)
        _write_revision(conn, record, actor, req.change_note)
        return record


def _find_record(conn: sqlite3.Connection, poi_id: str) -> PoiRecord:
    row = conn.execute("SELECT * FROM pois WHERE id=?", (poi_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"public landmark {poi_id!r} not found")
    return _record_from_row(conn, row)


router = APIRouter(prefix="/api/public-pois", tags=["public-pois"])


@router.get("/meta", response_model=CatalogueMeta)
def get_meta() -> CatalogueMeta:
    _ensure_db()
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM data_sources WHERE enabled=1 ORDER BY source_tier,id"
        ).fetchall()
    return CatalogueMeta(
        countries={code: CountrySummary(**names) for code, names in SUPPORTED_COUNTRIES.items()},
        categories=list(POI_CATEGORIES),
        domains=list(POI_DOMAINS),
        category_domains=dict(CATEGORY_DOMAIN),
        verification_states=[
            "unverified_user_entry",
            "community_sourced",
            "cross_source_matched",
            "official_source",
            "human_reviewed",
            "conflict",
        ],
        publication_states=["draft", "reviewed", "published", "archived"],
        sources=[
            SourceSummary(
                id=row["id"],
                name=row["name"],
                jurisdiction=row["jurisdiction"],
                source_tier=row["source_tier"],
                base_url=row["base_url"],
                license_name=row["license_name"],
                license_url=row["license_url"],
                attribution=row["attribution"],
                enabled=bool(row["enabled"]),
            )
            for row in rows
        ],
    )


@router.get("", response_model=PoiListResponse)
def list_pois(
    q: Optional[str] = Query(None, max_length=240),
    country_code: Optional[str] = Query(None, min_length=2, max_length=2),
    category: Optional[PoiCategory] = None,
    domain: Optional[PoiDomain] = None,
    publication_state: Optional[PublicationState] = None,
    include_archived: bool = False,
    min_lon: Optional[float] = Query(None, ge=-180.0, le=180.0),
    min_lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
    max_lon: Optional[float] = Query(None, ge=-180.0, le=180.0),
    max_lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
    near_lat: Optional[float] = Query(None, ge=-90.0, le=90.0),
    near_lon: Optional[float] = Query(None, ge=-180.0, le=180.0),
    radius_m: float = Query(10_000.0, ge=1.0, le=1_000_000.0),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> PoiListResponse:
    _ensure_db()
    bbox_values = (min_lon, min_lat, max_lon, max_lat)
    if any(v is not None for v in bbox_values) and not all(v is not None for v in bbox_values):
        raise HTTPException(status_code=422, detail="all four bbox values are required")
    if all(v is not None for v in bbox_values) and (min_lon >= max_lon or min_lat >= max_lat):
        raise HTTPException(status_code=422, detail="bbox minima must be smaller than maxima")
    if (near_lat is None) != (near_lon is None):
        raise HTTPException(
            status_code=422, detail="near_lat and near_lon must be supplied together"
        )
    clauses: list[str] = []
    params: list[Any] = []
    join = ""
    if not include_archived:
        clauses.append("p.publication_state <> 'archived'")
    if publication_state:
        clauses.append("p.publication_state = ?")
        params.append(publication_state)
    if country_code:
        code = country_code.upper()
        if code not in SUPPORTED_COUNTRIES:
            raise HTTPException(
                status_code=422, detail=f"unsupported country_code {country_code!r}"
            )
        clauses.append("p.country_code = ?")
        params.append(code)
    if category:
        clauses.append("p.category = ?")
        params.append(category)
    if domain:
        domain_categories = tuple(
            category_name
            for category_name, category_domain in CATEGORY_DOMAIN.items()
            if category_domain == domain
        )
        placeholders = ",".join("?" for _ in domain_categories)
        clauses.append(f"p.category IN ({placeholders})")
        params.extend(domain_categories)
    if q:
        token = f"%{q.strip().casefold()}%"
        clauses.append(
            "(lower(p.name_ar) LIKE ? OR lower(COALESCE(p.name_en,'')) LIKE ? "
            "OR lower(p.alternate_names_json) LIKE ? OR lower(COALESCE(p.locality,'')) LIKE ?)"
        )
        params.extend([token, token, token, token])
    if all(v is not None for v in bbox_values):
        join = " JOIN poi_rtree r ON r.row_pk=p.row_pk "
        clauses.append("r.max_lon >= ? AND r.min_lon <= ? AND r.max_lat >= ? AND r.min_lat <= ?")
        params.extend([min_lon, max_lon, min_lat, max_lat])
    elif near_lat is not None and near_lon is not None:
        # R*Tree prefilter before the exact great-circle test.  The latitude
        # delta is stable globally; longitude widens near the poles.
        lat_delta = radius_m / 111_320.0
        lon_scale = max(0.1, math.cos(math.radians(near_lat)))
        lon_delta = radius_m / (111_320.0 * lon_scale)
        join = " JOIN poi_rtree r ON r.row_pk=p.row_pk "
        clauses.append("r.max_lon >= ? AND r.min_lon <= ? AND r.max_lat >= ? AND r.min_lat <= ?")
        params.extend(
            [
                near_lon - lon_delta,
                near_lon + lon_delta,
                near_lat - lat_delta,
                near_lat + lat_delta,
            ]
        )
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with _db_conn() as conn:
        if near_lat is not None and near_lon is not None:
            rows = conn.execute(
                f"SELECT p.* FROM pois p {join} {where} ORDER BY p.updated_at DESC,p.id",
                params,
            ).fetchall()
        else:
            count_row = conn.execute(
                f"SELECT COUNT(*) AS n FROM pois p {join} {where}", params
            ).fetchone()
            rows = conn.execute(
                f"SELECT p.* FROM pois p {join} {where} ORDER BY p.updated_at DESC,p.id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        records = [_record_from_row(conn, row) for row in rows]
    if near_lat is not None and near_lon is not None:
        records = [
            item
            for item in records
            if _haversine_m(near_lat, near_lon, item.centroid_lat, item.centroid_lon) <= radius_m
        ]
        total = len(records)
        records = records[offset : offset + limit]
    else:
        total = int(count_row["n"])
    return PoiListResponse(items=records, total=total)


@router.post("", response_model=PoiRecord, status_code=status.HTTP_201_CREATED)
def create_poi(
    req: PoiCreate,
    actor: str = Depends(auth.require_role("engineer")),
) -> PoiRecord:
    return _create_poi(req, actor)


@router.post("/duplicates", response_model=list[DuplicateCandidate])
def check_duplicates(req: DuplicateCheckRequest) -> list[DuplicateCandidate]:
    _ensure_db()
    lat_delta = req.radius_m / 111_320.0
    lon_scale = max(0.1, math.cos(math.radians(req.lat)))
    lon_delta = req.radius_m / (111_320.0 * lon_scale)
    with _db_conn() as conn:
        rows = conn.execute(
            """SELECT p.* FROM pois p JOIN poi_rtree r ON r.row_pk=p.row_pk
               WHERE p.publication_state <> 'archived'
                 AND r.max_lon >= ? AND r.min_lon <= ?
                 AND r.max_lat >= ? AND r.min_lat <= ?""",
            (req.lon - lon_delta, req.lon + lon_delta, req.lat - lat_delta, req.lat + lat_delta),
        ).fetchall()
        records = [_record_from_row(conn, row) for row in rows]
    name_key = req.name.strip().casefold()
    out: list[DuplicateCandidate] = []
    for record in records:
        distance = _haversine_m(req.lat, req.lon, record.centroid_lat, record.centroid_lon)
        if distance <= req.radius_m:
            names = [record.name_ar, record.name_en or "", *record.alternate_names]
            out.append(
                DuplicateCandidate(
                    poi=record,
                    distance_m=distance,
                    name_match=any(name_key == name.strip().casefold() for name in names),
                    category_match=record.category == req.category,
                )
            )
    return sorted(out, key=lambda item: (item.distance_m, item.poi.id))


@router.get("/{poi_id}", response_model=PoiRecord)
def get_poi(poi_id: str) -> PoiRecord:
    _ensure_db()
    with _db_conn() as conn:
        return _find_record(conn, poi_id)


@router.patch("/{poi_id}", response_model=PoiRecord)
def patch_poi(
    poi_id: str,
    patch: PoiPatch,
    actor: str = Depends(auth.require_role("engineer")),
) -> PoiRecord:
    _ensure_db()
    updates = patch.model_dump(exclude_unset=True)
    expected_version = int(updates.pop("expected_version"))
    change_note = str(updates.pop("change_note"))
    source = updates.pop("source", None)
    with _DB_LOCK, _db_conn() as conn:
        current = _find_record(conn, poi_id)
        if current.version != expected_version:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "version_conflict",
                    "expected_version": expected_version,
                    "current_version": current.version,
                },
            )
        payload = current.model_dump(mode="python")
        payload.pop("sources", None)
        payload.update(updates)
        next_version = current.version + 1
        geometry = GeoJsonGeometry.model_validate(payload["geometry"])
        stats = _geometry_stats(geometry.type, geometry.coordinates)
        min_lon, max_lon, min_lat, max_lat, centroid_lon, centroid_lat = stats
        now = _utc_now()
        conn.execute(
            """UPDATE pois SET
                   category=?,subtype=?,name_ar=?,name_en=?,alternate_names_json=?,description=?,
                   country_code=?,admin1_code=?,admin2_code=?,locality=?,geometry_json=?,
                   min_lon=?,max_lon=?,min_lat=?,max_lat=?,centroid_lon=?,centroid_lat=?,
                   location_accuracy_m=?,confidence=?,verification_state=?,visibility=?,
                   publication_state=?,public_access=?,operational_status=?,tags_json=?,
                   updated_at=?,version=?,archived_at=NULL
               WHERE id=? AND version=?""",
            (
                payload["category"],
                payload.get("subtype"),
                payload["name_ar"],
                payload.get("name_en"),
                _canonical_json(payload["alternate_names"]),
                payload.get("description"),
                payload["country_code"],
                payload.get("admin1_code"),
                payload.get("admin2_code"),
                payload.get("locality"),
                geometry.model_dump_json(by_alias=True),
                min_lon,
                max_lon,
                min_lat,
                max_lat,
                centroid_lon,
                centroid_lat,
                payload["location_accuracy_m"],
                payload["confidence"],
                payload["verification_state"],
                payload["visibility"],
                payload["publication_state"],
                None if payload.get("public_access") is None else int(payload["public_access"]),
                payload["status"],
                _canonical_json(payload["tags"]),
                now,
                next_version,
                poi_id,
                expected_version,
            ),
        )
        row_pk = conn.execute("SELECT row_pk FROM pois WHERE id=?", (poi_id,)).fetchone()["row_pk"]
        conn.execute("DELETE FROM poi_rtree WHERE row_pk=?", (row_pk,))
        conn.execute(
            "INSERT INTO poi_rtree(row_pk,min_lon,max_lon,min_lat,max_lat) VALUES(?,?,?,?,?)",
            (row_pk, min_lon, max_lon, min_lat, max_lat),
        )
        if source is not None:
            _upsert_assertion(
                conn,
                poi_id,
                SourceAssertionInput.model_validate(source),
                geometry.model_dump_json(by_alias=True),
            )
        updated = _find_record(conn, poi_id)
        _write_revision(conn, updated, actor, change_note)
        return updated


@router.post("/{poi_id}/publish", response_model=PoiRecord)
def publish_poi(
    poi_id: str,
    expected_version: int = Query(..., ge=1),
    actor: str = Depends(auth.require_role("engineer")),
) -> PoiRecord:
    return patch_poi(
        poi_id,
        PoiPatch(
            expected_version=expected_version,
            publication_state="published",
            change_note="published",
        ),
        actor,
    )


@router.post("/{poi_id}/archive", response_model=PoiRecord)
def archive_poi(
    poi_id: str,
    expected_version: int = Query(..., ge=1),
    actor: str = Depends(auth.require_role("engineer")),
) -> PoiRecord:
    _ensure_db()
    with _DB_LOCK, _db_conn() as conn:
        current = _find_record(conn, poi_id)
        if current.version != expected_version:
            raise HTTPException(status_code=409, detail="version_conflict")
        now = _utc_now()
        conn.execute(
            """UPDATE pois SET publication_state='archived', archived_at=?,
               updated_at=?, version=version+1 WHERE id=? AND version=?""",
            (now, now, poi_id, expected_version),
        )
        updated = _find_record(conn, poi_id)
        _write_revision(conn, updated, actor, "archived")
        return updated


@router.get("/{poi_id}/revisions", response_model=list[RevisionSummary])
def list_revisions(poi_id: str) -> list[RevisionSummary]:
    _ensure_db()
    with _db_conn() as conn:
        _find_record(conn, poi_id)
        rows = conn.execute(
            "SELECT * FROM poi_revisions WHERE poi_id=? ORDER BY version DESC", (poi_id,)
        ).fetchall()
    return [
        RevisionSummary(
            version=row["version"],
            changed_by=row["changed_by"],
            change_note=row["change_note"],
            created_at=row["created_at"],
            snapshot_sha256=row["snapshot_sha256"],
        )
        for row in rows
    ]


def _geojson_feature_to_create(feature: dict[str, Any], req: GeoJsonImportRequest) -> PoiCreate:
    if feature.get("type") != "Feature" or not isinstance(feature.get("geometry"), dict):
        raise ValueError("entry is not a GeoJSON Feature with geometry")
    props = feature.get("properties") or {}
    if not isinstance(props, dict):
        raise ValueError("feature properties must be an object")
    geometry = GeoJsonGeometry.model_validate(feature["geometry"])
    name_ar = str(props.get("name_ar") or props.get("name:ar") or props.get("name") or "").strip()
    if not name_ar:
        raise ValueError("feature has no name/name_ar property")
    category_raw = str(props.get("category") or req.default_category)
    category = category_raw if category_raw in POI_CATEGORIES else req.default_category
    external_id = str(feature.get("id") or props.get("external_id") or _sha256_json(feature)[:24])
    source_url = str(props.get("source_url") or props.get("website") or "").strip()
    if not source_url:
        source_url = f"catalogue://{req.source_id}/{external_id}"
    return PoiCreate(
        category=category,
        subtype=props.get("subtype"),
        name_ar=name_ar,
        name_en=props.get("name_en") or props.get("name:en"),
        alternate_names=props.get("alternate_names") or [],
        description=props.get("description"),
        country_code=req.country_code,
        admin1_code=props.get("admin1_code"),
        admin2_code=props.get("admin2_code"),
        locality=props.get("locality") or props.get("addr:city"),
        geometry=geometry,
        location_accuracy_m=float(props.get("location_accuracy_m", 50.0)),
        confidence=float(props.get("confidence", 0.7)),
        verification_state=(
            "official_source"
            if req.source_id not in {"osm", "wikidata", "user"}
            else "community_sourced"
        ),
        visibility=req.visibility,
        publication_state=req.publication_state,
        public_access=props.get("public_access"),
        status=props.get("status", "unknown"),
        tags=props.get("tags") or [],
        source=SourceAssertionInput(
            source_id=req.source_id,
            external_id=external_id,
            source_url=source_url,
            source_updated_at=props.get("source_updated_at"),
            attributes=props,
        ),
        change_note=f"imported from {req.source_id}",
    )


def _import_job_from_row(row: sqlite3.Row) -> ImportJobSummary:
    return ImportJobSummary(
        id=row["id"],
        source_id=row["source_id"],
        country_code=row["country_code"],
        import_kind=row["import_kind"],
        status=row["status"],
        created_by=row["created_by"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        created_count=row["created_count"],
        updated_count=row["updated_count"],
        skipped_count=row["skipped_count"],
        errors=json.loads(row["errors_json"]),
    )


@router.get("/import/jobs", response_model=list[ImportJobSummary])
def list_import_jobs(limit: int = Query(50, ge=1, le=500)) -> list[ImportJobSummary]:
    _ensure_db()
    with _db_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM poi_import_jobs ORDER BY started_at DESC,id LIMIT ?", (limit,)
        ).fetchall()
    return [_import_job_from_row(row) for row in rows]


def _run_geojson_import(
    req: GeoJsonImportRequest,
    actor: str,
    import_kind: Literal["geojson", "osm"],
) -> ImportResponse:
    _ensure_db()
    fc = req.feature_collection
    if fc.get("type") != "FeatureCollection" or not isinstance(fc.get("features"), list):
        raise HTTPException(
            status_code=422, detail="feature_collection must be a GeoJSON FeatureCollection"
        )
    if len(fc["features"]) > 5000:
        raise HTTPException(
            status_code=422, detail="GeoJSON import is limited to 5000 features per request"
        )
    with _db_conn() as conn:
        _source_row(conn, req.source_id)
    job_id = uuid.uuid4().hex
    with _db_conn() as conn:
        conn.execute(
            """INSERT INTO poi_import_jobs(
                   id,source_id,country_code,import_kind,status,created_by,started_at,
                   created_count,updated_count,skipped_count,errors_json
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                job_id,
                req.source_id,
                req.country_code,
                import_kind,
                "running",
                actor,
                _utc_now(),
                0,
                0,
                0,
                "[]",
            ),
        )
    created = updated = skipped = 0
    errors: list[str] = []
    for index, raw in enumerate(fc["features"]):
        try:
            item = _geojson_feature_to_create(raw, req)
            with _db_conn() as conn:
                existing = None
                if item.source.external_id:
                    existing = conn.execute(
                        """SELECT p.* FROM pois p JOIN poi_source_assertions a ON a.poi_id=p.id
                           WHERE a.source_id=? AND a.external_id=?""",
                        (item.source.source_id, item.source.external_id),
                    ).fetchone()
            if existing is None:
                _create_poi(item, actor)
                created += 1
            else:
                existing_id = existing["id"]
                patch_poi(
                    existing_id,
                    PoiPatch(
                        expected_version=existing["version"],
                        category=item.category,
                        subtype=item.subtype,
                        name_ar=item.name_ar,
                        name_en=item.name_en,
                        alternate_names=item.alternate_names,
                        description=item.description,
                        country_code=item.country_code,
                        admin1_code=item.admin1_code,
                        admin2_code=item.admin2_code,
                        locality=item.locality,
                        geometry=item.geometry,
                        location_accuracy_m=item.location_accuracy_m,
                        confidence=item.confidence,
                        verification_state=item.verification_state,
                        visibility=item.visibility,
                        publication_state=item.publication_state,
                        public_access=item.public_access,
                        status=item.status,
                        tags=item.tags,
                        source=item.source,
                        change_note=f"refreshed from {req.source_id}",
                    ),
                    actor,
                )
                updated += 1
        except (ValueError, TypeError, HTTPException) as exc:
            skipped += 1
            errors.append(f"feature[{index}]: {type(exc).__name__}: {exc}")
    visible_errors = errors[:100]
    job_status = "partial" if skipped else "succeeded"
    with _db_conn() as conn:
        conn.execute(
            """UPDATE poi_import_jobs SET status=?,finished_at=?,created_count=?,
               updated_count=?,skipped_count=?,errors_json=? WHERE id=?""",
            (
                job_status,
                _utc_now(),
                created,
                updated,
                skipped,
                _canonical_json(visible_errors),
                job_id,
            ),
        )
    return ImportResponse(
        job_id=job_id,
        created=created,
        updated=updated,
        skipped=skipped,
        errors=visible_errors,
    )


@router.post("/import/geojson", response_model=ImportResponse)
def import_geojson(
    req: GeoJsonImportRequest,
    actor: str = Depends(auth.require_role("engineer")),
) -> ImportResponse:
    return _run_geojson_import(req, actor, "geojson")


_PETROLEUM_TAG_VALUES = frozenset(
    {
        "crude",
        "crude_oil",
        "fuel",
        "gas",
        "hydrocarbon",
        "hydrocarbons",
        "lng",
        "lpg",
        "natural_gas",
        "oil",
        "oil_and_gas",
        "petroleum",
        "petroleum_products",
    }
)
_PETROLEUM_OVERPASS_VALUE_PATTERN = (
    "^(" + "|".join(sorted(_PETROLEUM_TAG_VALUES)) + ")$"
)
_PETROLEUM_COMPANY_EVIDENCE_KEYS = (
    "company",
    "industry",
    "industrial",
    "product",
    "substance",
    "energy_source",
)
_PETROLEUM_COMPANY_EVIDENCE_KEY_PATTERN = (
    "^(" + "|".join(_PETROLEUM_COMPANY_EVIDENCE_KEYS) + ")$"
)
_MILITARY_AERODROME_NAME_MARKERS = (
    "air base",
    "airbase",
    "air force base",
    "naval base",
    "قاعدة جوية",
    "قاعدة بحرية",
)


def _has_petroleum_evidence(tags: dict[str, Any], keys: tuple[str, ...]) -> bool:
    for key in keys:
        raw = str(tags.get(key, "")).casefold()
        values = {
            token.strip()
            for chunk in raw.split(";")
            for token in chunk.split(",")
            if token.strip()
        }
        if values & _PETROLEUM_TAG_VALUES:
            return True
    return False


def _has_military_aerodrome_name_evidence(tags: dict[str, Any]) -> bool:
    names = " ".join(
        str(tags.get(key, "")).casefold()
        for key in ("name", "name:ar", "name:en")
    )
    arabic_base_name = "قاعدة" in names and any(
        marker in names for marker in ("جوية", "الجوية", "بحرية", "البحرية")
    )
    return arabic_base_name or any(
        marker in names for marker in _MILITARY_AERODROME_NAME_MARKERS
    )


def _osm_category(tags: dict[str, Any]) -> Optional[str]:
    industrial = tags.get("industrial")
    man_made = tags.get("man_made")
    power = tags.get("power")
    port_kind = str(tags.get("port", "")).casefold()
    is_recreational_marina = tags.get("leisure") == "marina"
    if tags.get("office") in {"company", "energy_supplier"} and _has_petroleum_evidence(
        tags, _PETROLEUM_COMPANY_EVIDENCE_KEYS
    ):
        return "petroleum_company"
    if (
        industrial == "port"
        or tags.get("commercial") == "port"
        or tags.get("amenity") == "ferry_terminal"
        or (
            not is_recreational_marina
            and (
                tags.get("harbour") == "yes"
                or tags.get("seamark:type") == "harbour"
                or port_kind not in {"", "no"}
            )
        )
    ):
        return "port"
    if industrial == "refinery":
        return "oil_refinery"
    if industrial == "petroleum_terminal":
        return "petroleum_terminal"
    if industrial == "oil":
        return "petroleum_facility"
    if man_made == "petroleum_well":
        return "petroleum_well"
    if man_made == "offshore_platform" and _has_petroleum_evidence(
        tags, ("industrial", "substance", "product", "content")
    ):
        return "offshore_petroleum_platform"
    if man_made == "pumping_station" and _has_petroleum_evidence(
        tags, ("substance", "content")
    ):
        return "petroleum_pumping_station"
    if man_made == "storage_tank" and _has_petroleum_evidence(tags, ("content",)):
        return "petroleum_storage_facility"
    if man_made == "pipeline" and _has_petroleum_evidence(tags, ("substance",)):
        return "petroleum_pipeline"
    if power == "plant":
        return "power_plant"
    if power == "substation":
        return "power_substation"
    military = tags.get("military")
    military_categories = {
        "barracks": "military_camp",
        "base": "military_base",
        "training_area": "military_training_area",
        "airfield": "military_airfield",
        "naval_base": "military_naval_base",
        "checkpoint": "security_checkpoint",
        "guard_post": "security_checkpoint",
        "depot": "military_logistics_facility",
        "logistics": "military_logistics_facility",
        "range": "military_danger_area",
        "danger_area": "military_danger_area",
    }
    if military in military_categories:
        return military_categories[military]
    if tags.get("aeroway") == "aerodrome" and (
        tags.get("aerodrome:type") == "military"
        or _has_military_aerodrome_name_evidence(tags)
    ):
        return "military_airfield"
    if tags.get("landuse") == "military" or military:
        return "military_installation"
    if tags.get("aeroway") == "aerodrome":
        return "airport"
    if tags.get("amenity") == "townhall":
        return "town_hall"
    if tags.get("office") == "government":
        return "government_service_office"
    if tags.get("amenity") == "university":
        return "university"
    if tags.get("amenity") == "hospital":
        return "hospital"
    if tags.get("amenity") == "school":
        return "school"
    if tags.get("tourism") == "museum":
        return "museum"
    if tags.get("amenity") == "library":
        return "public_library"
    if tags.get("public_transport") in {"station", "stop_area"}:
        return "transport_station"
    return None


def _osm_to_feature(element: dict[str, Any]) -> Optional[dict[str, Any]]:
    tags = element.get("tags") or {}
    category = _osm_category(tags)
    name = tags.get("name:ar") or tags.get("name") or tags.get("name:en")
    if category is None or not name:
        return None
    if element.get("type") == "node" and "lat" in element and "lon" in element:
        geometry: dict[str, Any] = {
            "type": "Point",
            "coordinates": [element["lon"], element["lat"]],
        }
    elif isinstance(element.get("geometry"), list):
        positions = [
            [point["lon"], point["lat"]]
            for point in element["geometry"]
            if "lon" in point and "lat" in point
        ]
        if len(positions) < 2:
            return None
        if (
            category != "petroleum_pipeline"
            and len(positions) >= 4
            and positions[0] == positions[-1]
        ):
            geometry = {"type": "Polygon", "coordinates": [positions]}
        else:
            geometry = {"type": "LineString", "coordinates": positions}
    else:
        center = element.get("center") or {}
        if "lat" not in center or "lon" not in center:
            return None
        geometry = {"type": "Point", "coordinates": [center["lon"], center["lat"]]}
    osm_id = f"{element.get('type', 'element')}/{element.get('id')}"
    is_security = CATEGORY_DOMAIN[category] == "security_public"
    access = str(tags.get("access", "")).casefold()
    explicitly_public = access in {"yes", "public", "permissive", "designated"}
    return {
        "type": "Feature",
        "id": osm_id,
        "geometry": geometry,
        "properties": {
            "name_ar": tags.get("name:ar") or tags.get("name"),
            "name_en": tags.get("name:en"),
            "category": category,
            "subtype": (
                tags.get("aerodrome:type")
                or tags.get("port:type")
                or tags.get("port")
                or tags.get("seamark:harbour:category")
                or tags.get("seamark:type")
                or tags.get("plant:source")
                or tags.get("industrial")
                or tags.get("commercial")
                or tags.get("harbour")
                or tags.get("man_made")
                or tags.get("power")
                or tags.get("military")
                or tags.get("aeroway")
                or tags.get("government")
                or tags.get("amenity")
                or tags.get("office")
            ),
            "locality": tags.get("addr:city"),
            "source_url": f"https://www.openstreetmap.org/{osm_id}",
            "location_accuracy_m": 20.0 if geometry["type"] == "Polygon" else 50.0,
            "confidence": 0.65,
            "public_access": explicitly_public if is_security else None,
            "source_updated_at": element.get("timestamp"),
            "tags": [
                f"osm:{key}={value}"
                for key, value in tags.items()
                if key
                in {
                    "amenity",
                    "office",
                    "government",
                    "tourism",
                    "leisure",
                    "public_transport",
                    "landuse",
                    "military",
                    "access",
                    "industrial",
                    "company",
                    "industry",
                    "energy_source",
                    "commercial",
                    "harbour",
                    "port",
                    "port:type",
                    "cargo",
                    "seamark:type",
                    "seamark:harbour:category",
                    "man_made",
                    "pipeline",
                    "substance",
                    "product",
                    "content",
                    "power",
                    "plant:source",
                    "aeroway",
                    "aerodrome:type",
                    "iata",
                    "icao",
                }
            ],
            "osm_tags": tags,
        },
    }


def _build_osm_query(req: OsmImportRequest) -> str:
    """Build the bounded public-reference Overpass query (testable SSOT)."""

    bbox = f"{req.min_lat},{req.min_lon},{req.max_lat},{req.max_lon}"
    petroleum_company_selector = (
        'nwr["office"~"^(company|energy_supplier)$"]'
        f'[~"{_PETROLEUM_COMPANY_EVIDENCE_KEY_PATTERN}"'
        f'~"{_PETROLEUM_OVERPASS_VALUE_PATTERN}",i]({bbox});'
    )
    return (
        "[out:json][timeout:25];("
        f'nwr["office"="government"]({bbox});'
        f'nwr["amenity"~"^(townhall|university|hospital|school|library)$"]({bbox});'
        f'nwr["tourism"="museum"]({bbox});'
        f'nwr["public_transport"~"^(station|stop_area)$"]({bbox});'
        f'nwr["industrial"="port"]({bbox});'
        f'nwr["commercial"="port"]({bbox});'
        f'nwr["harbour"="yes"]({bbox});'
        f'nwr["seamark:type"="harbour"]({bbox});'
        f'nwr["port"]({bbox});'
        f'nwr["amenity"="ferry_terminal"]({bbox});'
        f'nwr["aeroway"="aerodrome"]({bbox});'
        f"{petroleum_company_selector}"
        f'nwr["industrial"~"^(refinery|petroleum_terminal|oil)$"]["name"]({bbox});'
        f'nwr["man_made"~"^(petroleum_well|offshore_platform|pumping_station|storage_tank)$"]["name"]({bbox});'
        f'nwr["man_made"="pipeline"]["substance"~"{_PETROLEUM_OVERPASS_VALUE_PATTERN}",i]["name"]({bbox});'
        f'nwr["power"~"^(plant|substation)$"]["name"]({bbox});'
        f'nwr["military"]({bbox});'
        f'nwr["landuse"="military"]({bbox});'
        ");out center geom tags;"
    )


@router.post("/import/osm", response_model=ImportResponse)
def import_osm(
    req: OsmImportRequest,
    actor: str = Depends(auth.require_role("engineer")),
) -> ImportResponse:
    query = _build_osm_query(req)
    encoded = urllib.parse.urlencode({"data": query}).encode("utf-8")
    request = urllib.request.Request(
        "https://overpass-api.de/api/interpreter",
        data=encoded,
        headers={"User-Agent": "JIHAD-Sourced-Landmarks/1.0 (public reference catalogue)"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"OSM Overpass import failed: {type(exc).__name__}: {exc}",
        ) from exc
    features = []
    for element in payload.get("elements", []):
        feature = _osm_to_feature(element)
        if feature is not None:
            features.append(feature)
    return _run_geojson_import(
        GeoJsonImportRequest(
            source_id="osm",
            country_code=req.country_code,
            feature_collection={"type": "FeatureCollection", "features": features},
            publication_state=req.publication_state,
            visibility="public",
        ),
        actor,
        "osm",
    )


def _reset_for_tests(path: Optional[Path] = None) -> None:
    global _DB_PATH, _DB_INITIALIZED
    with _DB_LOCK:
        _DB_INITIALIZED = False
        if path is not None:
            _DB_PATH = path


__all__ = [
    "SUPPORTED_COUNTRIES",
    "POI_DOMAINS",
    "POI_CATEGORIES",
    "CATEGORY_DOMAIN",
    "PoiCreate",
    "PoiPatch",
    "PoiRecord",
    "GeoJsonGeometry",
    "GeoJsonImportRequest",
    "router",
    "_osm_category",
    "_osm_to_feature",
    "_build_osm_query",
    "_reset_for_tests",
]
