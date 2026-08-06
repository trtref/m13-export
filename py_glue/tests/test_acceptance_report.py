"""J-R7.10.1 — AcceptanceReport schema + pybind release_metrics wire tests.

Tests:
  1. AcceptanceReport schema validates with the 8 canonical required fields.
  2. AcceptanceReport rejects missing canonical fields (Rule #13).
  3. J-R7.62 — launcher metrics relocated to RunResponse.launcher sidecar
     (out of the controller-gated AcceptanceReport).
  4. LauncherReleaseMetrics validates in isolation.
  5. LauncherReleaseMetrics rejects out-of-envelope values (Rule #32).
  6. AcceptanceReport round-trips through model_dump / model_validate.
  7. RunResponse accepts the acceptance + launcher sidecars.
  8. pybind release_metrics returns dict with 4 launcher fields.
  9. pybind release_metrics fields match Python schema field names.
  10. pybind release_metrics values are finite and non-negative.

@req SR-LAUNCH-METRICS-001 Rule #16 Rule #17 Rule #14
"""
from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from m13_py.server.acceptance import AcceptanceReport, LauncherReleaseMetrics

# ──────────────────────────────────────────────────────────────
#  Fixtures
# ──────────────────────────────────────────────────────────────

VALID_CANONICAL = {
    "command_kind": "normal_accel",
    "rise_time_s": 0.45,
    "settling_time_s": 1.20,
    "overshoot_pct": 12.0,
    "steady_state_error_pct": 1.5,
    "cross_coupling_pct": 3.0,
    "gain_margin_db": 8.0,
    "phase_margin_deg": 45.0,
    "command_to_motion_lag_ms": 25.0,
}

VALID_LAUNCHER = {
    "exit_velocity_mps": 15.0,
    "tip_off_omega_rad_s": 0.08,
    "initial_dispersion_cep_m": 0.50,
    "release_time_s": 0.250,
}


# ──────────────────────────────────────────────────────────────
#  1. Schema accepts valid 12-field payload
# ──────────────────────────────────────────────────────────────


def test_acceptance_report_valid_canonical():
    report = AcceptanceReport(**VALID_CANONICAL)
    assert report.rise_time_s == 0.45
    assert report.gain_margin_db == 8.0
    assert report.command_kind == "normal_accel"


@pytest.mark.parametrize("kind", ["normal_accel", "attitude", "angular_accel"])
def test_acceptance_report_accepts_each_command_kind(kind: str):
    report = AcceptanceReport(**{**VALID_CANONICAL, "command_kind": kind})
    assert report.command_kind == kind


def test_acceptance_report_rejects_unknown_command_kind():
    # Rule #36 — command_kind is a closed Literal; an unknown value is rejected.
    with pytest.raises(ValidationError):
        AcceptanceReport(**{**VALID_CANONICAL, "command_kind": "bogus"})


# ──────────────────────────────────────────────────────────────
#  2. Missing canonical field rejected (Rule #13)
# ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("field", list(VALID_CANONICAL.keys()))
def test_acceptance_report_rejects_missing_canonical(field: str):
    payload = {**VALID_CANONICAL}
    del payload[field]
    with pytest.raises(ValidationError):
        AcceptanceReport(**payload)


# ──────────────────────────────────────────────────────────────
#  3. J-R7.62 — launcher metrics relocated out of AcceptanceReport
# ──────────────────────────────────────────────────────────────


def test_acceptance_report_has_no_launcher_field():
    """Guards the J-R7.62 move: launcher is a RunResponse sidecar, not an
    AcceptanceReport member (controller-independent, Page 2.3 Rule #31 L7)."""
    assert "launcher" not in AcceptanceReport.model_fields


