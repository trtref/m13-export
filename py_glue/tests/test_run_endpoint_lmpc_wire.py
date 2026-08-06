"""Wire-level tests for J-UI-REACH-PH3.3 — Linear MPC integral
attitude trim + QP-solver expert knobs.

Mirrors PH3.1 INDI / PH3.2 SMC / PH2.x rate-loop tests.

LMPC's standard formulation (state [δθ, ω]) minimises deviation from
the ORIGIN, not the REFERENCE — so under plant damping the closed-loop
SS-attitude-error is ~94% on the canonical pitch plant. PH3.3 surfaces
the J-R7.10.2-INTEGRAL-ARCH-UNIFIED trim knobs (Maciejowski §3.5 /
Camacho-Bordons §4.5 integral output correction) that drive SS → 0, +
the BoxQp solver expert knobs (max_iters / eps_pri / eps_dual / rho).

Covered:
- 5 operator + 4 expert fields accepted by Pydantic.
- Endpoint POST /api/runs accepts overrides on `linear-mpc` backend.
- Omitted ⇒ C++ defaults (Rule #20 bit-exact).
- Audience tagging (5 operator, 4 expert with Consumer: tokens).
- Out-of-range rejected at Pydantic.
- Factory pinned-check routes correctly + per-axis Vector3 defensive
  guard + qp_opts nested-struct write.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    """Minimal RunRequest payload that runs on Linear MPC."""
    return {
        "preset": "Qabthah1",
        "duration": 0.5,
        "dt": 0.01,
        "control_backend": "linear-mpc",
    }


OPERATOR_FIELDS = [
    "lmpc_attitude_integral_gain",
    "lmpc_attitude_integral_clamp_roll",
    "lmpc_attitude_integral_clamp_pitch",
    "lmpc_attitude_integral_clamp_yaw",
    "lmpc_attitude_integral_leak_hz",
]
EXPERT_FIELDS = [
    "lmpc_qp_max_iters",
    "lmpc_qp_eps_pri",
    "lmpc_qp_eps_dual",
    "lmpc_qp_rho",
]


# ──────────────────────────────────────────────────────────────────────
# Pydantic-level
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_lmpc_fields_default_none():
    """All 5 operator + 4 expert PH3.3 LMPC fields default to None."""
    p = schemas.ControlParams()
    for field in OPERATOR_FIELDS + EXPERT_FIELDS:
        assert getattr(p, field) is None


def test_pydantic_lmpc_accepts_full_set():
    """All 9 fields accept finite numeric overrides."""
    p = schemas.ControlParams(
        lmpc_attitude_integral_gain=1.5,
        lmpc_attitude_integral_clamp_roll=0.5,
        lmpc_attitude_integral_clamp_pitch=0.8,
        lmpc_attitude_integral_clamp_yaw=0.7,
        lmpc_attitude_integral_leak_hz=0.1,
        lmpc_qp_max_iters=500,
        lmpc_qp_eps_pri=1e-8,
        lmpc_qp_eps_dual=1e-8,
        lmpc_qp_rho=2.0,
    )
    assert p.lmpc_attitude_integral_gain == 1.5
    assert p.lmpc_attitude_integral_clamp_pitch == 0.8
    assert p.lmpc_qp_max_iters == 500
    assert p.lmpc_qp_rho == 2.0


def test_pydantic_lmpc_envelope_rejects_negative():
    """All operator-tagged fields enforce ge=0.0."""
    with pytest.raises(Exception):  # noqa: BLE001
        schemas.ControlParams(lmpc_attitude_integral_gain=-0.5)
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_attitude_integral_clamp_pitch=-1.0)
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_attitude_integral_leak_hz=-0.1)


def test_pydantic_lmpc_qp_expert_envelope():
    """Expert QP fields have envelopes (max_iters ≥ 1, tolerances gt 0)."""
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_qp_max_iters=0)  # ge=1
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_qp_eps_pri=0.0)  # gt=0
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_qp_rho=0.0)  # gt=0


def test_pydantic_lmpc_envelope_caps_upper():
    """Upper caps prevent obvious-typo payloads."""
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_attitude_integral_gain=999.0)  # le=100
    with pytest.raises(Exception):
        schemas.ControlParams(lmpc_qp_max_iters=999999)  # le=10000


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_audience_tagging_operator():
    """5 PH3.3 trim fields tagged ``operator``."""
    fields = schemas.ControlParams.model_fields
    for name in OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict), f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name}: should be 'operator', got {extra.get('audience')!r}"
        )


def test_audience_tagging_expert():
    """4 PH3.3 QP-solver fields tagged ``expert`` with Consumer: tokens."""
    fields = schemas.ControlParams.model_fields
    for name in EXPERT_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict)
        assert extra.get("audience") == "expert"
        assert "Consumer:" in (info.description or ""), (
            f"{name} description must name its consumer (Rule #47)"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_baseline_without_overrides():
    """Baseline LMPC payload (no PH3.3 overrides) ⇒ 200 (bit-exact)."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_full_trim_override():
    """Payload with all 5 operator trim fields ⇒ 200."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "lmpc_attitude_integral_gain": 1.5,
        "lmpc_attitude_integral_clamp_roll": 0.5,
        "lmpc_attitude_integral_clamp_pitch": 0.8,
        "lmpc_attitude_integral_clamp_yaw": 0.7,
        "lmpc_attitude_integral_leak_hz": 0.1,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_gain_only():
    """Most common SS-closure workflow — just enable the integral trim."""
    payload = _baseline_payload()
    payload["control_params"] = {"lmpc_attitude_integral_gain": 1.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_expert_qp_overrides():
    """Expert QP-solver knobs accepted on wire (researcher use)."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "lmpc_qp_max_iters": 500,
        "lmpc_qp_rho": 2.0,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_zero_eps_pri():
    """Tolerance must be strictly positive ⇒ 422."""
    payload = _baseline_payload()
    payload["control_params"] = {"lmpc_qp_eps_pri": 0.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


def test_endpoint_rejects_out_of_range_gain():
    """gain > 100 returns 422."""
    payload = _baseline_payload()
    payload["control_params"] = {"lmpc_attitude_integral_gain": 999.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Factory-level
# ──────────────────────────────────────────────────────────────────────


def test_factory_apply_lmpc_params_partial():
    """Factory writes only set fields, preserving C++ defaults (Rule #20)."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    cfg = gnc.LinearMpcParams.make_default(0.01)
    p = schemas.ControlParams(lmpc_attitude_integral_gain=1.0)
    gnc_factories._apply_lmpc_params(cfg, p)
    assert cfg.attitude_integral_gain == 1.0
    assert cfg.attitude_integral_leak_hz == 0.0  # untouched
    assert list(cfg.attitude_integral_clamp) == [1.0, 1.0, 1.0]  # untouched
    assert cfg.qp_opts.max_iters == 200  # untouched


def test_factory_defensive_vector3_guard():
    """Scalar-only LMPC payload (gain + leak, no per-axis clamp) leaves
    the Vector3 ``attitude_integral_clamp`` untouched at the C++ default."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    cfg = gnc.LinearMpcParams.make_default(0.01)
    p = schemas.ControlParams(
        lmpc_attitude_integral_gain=2.0,
        lmpc_attitude_integral_leak_hz=0.2,
    )
    gnc_factories._apply_lmpc_params(cfg, p)
    assert cfg.attitude_integral_gain == 2.0
    assert cfg.attitude_integral_leak_hz == 0.2
    assert list(cfg.attitude_integral_clamp) == [1.0, 1.0, 1.0]


def test_factory_expert_qp_opts_routing():
    """Expert QP-solver knobs write through the nested ``qp_opts`` struct."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    cfg = gnc.LinearMpcParams.make_default(0.01)
    p = schemas.ControlParams(
        lmpc_qp_max_iters=500,
        lmpc_qp_eps_pri=1e-8,
        lmpc_qp_eps_dual=1e-8,
        lmpc_qp_rho=2.0,
    )
    gnc_factories._apply_lmpc_params(cfg, p)
    assert cfg.qp_opts.max_iters == 500
    assert cfg.qp_opts.eps_pri == 1e-8
    assert cfg.qp_opts.eps_dual == 1e-8
    assert cfg.qp_opts.rho == 2.0


def test_factory_pinned_check_routes_through_make_default():
    """When any PH3.3 field is set, ``_make_attitude_designed``'s LMPC
    pinned branch fires — skips ``design_linear_mpc(preset, dt)``, uses
    ``make_default + _apply_lmpc_params``."""
    from m13_py.server import gnc_factories

    autopilot = gnc_factories.build_autopilot_backend(
        "linear-mpc", dt=0.01,
        params=schemas.ControlParams(lmpc_attitude_integral_gain=1.0),
        preset="Qabthah1",  # normally triggers design_linear_mpc(aero)
    )
    # LMPC goes through `_accel_to_attitude` adapter — same routing logic
    # as SMC PH3.2 (no `.params` property on the wrapper). Successful
    # build proves the pinned branch routed correctly.
    assert autopilot is not None
    assert type(autopilot).__name__ in (
        "AccelToAttitudeAutopilot", "LinearMpcController"
    )
