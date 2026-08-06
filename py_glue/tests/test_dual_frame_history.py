"""GEODETIC_TARGET_ECEF_MASTER_PLAN §6 / §233-234 (Phase 3, item 10) — dual-frame
history: every run-history sample carries BOTH pad-relative ``pos_ned`` AND a
launch-tangent geodetic companion ``geodetic_lla = [lat_deg, lon_deg, alt_m_HAE]``
for map rendering + long-range truth.

The companion is DERIVED in the Python serialization layer (no C++/SimSnapshot
change) from ``pos_ned`` + the launch origin via the WGS84 SSOT
(``geodesy.ned_to_geodetic``). This suite pins the contract at the HTTP boundary
(FastAPI TestClient, not a mock — Rule #14 / Rule #29):

  * a complete launch origin (``launch_latitude_deg`` AND the newly-plumbed
    ``launch_longitude_deg``) ⇒ ``geodetic_lla`` populated on every sample, with
    the FIRST sample sitting on the pad and the value matching an INDEPENDENT
    first-order NED→geodetic reference (so a wrong origin / sign / scale fails);
  * an INCOMPLETE origin (latitude only, or none) ⇒ ``geodetic_lla`` is None on
    every sample — no fabricated (0,0,0) anchor (Rule #36 honest-unavailable);
  * ``launch_longitude_deg`` is strictly DISPLAY-ONLY: a run with it set vs unset
    (same latitude/altitude) produces byte-identical ``pos_ned`` history — it
    never reaches the EOM (gravity is longitude-invariant), so no trajectory
    baseline moves (Rule #20);
  * the companion is emitted for EVERY integration frame (flat_ned / None / ecef),
    because ``pos_ned`` is launch-tangent NED in all of them;
  * flat_ned and the no-frame legacy path stay byte-identical INCLUDING the new
    field (Rule #20), and the derivation is deterministic.

@req SR-RUN-WIRE-001 Rule #14 Rule #16 Rule #20 Rule #36
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app

_WGS84_A = 6_378_137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)

# A real mid-latitude pad (Riyadh-ish) — both components non-trivial.
_LAT0 = 24.7
_LON0 = 46.7


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, **overrides) -> dict:
    body = {
        "preset": "bm21_lite",
        "dt": 0.05,
        "duration": 300.0,
        "history_min_dt": 1.0,
        "launch_pitch_deg": 45.0,
        "launch_heading_deg": 0.0,  # northward
        "stop_on_ground_impact": True,
    }
    body.update(overrides)
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _ned_to_geodetic_reference(n: float, e: float, lat0_deg: float,
                               lon0_deg: float) -> tuple[float, float]:
    """INDEPENDENT first-order local-tangent NED→geodetic (lat,lon in deg), not
    the server's geodesy module — the falsifiable reference for the value."""
    lat0 = math.radians(lat0_deg)
    sin0 = math.sin(lat0)
    meridional = _WGS84_A * (1 - _WGS84_E2) / (1 - _WGS84_E2 * sin0 * sin0) ** 1.5
    normal = _WGS84_A / math.sqrt(1 - _WGS84_E2 * sin0 * sin0)
    lat_i = lat0_deg + math.degrees(n / meridional)
    lon_i = lon0_deg + math.degrees(e / (normal * math.cos(lat0)))
    return lat_i, lon_i


def test_complete_origin_populates_geodetic_on_every_sample(client: TestClient) -> None:
    """A run with a complete launch origin emits a 3-element geodetic_lla on
    every history sample, and the FIRST sample sits on the pad (near-identity
    conversion) — proving the companion is wired and origin-anchored."""
    body = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)
    hist = body["history"]
    assert len(hist) > 5
    for s in hist:
        g = s["geodetic_lla"]
        assert isinstance(g, list) and len(g) == 3, g

    first = hist[0]["geodetic_lla"]
    # The first sample is essentially at the pad (a few cm of forward motion).
    assert abs(first[0] - _LAT0) < 1e-3, first
    assert abs(first[1] - _LON0) < 1e-3, first