def test_run_response_carries_launcher_sidecar():
    """RunResponse.launcher accepts a populated LauncherReleaseMetrics."""
    from m13_py.server.schemas import FaultInjectionReport, ImpactEvent, RunResponse

    resp = RunResponse(
        preset="aim9_lite",
        duration=2.0,
        steps=0,
        final_time=2.0,
        max_altitude=0.0,
        flight_phase_final=0,
        peak_q_pa=0.0,
        peak_lateral_g=0.0,
        impact_event=ImpactEvent(kind="horizon", t_s=2.0, altitude_m=0.0),
        history=[],
        fault_injection=FaultInjectionReport(
            armed_count=0,
            triggered_count=0,
            connected_count=0,
            no_effect_count=0,
            unknown_count=0,
            suppressed_count=0,
            overridden_count=0,
            entries=[],
        ),
        launcher=LauncherReleaseMetrics(**VALID_LAUNCHER).model_dump(),
    )
    assert resp.launcher is not None
    assert resp.launcher.exit_velocity_mps == 15.0
    # Default is None (free-body / no-launcher / legacy runs — Rule #36).
    assert RunResponse.model_fields["launcher"].default is None


# ──────────────────────────────────────────────────────────────
#  4. LauncherReleaseMetrics validates in isolation
# ──────────────────────────────────────────────────────────────


def test_launcher_metrics_valid():
    m = LauncherReleaseMetrics(**VALID_LAUNCHER)
    assert m.exit_velocity_mps == 15.0
    assert m.tip_off_omega_rad_s == 0.08
    assert m.initial_dispersion_cep_m == 0.50
    assert m.release_time_s == 0.250


# ──────────────────────────────────────────────────────────────
#  5. Envelope rejection (Rule #32)
# ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "field, bad_value",
    [
        ("exit_velocity_mps", -1.0),
        ("exit_velocity_mps", 6000.0),
        ("tip_off_omega_rad_s", -0.1),
        ("tip_off_omega_rad_s", 11.0),
        ("initial_dispersion_cep_m", -0.01),
        ("initial_dispersion_cep_m", 11.0),
        ("release_time_s", -0.001),
    ],
)
def test_launcher_metrics_rejects_out_of_envelope(field: str, bad_value: float):
    payload = {**VALID_LAUNCHER, field: bad_value}
    with pytest.raises(ValidationError):
        LauncherReleaseMetrics(**payload)


# ──────────────────────────────────────────────────────────────
#  6. Round-trip through model_dump / model_validate
# ──────────────────────────────────────────────────────────────


def test_acceptance_report_round_trip():
    original = AcceptanceReport(**VALID_CANONICAL)
    dumped = original.model_dump()
    restored = AcceptanceReport.model_validate(dumped)
    assert restored == original


# ──────────────────────────────────────────────────────────────
#  7. RunResponse accepts the acceptance sidecar
# ──────────────────────────────────────────────────────────────


def test_run_response_accepts_acceptance_field():
    from m13_py.server.schemas import RunResponse

    fields = RunResponse.model_fields
    assert "acceptance" in fields, "RunResponse must have 'acceptance' field"


# ──────────────────────────────────────────────────────────────
#  8-10. pybind release_metrics
# ──────────────────────────────────────────────────────────────

LAUNCHER_FIELDS = {
    "exit_velocity_mps",
    "tip_off_omega_rad_s",
    "initial_dispersion_cep_m",
    "release_time_s",
}


def _create_launcher(archetype: str = "rail"):
    """Create a launcher via pybind and return it."""
    try:
        import jihad_py  # type: ignore[import-untyped]
    except ImportError:
        pytest.skip("jihad_py not built")
    return jihad_py.launchers.create(archetype)


def test_pybind_release_metrics_returns_dict():
    handle = _create_launcher("rail")
    metrics = handle.release_metrics()
    assert isinstance(metrics, dict)
    assert set(metrics.keys()) == LAUNCHER_FIELDS


def test_pybind_release_metrics_match_schema_fields():
    handle = _create_launcher("free_body")
    metrics = handle.release_metrics()
    LauncherReleaseMetrics(**metrics)


@pytest.mark.parametrize(
    "archetype",
    [
        "free_body", "rail", "tube", "soft_tube", "canister_vls",
        "silo", "tel", "tower", "aircraft_pylon", "aircraft_rail",
    ],
)
def test_pybind_release_metrics_finite_nonnegative(archetype: str):
    handle = _create_launcher(archetype)
    metrics = handle.release_metrics()
    for key, val in metrics.items():
        assert math.isfinite(val), f"{archetype}.{key} = {val} is not finite"
        assert val >= 0.0, f"{archetype}.{key} = {val} is negative"
