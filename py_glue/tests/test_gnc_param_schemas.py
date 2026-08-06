"""J-R7.1.2 — Pydantic schema validation tests for GNC param payloads.

This file is the **schema half** of the J-R7.1.2 wiring proof. It
locks the validators on the four ``RunRequest`` param payloads:

  * :class:`schemas.GuidanceParams` — pn_gain, accel_cmd_max, N'
  * :class:`schemas.ControlParams`  — pid gains, lqr Q/R diagonals
  * :class:`schemas.NavigationParams` — EKF Q/R diagonals, sensor
    noise multipliers
  * :class:`schemas.AllocationParams` — blender q thresholds

The **wiring half** (factory mutates C++ Config struct ⇒ backend
captures the override) lives in ``test_gnc_param_wiring.py`` and
requires the compiled ``jihad_py.so``. Splitting the two lets the
schema invariants run on any host, and the binding round-trip run
only when the C++ layer has been built.

@req SR-GUI-WIRE-001 SR-CTL-WIRE-PARAMS-001 SR-NAV-WIRE-PARAMS-001
@req SR-ALLOC-WIRE-PARAMS-001
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Bypass m13_py.__init__ (which loads the C++ extension) — schemas.py
# only depends on pydantic, so we load it directly off disk.
# Pre-load _aliasing.py so the relative import inside schemas.py resolves.
# ---------------------------------------------------------------------------
_SERVER_DIR = Path(__file__).resolve().parents[1] / "m13_py" / "server"

_aliasing_spec = importlib.util.spec_from_file_location(
    "m13_py.server._aliasing", _SERVER_DIR / "_aliasing.py",
    submodule_search_locations=[],
)
assert _aliasing_spec is not None and _aliasing_spec.loader is not None
_aliasing_mod = importlib.util.module_from_spec(_aliasing_spec)
sys.modules["m13_py.server._aliasing"] = _aliasing_mod
_aliasing_spec.loader.exec_module(_aliasing_mod)

# Ensure the parent package exists in sys.modules so the relative import
# `from ._aliasing` inside schemas.py resolves.  Try the real import first
# so we don't clobber it for the rest of the pytest suite; fall back to a
# minimal stub only if the C++ extension isn't available.
import types as _types
try:
    import m13_py.server as _real_server  # noqa: F401
except Exception:
    sys.modules.setdefault("m13_py", _types.ModuleType("m13_py"))
    _stub = _types.ModuleType("m13_py.server")
    _stub.__path__ = [str(_SERVER_DIR)]
    sys.modules.setdefault("m13_py.server", _stub)
_server_pkg = sys.modules["m13_py.server"]
if not hasattr(_server_pkg, "__path__"):
    _server_pkg.__path__ = [str(_SERVER_DIR)]
_server_pkg._aliasing = _aliasing_mod  # type: ignore[attr-defined]

_SCHEMAS_PATH = _SERVER_DIR / "schemas.py"
_spec = importlib.util.spec_from_file_location(
    "m13_py.server.schemas", _SCHEMAS_PATH,
    submodule_search_locations=[],
)
assert _spec is not None and _spec.loader is not None
_schemas = importlib.util.module_from_spec(_spec)
sys.modules["m13_py.server.schemas"] = _schemas
_spec.loader.exec_module(_schemas)

GuidanceParams = _schemas.GuidanceParams
ControlParams = _schemas.ControlParams
NavigationParams = _schemas.NavigationParams
AllocationParams = _schemas.AllocationParams


# ---------------------------------------------------------------------------
# GuidanceParams
# ---------------------------------------------------------------------------
class TestGuidanceParamsValidation:
    def test_all_none_default_construction(self):
        """Empty payload is legal — bit-exact fallback path."""
        p = GuidanceParams()
        assert p.pn_gain is None
        assert p.accel_cmd_max is None
        assert p.optimal_pn_n_prime is None

    def test_pn_gain_in_range_accepted(self):
        # J-D5.PN-GAIN.1 (2026-06-05) — the strict-floor fixture set.
        # Pre-fix this list contained `2.0` (the boundary value PN does
        # NOT converge at — Zarchan Ch.6 characteristic-polynomial root at
        # N = 2 exactly). The fix tightened the bound from `ge=2.0` to
        # `gt=2.0`, so 2.0 is now rejected (locked by
        # ``test_pn_gain_equal_two_rejected_d5_regression`` below) — the
        # in-range set starts at 2.1, the first sane value above the
        # strict floor for a step=0.1 slider.
        for n in (2.1, 3.0, 4.0, 5.5, 10.0):
            assert GuidanceParams(pn_gain=n).pn_gain == pytest.approx(n)

    def test_pn_gain_below_two_rejected(self):
        with pytest.raises(Exception):
            GuidanceParams(pn_gain=1.5)

    def test_pn_gain_equal_two_rejected_d5_regression(self):
        """Rule #84 sibling regression — N = 2.0 EXACTLY must be rejected
        (PN convergence requires N > 2 STRICTLY, Zarchan Ch.6). Pre-fix
        the bound was `ge=2.0` and the comment said `N′ > 2`: the schema
        accepted the boundary value the math forbids, producing an
        oscillatory homing loop with huge miss distance. J-D5.PN-GAIN.1
        tightened to `gt=2.0` — this test locks the fix so a future
        loosening of the bound back to `ge=2.0` trips immediately."""
        with pytest.raises(Exception):
            GuidanceParams(pn_gain=2.0)

    def test_pn_gain_above_ten_rejected(self):
        with pytest.raises(Exception):
            GuidanceParams(pn_gain=11.0)

    def test_accel_cmd_max_zero_rejected(self):
        """gt=0 means strictly positive — caps at zero are nonsensical."""
        with pytest.raises(Exception):
            GuidanceParams(accel_cmd_max=0.0)

    def test_accel_cmd_max_above_500_rejected(self):
        with pytest.raises(Exception):
            GuidanceParams(accel_cmd_max=600.0)


# ---------------------------------------------------------------------------
# ControlParams
# ---------------------------------------------------------------------------
class TestControlParamsValidation:
    def test_all_none_default_construction(self):
        p = ControlParams()
        assert p.pid_kp is None
        assert p.lqr_q_diag is None
        assert p.lqr_r_diag is None

    def test_pid_kp_negative_rejected(self):
        with pytest.raises(Exception):
            ControlParams(pid_kp=-1.0)

    def test_lqr_q_diag_correct_shape_accepted(self):
        diag = [10.0, 20.0, 30.0, 1.0, 2.0, 3.0]
        p = ControlParams(lqr_q_diag=diag)
        assert p.lqr_q_diag == diag

    def test_lqr_q_diag_wrong_length_rejected(self):
        for bad in ([1.0, 2.0], [1.0] * 5, [1.0] * 7):
            with pytest.raises(Exception):
                ControlParams(lqr_q_diag=bad)

    def test_lqr_q_diag_zero_entry_rejected(self):
        """LQR Q must be PD (strictly positive) for DARE convergence."""
        with pytest.raises(Exception):
            ControlParams(lqr_q_diag=[1.0, 1.0, 1.0, 0.0, 1.0, 1.0])

    def test_lqr_q_diag_negative_entry_rejected(self):
        with pytest.raises(Exception):
            ControlParams(lqr_q_diag=[1.0, 1.0, 1.0, -1.0, 1.0, 1.0])

    def test_lqr_q_diag_nan_rejected(self):
        with pytest.raises(Exception):
            ControlParams(lqr_q_diag=[1.0, 1.0, 1.0, math.nan, 1.0, 1.0])

    def test_lqr_q_diag_inf_rejected(self):
        with pytest.raises(Exception):
            ControlParams(lqr_q_diag=[1.0, 1.0, 1.0, math.inf, 1.0, 1.0])

    def test_lqr_r_diag_correct_shape_accepted(self):
        p = ControlParams(lqr_r_diag=[0.1, 0.2, 0.3])
        assert p.lqr_r_diag == [0.1, 0.2, 0.3]

    def test_lqr_r_diag_wrong_length_rejected(self):
        for bad in ([], [1.0], [1.0, 2.0], [1.0] * 4):
            with pytest.raises(Exception):
                ControlParams(lqr_r_diag=bad)

    def test_lqr_r_diag_zero_entry_rejected(self):
        with pytest.raises(Exception):
            ControlParams(lqr_r_diag=[0.0, 0.1, 0.1])


# ---------------------------------------------------------------------------
# NavigationParams
# ---------------------------------------------------------------------------
class TestNavigationParamsValidation:
    def test_sensor_noise_seed_is_bounded_and_round_trips(self):
        assert NavigationParams(sensor_noise_seed=73).sensor_noise_seed == 73
        with pytest.raises(ValueError):
            NavigationParams(sensor_noise_seed=-1)
        with pytest.raises(ValueError):
            NavigationParams(sensor_noise_seed=9_007_199_254_740_992)

    def test_all_none_default_construction(self):
        p = NavigationParams()
        assert p.ekf_q_diag is None
        assert p.ekf_r_diag is None
        assert p.sensor_noise_multipliers is None

    def test_ekf_q_diag_accepts_canonical_15state_densities(self):
        # J-R7.62: ekf_q_diag = 4 process-noise densities for ekf15/ukf15/ckf15.
        # The schema is length-agnostic (backend-specific length is validated in
        # the factory → 422); it only enforces non-empty + finite + positive.
        diag = [0.05, 0.005, 5e-4, 1e-5]
        p = NavigationParams(ekf_q_diag=diag)
        assert p.ekf_q_diag == diag

    def test_ekf_q_diag_accepts_canonical_22state_densities(self):
        # ekf22 = 7 densities (+ mag_earth, mag_bias, baro_bias random walks).
        diag = [0.05, 0.005, 5e-4, 1e-5, 1e-9, 1e-3, 0.01]
        p = NavigationParams(ekf_q_diag=diag)
        assert len(p.ekf_q_diag) == 7

    def test_ekf_q_diag_empty_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(ekf_q_diag=[])

    def test_ekf_q_diag_negative_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(ekf_q_diag=[1e-3, -1e-3, 1e-3])

    def test_ekf_q_diag_nan_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(ekf_q_diag=[1e-3, math.nan, 1e-3])

    @pytest.mark.parametrize("field", ["ekf_q_diag", "ekf_r_diag"])
    def test_ekf_diag_overflow_envelope_rejected(self, field):
        with pytest.raises(Exception, match="<= 1e12"):
            NavigationParams(**{field: [1e308]})

    def test_sensor_noise_multipliers_accepts_known_keys(self):
        m = {
            "imu_accel": 2.0,
            "imu_gyro": 1.5,
            "gps_pos": 0.5,
            "gps_vel": 1.0,
            "baro": 0.0,  # zero is OK — caller is asking "no baro noise"
            "mag": 1.0,
        }
        p = NavigationParams(sensor_noise_multipliers=m)
        assert p.sensor_noise_multipliers == m

    def test_sensor_noise_multipliers_negative_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(
                sensor_noise_multipliers={"imu_accel": -1.0})

    def test_sensor_noise_multipliers_nan_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(
                sensor_noise_multipliers={"gps_pos": math.nan})

    def test_sensor_noise_multipliers_inf_rejected(self):
        with pytest.raises(Exception):
            NavigationParams(
                sensor_noise_multipliers={"baro": math.inf})

    def test_sensor_noise_multipliers_unknown_channel_rejected(self):
        with pytest.raises(Exception, match="unknown channel"):
            NavigationParams(sensor_noise_multipliers={"gps_post": 2.0})

    def test_sensor_noise_multiplier_overflow_envelope_rejected(self):
        with pytest.raises(Exception, match="1000x"):
            NavigationParams(sensor_noise_multipliers={"imu_accel": 1e308})


# ---------------------------------------------------------------------------
# AllocationParams
# ---------------------------------------------------------------------------
class TestAllocationParamsValidation:
    def test_all_none_default_construction(self):
        p = AllocationParams()
        assert p.blender_q_low_pa is None
        assert p.blender_q_high_pa is None

    def test_q_low_below_q_high_accepted(self):
        p = AllocationParams(
            blender_q_low_pa=200.0, blender_q_high_pa=5000.0)
        assert p.blender_q_low_pa == pytest.approx(200.0)
        assert p.blender_q_high_pa == pytest.approx(5000.0)

    def test_q_low_above_q_high_rejected(self):
        with pytest.raises(Exception):
            AllocationParams(
                blender_q_low_pa=5000.0, blender_q_high_pa=200.0)

    def test_q_low_equals_q_high_rejected(self):
        with pytest.raises(Exception):
            AllocationParams(
                blender_q_low_pa=500.0, blender_q_high_pa=500.0)

    def test_q_low_zero_rejected(self):
        """q ≥ 0 strictly — gt=0 in schema."""
        with pytest.raises(Exception):
            AllocationParams(blender_q_low_pa=0.0, blender_q_high_pa=100.0)

    def test_q_high_one_million_pa_accepted(self):
        """1 MPa is the upper edge — sea-level dynamic pressure of a
        Mach-3 missile in a tropopause inversion. Above that the
        blender's q-based scheduling is meaningless because no ground-
        launched airframe survives there."""
        p = AllocationParams(
            blender_q_low_pa=1.0, blender_q_high_pa=1_000_000.0)
        assert p.blender_q_high_pa == pytest.approx(1_000_000.0)

    def test_q_high_above_one_million_rejected(self):
        with pytest.raises(Exception):
            AllocationParams(
                blender_q_low_pa=100.0, blender_q_high_pa=2_000_000.0)

    def test_only_q_low_set_is_legal(self):
        """Partial overrides allowed: missing field falls through to
        C++ default in the factory."""
        p = AllocationParams(blender_q_low_pa=200.0)
        assert p.blender_q_low_pa == pytest.approx(200.0)
        assert p.blender_q_high_pa is None
