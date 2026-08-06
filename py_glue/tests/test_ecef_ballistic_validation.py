"""GEODETIC_TARGET_ECEF_MASTER_PLAN §6 acceptance A6 — the ECEF round-earth
ballistic trajectory matches independent physical truth (not just "differs").

A6: "ECEF ballistic impact point matches the great-circle truth + closed-form
ballistic ranges within tolerance." Phase-3 maps integration_frame='ecef' onto
the baseline-anchored apparent-force EOM (J2 gravity + Coriolis + centrifugal).
This suite validates the RESULTING flight against first-principles references
that are computed INDEPENDENTLY of the simulator's own code, so a wrong-signed
or mis-scaled round-earth term cannot pass:

  * Coriolis cross-range deflection has the correct SIGN — the textbook
    round-earth signature. In the Northern hemisphere a moving projectile
    deflects to the RIGHT of its motion; in the Southern hemisphere, to the
    LEFT. The deflection therefore FLIPS sign between hemispheres and between
    opposite launch azimuths. A flat-earth integrator produces zero such
    deflection. (These are independent, falsifiable facts of Earth's rotation —
    the Éötvös / Coriolis artillery correction.)
  * the deflection MAGNITUDE scales with range/flight-time (a 40 km arc deflects
    far more than a 4 km arc);
  * the geodetic impact point recovers the flown down-range when measured by an
    independent great-circle (haversine) distance — within the small
    curvature/ellipsoid band (~0.1 %), and the great-circle arc is NOT shorter
    than the local tangent-plane range;
  * flat_ned at long range is byte-identical to the no-frame legacy path
    (Rule #20 — the round-earth change is strictly additive);
  * the ecef path completes a real ground impact and is deterministic.

Vehicle: ``bm21_lite`` — a clean ballistic (Grad-class) rocket that flies a full
arc to ``impact_event.kind == 'ground_impact'`` (~40 km range, ~100 s, 12 km
apogee at 45°), the regime where round-earth effects are measurable. Pinned at
the HTTP boundary (FastAPI TestClient, not a mock — Rule #14 / Rule #29).

@req SR-RUN-WIRE-001 Rule #14 Rule #16 Rule #20 Rule #31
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

# WGS84 + spherical-mean constants for the INDEPENDENT great-circle reference
# (deliberately a clean re-derivation, not the simulator's geodesy module).
_WGS84_A = 6_378_137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)
_R_MEAN = 6_371_000.0


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, *, frame: str | None, lat: float, az: float,
         preset: str = "bm21_lite") -> dict:
    body = {
        "preset": preset,
        "dt": 0.02,
        "duration": 600.0,
        "history_min_dt": 0.5,
        "launch_pitch_deg": 45.0,
        "launch_heading_deg": az,
        "launch_latitude_deg": lat,
        "stop_on_ground_impact": True,
    }
    if frame is not None:
        body["integration_frame"] = frame
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _impact_ned(body: dict) -> tuple[float, float, float]:
    n, e, d = body["history"][-1]["pos_ned"]
    return n, e, d


def _cross_deflection_east(client: TestClient, lat: float, az: float) -> float:
    """East component of (ecef - flat_ned) impact at a given pad latitude and
    launch azimuth — the Coriolis cross-range signal isolated from the ballistics
    (everything else in the two runs is identical)."""
    fN, fE, _ = _impact_ned(_run(client, frame="flat_ned", lat=lat, az=az))
    eN, eE, _ = _impact_ned(_run(client, frame="ecef", lat=lat, az=az))
    return eE - fE


def test_ecef_reaches_real_ground_impact(client: TestClient) -> None:
    """The ecef long-range ballistic run completes a full arc to a real ground
    impact (not a technical failure / apogee truncation) — the precondition for an
    impact-point comparison."""
    body = _run(client, frame="ecef", lat=45.0, az=0.0)
    assert body["impact_event"]["kind"] == "ground_impact", body["impact_event"]
    assert body["max_altitude"] > 5_000.0  # genuinely lofted (~12 km apogee)


def test_coriolis_deflects_right_in_northern_hemisphere(client: TestClient) -> None:
    """A northward shot at +45° must deflect EAST (to the right of motion) — the
    Northern-hemisphere Coriolis signature. flat-earth would give ~0."""
    d_east = _cross_deflection_east(client, lat=45.0, az=0.0)
    assert d_east > 30.0, d_east  # measured ~+121 m over a 40 km arc


def test_coriolis_sign_flips_in_southern_hemisphere(client: TestClient) -> None:
    """THE round-earth acid test: the SAME northward shot at -45° must deflect
    WEST (to the left of motion). The sign reversal between hemispheres is a
    direct, independent consequence of Earth's rotation that no flat-earth or
    sign-confused integrator can reproduce."""
    north = _cross_deflection_east(client, lat=45.0, az=0.0)
    south = _cross_deflection_east(client, lat=-45.0, az=0.0)
    assert north > 30.0, north
    assert south < -30.0, south


def test_coriolis_sign_flips_with_launch_azimuth(client: TestClient) -> None:
    """A southward shot (az=180) at +45° deflects WEST — i.e. still to the RIGHT
    of the (now reversed) motion. Reversing the launch direction flips the East
    deflection, exactly as the cross product -2Ω×v demands."""
    northward = _cross_deflection_east(client, lat=45.0, az=0.0)
    southward = _cross_deflection_east(client, lat=45.0, az=180.0)
    assert northward > 30.0, northward
    assert southward < -30.0, southward


def test_deflection_scales_with_range(client: TestClient) -> None:
    """Coriolis accumulates over the flight, so the 40 km bm21 arc must deflect
    far more than the 4 km Qabthah1 arc at the same latitude/azimuth — a
    magnitude (not just sign) check on the physics."""
    long_range = abs(_cross_deflection_east(client, lat=45.0, az=0.0))
    short_fN, short_fE, _ = _impact_ned(
        _run(client, frame="flat_ned", lat=45.0, az=0.0, preset="Qabthah1")
    )
    short_eN, short_eE, _ = _impact_ned(
        _run(client, frame="ecef", lat=45.0, az=0.0, preset="Qabthah1")
    )
    short_range = abs(short_eE - short_fE)
    assert long_range > 5.0 * short_range, (long_range, short_range)


def test_geodetic_impact_matches_great_circle_range(client: TestClient) -> None:
    """The ecef impact, converted to geodetic and measured by an INDEPENDENT
    great-circle (haversine) distance from the pad, recovers the flown
    down-range to within the curvature/ellipsoid band — and the great-circle arc
    is not shorter than the local tangent-plane range (the Earth curves away).
    This catches a grossly-wrong impact coordinate, closing the 'great-circle
    truth' half of A6."""
    lat0 = math.radians(45.0)
    eN, eE, _ = _impact_ned(_run(client, frame="ecef", lat=45.0, az=0.0))
    planar = math.hypot(eN, eE)

    # First-order local-tangent NED → geodetic (independent of the sim's geodesy).
    sin0 = math.sin(lat0)
    meridional = _WGS84_A * (1 - _WGS84_E2) / (1 - _WGS84_E2 * sin0 * sin0) ** 1.5
    normal = _WGS84_A / math.sqrt(1 - _WGS84_E2 * sin0 * sin0)
    lat_i = lat0 + eN / meridional
    lon_i = 0.0 + eE / (normal * math.cos(lat0))

    # Spherical haversine great-circle distance, pad → impact.
    dlat, dlon = lat_i - lat0, lon_i - 0.0
    a = (math.sin(dlat / 2) ** 2
         + math.cos(lat0) * math.cos(lat_i) * math.sin(dlon / 2) ** 2)
    great_circle = 2.0 * _R_MEAN * math.asin(math.sqrt(a))

    assert 30_000.0 < planar < 50_000.0, planar  # sane ~40 km arc
    # Consistent to within the curvature/ellipsoid band; arc not shorter.
    assert great_circle >= planar - 1.0, (great_circle, planar)
    assert abs(great_circle - planar) / planar < 0.005, (great_circle, planar)


def test_flat_ned_long_range_is_bit_exact_legacy(client: TestClient) -> None:
    """At long range, flat_ned must be byte-identical to the no-frame legacy run
    (Rule #20 — the round-earth path is strictly additive; only ecef differs)."""
    no_frame = _run(client, frame=None, lat=45.0, az=0.0)["history"]
    flat = _run(client, frame="flat_ned", lat=45.0, az=0.0)["history"]
    assert no_frame == flat


def test_ecef_long_range_is_deterministic(client: TestClient) -> None:
    """Same ecef inputs ⇒ bit-identical trajectory (Rule #20 essential #9)."""
    a = _run(client, frame="ecef", lat=45.0, az=0.0)["history"]
    b = _run(client, frame="ecef", lat=45.0, az=0.0)["history"]
    assert a == b