def test_geodetic_value_matches_independent_reference(client: TestClient) -> None:
    """The emitted impact geodetic matches an INDEPENDENT first-order NED→geodetic
    reference within a band that tolerates first-order-vs-exact + sampling, but
    is tight enough that a wrong origin / sign / scale would fail. Also checks the
    physical direction: a northward shot moves the latitude NORTH (lat > lat0)."""
    body = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)
    n, e, _d = body["history"][-1]["pos_ned"]
    lat, lon, _alt = body["history"][-1]["geodetic_lla"]

    ref_lat, ref_lon = _ned_to_geodetic_reference(n, e, _LAT0, _LON0)
    assert abs(lat - ref_lat) < 5e-3, (lat, ref_lat)   # ≈ <0.5 km at this lat
    assert abs(lon - ref_lon) < 5e-3, (lon, ref_lon)
    # Northward shot ⇒ the impact latitude is clearly north of the pad.
    assert lat > _LAT0 + 0.1, (lat, _LAT0)


def test_incomplete_origin_yields_none_no_fabrication(client: TestClient) -> None:
    """Latitude-only (no longitude) and no-origin runs emit geodetic_lla=None on
    every sample — never a fabricated (0,0,0) point (Rule #36)."""
    lat_only = _run(client, launch_latitude_deg=_LAT0)["history"]
    assert all(s["geodetic_lla"] is None for s in lat_only)

    no_origin = _run(client)["history"]
    assert all(s["geodetic_lla"] is None for s in no_origin)


def test_longitude_is_display_only_pos_ned_unchanged(client: TestClient) -> None:
    """THE Rule #20 guard: setting launch_longitude_deg must NOT change the
    trajectory. Same latitude/altitude with vs without longitude ⇒ byte-identical
    pos_ned on every sample (longitude never reaches the EOM; gravity is
    longitude-invariant). Only the derived geodetic companion differs."""
    without = _run(client, launch_latitude_deg=_LAT0)["history"]
    with_lon = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)["history"]
    assert len(without) == len(with_lon)
    assert [s["pos_ned"] for s in without] == [s["pos_ned"] for s in with_lon]
    # ... yet the companion appears only once the origin is complete.
    assert all(s["geodetic_lla"] is None for s in without)
    assert all(s["geodetic_lla"] is not None for s in with_lon)


def test_geodetic_emitted_for_every_integration_frame(client: TestClient) -> None:
    """pos_ned is launch-tangent NED in every frame, so the geodetic companion is
    valid (and emitted) for flat_ned / None / ecef alike when the origin is
    complete. ecef requires a latitude anyway; all three carry it here."""
    for frame in (None, "flat_ned", "ecef"):
        kw = {"launch_latitude_deg": _LAT0, "launch_longitude_deg": _LON0}
        if frame is not None:
            kw["integration_frame"] = frame
        last = _run(client, **kw)["history"][-1]["geodetic_lla"]
        assert isinstance(last, list) and len(last) == 3, (frame, last)


def test_flat_ned_none_bit_exact_including_geodetic(client: TestClient) -> None:
    """flat_ned and the no-frame legacy path stay byte-identical INCLUDING the new
    geodetic_lla field, with a complete origin on both (Rule #20 — additive)."""
    none_hist = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)["history"]
    flat_hist = _run(
        client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0,
        integration_frame="flat_ned",
    )["history"]
    assert none_hist == flat_hist


def test_geodetic_derivation_is_deterministic(client: TestClient) -> None:
    """Two identical runs with a complete origin produce byte-identical
    geodetic_lla (ned_to_geodetic is a pure function — Rule #20 essential #9)."""
    a = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)["history"]
    b = _run(client, launch_latitude_deg=_LAT0, launch_longitude_deg=_LON0)["history"]
    assert [s["geodetic_lla"] for s in a] == [s["geodetic_lla"] for s in b]


def test_longitude_out_of_range_rejected(client: TestClient) -> None:
    """launch_longitude_deg honours the ±180 bound (Rule #14 wire-bound parity)."""
    r = client.post(
        "/api/runs",
        json={"preset": "bm21_lite", "launch_latitude_deg": _LAT0,
              "launch_longitude_deg": 200.0},
    )
    assert r.status_code == 422, r.text
