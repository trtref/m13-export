"""J-AUH Phase 1 — role-floor matrix for /api/calibration/* endpoints.

Closes HARDWARE_STAGE6_AUDIT §39 ("anyone on LAN can flash CAL"). The three
calibration endpoints had zero `require_role` calls.

Role floors (with `operator` as the explicit superuser):
  * /start  → engineer        (opens a session; benign)
  * /finish → operator        (signs + finalises payload)
  * /flash  → flight_director (writes to silicon flash; highest risk)

For each endpoint, three rows:
  * no bearer token            → 401
  * authenticated, wrong role  → 403
  * authenticated, role floor  → NOT 401/403 (auth passed; downstream may
                                 200 / 404 / 422 depending on session state)

@req SR-CAL-001
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_CAL_AUTH_USERS = (
    "viewer1:vpw:viewer,"
    "eng1:epw:engineer,"
    "op1:opw:operator,"
    "fd1:fpw:flight_director"
)
os.environ.setdefault("JIHAD_USERS", _CAL_AUTH_USERS)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: E402
    Ed25519PrivateKey,
)

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.calibration_flash import _CAL_SESSIONS  # noqa: E402


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    seed = b"\x42" * 32
    key = Ed25519PrivateKey.from_private_bytes(seed)
    public_key = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    public_path = tmp_path / "calibration_public_ed25519.hex"
    public_path.write_text(public_key.hex(), encoding="ascii")
    monkeypatch.setenv(
        "JIHAD_CALIBRATION_SIGNING_KEY", base64.b64encode(seed).decode("ascii")
    )
    monkeypatch.setenv("JIHAD_CALIBRATION_PUBLIC_KEY_FILE", str(public_path))
    monkeypatch.setenv("JIHAD_USERS", _CAL_AUTH_USERS)
    audit._reset_for_tests()
    _CAL_SESSIONS.clear()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _tok(c: TestClient, user: str, pw: str) -> str:
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


_START = {
    "flightId": "flight-auth-check",
    "boardId": "micoair-h743",
    "method": "dfu",
    "operatorId": "cal-tech",
}
_FINISH = {
    "flightId": "flight-auth-check",
    "sessionId": "CAL-nonexistent",
    "completedSteps": [],
}
_FLASH = {
    "boardId": "micoair-h743",
    "method": "dfu",
    "operatorId": "cal-tech",
    "gyroBiasRadS": [0.0, 0.0, 0.0],
    "accelBiasMS2": [0.0, 0.0, 0.0],
    "accelScale": [1.0, 1.0, 1.0],
    "imuTempC": 22.5,
    "magHardIronUt": [0.0, 0.0, 0.0],
    "magSoftIron": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
    "baroOffsetPa": 0.0,
    "pitotZeroPa": 0.0,
    "calibratedAtUnixS": 1781000000,
}

# (name, url, body, sufficient_user, sufficient_pw, insufficient_user, insufficient_pw)
_MATRIX = [
    ("start", "/api/calibration/start", _START, "eng1", "epw", "viewer1", "vpw"),
    ("finish", "/api/calibration/finish", _FINISH, "op1", "opw", "eng1", "epw"),
    ("flash", "/api/calibration/flash", _FLASH, "fd1", "fpw", "eng1", "epw"),
]


@pytest.mark.parametrize(
    "name,url,body,suf_u,suf_p,insf_u,insf_p", _MATRIX, ids=[r[0] for r in _MATRIX]
)
def test_calibration_endpoint_requires_token(
    client, name, url, body, suf_u, suf_p, insf_u, insf_p
) -> None:
    r = client.post(url, json=body)
    assert r.status_code == 401, f"{name}: anonymous must 401, got {r.status_code}"


@pytest.mark.parametrize(
    "name,url,body,suf_u,suf_p,insf_u,insf_p", _MATRIX, ids=[r[0] for r in _MATRIX]
)
def test_calibration_endpoint_rejects_insufficient_role(
    client, name, url, body, suf_u, suf_p, insf_u, insf_p
) -> None:
    t = _tok(client, insf_u, insf_p)
    r = client.post(url, json=body, headers=_h(t))
    assert r.status_code == 403, (
        f"{name}: {insf_u} must 403, got {r.status_code}: {r.text}"
    )


@pytest.mark.parametrize(
    "name,url,body,suf_u,suf_p,insf_u,insf_p", _MATRIX, ids=[r[0] for r in _MATRIX]
)
def test_calibration_endpoint_allows_sufficient_role(
    client, name, url, body, suf_u, suf_p, insf_u, insf_p
) -> None:
    t = _tok(client, suf_u, suf_p)
    r = client.post(url, json=body, headers=_h(t))
    assert r.status_code not in (401, 403), (
        f"{name}: {suf_u} (role floor) must pass auth, got {r.status_code}: {r.text}"
    )


@pytest.mark.parametrize(
    "name,url,body",
    [(row[0], row[1], row[2]) for row in _MATRIX],
    ids=[row[0] for row in _MATRIX],
)
def test_operator_superuser_passes_every_calibration_role_gate(
    client: TestClient,
    name: str,
    url: str,
    body: dict,
) -> None:
    token = _tok(client, "op1", "opw")
    response = client.post(url, json=body, headers=_h(token))
    assert response.status_code not in (401, 403), (
        f"{name}: operator is the superuser, got {response.status_code}: "
        f"{response.text}"
    )
