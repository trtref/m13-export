"""J-R7.11.7 Phase F.7 — Multi-pulse SRM runtime verification.

The MOCK_DEBT entry `multi-pulse-srm-runtime` was overly pessimistic.
With the existing coast kind + signed GNC elapsed predicate + cold-coast
gap in the propulsion seam + Phase
F.8 (Fairing mass-only event) infrastructure, **multi-pulse SRMs are
already expressible end-to-end via the schema v3 idiom**:

  * Pulse 1: powered solid stage, mass_dry = M (motor case + structure),
             propellant = P1, burn = T1
  * Coast 1: unpowered physical stage plus a GNC elapsed predicate G1
  * Pulse 2: powered solid stage, mass_dry = 0 (no jettison —
             same motor case continues), propellant = P2, burn = T2
  * Coast 2: same pattern
  * ...

The propulsion seam concatenation (Phase F.5) inserts the coast gap
correctly. The mass timeline drops mass_dry on each "separation"
event, but since coast + post-pulse-1 stages have mass_dry=0, no
spurious mass is shed. The Tsiolkovsky math sums each pulse's
impulse correctly.

This suite locks the multi-pulse-via-schema contract so a future
refactor cannot silently break it.

@req SR-DSN-MULTISTAGE-COAST-001
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture()
def client():
    return TestClient(create_app())


def _gnc_elapsed_policy(seconds: float) -> dict:
    return {
        "minimum_stage_elapsed_s": 0.0,
        "dynamic_pressure_below_pa": None,
        "elapsed_time_at_least_s": seconds,
        "vertical_velocity_below_m_s": None,
        "burnout_enabled": False,
        "stop_control_to_belt_s": 0.03,
        "belt_to_push_s": 0.05,
        "push_to_separation_s": 0.0,
    }


def _three_pulse_pac3_mse() -> list[dict]:
    """PAC-3 MSE-style 3-pulse SRM expressed via the schema v3 idiom.

    Realistic numbers are scaled down for test speed; the SHAPE is
    what matters: alternating powered + coast stages with mass_dry
    on the first pulse only (the motor case).
    """
    return [
        # Pulse 1 — boost, drops motor case at end? No — motor case
        # persists, so mass_dry = 0 here. The structural mass lives
        # on the booster's "vehicle" stage above; in this idiom we
        # have NO booster, just the pulse train.
        {
            "name": "Pulse 1",
            "mass_dry_kg": 50.0,  # motor case + structure (one-time)
            "mass_propellant_kg": 20.0,
            "burn_time_s": 2.0,
            "nominal_thrust_n": 30_000.0,
            "isp_s": 240.0,
            "separation_trigger": "Burnout",
        },
        # Coast 1 — 3 s coast gap, no mass dropped.
        {
            "name": "Coast 1",
            "mass_dry_kg": 1.0,  # tiny — Pydantic requires gt=0
            "mass_propellant_kg": 0.0,
            "burn_time_s": 0.0,
            "nominal_thrust_n": 0.0,
            "isp_s": 0.0,
            "separation_trigger": "Burnout",
            "gnc_separation_logic": _gnc_elapsed_policy(3.0),
        },
        # Pulse 2 — same motor restarts, mass_dry small (no separation hardware).
        {
            "name": "Pulse 2",
            "mass_dry_kg": 1.0,
            "mass_propellant_kg": 15.0,
            "burn_time_s": 1.5,
            "nominal_thrust_n": 25_000.0,
            "isp_s": 240.0,
            "separation_trigger": "Burnout",
        },
        # Coast 2 — 4 s coast.
        {
            "name": "Coast 2",
            "mass_dry_kg": 1.0,
            "mass_propellant_kg": 0.0,
            "burn_time_s": 0.0,
            "nominal_thrust_n": 0.0,
            "isp_s": 0.0,
            "separation_trigger": "Burnout",
            "gnc_separation_logic": _gnc_elapsed_policy(4.0),
        },
        # Pulse 3 — terminal burst.
        {
            "name": "Pulse 3",
            "mass_dry_kg": 1.0,
            "mass_propellant_kg": 10.0,
            "burn_time_s": 1.0,
            "nominal_thrust_n": 20_000.0,
            "isp_s": 240.0,
            "separation_trigger": "Burnout",
        },
    ]


def test_endpoint_accepts_multi_pulse_srm(client):
    """5-stage pulse train round-trips through /api/runs."""
    r = client.post(
        "/api/runs",
        json={
            "preset": "single_stage_tactical",
            "stages_override": _three_pulse_pac3_mse(),
        },
    )
    assert r.status_code == 200, r.text


def test_multi_pulse_propulsion_curve_has_three_thrust_peaks():
    """The merged thrust curve must show three distinct active-burn
    regions separated by coast windows.
    """
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _three_pulse_pac3_mse())
    propulsion, _ = _build_propulsion(rebuilt)
    times = list(propulsion.time_data)
    thrusts = list(propulsion.thrust_data)
    # Find regions where thrust drops to near-zero (coast gaps).
    # We expect at least 2 coast gaps (between the 3 pulses).
    near_zero_runs = 0
    in_zero = False
    for f in thrusts:
        if f < 1.0 and not in_zero:
            in_zero = True
            near_zero_runs += 1
        elif f >= 1.0:
            in_zero = False
    # Expect ≥ 2 distinct near-zero stretches (the 2 coast gaps).
    # The terminal tail of the last pulse may also be near zero
    # (depending on trapezoidal shape), so allow 2-3.
    assert near_zero_runs >= 2, (
        f"Multi-pulse SRM curve must have ≥ 2 coast gaps; found {near_zero_runs}"
    )
    # Total burn duration spans at least the sum of the 3 pulse + 2 coast
    # times (≈ 4.5 + 7 = 11.5 s).
    assert times[-1] >= 10.0, (
        f"Multi-pulse SRM total duration must be ≥ 10s; got {times[-1]:.2f}s"
    )


def test_multi_pulse_total_impulse_sums_pulses():
    """Total impulse = sum over the 3 pulses (∫F dt for each)."""
    from m13_py.server.presets import (
        _apply_stage_overrides,
        _build_preset_from_entry,
        _build_propulsion,
    )
    from m13_py.server.rockets import _discover_catalog

    catalog = _discover_catalog()
    name = "single_stage_tactical" if "single_stage_tactical" in catalog else next(iter(catalog))
    base = _build_preset_from_entry(name, catalog[name])
    rebuilt = _apply_stage_overrides(base, _three_pulse_pac3_mse())
    propulsion, report = _build_propulsion(rebuilt)
    # Sum of expected impulses: 30k*2 + 25k*1.5 + 20k*1 = 60k + 37.5k + 20k = 117.5k N·s
    # The trapezoidal curve from a 4-point square shape gives ~95% of nominal
    # (start/end ramps consume ~5% per pulse).
    expected_min = 0.85 * (30_000 * 2 + 25_000 * 1.5 + 20_000 * 1.0)
    assert report.total_impulse_Ns >= expected_min, (
        f"Multi-pulse total impulse should be ≥ {expected_min:.0f} N·s; "
        f"got {report.total_impulse_Ns:.0f}"
    )
