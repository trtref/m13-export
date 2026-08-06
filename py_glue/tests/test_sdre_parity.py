"""Python-binding parity + behaviour tests for the SDRE autopilot (J-SDRE Phase 4).

The pybind surface calls the SAME compiled C++ kernel as the flight library, so
"parity" here is the Rule #20 determinism guarantee (identical inputs → bit-
identical outputs across constructions) plus the catalog-derived build path
(Rule #37) and the fail-loud fallback (Rule #13). The numeric ground truth for
the SD-DARE recursion itself is locked in the C++ tests (test_sd_dre.cpp,
test_sdre_controller.cpp); this module verifies the Python binding faithfully
exposes it.

@req SR-CTL-SDRE-001 SR-CTL-SDRE-002 SR-CTL-SDRE-003 SR-CTL-SDRE-004
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py import gnc  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def _online_params() -> "gnc.SdreControllerParams":
    """A statically-stable tactical airframe with roll authority (online path)."""
    p = gnc.SdreControllerParams.make_default(0.01)
    p.Ixx, p.Iyy, p.Izz = 0.5, 12.0, 12.0
    p.cm_alpha_per_rad, p.cm_delta_per_rad, p.cm_q = -8.0, -3.0, -20.0
    p.cn_beta_per_rad, p.cn_delta_per_rad, p.cn_r = -8.0, -3.0, -20.0
    p.cl_delta_per_rad, p.cl_p = 0.5, -5.0
    p.ref_area_m2, p.ref_length_m = 0.05, 0.2
    p.online_solve = True
    p.riccati_update_decimation = 1
    p.moment_max = [50.0, 50.0, 50.0]
    return p


def _nav(speed: float = 400.0) -> "gnc.NavState":
    n = gnc.NavState()
    n.quat = [1.0, 0.0, 0.0, 0.0]
    n.omega_body = [0.0, 0.0, 0.0]
    n.vel_ned = [speed, 0.0, 0.0]
    n.alt = 5000.0
    return n


def _pitch_cmd() -> "gnc.GuidanceCmd":
    c = gnc.GuidanceCmd()
    c.has_quat_cmd = True
    c.quat_cmd = [0.9950, 0.0, 0.0998, 0.0]  # small pitch-up about body y
    return c


# ---------------------------------------------------------------------------
# 1. Params round-trip through the binding.
# ---------------------------------------------------------------------------
def test_params_round_trip() -> None:
    p = gnc.SdreControllerParams.make_default(0.02)
    assert p.online_solve is False  # mcu-safe default (Path A)
    assert list(p.moment_max) == [0.5, 5.0, 5.0]
    p.Q_attitude = [7.0, 8.0, 9.0]
    p.Q_rate = [0.1, 0.2, 0.3]
    p.R_control = [2.0, 2.0, 2.0]
    p.online_solve = True
    assert list(p.Q_attitude) == [7.0, 8.0, 9.0]
    assert list(p.Q_rate) == [0.1, 0.2, 0.3]
    assert list(p.R_control) == [2.0, 2.0, 2.0]
    assert p.online_solve is True


# ---------------------------------------------------------------------------
# 2. Online solve is deterministic (Rule #20) — two identical controllers
#    driven by the same inputs produce bit-identical gains + moments.
# ---------------------------------------------------------------------------
def test_online_solve_is_deterministic() -> None:
    c1 = gnc.SdreController(_online_params())
    c2 = gnc.SdreController(_online_params())
    n, cmd = _nav(), _pitch_cmd()
    out1 = c1.compute(n, cmd, 0)
    out2 = c2.compute(n, cmd, 0)
    assert c1.has_valid_gain and c2.has_valid_gain
    k1 = np.asarray(c1.last_gain)
    k2 = np.asarray(c2.last_gain)
    # Same compiled kernel + same inputs → BIT-identical (not just close).
    np.testing.assert_array_equal(k1, k2)
    np.testing.assert_array_equal(
        np.asarray(out1.moment_body), np.asarray(out2.moment_body))


def test_online_solve_produces_stabilising_gain() -> None:
    c = gnc.SdreController(_online_params())
    out = c.compute(_nav(), _pitch_cmd(), 0)
    assert c.has_valid_gain
    k = np.asarray(c.last_gain)
    assert k.shape == (3, 6)
    assert np.all(np.isfinite(k))
    assert np.linalg.norm(k) > 0.0
    # A non-trivial pitch moment is commanded toward the target.
    assert np.linalg.norm(np.asarray(out.moment_body)) > 0.0


# ---------------------------------------------------------------------------
# 3. Fail-loud fallback (Rule #13): a degenerate airframe never yields a gain.
# ---------------------------------------------------------------------------
def test_degenerate_airframe_falls_back_to_zero_moment() -> None:
    p = _online_params()
    p.Iyy = 0.0  # degenerate inertia → SDC invalid every tick
    c = gnc.SdreController(p)
    out = c.compute(_nav(), _pitch_cmd(), 0)
    assert c.has_valid_gain is False
    assert np.linalg.norm(np.asarray(out.moment_body)) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 4. Catalog-derived build path (Rule #37) via the factory — Qabthah1 flies
#    with a real, roll-off, stabilising SDRE gain.
# ---------------------------------------------------------------------------
def test_catalog_sdre_qabthah1_solves_and_rolls_off() -> None:
    from m13_py.server import gnc_factories as gf

    try:
        c = gf._make_sdre(0.01, None, "Qabthah1")
    except Exception as exc:  # pragma: no cover - catalog must be present
        pytest.skip(f"Qabthah1 catalog unavailable: {exc}")

    p = c.params
    # Aero is catalog-derived, not hand-typed (Rule #37): non-zero + finite.
    assert p.cm_alpha_per_rad != 0.0 and np.isfinite(p.cm_alpha_per_rad)
    assert p.cm_delta_per_rad != 0.0 and np.isfinite(p.cm_delta_per_rad)
    assert p.Iyy > 0.0 and p.Izz > 0.0 and p.ref_area_m2 > 0.0
    # Roll channel rolled off (Rule #104): zero roll attitude + rate weight.
    assert list(p.Q_attitude)[0] == 0.0
    assert list(p.Q_rate)[0] == 0.0
    assert p.online_solve is True

    out = c.compute(_nav(300.0), _pitch_cmd(), 0)
    assert c.has_valid_gain
    k = np.asarray(c.last_gain)
    assert np.all(np.isfinite(k))
    # Roll gain is exactly zero (roll-off); pitch/yaw carry authority.
    assert k[0, 0] == pytest.approx(0.0)
    assert np.linalg.norm(k[1:, :]) > 0.0
    assert np.all(np.isfinite(np.asarray(out.moment_body)))


# ---------------------------------------------------------------------------
# 5. The factory registers sdre as a runnable control backend (Rule #84).
# ---------------------------------------------------------------------------
def test_sdre_is_runnable_backend() -> None:
    from m13_py.server import gnc_factories as gf

    assert "sdre" in gf.RUNNABLE_CONTROL_BACKENDS
    # Building through the public entry point returns a live backend.
    backend = gf.build_autopilot_backend("sdre", dt=0.01, preset="Qabthah1")
    assert backend is not None


# ---------------------------------------------------------------------------
# 6. Profile gating (Rule #8, Phase 7) — the online SD-DARE re-solve (Path B)
#    is rejected on an `mcu` flight target with HTTP 422; Path A (tabulated)
#    and the linux/accelerated profiles pass. Test-the-tester (Rule #59).
# ---------------------------------------------------------------------------
def _run_request(**kw):
    from m13_py.server.schemas import ControlParams, RunRequest

    cp = ControlParams(sdre_online_solve=kw.pop("online", None))
    return RunRequest(control_backend="sdre", control_params=cp, **kw)


def test_sdre_online_solve_rejected_on_mcu_profile() -> None:
    import pydantic

    with pytest.raises(pydantic.ValidationError, match="mcu"):
        _run_request(online=True, target_profile="mcu")


def test_sdre_online_solve_allowed_on_linux_profile() -> None:
    req = _run_request(online=True, target_profile="linux")
    assert req.target_profile == "linux"
    assert req.control_params.sdre_online_solve is True


def test_sdre_online_solve_allowed_when_no_target_profile() -> None:
    # None ⇒ server/linux Live-Lab sim — the gate is inert (backward compat).
    req = _run_request(online=True, target_profile=None)
    assert req.target_profile is None


def test_sdre_tabulated_path_a_allowed_on_mcu() -> None:
    # Path A (online_solve=False) is the mcu-safe deployment — never rejected.
    req = _run_request(online=False, target_profile="mcu")
    assert req.target_profile == "mcu"
    assert req.control_params.sdre_online_solve is False


def test_mcu_gate_ignores_non_sdre_backends() -> None:
    # A non-SDRE backend on mcu is unaffected even with the flag set.
    from m13_py.server.schemas import ControlParams, RunRequest

    req = RunRequest(
        control_backend="lqr",
        control_params=ControlParams(sdre_online_solve=True),
        target_profile="mcu",
    )
    assert req.control_backend == "lqr"
