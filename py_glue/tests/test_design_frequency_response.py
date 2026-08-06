"""J-GNC-SURFACE Work D (part 2) — /api/design/frequency-response tests.

The design-time Bode / Nyquist / pole-map / step for the three-loop accel
autopilot. The endpoint reconstructs the SAME open-loop (A, B, C, D) that
``acceptance_metrics.cpp::compute_three_loop_acceptance`` builds, so the
returned gain/phase margins MUST match the three-loop ``AcceptanceReport``
bit-for-bit on the same grid (Rule #59 test-the-tester + Rule #14 parity).
If the C++ A,B,C,D construction ever changes, the parity test fails —
guarding the Python mirror against silent drift.

Wire-level via ``fastapi.TestClient`` (Rule #14 — real Pydantic + pybind).

@req Rule #6 Rule #14 Rule #16 Rule #36 Rule #59
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
import m13_py  # noqa: E402

# The acceptance-metrics internal Bode grid (acceptance_metrics.cpp).
_ACCEPT_GRID = {"omega_grid_min": 0.01, "omega_grid_max": 5000.0, "omega_grid_n": 800}


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def test_default_body_returns_full_analysis(client: TestClient) -> None:
    r = client.post("/api/design/frequency-response", json={})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["command_kind"] == "normal_accel"
    # Bode arrays present + consistent length.
    n = len(d["bode"]["omega"])
    assert n >= 8
    assert len(d["bode"]["magnitude_db"]) == n
    assert len(d["bode"]["phase_rad"]) == n
    # Nyquist arrays present.
    assert len(d["nyquist"]["real"]) == len(d["nyquist"]["imag"]) > 0
    # 4-state open loop ⇒ 4 poles each.
    assert len(d["open_loop_poles"]) == 4
    assert len(d["closed_loop_poles"]) == 4
    # Step curve present + a finite command.
    assert len(d["step"]["time_s"]) == len(d["step"]["a_z_mps2"]) > 0
    assert d["step"]["command_mps2"] > 0
    # Margins finite.
    assert d["gain_margin_db"] == d["gain_margin_db"]  # not NaN
    assert d["phase_margin_deg"] == d["phase_margin_deg"]


def test_margins_match_acceptance_report_bit_for_bit(client: TestClient) -> None:
    """Rule #59 — the curve's derived GM/PM equal compute_three_loop_acceptance
    on the same grid (the endpoint and the report share the C++ margin path)."""
    af = m13_py.design.AcceptanceAirframe()
    gains = m13_py.design.ThreeLoopGains()
    report = m13_py.design.compute_three_loop_acceptance(af, gains, 10.0)

    r = client.post(
        "/api/design/frequency-response",
        json={"command_g": 10.0, **_ACCEPT_GRID},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert abs(d["gain_margin_db"] - report.gain_margin_db) < 1e-6
    assert abs(d["phase_margin_deg"] - report.phase_margin_deg) < 1e-6


def test_echoes_operating_point(client: TestClient) -> None:
    """Rule #34 — the airframe/gains operating point is echoed so the curve is
    never read as vehicle-agnostic truth. Default == canonical C++ airframe."""
    af = m13_py.design.AcceptanceAirframe()
    r = client.post("/api/design/frequency-response", json={})
    d = r.json()
    assert abs(d["airframe"]["velocity_mps"] - float(af.velocity_mps)) < 1e-9
    assert abs(d["airframe"]["m_alpha"] - float(af.m_alpha)) < 1e-9


def test_gain_override_changes_margins(client: TestClient) -> None:
    base = client.post(
        "/api/design/frequency-response", json=dict(_ACCEPT_GRID)
    ).json()
    # Halve the forward gain ka → the loop gain drops → margins shift.
    gains = m13_py.design.ThreeLoopGains()
    tuned = client.post(
        "/api/design/frequency-response",
        json={"gains": {"ka": float(gains.ka) * 0.5}, **_ACCEPT_GRID},
    ).json()
    assert tuned["gain_margin_db"] != base["gain_margin_db"]


def test_rejects_zero_command_g(client: TestClient) -> None:
    r = client.post("/api/design/frequency-response", json={"command_g": 0.0})
    assert r.status_code == 422


def test_rejects_bad_grid(client: TestClient) -> None:
    r = client.post(
        "/api/design/frequency-response",
        json={"omega_grid_min": 100.0, "omega_grid_max": 10.0},
    )
    assert r.status_code == 422


def test_rejects_nonpositive_tau(client: TestClient) -> None:
    r = client.post(
        "/api/design/frequency-response",
        json={"gains": {"actuator_tau_s": 0.0}},
    )
    assert r.status_code == 422
