"""End-to-end parity test for the R3.8.7 HighMach toggle.

Locks the contract that ``RunRequest.enable_high_mach_corrections``
propagates through ``build_simulator → _synthetic_aero →
AerodynamicsModel.apply_high_mach_correction`` and produces a
measurably-different result above the selected vehicle's aerodynamic-table
ceiling.  The crossover is vehicle-specific; it is not always Mach 5.

A test that did **nothing** would shame Rule #1 — the whole point of
J-R3.8.7-FULL was to ensure the toggle is honest, not vaporware. Hence
the assertions here are deliberately strict.

@req SR-AER-HMA-005
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
import numpy as np
from fastapi.testclient import TestClient

from m13_py.server import create_app
from m13_py.server import presets


QABTHAH1_CATALOG_DIR = (
    REPO_ROOT / "web" / "public" / "data" / "rocket_models" / "Qabthah1"
)
QABTHAH1_YAML = QABTHAH1_CATALOG_DIR / "rocket_properties.yaml"
QABTHAH1_AERO_CSV = QABTHAH1_CATALOG_DIR / "aero_coeffs.csv"
BOUNDARY_OFFSET_MACH = 0.01
VERY_HIGH_MACH = 7.0
TEST_SOUND_SPEED_M_S = 340.0
TEST_AIR_DENSITY_KG_M3 = 1.225


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _hypersonic_request(*, toggle: bool) -> dict:
    """A vertical hypersonic launch that crosses Mach 5 within the duration.

    The 2500 m/s initial speed corresponds to ~Mach 7.3 at sea level and
    stays in the hypersonic regime for most of the 8-second window, so
    the Newtonian correction has plenty of dwell time to bend the
    trajectory away from the legacy table-extrapolation path.
    """
    return {
        "preset": "single_stage_tactical",
        "dt": 0.005,
        "duration": 8.0,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 2500.0,
        "stop_on_ground_impact": False,
        "enable_high_mach_corrections": toggle,
    }


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(scope="module")
def qabthah1_aero_models() -> tuple[Any, Any]:
    """Build the real Qabthah1 catalog model with the toggle off and on."""
    preset = presets.get_preset("Qabthah1")
    off, _ = presets._make_aero(
        preset,
        catalog_yaml_path=QABTHAH1_YAML,
        apply_high_mach_correction=False,
    )
    on, _ = presets._make_aero(
        preset,
        catalog_yaml_path=QABTHAH1_YAML,
        apply_high_mach_correction=True,
    )
    return off, on


def _qabthah1_table_mach_ceiling() -> float:
    """Read the authored ceiling instead of copying a Mach literal into tests."""
    with QABTHAH1_AERO_CSV.open(newline="", encoding="utf-8") as stream:
        return max(float(row["Mach"]) for row in csv.DictReader(stream))


def _axial_coefficient_at_mach(model: Any, mach: float) -> float:
    """Evaluate the native aerodynamic hot path at one isolated Mach value."""
    speed_m_s = mach * TEST_SOUND_SPEED_M_S
    dynamic_pressure_pa = (
        0.5 * TEST_AIR_DENSITY_KG_M3 * speed_m_s * speed_m_s
    )
    state = model.compute_state(
        np.array([speed_m_s, 0.0, 0.0]),
        np.zeros(3),
        np.array([1.0, 0.0, 0.0, 0.0]),
        dynamic_pressure_pa,
        TEST_AIR_DENSITY_KG_M3,
        [0.0, 0.0, 0.0, 0.0],
        motor_on=False,
        sound_speed=TEST_SOUND_SPEED_M_S,
    )
    return float(state.CA)


# ---------------------------------------------------------------------------
# Sanity — toggle is accepted
# ---------------------------------------------------------------------------
def test_toggle_default_true_applies_correction(client: TestClient) -> None:
    """J-HMA-AUTO (root-cause fix) — the correction is now ON by default.

    A request that omits the toggle must match one that sets it to ``True``
    bit-exactly (proves the field defaults to ``True``), and must DIFFER from
    an explicit ``False`` (the legacy edge-clamp opt-out). This locks the
    "without operator intervention" contract: a vehicle flown past its aero
    table no longer silently edge-clamps unless the operator explicitly opts
    into the legacy behaviour."""
    body = _hypersonic_request(toggle=True)
    body.pop("enable_high_mach_corrections")
    r_implicit = client.post("/api/runs", json=body).json()
    r_on = client.post("/api/runs", json=_hypersonic_request(toggle=True)).json()
    r_off = client.post("/api/runs", json=_hypersonic_request(toggle=False)).json()

    # Omitting the toggle == explicit True (correction on by default).
    assert r_implicit["max_altitude"] == pytest.approx(
        r_on["max_altitude"], abs=0.0, rel=0.0
    )
    assert r_implicit["final_time"] == pytest.approx(
        r_on["final_time"], abs=0.0, rel=0.0
    )
    # ...and differs from the explicit legacy edge-clamp opt-out (hypersonic
    # launch ⇒ the correction measurably bends the trajectory).
    assert r_implicit["max_altitude"] != pytest.approx(
        r_off["max_altitude"], abs=0.0, rel=0.0
    )


@pytest.mark.parametrize(
    ("offset_from_ceiling", "expect_effect"),
    [
        pytest.param(-BOUNDARY_OFFSET_MACH, False, id="just-below-table-ceiling"),
        pytest.param(0.0, False, id="exactly-at-table-ceiling"),
        pytest.param(BOUNDARY_OFFSET_MACH, True, id="just-above-table-ceiling"),
        pytest.param(None, True, id="very-high-mach"),
    ],
)
def test_toggle_boundary_follows_qabthah1_table_ceiling(
    qabthah1_aero_models: tuple[Any, Any],
    offset_from_ceiling: float | None,
    expect_effect: bool,
) -> None:
    """The toggle boundary is Qabthah1's table ceiling, not Mach 5.

    The native model is sampled just below, exactly at, just above, and far
    above the authored ceiling.  Below/at the boundary the blend is zero and
    ON must equal OFF bit-exactly.  Above it the correction must reduce axial
    drag for this slender body, proving both influence and direction.
    """
    model_off, model_on = qabthah1_aero_models
    table_ceiling = _qabthah1_table_mach_ceiling()

    # Guard the provenance chain: the native model must use the same upper
    # Mach bound that is authored in Qabthah1's real CSV.
    assert model_off.mach_max == pytest.approx(table_ceiling, abs=0.0, rel=0.0)
    assert model_on.mach_max == pytest.approx(table_ceiling, abs=0.0, rel=0.0)

    mach = (
        VERY_HIGH_MACH
        if offset_from_ceiling is None
        else table_ceiling + offset_from_ceiling
    )
    ca_off = _axial_coefficient_at_mach(model_off, mach)
    ca_on = _axial_coefficient_at_mach(model_on, mach)

    if expect_effect:
        assert ca_on < ca_off, (
            f"Above Qabthah1's table ceiling Mach {table_ceiling:g}, enabling "
            f"the correction must reduce axial coefficient; Mach={mach:g}, "
            f"OFF={ca_off:.12g}, ON={ca_on:.12g}"
        )
    else:
        assert ca_on == pytest.approx(ca_off, abs=0.0, rel=0.0), (
            f"At/below Qabthah1's table ceiling Mach {table_ceiling:g}, the "
            f"correction must be inactive; Mach={mach:g}, OFF={ca_off:.12g}, "
            f"ON={ca_on:.12g}"
        )


# ---------------------------------------------------------------------------
# The contract — toggle changes the trajectory at hypersonic Mach
# ---------------------------------------------------------------------------
def test_toggle_on_changes_trajectory_above_table_ceiling(
    client: TestClient,
) -> None:
    """The whole point of J-R3.8.7-FULL: enabling the toggle on a
    hypersonic trajectory must shift the max altitude by a measurable
    amount. The Newtonian CA is much smaller than the table-extrapolated
    one above Mach 5, so the ON path must coast higher."""
    r_off = client.post("/api/runs", json=_hypersonic_request(toggle=False)).json()
    r_on = client.post("/api/runs", json=_hypersonic_request(toggle=True)).json()

    assert r_off["max_altitude"] > 0, "sanity — vertical launch must climb"
    assert r_on["max_altitude"] > 0, "sanity — vertical launch must climb"

    # The deltas are dominated by the in-band physics; a 5 % shift is the
    # minimum we expect from the Newtonian correction at Mach 7 (the
    # actual run in this fixture lands closer to +40 %, but we keep the
    # bound loose so future model tuning doesn't flake the test).
    delta_frac = (r_on["max_altitude"] - r_off["max_altitude"]) / r_off["max_altitude"]
    assert delta_frac > 0.05, (
        f"Toggle must move the trajectory by ≥5 %; got {delta_frac:.3%}. "
        "Either the correction isn't firing, or the vehicle table ceiling "
        "moved above this fixture's flight regime (in which case the fixture "
        "must derive a higher initial speed from that ceiling)."
    )


def test_toggle_on_reduces_drag_so_altitude_increases(client: TestClient) -> None:
    """Physics: Newtonian CA ≪ table CA for this slender body far beyond
    its aerodynamic-table ceiling.
    Less drag → the ON path goes higher. This locks the SIGN of the
    correction so a buggy refactor that flipped the blend direction
    would fail loudly instead of silently."""
    r_off = client.post("/api/runs", json=_hypersonic_request(toggle=False)).json()
    r_on = client.post("/api/runs", json=_hypersonic_request(toggle=True)).json()
    assert r_on["max_altitude"] > r_off["max_altitude"]


# ---------------------------------------------------------------------------
# Cone-angle field is honoured
# ---------------------------------------------------------------------------
def test_cone_angle_changes_correction_magnitude(client: TestClient) -> None:
    """The cone-angle field gates the Newtonian CA magnitude
    (CA_newton ∝ sin² θ). A blunt re-entry shape (30°) should produce
    more drag than a sharp boost-glide nose (8°), so the 30° run must
    end up LOWER than the 8° run."""
    body = _hypersonic_request(toggle=True)
    r_sharp = client.post(
        "/api/runs",
        json=dict(body, high_mach_cone_half_angle_deg=8.0),
    ).json()
    r_blunt = client.post(
        "/api/runs",
        json=dict(body, high_mach_cone_half_angle_deg=30.0),
    ).json()
    assert r_sharp["max_altitude"] > r_blunt["max_altitude"], (
        f"Sharp nose ({r_sharp['max_altitude']:.1f} m) must coast higher "
        f"than a blunt one ({r_blunt['max_altitude']:.1f} m)"
    )


# ---------------------------------------------------------------------------
# Schema validation — cone angle range
# ---------------------------------------------------------------------------
def test_cone_angle_out_of_range_rejected(client: TestClient) -> None:
    """Pydantic must reject cone angles outside [2°, 45°]."""
    body = _hypersonic_request(toggle=True)
    body["high_mach_cone_half_angle_deg"] = 1.0   # too sharp
    r = client.post("/api/runs", json=body)
    assert r.status_code == 422
    body["high_mach_cone_half_angle_deg"] = 60.0  # too blunt
    r = client.post("/api/runs", json=body)
    assert r.status_code == 422
