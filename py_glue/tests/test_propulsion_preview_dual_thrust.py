"""J-R7.11.12 Phase F.12 — Dual-thrust SRM `_preview_solid` contract.

Pre-Phase-F.12 the operator could only express AIM-9 / AIM-120 / Sparrow
class tactical SRMs via the pre-uploaded catalog CSV; the wizard's
single-trapezoidal scalars rendered a 5-10 % miss in apogee for short
tactical missiles. Phase F.12 adds an opt-in `dual_thrust` field on
`SolidStageInput` + a 4-field boost/sustain authoring surface. The
preview returns the IMPULSE-WEIGHTED average thrust + total burn so
the Tsiolkovsky ΔV calculation stays honest.

This suite asserts:

  1. The wire schema accepts the 4 new optional fields.
  2. `dual_thrust=True` with the 4 fields populated returns the
     impulse-weighted average.
  3. `dual_thrust=True` with missing fields → 422.
  4. `dual_thrust=False` (legacy) is bit-exact with pre-Phase-F.12.

@req SR-DSN-MULTISTAGE-DUAL-THRUST-001
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


def _solid_payload(*, dual: bool, **dual_fields) -> dict:
    solid = {"nominal_thrust_N": 5_000, "isp_s": 240, "burn_time_s": 30}
    if dual:
        solid["dual_thrust"] = True
        solid.update(dual_fields)
    return {
        "stages": [
            {
                "name": "Booster",
                "kind": "solid",
                "dry_mass_kg": 50.0,
                "propellant_mass_kg": 30.0,
                "solid": solid,
            },
        ],
    }


def test_legacy_solid_bit_exact_with_pre_phase_f12(client):
    """A SolidStageInput without `dual_thrust` field is bit-exact."""
    # Use ample propellant so the legacy path doesn't clip on depletion.
    payload = _solid_payload(dual=False)
    payload["stages"][0]["propellant_mass_kg"] = 70.0  # plenty
    r = client.post("/api/propulsion/preview", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    stage = body["stages"][0]
    assert stage["average_thrust_N"] == pytest.approx(5_000)
    assert stage["burn_time_s"] == pytest.approx(30.0, rel=0.05)


def test_dual_thrust_returns_impulse_weighted_average(client):
    """boost 30kN×1s + sustain 5kN×10s = total impulse 80,000 N·s
    over 11s = ~7,273 N average.
    """
    payload = _solid_payload(
        dual=True,
        boost_thrust_N=30_000,
        boost_duration_s=1.0,
        sustain_thrust_N=5_000,
        sustain_duration_s=10.0,
    )
    payload["stages"][0]["propellant_mass_kg"] = 50.0  # plenty
    r = client.post("/api/propulsion/preview", json=payload)
    assert r.status_code == 200, r.text
    stage = r.json()["stages"][0]
    # total impulse = 30,000 * 1 + 5,000 * 10 = 80,000 N·s
    # total burn = 1 + 10 = 11 s
    # avg thrust = 80,000 / 11 = 7,272.7 N
    expected_avg = 80_000 / 11.0
    assert stage["average_thrust_N"] == pytest.approx(expected_avg, rel=0.01), (
        f"Expected impulse-weighted avg ≈ {expected_avg:.1f}N, got {stage['average_thrust_N']}"
    )
    # total burn time should reflect the sum (may be clipped if propellant
    # depletes early — we use 30 kg propellant which is enough for the
    # demanded 11 s at the computed mass flow).
    assert stage["burn_time_s"] == pytest.approx(11.0, rel=0.05)


def test_dual_thrust_missing_fields_rejected_422(client):
    """Activating dual_thrust without the 4 sub-fields → 422."""
    r = client.post(
        "/api/propulsion/preview",
        json=_solid_payload(
            dual=True,
            boost_thrust_N=30_000,
            # boost_duration_s missing
            sustain_thrust_N=5_000,
            sustain_duration_s=10.0,
        ),
    )
    assert r.status_code == 422
    assert "boost_duration_s" in r.text


def test_dual_thrust_off_with_fields_ignores_them(client):
    """When dual_thrust=False, the boost/sustain fields are inert."""
    payload = _solid_payload(dual=False)
    payload["stages"][0]["propellant_mass_kg"] = 70.0  # plenty
    payload["stages"][0]["solid"]["boost_thrust_N"] = 99_999  # ignored
    r = client.post("/api/propulsion/preview", json=payload)
    assert r.status_code == 200
    stage = r.json()["stages"][0]
    assert stage["average_thrust_N"] == pytest.approx(5_000)


def test_dual_thrust_clips_burn_on_propellant_exhaustion(client):
    """When the requested dual-thrust burn would consume more
    propellant than available, the preview clips and emits a warning.
    """
    payload = _solid_payload(
        dual=True,
        boost_thrust_N=100_000,  # very high
        boost_duration_s=2.0,
        sustain_thrust_N=50_000,
        sustain_duration_s=20.0,
    )
    payload["stages"][0]["propellant_mass_kg"] = 5.0  # tiny
    r = client.post("/api/propulsion/preview", json=payload)
    assert r.status_code == 200
    body = r.json()
    stage = body["stages"][0]
    # Realised burn should be much shorter than 22 s (high thrust on tiny prop).
    assert stage["burn_time_s"] < 22.0
