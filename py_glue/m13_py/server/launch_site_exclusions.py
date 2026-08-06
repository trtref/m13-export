"""Mapped land-use exclusion gate for launch-site suitability scans.

Terrain elevation cannot distinguish water, a roof, a cultivated field, or an
otherwise clear patch of ground.  This module supplies the semantic gate that
must run *before* terrain scoring.  It queries a fixed OpenStreetMap Overpass
endpoint for exclusion features, persists the exact response in a local cache,
and classifies a candidate footprint against the returned geometry.

The contract is deliberately fail-closed:

* no live response and no validated cache -> ``ExclusionDataUnavailableError``;
* malformed/oversized data -> ``ExclusionDataCorruptError``;
* a successful empty response is still explicit mapped-source coverage, not a
  fabricated land-use classification;
* every response carries source mode, timestamp, and SHA-256 provenance.

OpenStreetMap is mapped evidence, not a site survey.  Passing this gate means
"clear of the mapped exclusion features in this snapshot", never "field
certified".  The operator-facing response preserves that distinction.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence


OVERPASS_ENDPOINT = os.environ.get(
    "JIHAD_OVERPASS_ENDPOINT", "https://overpass-api.de/api/interpreter"
)
OVERPASS_USER_AGENT = "JIHAD-launch-site-exclusion/1.0 (mapped siting gate)"
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_CACHE_MAX_AGE_S = 7 * 24 * 60 * 60
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_EARTH_RADIUS_M = 6_371_000.0
_CACHE_ROOT = Path(
    os.environ.get(
        "JIHAD_LAND_USE_CACHE",
        str(Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
            / "jihad" / "land_use" / "osm_overpass"),
    )
)

LatLon = tuple[float, float]
_MOTOR_ROAD_CLASSES = frozenset(
    {
        "motorway", "trunk", "primary", "secondary", "tertiary",
        "unclassified", "residential", "living_street", "service",
        "track", "road",
    }
)


class ExclusionDataError(RuntimeError):
    """Base class for mapped-exclusion failures visible at the API boundary."""


class ExclusionDataUnavailableError(ExclusionDataError):
    """The authoritative mapped response is unavailable and no cache exists."""


class ExclusionDataCorruptError(ExclusionDataError):
    """The live or cached mapped response violates its format contract."""


@dataclass(frozen=True)
class PolygonGeometry:
    outer: tuple[LatLon, ...]
    holes: tuple[tuple[LatLon, ...], ...] = ()


@dataclass(frozen=True)
class ExclusionFeature:
    category: str
    osm_ref: str
    polygons: tuple[PolygonGeometry, ...] = ()
    lines: tuple[tuple[LatLon, ...], ...] = ()
    points: tuple[LatLon, ...] = ()


@dataclass(frozen=True)
class ExclusionVerdict:
    excluded: bool
    categories: tuple[str, ...]
    reasons: tuple[str, ...]
    nearest_distance_m: Optional[float]


@dataclass(frozen=True)
class ExclusionIndex:
    features: tuple[ExclusionFeature, ...]
    source: str
    source_mode: str
    fetched_at: str
    source_sha256: str
    query_radius_m: float

    def classify(
        self,
        lat_deg: float,
        lon_deg: float,
        *,
        footprint_radius_m: float,
    ) -> ExclusionVerdict:
        """Classify a circular candidate footprint against mapped exclusions."""

        categories: set[str] = set()
        refs: dict[str, list[str]] = {}
        nearest: Optional[float] = None
        nearest_coast: Optional[tuple[float, float, str]] = None

        for feature in self.features:
            if feature.category == "coastline":
                coast_distance, coast_side = _nearest_line_distance_and_side(
                    lat_deg, lon_deg, feature.lines
                )
                if coast_distance is not None and (
                    nearest_coast is None or coast_distance < nearest_coast[0]
                ):
                    nearest_coast = (coast_distance, coast_side, feature.osm_ref)
                continue

            distance = _feature_distance_m(lat_deg, lon_deg, feature)
            if distance is None:
                continue
            if nearest is None or distance < nearest:
                nearest = distance
            if distance <= footprint_radius_m:
                categories.add(feature.category)
                refs.setdefault(feature.category, []).append(feature.osm_ref)

        # OSM coastline ways are directed with land on the left and sea on the
        # right.  The nearest local segment therefore provides a deterministic
        # near-coast ocean mask.  The footprint itself also excludes either
        # side when it overlaps the shoreline.
        if nearest_coast is not None:
            coast_distance, coast_side, coast_ref = nearest_coast
            if nearest is None or coast_distance < nearest:
                nearest = coast_distance
            if coast_distance <= footprint_radius_m:
                categories.add("coastline")
                refs.setdefault("coastline", []).append(coast_ref)
            elif coast_side < 0.0:
                categories.add("water")
                refs.setdefault("water", []).append(coast_ref)

        ordered = tuple(sorted(categories))
        reasons = tuple(
            f"mapped {category} intersects candidate footprint "
            f"({', '.join(sorted(set(refs.get(category, []))))})"
            for category in ordered
        )
        return ExclusionVerdict(
            excluded=bool(ordered),
            categories=ordered,
            reasons=reasons,
            nearest_distance_m=nearest,
        )

    def nearest_category_distance_m(
        self, lat_deg: float, lon_deg: float, category: str
    ) -> Optional[float]:
        """Return distance to the nearest mapped feature in one category."""

        nearest: Optional[float] = None
        for feature in self.features:
            if feature.category != category:
                continue
            distance = _feature_distance_m(lat_deg, lon_deg, feature)
            if distance is not None and (nearest is None or distance < nearest):
                nearest = distance
        return nearest


def empty_exclusion_index(*, query_radius_m: float = 5_000.0) -> ExclusionIndex:
    """Explicit empty mapped snapshot for deterministic tests only."""

    return ExclusionIndex(
        features=(),
        source="test mapped-exclusion fixture",
        source_mode="injected",
        fetched_at="1970-01-01T00:00:00Z",
        source_sha256=hashlib.sha256(b"test-empty-exclusion-index").hexdigest(),
        query_radius_m=query_radius_m,
    )


def build_overpass_query(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
) -> str:
    """Build the closed-list OSM exclusion query used by production scans."""

    scope = _query_scope(center_lat_deg, center_lon_deg, radius_m)
    selectors = tuple(item for shard in _selector_shards(scope) for item in shard)
    return "[out:json][timeout:25];(" + "".join(selectors) + ");out body geom;"


def build_overpass_shard_queries(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
) -> tuple[str, ...]:
    """Build bounded layer queries used sequentially by production.

    A single city-scale ``nwr`` query can exceed a public Overpass worker's
    execution budget.  Three independent layer queries keep the same closed
    taxonomy while bounding each worker request.  The responses are merged and
    hashed deterministically before parsing/caching.
    """

    scope = _query_scope(center_lat_deg, center_lon_deg, radius_m)
    return tuple(
        "[out:json][timeout:25];(" + "".join(shard) + ");out body geom;"
        for shard in _selector_shards(scope)
    )


def _query_scope(center_lat_deg: float, center_lon_deg: float, radius_m: float) -> str:
    lat_delta = math.degrees(radius_m / _EARTH_RADIUS_M)
    cos_lat = max(abs(math.cos(math.radians(center_lat_deg))), 1e-9)
    lon_delta = math.degrees(radius_m / (_EARTH_RADIUS_M * cos_lat))
    south = max(-90.0, center_lat_deg - lat_delta)
    north = min(90.0, center_lat_deg + lat_delta)
    west = center_lon_deg - lon_delta
    east = center_lon_deg + lon_delta
    if west < -180.0 or east > 180.0:
        # A bbox cannot cross the antimeridian.  The bounded around query is
        # the correct equivalent for this rare footprint.
        return f"(around:{int(math.ceil(radius_m))},{center_lat_deg:.7f},{center_lon_deg:.7f})"
    return f"({south:.7f},{west:.7f},{north:.7f},{east:.7f})"


def _selector_shards(scope: str) -> tuple[tuple[str, ...], ...]:
    return (
        (
            f'way["building"]{scope};',
            f'relation["building"]{scope};',
            f'node["building"]{scope};',
            f'nwr["landuse"~"^(farmland|farmyard|orchard|vineyard|plant_nursery|greenhouse_horticulture|allotments|residential|commercial|industrial|retail|construction|cemetery|forest|military)$"]{scope};',
            f'nwr["amenity"~"^(school|hospital|kindergarten|place_of_worship|marketplace)$"]{scope};',
        ),
        (
            f'nwr["natural"~"^(water|wetland|bay|strait|coastline|wood|scrub)$"]{scope};',
            f'nwr["waterway"]{scope};',
            f'nwr["boundary"="protected_area"]{scope};',
            f'nwr["leisure"="nature_reserve"]{scope};',
            f'nwr["protect_class"]{scope};',
        ),
        (
            f'nwr["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service|track|road)$"]{scope};',
            f'nwr["railway"]{scope};',
            f'nwr["aeroway"]{scope};',
            f'nwr["power"~"^(line|minor_line|substation|plant)$"]{scope};',
        ),
    )


def load_exclusion_index(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
    *,
    footprint_radius_m: float,
    road_access_radius_m: float = 0.0,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    cache_max_age_s: float = DEFAULT_CACHE_MAX_AGE_S,
    cache_root: Optional[Path] = None,
) -> ExclusionIndex:
    """Load one validated live/cached OSM exclusion snapshot.

    A fresh cache is preferred to avoid making repeated identical scans depend
    on network timing.  A stale cache is used only when a live refresh fails;
    ``source_mode='cache_stale'`` makes that recovery visible to the operator.
    """

    query_radius_m = radius_m + max(footprint_radius_m, road_access_radius_m)
    query = build_overpass_query(center_lat_deg, center_lon_deg, query_radius_m)
    query_sha = hashlib.sha256(query.encode("utf-8")).hexdigest()
    root = (cache_root or _CACHE_ROOT).expanduser()
    cache_path = root / query_sha[:2] / f"{query_sha}.json"
    cached = _read_cache(cache_path, query_sha, query_radius_m)
    now_s = datetime.now(timezone.utc).timestamp()
    if cached is not None:
        cached_index, fetched_epoch_s = cached
        if now_s - fetched_epoch_s <= cache_max_age_s:
            return _replace_source_mode(cached_index, "cache_fresh")

    try:
        payload, payload_bytes, live_mode = _fetch_payload_with_fallback(
            center_lat_deg,
            center_lon_deg,
            query_radius_m,
            combined_query=query,
            timeout_s=timeout_s,
        )
        fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        source_sha = hashlib.sha256(payload_bytes).hexdigest()
        index = exclusion_index_from_payload(
            payload,
            source="OpenStreetMap contributors / Overpass API",
            source_mode=live_mode,
            fetched_at=fetched_at,
            source_sha256=source_sha,
            query_radius_m=query_radius_m,
        )
        _write_cache(
            cache_path,
            query_sha=query_sha,
            query_radius_m=query_radius_m,
            fetched_at=fetched_at,
            source_sha256=source_sha,
            payload=payload,
        )
        return index
    except ExclusionDataUnavailableError as exc:
        if cached is not None:
            return _replace_source_mode(cached[0], "cache_stale")
        raise ExclusionDataUnavailableError(
            "mapped land-use exclusions are unavailable and no validated cache "
            f"exists for this scan: {type(exc).__name__}: {exc}"
        ) from exc


def exclusion_index_from_payload(
    payload: Mapping[str, Any],
    *,
    source: str = "injected OSM fixture",
    source_mode: str = "injected",
    fetched_at: str = "1970-01-01T00:00:00Z",
    source_sha256: Optional[str] = None,
    query_radius_m: float = 5_000.0,
) -> ExclusionIndex:
    """Parse an Overpass payload into the deterministic geometry index."""

    elements = payload.get("elements")
    if not isinstance(elements, list):
        raise ExclusionDataCorruptError("Overpass payload has no elements list")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    features: list[ExclusionFeature] = []
    for element in elements:
        if not isinstance(element, Mapping):
            raise ExclusionDataCorruptError("Overpass element is not an object")
        feature = _parse_element(element)
        if feature is not None:
            features.append(feature)
    features.sort(key=lambda item: (item.category, item.osm_ref))
    return ExclusionIndex(
        features=tuple(features),
        source=source,
        source_mode=source_mode,
        fetched_at=fetched_at,
        source_sha256=source_sha256 or hashlib.sha256(canonical).hexdigest(),
        query_radius_m=query_radius_m,
    )


def _fetch_overpass(query: str, *, timeout_s: float) -> bytes:
    request = urllib.request.Request(
        OVERPASS_ENDPOINT,
        data=query.encode("utf-8"),
        headers={
            "Content-Type": "text/plain;charset=UTF-8",
            "User-Agent": OVERPASS_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ExclusionDataUnavailableError(
            f"Overpass request failed: {type(exc).__name__}: {exc}"
        ) from exc
    if len(data) > MAX_RESPONSE_BYTES:
        raise ExclusionDataCorruptError(
            f"Overpass response exceeds {MAX_RESPONSE_BYTES} bytes"
        )
    return data


def _fetch_sharded_payload(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
    *,
    timeout_s: float,
) -> tuple[Mapping[str, Any], bytes]:
    queries = build_overpass_shard_queries(center_lat_deg, center_lon_deg, radius_m)
    # Keep requests sequential.  Public Overpass instances account resources
    # per client IP; opening three simultaneous slots can legitimately produce
    # HTTP 429 even though every individual bounded query is acceptable.
    payloads = [
        _decode_payload(_fetch_overpass(query, timeout_s=timeout_s))
        for query in queries
    ]

    # A feature can match multiple selectors (e.g. a school building).  Merge
    # by OSM identity so category precedence is applied exactly once.
    merged: dict[tuple[str, str], Mapping[str, Any]] = {}
    for payload in payloads:
        for element in payload["elements"]:
            if not isinstance(element, Mapping):
                raise ExclusionDataCorruptError("Overpass element is not an object")
            key = (str(element.get("type", "element")), str(element.get("id", "unknown")))
            merged[key] = element
    ordered = [merged[key] for key in sorted(merged)]
    payload = {"elements": ordered}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return payload, canonical


def _fetch_payload_with_fallback(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
    *,
    combined_query: str,
    timeout_s: float,
) -> tuple[Mapping[str, Any], bytes, str]:
    """Prefer one bounded request; shard only after an availability failure."""

    try:
        data = _fetch_overpass(combined_query, timeout_s=timeout_s)
        return _decode_payload(data), data, "live"
    except ExclusionDataUnavailableError as combined_exc:
        try:
            payload, canonical = _fetch_sharded_payload(
                center_lat_deg,
                center_lon_deg,
                radius_m,
                timeout_s=timeout_s,
            )
        except ExclusionDataUnavailableError as sharded_exc:
            raise ExclusionDataUnavailableError(
                "combined and sharded Overpass requests failed: "
                f"combined={combined_exc}; sharded={sharded_exc}"
            ) from sharded_exc
        return payload, canonical, "live_sharded"


def _decode_payload(data: bytes) -> Mapping[str, Any]:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExclusionDataCorruptError(
            f"Overpass response is not valid UTF-8 JSON: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, Mapping) or not isinstance(payload.get("elements"), list):
        raise ExclusionDataCorruptError("Overpass response has no elements list")
    return payload


def _read_cache(
    path: Path,
    query_sha: str,
    query_radius_m: float,
) -> Optional[tuple[ExclusionIndex, float]]:
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        envelope = json.loads(raw.decode("utf-8"))
        if not isinstance(envelope, Mapping):
            raise ValueError("cache envelope is not an object")
        if envelope.get("query_sha256") != query_sha:
            raise ValueError("cache query hash mismatch")
        payload = envelope.get("payload")
        if not isinstance(payload, Mapping):
            raise ValueError("cache payload is not an object")
        source_sha = str(envelope.get("source_sha256", ""))
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        canonical_sha = hashlib.sha256(canonical).hexdigest()
        if source_sha != canonical_sha:
            raise ValueError("cache payload hash mismatch")
        fetched_at = str(envelope["fetched_at"])
        fetched_epoch = datetime.fromisoformat(fetched_at.replace("Z", "+00:00")).timestamp()
        return (
            exclusion_index_from_payload(
                payload,
                source="OpenStreetMap contributors / validated local cache",
                source_mode="cache_fresh",
                fetched_at=fetched_at,
                source_sha256=source_sha,
                query_radius_m=query_radius_m,
            ),
            fetched_epoch,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError) as exc:
        raise ExclusionDataCorruptError(
            f"mapped-exclusion cache {path} is corrupt: {type(exc).__name__}: {exc}"
        ) from exc


def _write_cache(
    path: Path,
    *,
    query_sha: str,
    query_radius_m: float,
    fetched_at: str,
    source_sha256: str,
    payload: Mapping[str, Any],
) -> None:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    canonical_sha = hashlib.sha256(canonical).hexdigest()
    envelope = {
        "schema_version": 1,
        "query_sha256": query_sha,
        "query_radius_m": query_radius_m,
        "fetched_at": fetched_at,
        # Cache integrity covers the canonical bytes actually persisted, not
        # the transport's insignificant whitespace.
        "source_sha256": canonical_sha,
        "transport_sha256": source_sha256,
        "payload": payload,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f".{path.stem}.",
            suffix=".part",
            dir=path.parent,
            delete=False,
        ) as temporary:
            json.dump(envelope, temporary, sort_keys=True, separators=(",", ":"))
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _replace_source_mode(index: ExclusionIndex, source_mode: str) -> ExclusionIndex:
    return ExclusionIndex(
        features=index.features,
        source=index.source,
        source_mode=source_mode,
        fetched_at=index.fetched_at,
        source_sha256=index.source_sha256,
        query_radius_m=index.query_radius_m,
    )


def _parse_element(element: Mapping[str, Any]) -> Optional[ExclusionFeature]:
    tags_value = element.get("tags") or {}
    if not isinstance(tags_value, Mapping):
        raise ExclusionDataCorruptError("Overpass tags field is not an object")
    tags = {str(key): str(value) for key, value in tags_value.items()}
    category = _category_for_tags(tags)
    if category is None:
        return None
    element_type = str(element.get("type", "element"))
    osm_ref = f"{element_type}/{element.get('id', 'unknown')}"

    if element_type == "node":
        point = _latlon_from_mapping(element)
        return ExclusionFeature(category=category, osm_ref=osm_ref, points=(point,))

    if element_type == "relation":
        polygons, lines = _relation_geometry(element, category)
        return ExclusionFeature(
            category=category,
            osm_ref=osm_ref,
            polygons=tuple(polygons),
            lines=tuple(lines),
        )

    geometry = _geometry_points(element.get("geometry"))
    if not geometry:
        center = element.get("center")
        if isinstance(center, Mapping):
            return ExclusionFeature(
                category=category,
                osm_ref=osm_ref,
                points=(_latlon_from_mapping(center),),
            )
        raise ExclusionDataCorruptError(f"{osm_ref} has no usable geometry")

    if category != "coastline" and _is_area(tags, geometry):
        return ExclusionFeature(
            category=category,
            osm_ref=osm_ref,
            polygons=(PolygonGeometry(outer=_close_ring(geometry)),),
        )
    return ExclusionFeature(category=category, osm_ref=osm_ref, lines=(geometry,))


def _category_for_tags(tags: Mapping[str, str]) -> Optional[str]:
    natural = tags.get("natural", "")
    landuse = tags.get("landuse", "")
    if natural == "coastline":
        return "coastline"
    if natural in {"water", "wetland", "bay", "strait"} or "waterway" in tags:
        return "water"
    if "building" in tags:
        return "building"
    if landuse in {
        "farmland", "farmyard", "orchard", "vineyard", "plant_nursery",
        "greenhouse_horticulture", "allotments",
    }:
        return "agriculture"
    if landuse in {
        "residential", "commercial", "industrial", "retail", "construction", "cemetery",
    } or tags.get("amenity") in {
        "school", "hospital", "kindergarten", "place_of_worship", "marketplace",
    }:
        return "settlement"
    if landuse == "military":
        return "restricted"
    if (
        tags.get("boundary") == "protected_area"
        or tags.get("leisure") == "nature_reserve"
        or "protect_class" in tags
    ):
        return "protected"
    if natural in {"wood", "scrub"} or landuse == "forest":
        return "vegetation"
    if (
        tags.get("highway") in _MOTOR_ROAD_CLASSES
        and tags.get("access") != "no"
        and tags.get("motor_vehicle") != "no"
    ):
        return "road"
    if any(key in tags for key in ("railway", "aeroway", "power")):
        return "infrastructure"
    return None


def _relation_geometry(
    element: Mapping[str, Any], category: str
) -> tuple[list[PolygonGeometry], list[tuple[LatLon, ...]]]:
    members = element.get("members")
    if not isinstance(members, list):
        raise ExclusionDataCorruptError("Overpass relation has no members list")
    outer_parts: list[tuple[LatLon, ...]] = []
    inner_parts: list[tuple[LatLon, ...]] = []
    lines: list[tuple[LatLon, ...]] = []
    for member in members:
        if not isinstance(member, Mapping):
            continue
        geometry = _geometry_points(member.get("geometry"))
        if len(geometry) < 2:
            continue
        role = str(member.get("role", ""))
        if category == "coastline":
            lines.append(geometry)
        elif role == "inner":
            inner_parts.append(geometry)
        else:
            outer_parts.append(geometry)
    if category == "coastline":
        return [], lines
    outers = _stitch_rings(outer_parts)
    inners = _stitch_rings(inner_parts)
    polygons = [
        PolygonGeometry(
            outer=outer,
            holes=tuple(inner for inner in inners if _point_in_ring(inner[0], outer)),
        )
        for outer in outers
    ]
    # Any member that is not independently closed remains a conservative
    # linear exclusion as well.  Even if sibling members assembled into one
    # valid ring, retaining their boundaries is harmless; if a relation is
    # partially clipped/corrupt, this prevents the unassembled fragment from
    # disappearing silently.
    lines.extend(part for part in outer_parts if part[0] != part[-1])
    lines.extend(part for part in inner_parts if part[0] != part[-1])
    return polygons, lines


def _geometry_points(value: Any) -> tuple[LatLon, ...]:
    if not isinstance(value, list):
        return ()
    points: list[LatLon] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        points.append(_latlon_from_mapping(item))
    return tuple(points)


def _latlon_from_mapping(value: Mapping[str, Any]) -> LatLon:
    try:
        lat = float(value["lat"])
        lon = float(value["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ExclusionDataCorruptError(
            f"OSM coordinate is invalid: {type(exc).__name__}: {exc}"
        ) from exc
    if not math.isfinite(lat) or not math.isfinite(lon):
        raise ExclusionDataCorruptError("OSM coordinate is non-finite")
    return lat, lon


def _is_area(tags: Mapping[str, str], geometry: Sequence[LatLon]) -> bool:
    if tags.get("area") == "yes":
        return True
    if len(geometry) >= 4 and geometry[0] == geometry[-1]:
        return True
    return any(
        key in tags for key in ("building", "landuse", "boundary", "leisure", "protect_class")
    ) or tags.get("natural") in {"water", "wetland", "bay", "strait", "wood", "scrub"}


def _close_ring(points: Sequence[LatLon]) -> tuple[LatLon, ...]:
    ring = tuple(points)
    if len(ring) < 3:
        raise ExclusionDataCorruptError("OSM area geometry has fewer than 3 points")
    return ring if ring[0] == ring[-1] else ring + (ring[0],)


def _stitch_rings(parts: Iterable[tuple[LatLon, ...]]) -> list[tuple[LatLon, ...]]:
    remaining = [list(part) for part in parts if len(part) >= 2]
    rings: list[tuple[LatLon, ...]] = []
    while remaining:
        chain = remaining.pop(0)
        changed = True
        while changed and chain[0] != chain[-1]:
            changed = False
            for index, part in enumerate(remaining):
                if chain[-1] == part[0]:
                    chain.extend(part[1:])
                elif chain[-1] == part[-1]:
                    chain.extend(reversed(part[:-1]))
                elif chain[0] == part[-1]:
                    chain = part[:-1] + chain
                elif chain[0] == part[0]:
                    chain = list(reversed(part[1:])) + chain
                else:
                    continue
                remaining.pop(index)
                changed = True
                break
        if len(chain) >= 4 and chain[0] == chain[-1]:
            rings.append(tuple(chain))
    return rings


def _feature_distance_m(lat_deg: float, lon_deg: float, feature: ExclusionFeature) -> Optional[float]:
    best: Optional[float] = None
    point = (lat_deg, lon_deg)
    for polygon in feature.polygons:
        if _point_in_polygon(point, polygon):
            return 0.0
        distance = _line_distance_m(lat_deg, lon_deg, (polygon.outer, *polygon.holes))
        if distance is not None and (best is None or distance < best):
            best = distance
    distance = _line_distance_m(lat_deg, lon_deg, feature.lines)
    if distance is not None and (best is None or distance < best):
        best = distance
    for candidate in feature.points:
        distance = _distance_m(point, candidate)
        if best is None or distance < best:
            best = distance
    return best


def _point_in_polygon(point: LatLon, polygon: PolygonGeometry) -> bool:
    return _point_in_ring(point, polygon.outer) and not any(
        _point_in_ring(point, hole) for hole in polygon.holes
    )


def _point_in_ring(point: LatLon, ring: Sequence[LatLon]) -> bool:
    lat, lon = point
    inside = False
    if len(ring) < 3:
        return False
    previous = ring[-1]
    for current in ring:
        lat_i, lon_i = current
        lat_j, lon_j = previous
        crosses = (lat_i > lat) != (lat_j > lat)
        if crosses:
            lon_cross = (lon_j - lon_i) * (lat - lat_i) / (lat_j - lat_i) + lon_i
            if lon < lon_cross:
                inside = not inside
        previous = current
    return inside


def _distance_m(a: LatLon, b: LatLon) -> float:
    mean_lat = math.radians((a[0] + b[0]) * 0.5)
    north = math.radians(b[0] - a[0]) * _EARTH_RADIUS_M
    east = math.radians(b[1] - a[1]) * _EARTH_RADIUS_M * math.cos(mean_lat)
    return math.hypot(north, east)


def _to_local_m(origin: LatLon, point: LatLon) -> tuple[float, float]:
    mean_lat = math.radians((origin[0] + point[0]) * 0.5)
    north = math.radians(point[0] - origin[0]) * _EARTH_RADIUS_M
    east = math.radians(point[1] - origin[1]) * _EARTH_RADIUS_M * math.cos(mean_lat)
    return east, north


def _segment_distance_and_side_m(
    point: LatLon, start: LatLon, end: LatLon
) -> tuple[float, float]:
    sx, sy = _to_local_m(point, start)
    ex, ey = _to_local_m(point, end)
    vx, vy = ex - sx, ey - sy
    length_sq = vx * vx + vy * vy
    if length_sq <= 1e-12:
        return math.hypot(sx, sy), 0.0
    projection = max(0.0, min(1.0, -(sx * vx + sy * vy) / length_sq))
    closest_x = sx + projection * vx
    closest_y = sy + projection * vy
    # Cross product of directed coastline segment with segment->point.  The
    # candidate is the local origin, so point-start = (-sx, -sy).
    side = vx * (-sy) - vy * (-sx)
    return math.hypot(closest_x, closest_y), side


def _line_distance_m(
    lat_deg: float,
    lon_deg: float,
    lines: Iterable[Sequence[LatLon]],
) -> Optional[float]:
    best: Optional[float] = None
    point = (lat_deg, lon_deg)
    for line in lines:
        for start, end in zip(line, line[1:]):
            distance, _side = _segment_distance_and_side_m(point, start, end)
            if best is None or distance < best:
                best = distance
    return best


def _nearest_line_distance_and_side(
    lat_deg: float,
    lon_deg: float,
    lines: Iterable[Sequence[LatLon]],
) -> tuple[Optional[float], float]:
    best: Optional[float] = None
    best_side = 0.0
    point = (lat_deg, lon_deg)
    for line in lines:
        for start, end in zip(line, line[1:]):
            distance, side = _segment_distance_and_side_m(point, start, end)
            if best is None or distance < best:
                best = distance
                best_side = side
    return best, best_side
