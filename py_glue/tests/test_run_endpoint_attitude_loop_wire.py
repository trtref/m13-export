"""Wire-level tests for J-UI-REACH-PH2.1 — outer attitude-loop tuning.

Mirrors the test patterns from:
  - ``test_run_endpoint_pid_per_axis_wire.py`` (P1.2 — inner rate loop)
  - ``test_run_endpoint_integrator_wire.py`` (P1.1)

The attitude-loop fields apply to the middle layer of the cascade
(Accel → Attitude → Rate). Without integral action HERE the cascade
structurally cannot drive SS-attitude-error to zero on a damped plant.

Covered:
- Pydantic validation accepts the 11 operator fields + 3 expert fields.
- Endpoint POST /api/runs accepts a payload with attitude-loop overrides
  (no 422).
- Omitted attitude-loop fields fall through to C++ canonical defaults
  (bit-exact pre-PH2.1 — Rule #20).
- Audience tagging is correctly applied (11 operator + 3 expert).
- Out-of-range values are rejected at Pydantic level (clamp envelope).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    """Minimal RunRequest payload that runs to completion."""
    return {
        "preset": "Qabthah1",
        "duration": 0.5,
        "dt": 0.01,
        "control_backend": "pid-cascade",
    }


# ──────────────────────────────────────────────────────────────────────
# Pydantic-level: field acceptance, defaults, validation envelope
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_attitude_loop_fields_default_none():
    """All 11 operator + 3 expert attitude-loop fields default to None."""
    p = schemas.ControlParams()
    operator_fields = [
        "k_att_pitch",
        "k_att_yaw",
        "k_att_roll",
        "k_att_i_pitch",
        "k_att_i_yaw",
        "k_att_i_roll",
        "att_integrator_clamp_roll",
        "att_integrator_clamp_pitch",
        "att_integrator_clamp_yaw",
        "att_integrator_leak_hz",
        "omega_cmd_max",
    ]
    expert_fields = [
        "kaw_att_back_calc_roll",
        "kaw_att_back_calc_pitch",
        "kaw_att_back_calc_yaw",
    ]
    for field in operator_fields + expert_fields:
        assert getattr(p, field) is None, (
            f"{field} default should be None to preserve bit-exact "
            "pre-PH2.1 behaviour (Rule #20)"
        )


def test_pydantic_attitude_loop_accepts_full_set():
    """All attitude-loop fields accept finite numeric overrides."""
    p = schemas.ControlParams(
        k_att_pitch=6.0,
        k_att_yaw=5.0,
        k_att_roll=4.5,
        k_att_i_pitch=2.0,
        k_att_i_yaw=1.5,
        k_att_i_roll=1.0,
        att_integrator_clamp_roll=0.5,
        att_integrator_clamp_pitch=0.8,
        att_integrator_clamp_yaw=0.7,
        att_integrator_leak_hz=0.08,
        omega_cmd_max=10.0,
        kaw_att_back_calc_roll=0.1,
        kaw_att_back_calc_pitch=0.2,
        kaw_att_back_calc_yaw=0.15,
    )
    assert p.k_att_pitch == 6.0
    assert p.k_att_i_pitch == 2.0
    assert p.att_integrator_clamp_pitch == 0.8
    assert p.att_integrator_leak_hz == 0.08
    assert p.omega_cmd_max == 10.0
    assert p.kaw_att_back_calc_pitch == 0.2


def test_pydantic_attitude_loop_envelope_rejects_negative():
    """All attitude-loop fields enforce ge=0.0 (no negative gains)."""
    with pytest.raises(Exception):  # noqa: BLE001 — Pydantic ValidationError
        schemas.ControlParams(k_att_pitch=-1.0)
    with pytest.raises(Exception):
        schemas.ControlParams(att_integrator_leak_hz=-0.1)
    with pytest.raises(Exception):
        schemas.ControlParams(omega_cmd_max=-5.0)


def test_pydantic_attitude_loop_envelope_rejects_over_max():
    """All attitude-loop fields enforce le=100.0 to keep operator within
    the physically-sensible envelope (Rule #32 territory)."""
    with pytest.raises(Exception):
        schemas.ControlParams(k_att_pitch=1000.0)
    with pytest.raises(Exception):
        schemas.ControlParams(omega_cmd_max=500.0)


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_audience_tagging_operator_fields():
    """The 11 attitude-loop fields surfaced on Page 3.4 are tagged
    ``operator`` so check_param_audience accepts them as wired."""
    fields = schemas.ControlParams.model_fields
    operator_fields = [
        "k_att_pitch",
        "k_att_yaw",
        "k_att_roll",
        "k_att_i_pitch",
        "k_att_i_yaw",
        "k_att_i_roll",
        "att_integrator_clamp_roll",
        "att_integrator_clamp_pitch",
        "att_integrator_clamp_yaw",
        "att_integrator_leak_hz",
        "omega_cmd_max",
    ]
    for name in operator_fields:
        info = fields[name]
        extra = info.json_schema_extra
        assert extra is not None, f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name} audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_audience_tagging_expert_fields():
    """The 3 anti-windup back-calc fields are tagged ``expert`` (not
    surfaced on Page 3.4; reachable via API for tuning research)."""
    fields = schemas.ControlParams.model_fields
    for name in (
        "kaw_att_back_calc_roll",
        "kaw_att_back_calc_pitch",
        "kaw_att_back_calc_yaw",
    ):
        info = fields[name]
        extra = info.json_schema_extra
        assert extra is not None
        assert extra.get("audience") == "expert", (
            f"{name} audience tag should be 'expert', got "
            f"{extra.get('audience')!r}"
        )
        assert "Consumer:" in (info.description or ""), (
            f"{name} description must name its consumer (Rule #47 expert "
            "field discipline)"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire: POST /api/runs accepts payloads with attitude overrides
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_baseline_without_attitude_loop():
    """Baseline payload without any attitude-loop override returns 200
    (bit-exact pre-PH2.1 — Rule #20)."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "preset" in body and "duration" in body


def test_endpoint_accepts_full_attitude_loop_override():
    """Payload with all 11 operator attitude-loop overrides returns 200."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "k_att_pitch": 6.0,
        "k_att_yaw": 5.0,
        "k_att_roll": 4.5,
        "k_att_i_pitch": 2.0,
        "k_att_i_yaw": 1.5,
        "k_att_i_roll": 1.0,
        "att_integrator_clamp_roll": 0.5,
        "att_integrator_clamp_pitch": 0.8,
        "att_integrator_clamp_yaw": 0.7,
        "att_integrator_leak_hz": 0.08,
        "omega_cmd_max": 10.0,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_attitude_loop_override():
    """Setting only one attitude-loop field (k_att_i_pitch) — the most
    common SS-error-closure workflow — returns 200."""
    payload = _baseline_payload()
    payload["control_params"] = {"k_att_i_pitch": 2.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_expert_kaw_back_calc():
    """Expert back-calc fields are accepted on the wire even without UI
    exposure (per-axis Vector3 → Kaw_att_back_calc[idx])."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "kaw_att_back_calc_pitch": 0.3,
        "kaw_att_back_calc_yaw": 0.2,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_out_of_range_attitude_gain():
    """Pydantic clamp envelope rejects out-of-range attitude gains with
    a 422 (Rule #13 fail-loud)."""
    payload = _baseline_payload()
    payload["control_params"] = {"k_att_pitch": -1.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422, resp.text


def test_endpoint_rejects_out_of_range_omega_cmd_max():
    """omega_cmd_max above the 100 rad/s envelope returns 422."""
    payload = _baseline_payload()
    payload["control_params"] = {"omega_cmd_max": 999.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422, resp.text


def test_endpoint_rejects_out_of_range_leak():
    """Negative leak rate returns 422 (the leak is a frequency, ge=0)."""
    payload = _baseline_payload()
    payload["control_params"] = {"att_integrator_leak_hz": -0.5}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422, resp.text


# ──────────────────────────────────────────────────────────────────────
# Factory-level: _apply_pid_gains applies attitude-loop overrides
# ──────────────────────────────────────────────────────────────────────


def test_factory_applies_attitude_gains_to_cfg():
    """The factory wires every attitude-loop field that is set,
    preserving C++ defaults for unset ones (Rule #20 bit-exact)."""
    import numpy as np

    from m13_py.server import gnc_factories

    class _FakeCfg:
        def __init__(self) -> None:
            for axis in ("pitch", "yaw", "roll"):
                for gain in ("Kp", "Ki", "Kd"):
                    setattr(self, f"{gain}_rate_{axis}", 0.0)
            self.K_att_pitch = 4.0
            self.K_att_yaw = 4.0
            self.K_att_roll = 4.0
            self.K_att_i_pitch = 0.0
            self.K_att_i_yaw = 0.0
            self.K_att_i_roll = 0.0
            self.att_integrator_clamp = np.array([1.0, 1.0, 1.0])
            self.Kaw_att_back_calc = np.array([0.0, 0.0, 0.0])
            self.att_integrator_leak_hz = 0.0
            self.omega_cmd_max = 5.0

    # Partial: only pitch I + leak
    cfg = _FakeCfg()
    p = schemas.ControlParams(k_att_i_pitch=2.0, att_integrator_leak_hz=0.08)
    gnc_factories._apply_pid_gains(cfg, p)
    assert cfg.K_att_i_pitch == 2.0
    assert cfg.K_att_i_yaw == 0.0  # untouched
    assert cfg.K_att_i_roll == 0.0  # untouched
    assert cfg.att_integrator_leak_hz == 0.08
    assert cfg.omega_cmd_max == 5.0  # untouched
    assert list(cfg.att_integrator_clamp) == [1.0, 1.0, 1.0]  # untouched

    # Vector3 clamp: per-axis order roll/pitch/yaw
    cfg = _FakeCfg()
    p = schemas.ControlParams(att_integrator_clamp_pitch=0.5)
    gnc_factories._apply_pid_gains(cfg, p)
    assert list(cfg.att_integrator_clamp) == [1.0, 0.5, 1.0]
