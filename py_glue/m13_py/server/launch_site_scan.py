"""J-MIS.LAUNCH-SITE-SCAN — POST /api/design/launch-site-scan.

Intelligent launch-emplacement selection over an operator-scanned area.

The operator scans a circular area on the mission map.  Before any terrain
score is allowed, this endpoint intersects each candidate footprint with a
validated OpenStreetMap exclusion snapshot (``launch_site_exclusions``) and
hard-rejects mapped water/coastline, buildings, agriculture, settlements,
protected/restricted land, vegetation, and infrastructure.  Only mapped-clear
candidates reach the authoritative offline SRTM/EGM96 terrain scorer:

  * **Slope** — launch positions require firm, level ground. Excess ground
    slope tips the erector/launcher and biases the initial attitude. Doctrine
    (US Army ATP 3-09.x position-area selection; general launch-pad practice)
    favours near-level ground; we treat slope as the dominant criterion.
  * **Local relief / roughness** — peak-to-peak elevation variation in the
    immediate footprint. A hummocky or broken surface is unsuitable for a
    stable baseplate/erector even when the mean slope is small.
  * **Downrange crest clearance (azimuth mask angle)** — the maximum terrain
    elevation angle along the firing azimuth. A ridge or crest ahead of the
    launcher forces a higher minimum launch elevation and can foul a low-
    trajectory shot. Lower mask angle ⇒ cleaner downrange.
  * **Vehicle-road access** — the candidate must be close enough to a mapped
    motor-vehicle road for the launcher/support vehicles to reach it, while
    the road itself must remain outside the launcher footprint.

Decision class: **ADVISORY / DECISION-SUPPORT** (Rule #34 + Rule #36). The
scores are a transparent, operator-inspectable heuristic grounded in *real*
terrain — NOT a fabricated "international standard" number. The exact
thresholds and weights are returned in the response (``criteria``) so the
operator reads them as configurable engineering defaults, not hidden truth.
The 6-DOF run remains the authoritative launch feasibility source.

Semantic provenance: each response exposes the exact OSM source mode,
timestamp, feature count, and SHA-256.  OSM is mapped evidence, not a field
survey; absence of a mapped feature is never represented as certification.
If neither a live response nor a validated cache exists, the endpoint returns
503 and never falls back to terrain-only ranking.

Terrain provenance: every elevation sample is the authoritative NASA SRTM1
value in EGM96/MSL via ``server.elevation.lookup_elevation``. Missing tiles
are reported honestly (``terrain_available = false``); synthetic terrain is
never substituted (Rule #36).

Test : py_glue/tests/test_launch_site_scan.py (scoring + wire-level, Rule #14).
"""
from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from . import elevation as _elevation
from . import launch_site_exclusions as _exclusions

router = APIRouter(prefix="/api/design", tags=["design-tools"])

# ---------------------------------------------------------------------------
# Siting doctrine defaults (documented, configurable — NOT hidden truth)
# ---------------------------------------------------------------------------

# Hard slope limit. Field launch positions want firm level ground; 10° (~17.6%
# grade) is a generous upper bound past which an erected launcher is unsafe.
DEFAULT_MAX_SLOPE_DEG = 10.0
# Ideal slope — candidates at or below this earn the full slope sub-score.
DEFAULT_IDEAL_SLOPE_DEG = 2.0
# Hard local-relief (peak-to-peak) limit over the footprint, metres.
DEFAULT_MAX_RELIEF_M = 5.0
# Hard downrange crest-clearance (mask) limit along the firing azimuth, deg.
DEFAULT_MAX_MASK_DEG = 3.0
# Distance to which the firing-azimuth mask is evaluated, metres.
DEFAULT_MASK_RANGE_M = 3000.0
# Neighbour probe spacing for slope/relief, metres (~1 SRTM1 post = 30 m).
DEFAULT_PROBE_SPACING_M = 30.0
# Circular launcher/baseplate footprint checked against mapped land-use
# exclusions.  This is a transparent engineering default, not a certified
# stand-off distance; callers can make it more conservative.
DEFAULT_FOOTPRINT_RADIUS_M = 50.0
# Maximum straight-line distance from the emplacement centre to a mapped
# motor-vehicle road. This is an access-screening default, not a guarantee of
# road surface/load capacity or an engineered last-mile spur.
DEFAULT_MAX_ROAD_DISTANCE_M = 500.0

