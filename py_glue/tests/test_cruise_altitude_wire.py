#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-CRUISE-ALT — Stage 3.3 cruise altitude-hold wire-up (Rule #16 + #14 + #13).

The cruise hold fields existed end-to-end on the Python side
(``schemas.GuidanceParams.{cruise_altitude_m, sea_skim_altitude_m}`` +
``gnc_factories._make_cruise_config`` → ``CruiseConfig``) but no UI authored
them, so altitude-hold was an orphan runtime-reach gap. This wire-level test
proves the run wire ACCEPTS the field (no 422 under ``extra="forbid"`` — Rule
#14) and the factory CONSUMES it into ``CruiseConfig`` (Rule #16). A deliberate
out-of-envelope value is REJECTED (Rule #13/#32 — the field is validated, not
silently swallowed).

Uses the EXISTING prebuilt pybind (no rebuild) via the FastAPI TestClient,
mirroring ``test_air_launch_glide_cruise.py::_air_run``.
"""
from __future__ import annotations

import math
from typing import Optional

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server.gnc_factories import _make_cruise_config
from m13_py.server.schemas import GuidanceParams


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _cruise_run(
    client: TestClient,
    *,
    cruise_alt: Optional[float] = None,
    sea_skim: Optional[float] = None,
):
    """POST an air-launched cruise run with the optional altitude-hold knobs.

    Mirrors ``test_air_launch_glide_cruise.py`` — anti-ship cruise airframe,
    cruise coast leg + PN terminal, toward a target. ``guidance_params`` carries
    the cruise altitude-hold the Stage 3.3 panel authors.
    """
    gp: dict = {}
    if cruise_alt is not None:
        gp["cruise_altitude_m"] = cruise_alt
    if sea_skim is not None:
        gp["sea_skim_altitude_m"] = sea_skim
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "dt": 0.05,
            "duration": 12.0,
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 220.0,
                "carrier_pitch_deg": 0.0,
            },
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "allocation_backend": "fins",
            # Migration of the legacy per-phase schedule:
            # coast   -> cruise until flight-phase terminal (11),
            # terminal -> pn for the remainder of flight.
            "guidance_program": [
                {"law_id": "cruise", "guard": "flight_phase_reached", "guard_value": 11},
                {"law_id": "pn", "guard": "manual"},
            ],
            "guidance_params": gp or None,
            "target_pose": {"position_ned": [60000.0, 0.0, -50.0]},
            "stop_on_ground_impact": True,
            "history_min_dt": 1.0,
        },
    )


# --------------------------------------------------------------------------- #
# 1. Wire accepts the field (Rule #14 — extra="forbid" parity) + run completes
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_cruise_altitude_field_accepted_by_wire(client: TestClient) -> None:
    """guidance_params.cruise_altitude_m is accepted (200, NOT 422) and the run
    completes — proving the orphan field reaches a live /api/runs end to end."""
    r = _cruise_run(client, cruise_alt=1500.0)
    assert r.status_code == 200, r.text
    hist = r.json().get("history") or []
    assert hist, "cruise run produced no history"


@pytest.mark.essential
def test_sea_skim_altitude_field_accepted_by_wire(client: TestClient) -> None:
    """sea_skim_altitude_m (the anti-ship low-band override) is accepted too."""
    r = _cruise_run(client, cruise_alt=1500.0, sea_skim=50.0)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "cruise run produced no history"


def test_cruise_altitude_baseline_still_runs(client: TestClient) -> None:
    """Bit-exact legacy: a cruise run WITHOUT the hold (null guidance_params)
    still completes — the new field is purely additive."""
    r = _cruise_run(client)
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- #
# 2. Out-of-envelope is REJECTED, not silently swallowed (Rule #13 + #32)
# --------------------------------------------------------------------------- #
def test_cruise_altitude_out_of_range_rejected(client: TestClient) -> None:
    """cruise_altitude_m above the schema envelope (le=30000) → 422, not a
    silent clamp — the wire validates the operator's value (Rule #13)."""
    r = _cruise_run(client, cruise_alt=99999.0)
    assert r.status_code == 422, r.text


def test_sea_skim_altitude_out_of_range_rejected(client: TestClient) -> None:
    """sea_skim_altitude_m above the schema envelope (le=5000) → 422."""
    r = _cruise_run(client, cruise_alt=1500.0, sea_skim=99999.0)
    assert r.status_code == 422, r.text


# --------------------------------------------------------------------------- #
# 3. Factory CONSUMES the field into CruiseConfig (Rule #16 — deterministic)
# --------------------------------------------------------------------------- #
def test_make_cruise_config_consumes_altitude_fields() -> None:
    """_make_cruise_config maps GuidanceParams.{cruise_altitude_m,
    sea_skim_altitude_m} onto the C++ CruiseConfig — the consumption proof that
    the accepted wire field actually changes the law's configuration."""
    cfg = _make_cruise_config(
        GuidanceParams(cruise_altitude_m=1500.0, sea_skim_altitude_m=50.0)
    )
    assert math.isclose(cfg.cruise_altitude_m, 1500.0)
    assert math.isclose(cfg.sea_skim_altitude_m, 50.0)


def test_make_cruise_config_defaults_when_unset() -> None:
    """No params ⇒ the C++ CruiseConfig defaults survive (bit-exact legacy:
    the law holds the altitude captured at guidance handoff)."""
    default = m13_py.gnc.CruiseConfig()
    cfg = _make_cruise_config(None)
    assert math.isclose(cfg.cruise_altitude_m, default.cruise_altitude_m)
    assert math.isclose(cfg.sea_skim_altitude_m, default.sea_skim_altitude_m)
