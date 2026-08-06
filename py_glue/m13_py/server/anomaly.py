"""Anomaly detection rules (DESIGN_VISION §10.1.9).

Stateless evaluators that turn one telemetry frame + the running tape into
zero or more `Anomaly` events. The router calls `detect()` after every
`record_telemetry()` and broadcasts each anomaly over the flight's WS.

Rules are intentionally simple and readable — production deployments
extend this with vehicle-specific limits via the `Limits` dataclass.

Levels:
    `warning`  — operator should glance at the panel
    `critical` — severe diagnostic violation (logged; never a stop command)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class Limits:
    """Per-vehicle envelope. Defaults are tactical-rocket conservative."""
    max_alt_m: float = 18_000.0
    max_speed_mps: float = 700.0
    max_g: float = 18.0
    max_q_pa: float = 80_000.0
    # Circular geofence anchored at the flight's launch site.
    launch_lat: float = 0.0
    launch_lon: float = 0.0
    geofence_radius_m: float = 0.0   # 0 → rule disabled


@dataclass
class Anomaly:
    level: str          # "warning" | "critical"
    code: str           # short machine token
    detail: str         # human sentence
    t: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"level": self.level, "code": self.code, "detail": self.detail, "t": self.t}


# ── Rules ─────────────────────────────────────────────────────────────────
def _altitude_rule(sample: Dict[str, Any], lim: Limits) -> List[Anomaly]:
    raw = sample.get("alt")
    if raw is None:
        return []
    alt = float(raw)
    out: List[Anomaly] = []
    if alt > lim.max_alt_m * 0.95:
        out.append(
            Anomaly(
                level="warning" if alt < lim.max_alt_m else "critical",
                code="alt_envelope",
                detail=f"altitude {alt:.0f} m above {lim.max_alt_m * 0.95:.0f} m",
                t=sample.get("t"),
            )
        )
    return out


def _speed_rule(sample: Dict[str, Any], lim: Limits) -> List[Anomaly]:
    raw = sample.get("speed")
    if raw is None:
        return []
    v = float(raw)
    out: List[Anomaly] = []
    if v > lim.max_speed_mps * 0.95:
        out.append(
            Anomaly(
                level="warning" if v < lim.max_speed_mps else "critical",
                code="speed_envelope",
                detail=f"speed {v:.0f} m/s above {lim.max_speed_mps * 0.95:.0f} m/s",
                t=sample.get("t"),
            )
        )
    return out


def _g_rule(sample: Dict[str, Any], lim: Limits) -> List[Anomaly]:
    raw = sample.get("g")
    if raw is None:
        return []
    g = float(raw)
    out: List[Anomaly] = []
    if abs(g) > lim.max_g:
        out.append(
            Anomaly(
                level="critical",
                code="g_overload",
                detail=f"|g| {abs(g):.1f} > {lim.max_g:.1f}",
                t=sample.get("t"),
            )
        )
    return out


def _q_rule(sample: Dict[str, Any], lim: Limits) -> List[Anomaly]:
    raw = sample.get("q")
    if raw is None:
        return []
    q = float(raw)
    out: List[Anomaly] = []
    if q > lim.max_q_pa * 0.9:
        out.append(
            Anomaly(
                level="warning" if q < lim.max_q_pa else "critical",
                code="dynamic_pressure",
                detail=f"dyn-Q {q:.0f} Pa above {lim.max_q_pa * 0.9:.0f} Pa",
                t=sample.get("t"),
            )
        )
    return out


def _geofence_rule(sample: Dict[str, Any], lim: Limits) -> List[Anomaly]:
    if lim.geofence_radius_m <= 0:
        return []
    raw_lat = sample.get("lat")
    raw_lon = sample.get("lon")
    if raw_lat is None or raw_lon is None:
        return []
    lat = float(raw_lat)
    lon = float(raw_lon)
    if lat == 0 and lon == 0:
        return []
    # Haversine great-circle distance from the launch site.
    R = 6_371_000.0
    p1, p2 = math.radians(lim.launch_lat), math.radians(lat)
    dp = math.radians(lat - lim.launch_lat)
    dl = math.radians(lon - lim.launch_lon)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    range_m = 2 * R * math.asin(math.sqrt(a))
    if range_m <= lim.geofence_radius_m:
        return []
    # Two-step severity: 0–10 % over → warning, beyond that → critical.
    over_pct = (range_m - lim.geofence_radius_m) / lim.geofence_radius_m
    level = "warning" if over_pct < 0.10 else "critical"
    return [
        Anomaly(
            level=level,
            code="geofence_breach",
            detail=(
                f"range {range_m:.0f} m exceeds fence "
                f"{lim.geofence_radius_m:.0f} m by {over_pct * 100:.1f} %"
            ),
            t=sample.get("t"),
        )
    ]


_RULES = (_altitude_rule, _speed_rule, _g_rule, _q_rule, _geofence_rule)


def detect(
    sample: Dict[str, Any],
    limits: Optional[Limits] = None,
    *,
    launch_lat: Optional[float] = None,
    launch_lon: Optional[float] = None,
    geofence_radius_m: Optional[float] = None,
) -> List[Anomaly]:
    """Evaluate every rule against one frame; return the flat list.

    `launch_lat / launch_lon / geofence_radius_m` — convenience overrides
    that build a Limits on the fly without requiring callers to import
    the dataclass. Useful for the GCS engine bridge.
    """
    if limits is None:
        kwargs: Dict[str, Any] = {}
        if launch_lat is not None:
            kwargs["launch_lat"] = launch_lat
        if launch_lon is not None:
            kwargs["launch_lon"] = launch_lon
        if geofence_radius_m is not None:
            kwargs["geofence_radius_m"] = geofence_radius_m
        lim = Limits(**kwargs)
    else:
        lim = limits
    out: List[Anomaly] = []
    for rule in _RULES:
        out.extend(rule(sample, lim))
    return out