# Suitability weights (sum to 1.0 when all criteria are evaluated). Re-normalised
# when the firing azimuth is not supplied (mask criterion skipped).
_WEIGHT_SLOPE = 0.35
_WEIGHT_RELIEF = 0.25
_WEIGHT_MASK = 0.20
_WEIGHT_ROAD_ACCESS = 0.20

_EARTH_RADIUS_M = 6_371_000.0
_MASK_STEP_M = 200.0

# ---------------------------------------------------------------------------
# Local geodesy (equirectangular; exact enough for a few-km scan footprint)
# ---------------------------------------------------------------------------


def _offset_latlon(
    lat_deg: float, lon_deg: float, north_m: float, east_m: float
) -> tuple[float, float]:
    """Offset a lat/lon by a local NE displacement in metres."""

    d_lat = math.degrees(north_m / _EARTH_RADIUS_M)
    cos_lat = math.cos(math.radians(lat_deg))
    if abs(cos_lat) < 1e-9:
        cos_lat = 1e-9  # pole guard
    d_lon = math.degrees(east_m / (_EARTH_RADIUS_M * cos_lat))
    return lat_deg + d_lat, lon_deg + d_lon


# ---------------------------------------------------------------------------
# Wire models (mirrored 1:1 in web/src/api/launchSiteScan.ts — Rule #14)
# ---------------------------------------------------------------------------


class SitingCriteria(BaseModel):
    """The documented thresholds + weights actually used for scoring."""

    max_slope_deg: float
    ideal_slope_deg: float
    max_relief_m: float
    max_mask_deg: float
    mask_range_m: float
    probe_spacing_m: float
    footprint_radius_m: float
    max_road_distance_m: float
    weight_slope: float
    weight_relief: float
    weight_mask: float
    weight_road_access: float


class LaunchSiteCandidate(BaseModel):
    """One scored candidate emplacement."""

    lat_deg: float
    lon_deg: float
    elevation_m: Optional[float]
    slope_deg: Optional[float]
    relief_m: Optional[float]
    # None ⇒ firing azimuth not supplied ⇒ crest clearance not evaluated.
    azimuth_mask_deg: Optional[float]
    suitability: Optional[float]  # 0..100, higher is better; None if excluded
    compliant: bool  # within every hard limit AND terrain available
    terrain_available: bool
    terrain_evaluated: bool
    excluded: bool
    exclusion_categories: List[str]
    nearest_exclusion_distance_m: Optional[float]
    nearest_road_distance_m: Optional[float]
    road_accessible: bool
    reasons: List[str]  # human-readable fail causes (empty ⇒ fully compliant)


