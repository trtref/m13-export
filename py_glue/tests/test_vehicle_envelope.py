"""R9.1.4 — Vehicle envelope dataclass + endpoint tests.
@req SR-ENVELOPE-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS = "operator:operator:engineer|approver|viewer"
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.vehicle_envelope import (  # noqa: E402
    VehicleEnvelope,
    get_envelope,
    _ENVELOPES,
    _DEFAULT,
)


@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield  # type: ignore[misc]


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": "operator", "password": "operator"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ── Unit tests ────────────────────────────────────────────────────


def test_default_envelope_has_sane_values() -> None:
    env = VehicleEnvelope()
    assert env.q_max_pa > 0
    assert env.g_max > 0
    assert env.mach_max > 0
    assert env.pitch_dev_max_deg > 0
    assert env.alt_max_m > 0
    assert env.speed_max_mps > 0


def test_tactical_envelope_q_max() -> None:
    env = _ENVELOPES["tactical"]
    assert env.q_max_pa == 80_000


# test_sounding_envelope_lower_g REMOVED J-R7.7.5.23 (sounding envelope removed).


def test_glide_envelope_higher_mach() -> None:
    env = _ENVELOPES["glide"]
    assert env.mach_max == 6.0


def test_get_envelope_falls_back_to_default() -> None:
    env = get_envelope("xyz_unknown_rocket_123")
    assert env.q_max_pa == _DEFAULT.q_max_pa
    assert env.g_max == _DEFAULT.g_max


def test_to_dict_uses_camelcase() -> None:
    d = VehicleEnvelope().to_dict()
    expected_keys = {"qMaxPa", "gMax", "machMax", "pitchDevMaxDeg", "altMaxM", "speedMaxMps"}
    assert set(d.keys()) == expected_keys


# test_get_envelope_sounding_match REMOVED J-R7.7.5.23 (sounding envelope out of scope).


def test_get_envelope_glide_match() -> None:
    env = get_envelope("hypersonic_glide_vehicle")
    assert env.mach_max == 6.0
    assert env.g_max == 8


# ── Endpoint tests ────────────────────────────────────────────────


def test_endpoint_returns_envelope(client: TestClient) -> None:
    tok = _login(client)
    r = client.get(
        "/api/rockets/single_stage_tactical/envelope",
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rocket_id"] == "single_stage_tactical"
    assert body["family"] == "tactical"
    assert body["envelope"]["qMaxPa"] == 80_000


def test_endpoint_unknown_rocket_returns_default(client: TestClient) -> None:
    tok = _login(client)
    r = client.get(
        "/api/rockets/xyz123/envelope",
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rocket_id"] == "xyz123"
    assert body["family"] == "tactical"
    assert body["envelope"]["qMaxPa"] == _DEFAULT.q_max_pa


# test_endpoint_sounding_family REMOVED J-R7.7.5.23 (sounding envelope removed).


def test_endpoint_glide_family(client: TestClient) -> None:
    tok = _login(client)
    r = client.get(
        "/api/rockets/glide_test/envelope",
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["family"] == "glide"
    assert body["envelope"]["machMax"] == 6.0
