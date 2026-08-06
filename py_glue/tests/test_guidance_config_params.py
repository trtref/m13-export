"""J-R7.GUIDANCE-PARAMS — the 5 guidance backends that previously ran on bare
C++ defaults now build from operator GuidanceParams overrides.

Closes the remaining (clos / igc / impact-angle / sliding-mode-guidance /
pure-pursuit) half of ``MOCK_DEBT::guidance-config-params-ui-reach``. Each unset
field keeps the C++ default; ``impact_angle_gamma_deg`` is converted deg→rad for
the C++ ``gamma_desired_rad``. @req SR-GUI-PARAMS-001
"""

from __future__ import annotations

import math

import pytest

from m13_py.server.schemas import GuidanceParams

try:
    from m13_py.server.gnc_factories import (
        _make_clos_config,
        _make_igc_config,
        _make_impact_angle_config,
        _make_sliding_mode_guidance_config,
        _make_pure_pursuit_config,
        _make_lead_collision_config,
        _make_bang_bang_config,
        build_guidance_backend,
    )
    _HAVE = True
except Exception:  # pragma: no cover
    _HAVE = False

pytestmark = pytest.mark.skipif(not _HAVE, reason="pybind gnc unavailable")


# ── CLOS ────────────────────────────────────────────────────────────────────
def test_clos_honors_overrides():
    cfg = _make_clos_config(GuidanceParams(clos_kp=12.0, clos_kd=3.5))
    assert cfg.Kp == pytest.approx(12.0)
    assert cfg.Kd == pytest.approx(3.5)


def test_clos_defaults_when_none_or_empty():
    for p in (None, GuidanceParams()):
        cfg = _make_clos_config(p)
        assert cfg.Kp == pytest.approx(5.0)
        assert cfg.Kd == pytest.approx(2.5)


# ── IGC ─────────────────────────────────────────────────────────────────────
def test_igc_honors_overrides():
    cfg = _make_igc_config(
        GuidanceParams(igc_n=5.0, igc_angular_accel_max_rad_s2=25.0))
    assert cfg.N == pytest.approx(5.0)
    assert cfg.angular_accel_max == pytest.approx(25.0)


def test_igc_defaults_when_none():
    cfg = _make_igc_config(None)
    assert cfg.N == pytest.approx(4.0)
    assert cfg.angular_accel_max == pytest.approx(10.0)


# ── Impact-angle (deg → rad conversion is the subtle one) ────────────────────
def test_impact_angle_honors_overrides_and_converts_gamma_to_radians():
    cfg = _make_impact_angle_config(
        GuidanceParams(impact_angle_n1=7.0, impact_angle_n2=5.0,
                       impact_angle_gamma_deg=-60.0))
    assert cfg.N1 == pytest.approx(7.0)
    assert cfg.N2 == pytest.approx(5.0)
    # -60° must reach C++ as radians, NOT the raw degree value.
    assert cfg.gamma_desired_rad == pytest.approx(math.radians(-60.0))


def test_impact_angle_defaults_when_none():
    cfg = _make_impact_angle_config(None)
    assert cfg.N1 == pytest.approx(6.0)
    assert cfg.N2 == pytest.approx(4.0)
    assert cfg.gamma_desired_rad == pytest.approx(-1.4)  # ≈ -80° C++ default


# ── Sliding-mode guidance ────────────────────────────────────────────────────
def test_sliding_mode_honors_overrides():
    cfg = _make_sliding_mode_guidance_config(
        GuidanceParams(smc_k=120.0, smc_phi=0.2))
    assert cfg.K == pytest.approx(120.0)
    assert cfg.Phi == pytest.approx(0.2)


def test_sliding_mode_defaults_when_none():
    cfg = _make_sliding_mode_guidance_config(None)
    assert cfg.K == pytest.approx(50.0)
    assert cfg.Phi == pytest.approx(0.05)


# ── Pure-pursuit + lead-collision (shared config, mode flag differs) ─────────
def test_pure_pursuit_honors_k_and_stays_pursuit():
    cfg = _make_pure_pursuit_config(GuidanceParams(pure_pursuit_k=4.0))
    assert cfg.K == pytest.approx(4.0)
    assert cfg.lead_collision is False


def test_lead_collision_sets_mode_and_honors_k():
    cfg = _make_lead_collision_config(GuidanceParams(pure_pursuit_k=6.0))
    assert cfg.K == pytest.approx(6.0)
    assert cfg.lead_collision is True  # the distinguishing flag (Rule #16)


def test_pure_pursuit_defaults_when_none():
    cfg = _make_pure_pursuit_config(None)
    assert cfg.K == pytest.approx(2.0)
    assert cfg.lead_collision is False