class LaunchSiteScanRequest(BaseModel):
    """Scan a circular area and rank candidate launch emplacements."""

    center_lat_deg: float
    center_lon_deg: float
    radius_m: float = Field(default=1500.0)
    samples_per_axis: int = Field(default=15)
    # Firing azimuth (compass: 0 = N, 90 = E). Optional; enables the downrange
    # crest-clearance criterion when supplied.
    azimuth_deg: Optional[float] = None
    max_candidates: int = Field(default=12)

    # Optional criteria overrides (default to documented doctrine constants).
    max_slope_deg: float = DEFAULT_MAX_SLOPE_DEG
    ideal_slope_deg: float = DEFAULT_IDEAL_SLOPE_DEG
    max_relief_m: float = DEFAULT_MAX_RELIEF_M
    max_mask_deg: float = DEFAULT_MAX_MASK_DEG
    mask_range_m: float = DEFAULT_MASK_RANGE_M
    probe_spacing_m: float = DEFAULT_PROBE_SPACING_M
    footprint_radius_m: float = DEFAULT_FOOTPRINT_RADIUS_M
    max_road_distance_m: float = DEFAULT_MAX_ROAD_DISTANCE_M

    @field_validator("center_lat_deg")
    @classmethod
    def _lat_range(cls, v: float) -> float:
        if not math.isfinite(v) or not -90.0 <= v <= 90.0:
            raise ValueError("center_lat_deg must be finite and within [-90, 90]")
        return v

    @field_validator("center_lon_deg")
    @classmethod
    def _lon_range(cls, v: float) -> float:
        if not math.isfinite(v) or not -180.0 <= v <= 180.0:
            raise ValueError("center_lon_deg must be finite and within [-180, 180]")
        return v

    @field_validator("radius_m")
    @classmethod
    def _radius_range(cls, v: float) -> float:
        if not math.isfinite(v) or not 50.0 <= v <= 20_000.0:
            raise ValueError("radius_m must be finite and within [50, 20000]")
        return v

    @field_validator("samples_per_axis")
    @classmethod
    def _samples_range(cls, v: int) -> int:
        if not 3 <= v <= 25:
            raise ValueError("samples_per_axis must be within [3, 25]")
        return v

    @field_validator("max_candidates")
    @classmethod
    def _max_candidates_range(cls, v: int) -> int:
        if not 1 <= v <= 50:
            raise ValueError("max_candidates must be within [1, 50]")
        return v

    @field_validator("azimuth_deg")
    @classmethod
    def _azimuth_range(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        if not math.isfinite(v):
            raise ValueError("azimuth_deg must be finite")
        return v % 360.0

    @field_validator(
        "max_slope_deg",
        "ideal_slope_deg",
        "max_relief_m",
        "max_mask_deg",
        "mask_range_m",
        "probe_spacing_m",
        "footprint_radius_m",
        "max_road_distance_m",
    )
    @classmethod
    def _positive_finite(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError("criteria thresholds must be positive and finite")
        return v

    @field_validator("footprint_radius_m")
    @classmethod
    def _footprint_range(cls, v: float) -> float:
        if not 5.0 <= v <= 500.0:
            raise ValueError("footprint_radius_m must be within [5, 500]")
        return v

    @field_validator("max_road_distance_m")
    @classmethod
    def _road_distance_range(cls, v: float) -> float:
        if not 50.0 <= v <= 5_000.0:
            raise ValueError("max_road_distance_m must be within [50, 5000]")
        return v

    @model_validator(mode="after")
    def _road_access_must_extend_beyond_footprint(self) -> "LaunchSiteScanRequest":
        if self.max_road_distance_m <= self.footprint_radius_m:
            raise ValueError(
                "max_road_distance_m must exceed footprint_radius_m so a road "
                "can be outside the launcher footprint and still provide access"
            )
        return self


class LaunchSiteScanResponse(BaseModel):
    """Ranked candidate emplacements + the criteria that produced them."""

    criteria: SitingCriteria
    candidates: List[LaunchSiteCandidate]  # ranked best-first
    evaluated_count: int  # candidates inside the scan circle that were scored
    compliant_count: int  # subset passing every hard limit
    excluded_count: int  # hard-rejected by mapped semantic exclusions
    eligible_count: int  # candidates that reached terrain evaluation
    terrain_unavailable_count: int
    terrain_source: str  # honest provenance label
    exclusion_source: str
    exclusion_source_mode: str
    exclusion_source_sha256: str
    exclusion_fetched_at: str
    exclusion_feature_count: int
    advisory: bool = True  # Rule #34/#36 — decision-support, not truth


# Sampler contract: return EGM96/MSL height in metres, or raise
# ``elevation.ElevationError`` when authoritative terrain is unavailable.
Sampler = Callable[[float, float], float]


def _default_sampler(lat_deg: float, lon_deg: float) -> float:
    return _elevation.lookup_elevation(lat_deg, lon_deg).height_m


# ---------------------------------------------------------------------------
# Scoring core (pure; sampler injected for deterministic offline tests)
# ---------------------------------------------------------------------------


def _memoized(sampler: Sampler) -> Sampler:
    """Cache samples keyed to ~1 m so shared probe points cost one lookup."""

    cache: Dict[tuple[int, int], float] = {}

    def wrapped(lat_deg: float, lon_deg: float) -> float:
        key = (round(lat_deg * 1e5), round(lon_deg * 1e5))
        hit = cache.get(key)
        if hit is not None:
            return hit
        value = sampler(lat_deg, lon_deg)
        cache[key] = value
        return value

    return wrapped


def _slope_and_relief(
    sampler: Sampler, lat_deg: float, lon_deg: float, spacing_m: float
) -> tuple[float, float, float]:
    """Return (elevation_m, slope_deg, relief_m) from a 3x3 probe stencil."""

    heights: List[float] = []
    grid: Dict[tuple[int, int], float] = {}
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            plat, plon = _offset_latlon(
                lat_deg, lon_deg, i * spacing_m, j * spacing_m
            )
            h = sampler(plat, plon)
            grid[(i, j)] = h
            heights.append(h)

    center = grid[(0, 0)]
    # Central-difference gradient (E-W and N-S), metres per metre.
    dz_de = (grid[(0, 1)] - grid[(0, -1)]) / (2.0 * spacing_m)
    dz_dn = (grid[(1, 0)] - grid[(-1, 0)]) / (2.0 * spacing_m)
    slope_deg = math.degrees(math.atan(math.hypot(dz_de, dz_dn)))
    relief_m = max(heights) - min(heights)
    return center, slope_deg, relief_m


def _azimuth_mask_deg(
    sampler: Sampler,
    lat_deg: float,
    lon_deg: float,
    base_height_m: float,
    azimuth_deg: float,
    mask_range_m: float,
) -> float:
    """Max terrain elevation angle (deg) along the firing azimuth."""

    az = math.radians(azimuth_deg)
    north_unit = math.cos(az)
    east_unit = math.sin(az)
    mask = 0.0
    dist = _MASK_STEP_M
    while dist <= mask_range_m + 1e-6:
        plat, plon = _offset_latlon(
            lat_deg, lon_deg, north_unit * dist, east_unit * dist
        )
        h = sampler(plat, plon)
        angle = math.degrees(math.atan2(h - base_height_m, dist))
        if angle > mask:
            mask = angle
        dist += _MASK_STEP_M
    return mask


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def scan_launch_sites(
    request: LaunchSiteScanRequest,
    *,
    sampler: Optional[Sampler] = None,
    exclusion_index: Optional[_exclusions.ExclusionIndex] = None,
) -> LaunchSiteScanResponse:
    """Score a grid of candidate emplacements over the scanned circle."""

    if exclusion_index is None:
        raise _exclusions.ExclusionDataUnavailableError(
            "scan_launch_sites requires a validated mapped-exclusion index; "
            "terrain-only ranking is forbidden"
        )
    probe = _memoized(sampler or _default_sampler)
    criteria = SitingCriteria(
        max_slope_deg=request.max_slope_deg,
        ideal_slope_deg=min(request.ideal_slope_deg, request.max_slope_deg),
        max_relief_m=request.max_relief_m,
        max_mask_deg=request.max_mask_deg,
        mask_range_m=request.mask_range_m,
        probe_spacing_m=request.probe_spacing_m,
        footprint_radius_m=request.footprint_radius_m,
        max_road_distance_m=request.max_road_distance_m,
        weight_slope=_WEIGHT_SLOPE,
        weight_relief=_WEIGHT_RELIEF,
        weight_mask=_WEIGHT_MASK,
        weight_road_access=_WEIGHT_ROAD_ACCESS,
    )

    evaluate_mask = request.azimuth_deg is not None
    if evaluate_mask:
        w_sum = (
            _WEIGHT_SLOPE + _WEIGHT_RELIEF + _WEIGHT_MASK + _WEIGHT_ROAD_ACCESS
        )
        w_slope, w_relief, w_mask, w_road = (
            _WEIGHT_SLOPE / w_sum,
            _WEIGHT_RELIEF / w_sum,
            _WEIGHT_MASK / w_sum,
            _WEIGHT_ROAD_ACCESS / w_sum,
        )
    else:
        w_sum = _WEIGHT_SLOPE + _WEIGHT_RELIEF + _WEIGHT_ROAD_ACCESS
        w_slope, w_relief, w_mask, w_road = (
            _WEIGHT_SLOPE / w_sum,
            _WEIGHT_RELIEF / w_sum,
            0.0,
            _WEIGHT_ROAD_ACCESS / w_sum,
        )
    criteria.weight_slope = w_slope
    criteria.weight_relief = w_relief
    criteria.weight_mask = w_mask
    criteria.weight_road_access = w_road

    n = request.samples_per_axis
    radius = request.radius_m
    # Grid spans [-radius, +radius] on each axis; keep points inside the circle.
    step = (2.0 * radius) / (n - 1)

    candidates: List[LaunchSiteCandidate] = []
    evaluated = 0
    excluded_count = 0
    terrain_unavailable_count = 0
    for iy in range(n):
        north_m = -radius + iy * step
        for ix in range(n):
            east_m = -radius + ix * step
            if math.hypot(north_m, east_m) > radius:
                continue
            evaluated += 1
            clat, clon = _offset_latlon(
                request.center_lat_deg, request.center_lon_deg, north_m, east_m
            )

            reasons: List[str] = []
            exclusion = exclusion_index.classify(
                clat,
                clon,
                footprint_radius_m=request.footprint_radius_m,
            )
            road_distance_m = exclusion_index.nearest_category_distance_m(
                clat, clon, "road"
            )
            road_accessible = (
                road_distance_m is not None
                and road_distance_m <= request.max_road_distance_m
            )
            if exclusion.excluded:
                excluded_count += 1
                candidates.append(
                    LaunchSiteCandidate(
                        lat_deg=clat,
                        lon_deg=clon,
                        elevation_m=None,
                        slope_deg=None,
                        relief_m=None,
                        azimuth_mask_deg=None,
                        suitability=None,
                        compliant=False,
                        terrain_available=False,
                        terrain_evaluated=False,
                        excluded=True,
                        exclusion_categories=list(exclusion.categories),
                        nearest_exclusion_distance_m=exclusion.nearest_distance_m,
                        nearest_road_distance_m=road_distance_m,
                        road_accessible=False,
                        reasons=list(exclusion.reasons),
                    )
                )
                continue
            try:
                elev, slope_deg, relief_m = _slope_and_relief(
                    probe, clat, clon, request.probe_spacing_m
                )
                mask_deg: Optional[float] = None
                if evaluate_mask:
                    mask_deg = _azimuth_mask_deg(
                        probe,
                        clat,
                        clon,
                        elev,
                        float(request.azimuth_deg or 0.0),
                        request.mask_range_m,
                    )
            except _elevation.ElevationError as exc:
                terrain_unavailable_count += 1
                candidates.append(
                    LaunchSiteCandidate(
                        lat_deg=clat,
                        lon_deg=clon,
                        elevation_m=None,
                        slope_deg=None,
                        relief_m=None,
                        azimuth_mask_deg=None,
                        suitability=None,
                        compliant=False,
                        terrain_available=False,
                        terrain_evaluated=True,
                        excluded=False,
                        exclusion_categories=[],
                        nearest_exclusion_distance_m=exclusion.nearest_distance_m,
                        nearest_road_distance_m=road_distance_m,
                        road_accessible=road_accessible,
                        reasons=[f"terrain unavailable: {exc}"],
                    )
                )
                continue

            # --- sub-scores (1.0 = ideal, 0.0 = at/over the hard limit) ----
            slope_span = max(criteria.max_slope_deg - criteria.ideal_slope_deg, 1e-6)
            slope_score = _clamp01(
                (criteria.max_slope_deg - slope_deg) / slope_span
            )
            relief_score = _clamp01(
                (criteria.max_relief_m - relief_m) / criteria.max_relief_m
            )
            mask_score = 1.0
            if evaluate_mask and mask_deg is not None:
                mask_score = _clamp01(
                    (criteria.max_mask_deg - mask_deg) / criteria.max_mask_deg
                )
            road_score = 0.0
            if road_distance_m is not None:
                road_span_m = max(
                    criteria.max_road_distance_m - criteria.footprint_radius_m,
                    1e-6,
                )
                road_score = _clamp01(
                    (criteria.max_road_distance_m - road_distance_m) / road_span_m
                )

            suitability = 100.0 * (
                w_slope * slope_score
                + w_relief * relief_score
                + w_mask * mask_score
                + w_road * road_score
            )

            if slope_deg > criteria.max_slope_deg:
                reasons.append(
                    f"slope {slope_deg:.1f}° exceeds {criteria.max_slope_deg:.1f}° limit"
                )
            if relief_m > criteria.max_relief_m:
                reasons.append(
                    f"relief {relief_m:.1f} m exceeds {criteria.max_relief_m:.1f} m limit"
                )
            if evaluate_mask and mask_deg is not None and mask_deg > criteria.max_mask_deg:
                reasons.append(
                    f"downrange crest {mask_deg:.1f}° exceeds "
                    f"{criteria.max_mask_deg:.1f}° clearance limit"
                )
            if road_distance_m is None:
                reasons.append("no mapped motor-vehicle access road in scan coverage")
            elif road_distance_m > criteria.max_road_distance_m:
                reasons.append(
                    f"nearest mapped access road {road_distance_m:.0f} m away exceeds "
                    f"{criteria.max_road_distance_m:.0f} m limit"
                )

            candidates.append(
                LaunchSiteCandidate(
                    lat_deg=clat,
                    lon_deg=clon,
                    elevation_m=elev,
                    slope_deg=slope_deg,
                    relief_m=relief_m,
                    azimuth_mask_deg=mask_deg,
                    suitability=suitability,
                    compliant=len(reasons) == 0,
                    terrain_available=True,
                    terrain_evaluated=True,
                    excluded=False,
                    exclusion_categories=[],
                    nearest_exclusion_distance_m=exclusion.nearest_distance_m,
                    nearest_road_distance_m=road_distance_m,
                    road_accessible=road_accessible,
                    reasons=reasons,
                )
            )

    # Rank: compliant first, then higher suitability, then lower slope. Stable
    # + deterministic (Rule #20) — ties broken by (lat, lon).
    candidates.sort(
        key=lambda c: (
            c.excluded,
            not c.compliant,
            -(c.suitability if c.suitability is not None else -1.0),
            c.slope_deg if c.slope_deg is not None else math.inf,
            c.lat_deg,
            c.lon_deg,
        )
    )
    compliant_count = sum(1 for c in candidates if c.compliant)
    eligible_count = evaluated - excluded_count
    ranked = candidates[: request.max_candidates]

    return LaunchSiteScanResponse(
        criteria=criteria,
        candidates=ranked,
        evaluated_count=evaluated,
        compliant_count=compliant_count,
        excluded_count=excluded_count,
        eligible_count=eligible_count,
        terrain_unavailable_count=terrain_unavailable_count,
        terrain_source="NASA SRTM1 / EGM96 MSL (authoritative offline DEM)",
        exclusion_source=exclusion_index.source,
        exclusion_source_mode=exclusion_index.source_mode,
        exclusion_source_sha256=exclusion_index.source_sha256,
        exclusion_fetched_at=exclusion_index.fetched_at,
        exclusion_feature_count=len(exclusion_index.features),
    )


@router.post("/launch-site-scan", response_model=LaunchSiteScanResponse)
def launch_site_scan(body: LaunchSiteScanRequest) -> LaunchSiteScanResponse:
    """Rank candidate launch emplacements over an operator-scanned area.

    Uses the authoritative offline SRTM/EGM96 DEM. If the scanned area's
    covering tile is not yet cached, one explicit fetch is attempted (the scan
    is an explicit operator map request, mirroring GET /api/elevation); missing
    tiles thereafter are reported honestly per-candidate (Rule #36).
    """

    # Semantic exclusions are a hard prerequisite.  A terrain-only scan would
    # systematically reward flat water, roofs, and cultivated land.  The
    # loader may use a validated cache, but never fabricates an empty mask.
    try:
        exclusion_index = _exclusions.load_exclusion_index(
            body.center_lat_deg,
            body.center_lon_deg,
            body.radius_m,
            footprint_radius_m=body.footprint_radius_m,
            road_access_radius_m=body.max_road_distance_m,
        )
    except _exclusions.ExclusionDataError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "mapped_exclusion_data_unavailable",
                "message": f"{type(exc).__name__}: {exc}",
                "remediation": (
                    "restore Overpass connectivity or pre-populate the validated "
                    "JIHAD_LAND_USE_CACHE for this scan area"
                ),
            },
        ) from exc

    # Ensure the centre tile is available; a scan is an explicit operator
    # request so one on-demand fetch is acceptable (same policy as
    # GET /api/elevation). Failures stay non-fatal — per-candidate terrain
    # availability is reported honestly.
    try:
        _elevation.lookup_elevation(body.center_lat_deg, body.center_lon_deg)
    except _elevation.ElevationUnavailableError:
        try:
            _elevation.cache_srtm_tile(
                body.center_lat_deg, body.center_lon_deg, timeout_s=8.0
            )
        except _elevation.ElevationError:
            pass  # honest per-candidate terrain_available=false will surface it
    except _elevation.InvalidCoordinateError as exc:
        raise HTTPException(
            status_code=422,
            detail={"reason": "invalid_scan_coordinate", "message": str(exc)},
        ) from exc

    result = scan_launch_sites(body, exclusion_index=exclusion_index)

    if (
        result.eligible_count > 0
        and result.terrain_unavailable_count == result.eligible_count
    ):
        # Every scored candidate lacked authoritative terrain — surface it as a
        # 503 rather than returning an all-zero ranking that looks like data.
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "authoritative_terrain_unavailable",
                "message": (
                    "no authoritative SRTM terrain covers the scanned area; "
                    "synthetic terrain is never substituted (Rule #36)"
                ),
                "center_lat": body.center_lat_deg,
                "center_lon": body.center_lon_deg,
            },
        )

    return result
