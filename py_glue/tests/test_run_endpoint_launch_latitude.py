"""Wire-level coverage of J-R7.59.6 — launch-site latitude → body-force gravity.

Page 2.2 (Launch site) deep-inspection latitude physics-reach finding (the converse of the
altitude Finding #2 closed in J-R7.59): the operator-authored launch-site
latitude (`launchSite.lat_deg`) never reached the simulation PHYSICS. The
body gravity was a flat-earth Constant 9.80665 m/s² and the atmosphere density
is table-interpolated by geometric altitude, so a pad at the equator flew a
bit-identical trajectory to one at the pole — a silent Rule #16 runtime-reach
gap (the inspection's apogee experiment showed exactly 0.0 m difference).

The fix forwards `RunRequest.launch_latitude_deg` → `presets.build_simulator`,
which switches the EOM gravity model from Constant to WGS84 Somigliana anchored
at the pad (`m13_py.eom.GravityModel.Somigliana` + `origin_lla`). Gravity is
the dominant force on the rocket, so the latitude now genuinely bends the
flight: equator g≈9.780 ⇒ higher apogee; pole g≈9.832 ⇒ lower apogee.

These tests pin the contract at the HTTP boundary (FastAPI TestClient, not a
mock — Rule #14 / Rule #29 essential) so the regression cannot reappear:
  * equator vs pole launches fly measurably different trajectories (reach);
  * omitting / null launch_latitude_deg is bit-exact with the legacy Constant
    gravity path (Rule #20);
  * a fixed latitude is deterministic across repeated runs (Rule #20);
  * an out-of-envelope value is rejected with 422 (Rule #32 / Rule #14 — the
    bound mirrors LaunchSiteSpec.lat_deg, ±90).

@req SR-AER-WIND-001 Rule #16 Rule #20 Rule #31 Rule #32
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, **overrides) -> dict:
    base = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 40.0,
        "history_min_dt": 0.1,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "stop_on_ground_impact": True,
    }
    base.update(overrides)
    r = client.post("/api/runs", json=base)
    assert r.status_code == 200, r.text
    return r.json()


def _apogee(body: dict) -> float:
    return max(s["altitude"] for s in body["history"])


def test_equator_launch_flies_higher_than_pole(client: TestClient) -> None:
    """Equator gravity (≈9.780) is weaker than pole gravity (≈9.832), so the
    same vertical launch reaches a measurably higher apogee at the equator.

    This is the end-to-end proof that the authored launch latitude reaches the
    C++ gravity model: nothing else in the two requests differs. Pre-J-R7.59.6
    these two apogees were bit-identical (gravity was a fixed Constant).
    """
    equator = _run(client, launch_latitude_deg=0.0)
    pole = _run(client, launch_latitude_deg=90.0)

    eq_apogee = _apogee(equator)
    pole_apogee = _apogee(pole)

    # Sanity — the rocket actually flew (guards against a degenerate preset).
    assert eq_apogee > 100.0, eq_apogee
    # Weaker equatorial gravity ⇒ a clearly higher apogee. The measured spread
    # is ~11 m on this preset (0.4 %); 2 m is comfortably above float noise and
    # well below the real signal, so the assertion is robust, not flaky.
    assert eq_apogee > pole_apogee + 2.0, (eq_apogee, pole_apogee)


def test_launch_latitude_changes_the_trajectory(client: TestClient) -> None:
    """Equator and pole histories must differ element-wise — direct reach proof
    independent of the apogee aggregate (Rule #16)."""
    equator = _run(client, launch_latitude_deg=0.0)["history"]
    pole = _run(client, launch_latitude_deg=90.0)["history"]
    assert len(equator) == len(pole)
    # At least one snapshot must differ; identical histories would mean the
    # latitude was silently dropped (the pre-fix vaporware state).
    assert any(a != b for a, b in zip(equator, pole))


def test_default_latitude_is_constant_gravity_bit_exact(client: TestClient) -> None:
    """Omitting launch_latitude_deg must equal an explicit null — both take the
    legacy Constant-gravity path, bit-identical (Rule #20)."""
    omitted = _run(client)
    explicit_null = _run(client, launch_latitude_deg=None)
    assert len(omitted["history"]) == len(explicit_null["history"])
    for a, b in zip(omitted["history"][:20], explicit_null["history"][:20]):
        assert a == b, (a, b)


def test_default_differs_from_both_latitude_endpoints(client: TestClient) -> None:
    """The Constant-gravity default (9.80665) is not accidentally equal to the
    Somigliana equator or pole result — proves the default really is the legacy
    path, not a silent re-route through the new gravity model."""
    default_apogee = _apogee(_run(client))
    eq_apogee = _apogee(_run(client, launch_latitude_deg=0.0))
    pole_apogee = _apogee(_run(client, launch_latitude_deg=90.0))
    assert default_apogee != eq_apogee
    assert default_apogee != pole_apogee
    # The Constant g sits between the equator and pole Somigliana values.
    assert pole_apogee < default_apogee < eq_apogee


def test_fixed_latitude_is_deterministic(client: TestClient) -> None:
    """Same latitude, two runs ⇒ bit-identical output (Rule #20 essential #9)."""
    a = _run(client, launch_latitude_deg=51.5)["history"]
    b = _run(client, launch_latitude_deg=51.5)["history"]
    assert a == b


def test_launch_latitude_above_envelope_rejected(client: TestClient) -> None:
    """> +90° ⇒ 422 (bound mirrors LaunchSiteSpec.lat_deg, Rule #32 / #14)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "launch_latitude_deg": 120.0},
    )
    assert r.status_code == 422, r.text


def test_launch_latitude_below_envelope_rejected(client: TestClient) -> None:
    """< -90° ⇒ 422."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "launch_latitude_deg": -91.0},
    )
    assert r.status_code == 422, r.text


def test_pole_launch_accepted_at_envelope_edge(client: TestClient) -> None:
    """Exactly ±90° (a pole launch) is valid — the envelope is inclusive."""
    north = _run(client, launch_latitude_deg=90.0)
    south = _run(client, launch_latitude_deg=-90.0)
    # Both poles have the same |latitude| ⇒ same Somigliana g ⇒ same apogee.
    assert _apogee(north) == pytest.approx(_apogee(south), abs=1e-6)
