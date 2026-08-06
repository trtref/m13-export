"""End-to-end tests for the R3.x variable-wind + g-load envelope toggles.

These exercise the last two Rule #1 violations in the wizard ↔ engine
contract:

  * ``RunRequest.wind_profile`` — altitude-vs-wind table the engine
    interpolates onto its atmosphere grid.
  * ``RunRequest.g_load_max``   — body-frame |a| / g_earth ceiling that
    reports a strict violation without stopping the run.

Both default to legacy bit-exact paths so unaware callers are unaffected.

@req SR-AER-WIND-001 SR-CONS-GLOAD-001
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from fastapi.testclient import TestClient

from m13_py.server import create_app


def _request(**overrides) -> dict:
    """A short, repeatable RunRequest body for the tests."""
    body = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": False,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 0.0,
    }
    body.update(overrides)
    return body


# ===========================================================================
# Variable wind profile
# ===========================================================================
def test_legacy_run_returns_no_wind_block() -> None:
    """Without ``wind_profile`` the response's ``wind`` field stays None."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request())
    assert r.status_code == 200, r.text
    assert r.json()["wind"] is None


def test_wind_profile_populates_wind_block() -> None:
    """Supplying a non-empty profile returns a populated WindReport."""
    client = TestClient(create_app())
    body = _request(
        duration=2.0,
        wind_profile=[
            {"altitude_m": 0.0, "north_m_s": 5.0, "east_m_s": 0.0, "down_m_s": 0.0},
            {"altitude_m": 1000.0, "north_m_s": 30.0, "east_m_s": 0.0, "down_m_s": 0.0},
            {"altitude_m": 5000.0, "north_m_s": 50.0, "east_m_s": 0.0, "down_m_s": 0.0},
        ],
    )
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    wind = r.json()["wind"]
    assert wind is not None
    assert wind["nodes_supplied"] == 3
    # Profile is "active" once the engine sees a non-zero atmosphere wind.
    # The rocket starts at z=0; the very first tick picks up 5 m/s.
    assert wind["profile_active"] is True
    assert wind["max_wind_speed_m_s"] >= 4.0  # ~5 at SL, slack for FP


def test_wind_profile_changes_trajectory() -> None:
    """Two runs — one with wind, one without — must land on different
    NED positions over a 2 s flight.
    """
    client = TestClient(create_app())
    base = _request(duration=2.0, initial_speed_m_s=200.0)
    r_no = client.post("/api/runs", json=base).json()

    r_yes = client.post(
        "/api/runs",
        json={
            **base,
            "wind_profile": [
                {"altitude_m": 0.0, "north_m_s": 30.0, "east_m_s": 0.0, "down_m_s": 0.0},
                {"altitude_m": 5000.0, "north_m_s": 30.0, "east_m_s": 0.0, "down_m_s": 0.0},
            ],
        },
    ).json()

    p_no = r_no["history"][-1]["pos_ned"]
    p_yes = r_yes["history"][-1]["pos_ned"]
    # NED-N component must shift by > 1 cm over the 2 s flight.
    assert abs(p_yes[0] - p_no[0]) > 1e-2, (
        f"wind profile failed to bend trajectory: Δx = "
        f"{abs(p_yes[0] - p_no[0])} m"
    )


def test_empty_wind_profile_is_legacy() -> None:
    """An empty list is treated like None — no wind block emitted."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(wind_profile=[]))
    assert r.status_code == 200, r.text
    assert r.json()["wind"] is None


def test_wind_node_validation() -> None:
    """A wind node with ``altitude_m`` out of range gets rejected (422)."""
    client = TestClient(create_app())
    body = _request(
        wind_profile=[
            {
                "altitude_m": 999_999_999.0,  # well over the 60 km bound
                "north_m_s": 0.0,
                "east_m_s": 0.0,
                "down_m_s": 0.0,
            }
        ],
    )
    r = client.post("/api/runs", json=body)
    assert r.status_code == 422


def test_wind_profile_node_count_cap() -> None:
    """R7.PAGE27-WIND-MAXLEN (Rule #31 finding #3) — wind_profile is capped at
    64 nodes (RunRequest.wind_profile max_length, mirrored by the Vue
    WIND_MAX_LAYERS addLayer cap). Exactly 64 is accepted; 65 is rejected at
    the wire (422) rather than silently resampled."""
    client = TestClient(create_app())

    def _nodes(n: int) -> list[dict]:
        # Ascending altitudes, all within the [0, 60000] m WindProfileNode
        # bound (64 × 900 = 56.7 km; 65 × 900 = 57.6 km — count is the only
        # thing under test).
        return [
            {"altitude_m": float(i * 900), "north_m_s": 0.0,
             "east_m_s": 0.0, "down_m_s": 0.0}
            for i in range(n)
        ]

    r_ok = client.post(
        "/api/runs", json=_request(duration=0.5, wind_profile=_nodes(64)),
    )
    assert r_ok.status_code == 200, r_ok.text

    r_too_many = client.post("/api/runs", json=_request(wind_profile=_nodes(65)))
    assert r_too_many.status_code == 422


# ===========================================================================
# G-load envelope
# ===========================================================================
def test_g_load_block_always_present() -> None:
    """``g_load`` is populated on every run (peak is informative even
    when the envelope check is disabled)."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["g_load"] is not None
    assert body["g_load"]["violated"] is False
    assert body["g_load"]["g_load_max_configured"] == 0.0
    assert body["g_load"]["peak_g_load"] >= 0.0


def test_g_load_zero_envelope_does_not_violate() -> None:
    """``g_load_max == 0`` disables the check — full duration runs."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(duration=2.0, g_load_max=0.0))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["g_load"]["violated"] is False
    # final_time should land within one dt of the requested duration
    assert body["final_time"] >= 1.99


def test_g_load_high_envelope_does_not_violate() -> None:
    """A 200 g envelope is unreachable for the test rocket — no violation."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(duration=2.0, g_load_max=200.0))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["g_load"]["violated"] is False
    assert body["g_load"]["g_load_max_configured"] == 200.0
    # We still observe a peak (>0) — just nothing close to the ceiling.
    assert body["g_load"]["peak_g_load"] > 0.0


def test_g_load_low_envelope_reports_violation_without_stopping() -> None:
    """A 0.1 g envelope is unreachable for any rocket under thrust —
    the run must report a violation within the first few ticks."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(duration=5.0, g_load_max=0.1))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["g_load"]["violated"] is True
    # Envelope evaluation has no in-flight command authority.
    assert body["final_time"] >= 4.99
    assert body["g_load"]["peak_g_load"] > 0.1


def test_g_load_max_validation() -> None:
    """``g_load_max`` over the 200 g cap rejects with 422."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(g_load_max=1e6))
    assert r.status_code == 422


# ===========================================================================
# Combined — both knobs at once must compose cleanly.
# ===========================================================================
def test_wind_and_g_load_compose() -> None:
    """A run with both knobs ON must surface both reports independently."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(
            duration=1.5,
            wind_profile=[
                {"altitude_m": 0.0, "north_m_s": 10.0, "east_m_s": 0.0, "down_m_s": 0.0},
                {"altitude_m": 1000.0, "north_m_s": 25.0, "east_m_s": 0.0, "down_m_s": 0.0},
            ],
            g_load_max=150.0,  # high enough not to report a violation, within 200 cap
        ),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["wind"] is not None
    assert body["wind"]["nodes_supplied"] == 2
    assert body["g_load"] is not None
    assert body["g_load"]["g_load_max_configured"] == 150.0
    assert body["g_load"]["violated"] is False
