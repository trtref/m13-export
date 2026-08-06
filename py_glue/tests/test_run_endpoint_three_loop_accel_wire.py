"""Wire-level tests for J-UI-REACH-PH2.3 — three-loop outer accel-loop tuning.

Mirrors:
  - ``test_run_endpoint_rate_loop_wire.py`` (PH2.2 — PID rate-loop)
  - ``test_run_endpoint_attitude_loop_wire.py`` (PH2.1 — outer attitude)

The three-loop autopilot is the cascade Accel → Rate → Damping
(Garnell §VII). Pre-PH2.3 the wizard could tune K_a/K_q/K_d/K_roll +
moment_max, but the OUTER accel loop's lead time constant + integrator
+ anti-windup clamp ran C++ canonical defaults (T_a=0 ⇒ pure-P,
K_i_a=0 ⇒ no integral, accel_int_clamp=1.0). The 3 operator fields
exposed here are the project three-loop tuning knobs that close the
SS-accel error on type-0 plants.

Covered:
- 3 operator + 1 expert (default_dt) fields accepted by Pydantic.
- Endpoint POST /api/runs accepts payloads with accel-loop overrides
  on the three-loop backend.
- Omitted fields fall through to C++ canonical defaults (bit-exact
  pre-PH2.3 — Rule #20).
- Audience tagging correct (3 operator + 1 expert with Consumer:).
- Out-of-range rejected at Pydantic envelope.
- Factory writes scalars 1:1, untouched fields preserved.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    """Minimal RunRequest payload that runs to completion on three-loop."""
    return {
        "preset": "Qabthah1",
        "duration": 0.5,
        "dt": 0.01,
        "control_backend": "three-loop",
    }


OPERATOR_FIELDS = [
    "three_loop_t_a",
    "three_loop_k_i_a",
    "three_loop_accel_int_clamp",
]
EXPERT_FIELDS = ["three_loop_default_dt"]


# ──────────────────────────────────────────────────────────────────────
# Pydantic-level
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_three_loop_accel_fields_default_none():
    """All 3 operator + 1 expert PH2.3 fields default to None."""
    p = schemas.ControlParams()
    for field in OPERATOR_FIELDS + EXPERT_FIELDS:
        assert getattr(p, field) is None, (
            f"{field} default should be None to preserve bit-exact "
            "pre-PH2.3 (Rule #20)"
        )


def test_pydantic_three_loop_accel_accepts_full_set():
    """All PH2.3 fields accept finite numeric overrides."""
    p = schemas.ControlParams(
        three_loop_t_a=0.15,
        three_loop_k_i_a=3.0,
        three_loop_accel_int_clamp=2.0,
        three_loop_default_dt=0.005,
    )
    assert p.three_loop_t_a == 0.15
    assert p.three_loop_k_i_a == 3.0
    assert p.three_loop_accel_int_clamp == 2.0
    assert p.three_loop_default_dt == 0.005


def test_pydantic_three_loop_accel_envelope_rejects_negative():
    """All ge=0.0 envelopes reject negatives (gt=0.0 for default_dt)."""
    with pytest.raises(Exception):  # noqa: BLE001
        schemas.ControlParams(three_loop_t_a=-0.1)
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_k_i_a=-1.0)
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_accel_int_clamp=-2.0)
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_default_dt=0.0)  # gt=0


def test_pydantic_three_loop_accel_caps_at_envelope_upper():
    """All envelopes have upper caps to keep operator within sensible
    physical range (Rule #32 territory)."""
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_t_a=100.0)  # le=10
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_k_i_a=1e6)  # le=1e4
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_accel_int_clamp=1e4)  # le=1e3
    with pytest.raises(Exception):
        schemas.ControlParams(three_loop_default_dt=10.0)  # le=1.0


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_audience_tagging_operator_fields():
    """The 3 accel-loop tuning fields surfaced on Page 3.4 are tagged
    ``operator`` so check_param_audience accepts them as wired."""
    fields = schemas.ControlParams.model_fields
    for name in OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert extra is not None, f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name} audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_audience_tagging_default_dt_expert():
    """default_dt is tagged ``expert`` (cold-start replay debug knob,
    operator never tunes it — the runtime dt comes from the closed-loop
    runner, not this default)."""
    fields = schemas.ControlParams.model_fields
    info = fields["three_loop_default_dt"]
    extra = info.json_schema_extra
    assert extra is not None
    assert extra.get("audience") == "expert"
    assert "Consumer:" in (info.description or ""), (
        "expert field must name its consumer (Rule #47 discipline)"
    )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_baseline_without_accel_loop():
    """Baseline three-loop payload without accel-loop overrides ⇒ 200."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "preset" in body and "duration" in body


def test_endpoint_accepts_full_accel_loop_override():
    """Payload with all 3 operator accel-loop overrides returns 200."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "three_loop_t_a": 0.15,
        "three_loop_k_i_a": 3.0,
        "three_loop_accel_int_clamp": 2.0,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_k_i_a_only():
    """The most common workflow — just close SS-accel-error with K_i_a."""
    payload = _baseline_payload()
    payload["control_params"] = {"three_loop_k_i_a": 5.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_expert_default_dt():
    """Expert default_dt accepted on the wire without UI exposure."""
    payload = _baseline_payload()
    payload["control_params"] = {"three_loop_default_dt": 0.005}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_out_of_range_t_a():
    """T_a > 10 s returns 422 (clearly nonsensical lead constant)."""
    payload = _baseline_payload()
    payload["control_params"] = {"three_loop_t_a": 100.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


def test_endpoint_rejects_zero_default_dt():
    """default_dt must be strictly positive (division by 0 hazard)."""
    payload = _baseline_payload()
    payload["control_params"] = {"three_loop_default_dt": 0.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Factory-level: _apply_three_loop_gains applies accel-loop overrides
# ──────────────────────────────────────────────────────────────────────


def test_factory_applies_accel_loop_overrides_partial():
    """Factory writes only set fields, preserving C++ defaults (Rule #20)."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    # Partial: only K_i_a — most common SS-closure workflow
    cfg = gnc.ThreeLoopAutopilotParams()
    p = schemas.ControlParams(three_loop_k_i_a=5.0)
    gnc_factories._apply_three_loop_gains(cfg, p)
    assert cfg.K_i_a == 5.0
    assert cfg.T_a == 0.0  # untouched ⇒ legacy default
    assert cfg.accel_int_clamp == 1.0  # untouched ⇒ legacy default
    assert cfg.default_dt == 0.001  # untouched ⇒ legacy default

    # Full: all 4 fields set
    cfg = gnc.ThreeLoopAutopilotParams()
    p = schemas.ControlParams(
        three_loop_t_a=0.15,
        three_loop_k_i_a=3.0,
        three_loop_accel_int_clamp=2.0,
        three_loop_default_dt=0.005,
    )
    gnc_factories._apply_three_loop_gains(cfg, p)
    assert cfg.T_a == 0.15
    assert cfg.K_i_a == 3.0
    assert cfg.accel_int_clamp == 2.0
    assert cfg.default_dt == 0.005


def test_factory_accel_loop_counts_as_operator_tuned():
    """Setting only an accel-loop field marks the controller as operator-
    tuned (bypassing the lift-inertia auto-scaling that the unmodified
    default chain would apply — same precedence as K_a/K_q/K_d/K_roll/
    moment_max from earlier sessions)."""
    from m13_py.server import gnc_factories

    # Mock a params object with only three_loop_k_i_a set
    p = schemas.ControlParams(three_loop_k_i_a=5.0)
    autopilot = gnc_factories._make_three_loop(p, lift_inertia_kgm2=2.5)
    # The mere fact that _make_three_loop succeeded with a non-None
    # lift_inertia_kgm2 + operator override exercises the
    # `operator_tuned` branch. We assert the resulting C++ K_i_a
    # carries the operator's value (not a scaled default).
    # NOTE: ``params`` is a pybind property, not a method.
    assert autopilot.params.K_i_a == 5.0
