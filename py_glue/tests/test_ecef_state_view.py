# SPDX-License-Identifier: Apache-2.0
"""J-GEO-ECEF.TRUE-INTEGRATOR slice 1b — end-to-end wiring of the round-earth
ECEF state view + frame-honest gravity through the REST run path.

Phase-3 maps ``integration_frame='ecef'`` onto the round-earth EOM. Slice 1b
adds two observable things to every per-tick snapshot on that frame:

  * frame-honest gravity (evaluated in ECEF at the true position, not the buggy
    launch-tangent LOCAL-NED) — locked at the unit level in
    ``core_cpp/tests/test_eom_ecef.cpp``; here we only assert it did NOT break
    the independently-validated Coriolis signature (the existing ballistic
    suite runs alongside).
  * the ECEF state view ``pos_ecef`` / ``vel_ecef`` — the in-engine round-earth
    position/velocity, distinct from the launch-tangent ``geodetic_lla`` display
    derivation. This test cross-checks it against an INDEPENDENT WGS84 NED→ECEF
    re-derivation (not the simulator's geodesy), and verifies it is honestly
    absent (None) on the flat_ned path (Rule #36 — never a fabricated 0,0,0).
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app

# Independent WGS84 NED→ECEF (a clean re-derivation, NOT the sim's geodesy).
_A = 6_378_137.0
_F = 1.0 / 298.257223563
_E2 = _F * (2.0 - _F)
_D2R = math.pi / 180.0


def _lla_to_ecef(lat: float, lon: float, alt: float) -> tuple[float, float, float]:
    n = _A / math.sqrt(1.0 - _E2 * math.sin(lat) ** 2)
    return (
        (n + alt) * math.cos(lat) * math.cos(lon),
        (n + alt) * math.cos(lat) * math.sin(lon),
        (n * (1.0 - _E2) + alt) * math.sin(lat),
    )


def _ned_to_ecef(pos_ned, lat: float, lon: float, alt: float) -> tuple[float, float, float]:
    sl, cl = math.sin(lat), math.cos(lat)
    so, co = math.sin(lon), math.cos(lon)
    # NED basis vectors expressed in ECEF.
    bn = (-sl * co, -sl * so, cl)
    be = (-so, co, 0.0)
    bd = (-cl * co, -cl * so, -sl)
    ox, oy, oz = _lla_to_ecef(lat, lon, alt)
    pn, pe, pd = pos_ned
    return (
        ox + bn[0] * pn + be[0] * pe + bd[0] * pd,
        oy + bn[1] * pn + be[1] * pe + bd[1] * pd,
        oz + bn[2] * pn + be[2] * pe + bd[2] * pd,
    )


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, *, frame, lat: float = 45.0) -> dict:
    body = {
        "preset": "bm21_lite",
        "dt": 0.02,
        "duration": 600.0,
        "history_min_dt": 0.5,
        "launch_pitch_deg": 45.0,
        "launch_heading_deg": 0.0,
        "launch_latitude_deg": lat,
        "stop_on_ground_impact": True,
    }
    if frame is not None:
        body["integration_frame"] = frame
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_ecef_view_present_and_matches_independent_wgs84(client: TestClient) -> None:
    """On the ecef frame every history snapshot carries pos_ecef/vel_ecef, and
    pos_ecef equals an INDEPENDENT WGS84 NED→ECEF transform of pos_ned about the
    pad origin (lat, lon=0, alt=0 — the preset's launch-origin convention)."""
    hist = _run(client, frame="ecef", lat=45.0)["history"]
    assert len(hist) > 10
    lat0 = 45.0 * _D2R

    checked = 0
    for snap in hist:
        pe = snap.get("pos_ecef")
        assert pe is not None, "ecef frame must populate pos_ecef"
        assert snap.get("vel_ecef") is not None
        # ECEF is ~6378 km from the geocentre — never near zero.
        assert math.hypot(pe[0], pe[1], pe[2]) > 6.0e6
        expect = _ned_to_ecef(snap["pos_ned"], lat0, 0.0, 0.0)
        for got, exp in zip(pe, expect):
            assert abs(got - exp) < 1.0, (got, exp, snap["pos_ned"])
        checked += 1
    assert checked > 10


def test_ecef_view_absent_on_flat_ned(client: TestClient) -> None:
    """flat_ned (and the no-frame default) is the launch-tangent tactical path:
    pos_ecef/vel_ecef must be honestly absent (None), never a fabricated 0,0,0
    (Rule #36) — the byte-exact-view companion to the gated C++ population."""
    for frame in ("flat_ned", None):
        hist = _run(client, frame=frame)["history"]
        assert len(hist) > 5
        assert all(s.get("pos_ecef") is None for s in hist), frame
        assert all(s.get("vel_ecef") is None for s in hist), frame


def test_ecef_view_origin_seed_is_consistent(client: TestClient) -> None:
    """The very first ecef snapshot (near the pad) sits at the launch origin's
    ECEF — a sanity floor that the t=0 seed and the per-tick recompute agree."""
    hist = _run(client, frame="ecef", lat=30.0)["history"]
    first = hist[0]
    origin_ecef = _lla_to_ecef(30.0 * _D2R, 0.0, 0.0)
    # First logged sample is at/just off the pad: within a few hundred m.
    assert math.dist(first["pos_ecef"], origin_ecef) < 500.0