# ── Factory dispatch path accepts params for every one of the 5 ──────────────
@pytest.mark.parametrize(
    "name,params",
    [
        ("clos", GuidanceParams(clos_kp=9.0)),
        ("igc", GuidanceParams(igc_n=5.0)),
        ("impact-angle", GuidanceParams(impact_angle_gamma_deg=-70.0)),
        ("sliding-mode-guidance", GuidanceParams(smc_k=99.0)),
        ("pure-pursuit", GuidanceParams(pure_pursuit_k=3.0)),
        ("lead-collision", GuidanceParams(pure_pursuit_k=3.0)),
    ],
)
def test_factory_builds_with_params(name, params):
    law = build_guidance_backend(name, params=params)
    assert law is not None


# ── Schema bounds (Rule #14 + #32) ───────────────────────────────────────────
def test_schema_rejects_out_of_range():
    with pytest.raises(Exception):
        GuidanceParams(clos_kp=-1.0)              # gt=0.0
    with pytest.raises(Exception):
        GuidanceParams(igc_n=1.0)                 # ge=2.0
    with pytest.raises(Exception):
        GuidanceParams(impact_angle_gamma_deg=120.0)  # le=90.0
    with pytest.raises(Exception):
        GuidanceParams(smc_k=999.0)              # le=500.0
    with pytest.raises(Exception):
        GuidanceParams(pure_pursuit_k=99.0)      # le=20.0


# ── Universal accel cap reaches EVERY law (J-ACCELCAP-MIXMATRIX, Rule #99) ────
#
# Pre-fix the ``GuidanceParams.accel_cmd_max`` slider only reached PN +
# optimal-PN; the six homing laws below ran on the bare C++ default (100 m/s²)
# so the slider was inert for 6/12 laws. These tests pin the closure: the ONE
# cap now saturates all of them.

# The continuous-accel laws expose ``accel_cmd_max`` directly (C++ default 100).
_CAP_LAW_FACTORIES = {
    "clos": _make_clos_config,
    "igc": _make_igc_config,
    "impact-angle": _make_impact_angle_config,
    "sliding-mode-guidance": _make_sliding_mode_guidance_config,
    "pure-pursuit": _make_pure_pursuit_config,
    "lead-collision": _make_lead_collision_config,
}


@pytest.mark.parametrize("name,factory", list(_CAP_LAW_FACTORIES.items()))
def test_universal_accel_cap_reaches_every_law(name, factory):
    """The operator's accel_cmd_max slider now saturates each law's config."""
    cfg = factory(GuidanceParams(accel_cmd_max=42.0))
    assert cfg.accel_cmd_max == pytest.approx(42.0), name


@pytest.mark.parametrize("name,factory", list(_CAP_LAW_FACTORIES.items()))
def test_universal_accel_cap_default_is_cpp_100(name, factory):
    """Rule #20 — unset cap keeps the C++ FinAllocator-family default 100 m/s²."""
    for p in (None, GuidanceParams()):
        cfg = factory(p)
        assert cfg.accel_cmd_max == pytest.approx(100.0), (name, p)


def test_universal_accel_cap_still_reaches_pn_family():
    """Regression — the PN + optimal-PN path (refactored to the shared helper)
    still forwards the cap."""
    from m13_py.server.gnc_factories import (
        _make_pn_config, _make_optimal_pn_config,
    )
    assert _make_pn_config(
        GuidanceParams(accel_cmd_max=55.0)).accel_cmd_max == pytest.approx(55.0)
    assert _make_optimal_pn_config(
        GuidanceParams(accel_cmd_max=55.0)).accel_cmd_max == pytest.approx(55.0)


# ── Bang-bang: the cap bounds U_max (discrete RCS law has no accel_cmd_max) ───
def test_bang_bang_cap_clamps_u_max_below_default():
    """A cap below the RCS fire accel (default 20 m/s²) lowers U_max —
    the vehicle physically cannot pull more than the operator's cap."""
    cfg = _make_bang_bang_config(GuidanceParams(accel_cmd_max=8.0))
    assert cfg.U_max == pytest.approx(8.0)


def test_bang_bang_cap_above_default_leaves_u_max():
    """A cap above the default is a no-op ceiling (min semantics)."""
    cfg = _make_bang_bang_config(GuidanceParams(accel_cmd_max=42.0))
    assert cfg.U_max == pytest.approx(20.0)


def test_bang_bang_cap_bounds_explicit_u_max_override():
    """The cap is a TRUE ceiling — applied after the explicit U_max override."""
    cfg = _make_bang_bang_config(
        GuidanceParams(bang_bang_u_max_mps2=30.0, accel_cmd_max=12.0))
    assert cfg.U_max == pytest.approx(12.0)  # min(30, 12)


def test_bang_bang_no_cap_is_bit_exact():
    """Rule #20 — no cap ⇒ C++ default U_max=20 (bit-exact)."""
    for p in (None, GuidanceParams()):
        assert _make_bang_bang_config(p).U_max == pytest.approx(20.0), p
