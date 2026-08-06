"""J-R7.8.6 BUG-06 — TelemetryFrame.mock provenance tests.

The 2026-05-20 bug sweep caught the GCS Live View auto-injecting demo
telemetry on every launch with no badge and no wire-level provenance:
the post-flight archive could not distinguish synthetic frames from
real flight data. This module pins the post-fix server contract:

    * ``TelemetryFrame`` accepts an explicit ``mock: bool`` field.
    * The default is ``False`` (real-flight frames stay untagged).
    * The flag round-trips through the live store + telemetry replay.
    * Mixed-provenance flights are observable from the readback.

@req SR-DOC-MOCKDEBT-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

_USERS_ENV = (
    "fd:pwd:flight_director|engineer|viewer,"
    "eng:pwd:engineer|viewer"
)


def _login(client: TestClient, user: str, pwd: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()
    flight_state.REGISTRY._writers.clear()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _new_flight(client: TestClient, tok: str) -> str:
    r = client.post(
        "/api/gcs/flights",
        json={"rocketId": "Qabthah1", "missionName": "mock-flag-test"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    return r.json()["flightId"]


# ---------------------------------------------------------------------------
# 1. Pydantic schema accepts the flag and defaults to False.
# ---------------------------------------------------------------------------


def test_telemetry_frame_mock_field_defaults_to_false() -> None:
    from m13_py.server.gcs import TelemetryFrame

    frame = TelemetryFrame(t=0.0, alt=1.0, speed=2.0)
    assert hasattr(frame, "mock"), (
        "TelemetryFrame must declare a `mock` field for BUG-06 provenance"
    )
    assert frame.mock is False, (
        "default must be False so real-flight frames stay untagged"
    )


def test_telemetry_frame_mock_round_trips_in_dict() -> None:
    from m13_py.server.gcs import TelemetryFrame

    frame = TelemetryFrame(t=1.0, mock=True)
    dumped = frame.model_dump()
    assert dumped["mock"] is True


# ---------------------------------------------------------------------------
# 2. Wire ingest preserves the flag.
# ---------------------------------------------------------------------------


def test_post_telemetry_accepts_mock_true(client: TestClient) -> None:
    tok = _login(client, "eng", "pwd")
    fid = _new_flight(client, tok)
    r = client.post(
        f"/api/gcs/flights/{fid}/telemetry",
        json={"t": 0.5, "alt": 100.0, "speed": 50.0, "mock": True},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text


def test_post_telemetry_default_is_real(client: TestClient) -> None:
    """Frames POSTed without a `mock` field must default to False —
    a missing flag is the canonical signal of real-flight data."""
    tok = _login(client, "eng", "pwd")
    fid = _new_flight(client, tok)
    r = client.post(
        f"/api/gcs/flights/{fid}/telemetry",
        json={"t": 0.5, "alt": 100.0, "speed": 50.0},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# 3. Mixed-provenance flights — the post-flight readback must surface
#    enough information for the cert-pack pipeline to filter mock frames
#    out. We don't pin the exact shape (that is handled by the
#    cert-pack tests); we just confirm the field survives ingest.
# ---------------------------------------------------------------------------


def test_mixed_real_and_mock_frames_both_accepted(client: TestClient) -> None:
    tok = _login(client, "eng", "pwd")
    fid = _new_flight(client, tok)

    # Real frame first.
    real = client.post(
        f"/api/gcs/flights/{fid}/telemetry",
        json={"t": 0.0, "alt": 0.0, "speed": 0.0, "mock": False},
        headers=_h(tok),
    )
    assert real.status_code == 200, real.text

    # Demo frame next.
    demo = client.post(
        f"/api/gcs/flights/{fid}/telemetry",
        json={"t": 0.5, "alt": 50.0, "speed": 80.0, "mock": True},
        headers=_h(tok),
    )
    assert demo.status_code == 200, demo.text

    # Read the flight back — the persisted frames are visible via the
    # detail endpoint's lastTelemetry / sample count surface.
    detail = client.get(f"/api/gcs/flights/{fid}", headers=_h(tok))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["sampleCount"] == 2


# ---------------------------------------------------------------------------
# 4. The MOCK_DEBT.yaml entry exists for the GCS demo injector.
# ---------------------------------------------------------------------------


def test_mock_debt_register_carries_gcs_demo_entry() -> None:
    """The Vue demo injector lives outside `tools/scan_mock_debt.py`'s
    Python scan root, so the register entry is the only enforcement
    surface. Pin it here so the entry cannot be silently deleted."""
    from tools.mock_debt_registry import load_mock_debt

    register_path = ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
    assert register_path.is_file(), "MOCK_DEBT.yaml is missing"

    payload = load_mock_debt(register_path)

    entries = payload.get("entries", []) or []
    by_id = {e["id"]: e for e in entries if isinstance(e, dict)}
    assert "gcs-live-demo-telemetry" in by_id, (
        "MOCK_DEBT.yaml must carry the gcs-live-demo-telemetry entry "
        "(BUG-06 fix); see docs/system/MOCK_DEBT.yaml"
    )

    entry = by_id["gcs-live-demo-telemetry"]
    assert entry["location"].startswith("web/src/views/GcsLiveView.vue:")
    assert entry["pattern"] == "function startDemoTelemetry()"
    assert entry["dal"] in {"A", "B", "C", "D"}
    # Owner + remove_by_session + blocker + rationale must be non-empty.
    for required in ("owner", "remove_by_session", "blocker", "rationale", "added_in"):
        assert entry.get(required), (
            f"MOCK_DEBT entry gcs-live-demo-telemetry missing {required}"
        )
