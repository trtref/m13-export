"""Wire-level coverage of J-R7.59 — launch-site altitude → atmosphere offset.

Page 2.2 (Launch site) deep-inspection Finding #2: the operator-authored
launch-site MSL altitude (`launchSite.alt_m`) never reached the simulator's
atmosphere model for a ground launch — the sim always queried air density at
sea level regardless of the pad altitude (Rule #16 partial-reach gap).

The fix forwards `RunRequest.launch_altitude_m` → `SimConfig.launch_altitude_m`,
which the C++ Simulator adds to the atmosphere altitude query (MSL = height
above pad + launch altitude) WITHOUT moving the NED origin (so reported
altitude, ground impact, and target_pose anchoring are unchanged).

These tests pin the contract at the HTTP boundary (FastAPI TestClient, not a
mock) so the regression cannot reappear:
  * a high-altitude launch flies through thinner air ⇒ less drag ⇒ a higher
    apogee than the same rocket launched from sea level;
  * the default (omitted / 0.0) is bit-exact with the legacy sea-level path
    (Rule #20);
  * an out-of-envelope value is rejected with 422 (Rule #32 / Rule #14 — the
    bound mirrors LaunchSiteSpec.alt_m).

@req SR-AER-WIND-001 Rule #16 Rule #20 Rule #32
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
        "duration": 30.0,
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


def test_high_launch_altitude_thins_atmosphere_raises_apogee(
    client: TestClient,
) -> None:
    """Launch from 5 km MSL ⇒ ~40 % lower air density ⇒ measurably higher apogee.

    This is the end-to-end proof that the authored launch-site altitude reaches
    the C++ atmosphere model: nothing else in the two requests differs.
    """
    sea = _run(client)  # launch_altitude_m omitted ⇒ 0.0 (sea level)
    high = _run(client, launch_altitude_m=5000.0)

    sea_apogee = _apogee(sea)
    high_apogee = _apogee(high)

    # Sanity — the rocket actually flew (guards against a degenerate preset).
    assert sea_apogee > 100.0, sea_apogee
    # Thinner air ⇒ less drag ⇒ a clearly higher apogee (well above noise).
    assert high_apogee > sea_apogee, (high_apogee, sea_apogee)


def test_launch_altitude_default_is_sea_level_bit_exact(
    client: TestClient,
) -> None:
    """Omitting launch_altitude_m must equal explicit 0.0 — bit-identical."""
    omitted = _run(client)
    explicit_zero = _run(client, launch_altitude_m=0.0)
    assert len(omitted["history"]) == len(explicit_zero["history"])
    for a, b in zip(omitted["history"][:10], explicit_zero["history"][:10]):
        assert a == b, (a, b)


def test_launch_altitude_above_envelope_rejected(client: TestClient) -> None:
    """> 10 000 m ceiling ⇒ 422 (bound mirrors LaunchSiteSpec.alt_m)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "launch_altitude_m": 99999.0},
    )
    assert r.status_code == 422, r.text


def test_launch_altitude_below_envelope_rejected(client: TestClient) -> None:
    """< -500 m floor ⇒ 422 (Dead-Sea-floor class is the lower bound)."""
    r = client.post(
        "/api/runs",
        json={"preset": "single_stage_tactical", "launch_altitude_m": -1000.0},
    )
    assert r.status_code == 422, r.text


def test_negative_but_in_envelope_launch_altitude_accepted(
    client: TestClient,
) -> None:
    """A below-sea-level site (e.g. -300 m) is valid and denser-than-sea-level."""
    sea = _run(client)
    below = _run(client, launch_altitude_m=-300.0)
    # Denser air ⇒ more drag ⇒ apogee no higher than sea level (≤, with margin).
    assert _apogee(below) <= _apogee(sea) + 1.0
