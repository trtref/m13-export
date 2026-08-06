#!/usr/bin/env python3
"""Phase 9 (J-CTRL-SDRE) — closed-loop stability regression for the SDRE autopilot.

The three-loop autopilot that motivated Rule #104 enters a limit-cycle on the
ballistic→PN handoff for Qabthah1: body rates explode (~42 rad/s), the vehicle
departs and exceeds the 12.8 g qualification threshold. This suite proves that
the SDRE controller flies the *same* airframe stably end-to-end through the real
``/api/runs`` closed-loop path (Rule #5 vertical slice — no mocks).

Acceptance (Rule #17 / Rule #38 — honest metrics only):
  * run completes the full flight without departure,
  * every attitude/rate/position sample stays finite (Rule #13 fail-loud would
    surface NaN — here we assert its absence),
  * body rates stay bounded far below the departure envelope (no limit-cycle),
  * fin deflections stay bounded (no saturation thrash),
  * SDRE actually moves the fins vs a passthrough baseline (Rule #1 — a real
    autopilot, not vaporware),
  * the run is bit-for-bit deterministic (Rule #20).

@req SR-CTL-SDRE-003 (SdreController is a runnable AutopilotBackend)
@req SR-CTL-SDRE-004 (deterministic closed-loop trajectory)
@req Rule #104 (SDRE flies Qabthah1 where three-loop departs)
"""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402

# Departure envelope: the three-loop limit-cycle that motivated Rule #104 hit
# ~42 rad/s. A stable SDRE run must stay an order of magnitude below that.
_DEPARTURE_RATE_RAD_S = 5.0
# Fin authority saturation ceiling (rad). Bounded, non-thrashing deflections.
_FIN_SATURATION_RAD = math.radians(30.0)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client, **fields):
    """POST /api/runs for Qabthah1 with a 75° off-vertical launch so gravity
    induces a real pitch error to exercise the autopilot."""
    payload = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.02,
        "launch_pitch_deg": 75.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 30.0,
        "stop_on_ground_impact": False,
        **fields,
    }
    r = client.post("/api/runs", json=payload)
    return r


def _sdre(client, **fields):
    return _run(
        client,
        navigation_backend="ekf15",
        guidance_backend="passthrough",
        control_backend="sdre",
        allocation_backend="fins",
        **fields,
    )


def _passthrough(client, **fields):
    return _run(
        client,
        navigation_backend="truth",
        guidance_backend="passthrough",
        control_backend="passthrough",
        allocation_backend="ballistic-passthrough",
        **fields,
    )


# ---------------------------------------------------------------------------
# 1. Qabthah1 flies stable with SDRE — no departure, no NaN, no limit-cycle.
# ---------------------------------------------------------------------------
def test_sdre_qabthah1_flies_stable(client):
    r = _sdre(client)
    assert r.status_code == 200, r.text
    d = r.json()

    # Completes a full flight without a departure.
    assert d["steps"] > 100
    assert d["final_time"] > 10.0
    assert d["max_altitude"] > 0.0

    max_rate = 0.0
    nonfinite = 0
    for h in d["history"]:
        for v in h["omega_body"]:
            if not math.isfinite(v):
                nonfinite += 1
            max_rate = max(max_rate, abs(v))
        for v in h["quat"]:
            if not math.isfinite(v):
                nonfinite += 1
        for v in h["pos_ned"]:
            if not math.isfinite(v):
                nonfinite += 1

    assert nonfinite == 0, "SDRE closed-loop produced non-finite state (departure)"
    assert max_rate < _DEPARTURE_RATE_RAD_S, (
        f"body rate {max_rate:.3f} rad/s exceeds departure envelope "
        f"{_DEPARTURE_RATE_RAD_S} rad/s — limit-cycle (Rule #104 regression)"
    )


# ---------------------------------------------------------------------------
# 2. Fin deflections stay bounded — no saturation thrash.
# ---------------------------------------------------------------------------
def test_sdre_fin_deflections_bounded(client):
    d = _sdre(client).json()
    max_fin = max(
        abs(x) for h in d["history"] for x in h["fin_deflections"]
    )
    assert max_fin < _FIN_SATURATION_RAD, (
        f"max fin deflection {math.degrees(max_fin):.1f}° saturates the "
        "actuator — limit-cycle thrash"
    )


# ---------------------------------------------------------------------------
# 3. SDRE actually actuates the fins vs passthrough (Rule #1 — not vaporware).
# ---------------------------------------------------------------------------
def test_sdre_actuates_fins_vs_passthrough(client):
    sd = _sdre(client).json()
    pt = _passthrough(client).json()
    assert sd["steps"] == pt["steps"]
    differences = sum(
        1
        for a, b in zip(sd["history"], pt["history"])
        if a["fin_deflections"] != b["fin_deflections"]
    )
    assert differences > 0, (
        "SDRE produced byte-identical fins to passthrough → controller not "
        "wired into the closed-loop runner (Rule #1 violation)."
    )


# ---------------------------------------------------------------------------
# 4. Deterministic — identical inputs yield bit-identical history (Rule #20).
# ---------------------------------------------------------------------------
def test_sdre_closed_loop_deterministic(client):
    a = _sdre(client).json()
    b = _sdre(client).json()
    assert a["history"] == b["history"], (
        "SDRE closed-loop trajectory is not reproducible (Rule #20)."
    )
