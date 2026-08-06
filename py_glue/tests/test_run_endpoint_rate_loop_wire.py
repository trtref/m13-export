"""Wire-level tests for J-UI-REACH-PH2.2 — rate-loop tuning.

Mirrors:
  - ``test_run_endpoint_attitude_loop_wire.py`` (PH2.1 — outer attitude)
  - ``test_run_endpoint_pid_per_axis_wire.py`` (P1.2 — inner rate gains)

The rate-loop fields apply to the inner layer of the cascade (Accel →
Attitude → Rate). They tune the gyro low-pass filter (legacy α scalar
or Zarchan dt-aware cutoff), the per-axis moment saturation Vector3,
and the per-axis integrator clamp Vector3.

Covered:
- 8 operator + 3 expert fields accepted by Pydantic.
- Endpoint POST /api/runs accepts payloads with rate-loop overrides.
- Omitted fields fall through to C++ canonical defaults (bit-exact
  pre-PH2.2 — Rule #20).
- Audience tagging applied correctly (8 operator + 3 expert).
- Out-of-range rejected at Pydantic level (clamp envelope).
- Factory writes Vector3 fields via defensive guard (only when ≥1 axis
  override; LPF scalars assigned independently).
- ``Kaw_back_calc`` binding regression — previously orphaned (F46),
  now reachable from Python.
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


OPERATOR_FIELDS = [
    "omega_lpf_alpha",
    "omega_lpf_cutoff_hz",
    "moment_max_roll",
    "moment_max_pitch",
    "moment_max_yaw",
    "integrator_clamp_roll",
    "integrator_clamp_pitch",
    "integrator_clamp_yaw",
]
EXPERT_FIELDS = [
    "kaw_back_calc_roll",
    "kaw_back_calc_pitch",
    "kaw_back_calc_yaw",
]


# ──────────────────────────────────────────────────────────────────────
# Pydantic-level
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_rate_loop_fields_default_none():
    """All 8 operator + 3 expert rate-loop fields default to None."""
    p = schemas.ControlParams()
    for field in OPERATOR_FIELDS + EXPERT_FIELDS:
        assert getattr(p, field) is None, (
            f"{field} default should be None to preserve bit-exact "
            "pre-PH2.2 (Rule #20)"
        )


def test_pydantic_rate_loop_accepts_full_set():
    """All rate-loop fields accept finite numeric overrides."""
    p = schemas.ControlParams(
        omega_lpf_alpha=0.5,
        omega_lpf_cutoff_hz=10.0,
        moment_max_roll=1.0,
        moment_max_pitch=10.0,
        moment_max_yaw=8.0,
        integrator_clamp_roll=2.0,
        integrator_clamp_pitch=10.0,
        integrator_clamp_yaw=7.5,
        kaw_back_calc_roll=0.1,
        kaw_back_calc_pitch=0.2,
        kaw_back_calc_yaw=0.15,
    )
    assert p.omega_lpf_alpha == 0.5
    assert p.omega_lpf_cutoff_hz == 10.0
    assert p.moment_max_pitch == 10.0
    assert p.integrator_clamp_yaw == 7.5
    assert p.kaw_back_calc_roll == 0.1


def test_pydantic_rate_loop_envelope_rejects_negative():
    """All ge=0.0 envelopes reject negatives."""
    with pytest.raises(Exception):  # noqa: BLE001
        schemas.ControlParams(omega_lpf_alpha=-0.1)
    with pytest.raises(Exception):
        schemas.ControlParams(moment_max_pitch=-1.0)
    with pytest.raises(Exception):
        schemas.ControlParams(integrator_clamp_yaw=-2.0)


def test_pydantic_rate_loop_envelope_caps_alpha_at_one():
    """omega_lpf_alpha is a filter blend factor ∈ [0, 1] — reject > 1."""
    with pytest.raises(Exception):
        schemas.ControlParams(omega_lpf_alpha=1.5)


def test_pydantic_rate_loop_envelope_caps_cutoff_at_1khz():
    """omega_lpf_cutoff_hz is le=1000 (sane upper bound for body-rate gyro)."""
    with pytest.raises(Exception):
        schemas.ControlParams(omega_lpf_cutoff_hz=5000.0)


def test_pydantic_rate_loop_envelope_caps_moment_max():
    """moment_max axes are le=1000 N·m — reject obvious typos."""
    with pytest.raises(Exception):
        schemas.ControlParams(moment_max_pitch=99999.0)


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_audience_tagging_operator_fields():
    """The 8 rate-loop fields surfaced on Page 3.4 are tagged ``operator``."""
    fields = schemas.ControlParams.model_fields
    for name in OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert extra is not None, f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name} audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_audience_tagging_expert_fields():
    """The 3 rate-loop Kaw fields are tagged ``expert`` (not in Page 3.4)."""
    fields = schemas.ControlParams.model_fields
    for name in EXPERT_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert extra is not None
        assert extra.get("audience") == "expert", (
            f"{name} audience tag should be 'expert', got "
            f"{extra.get('audience')!r}"
        )
        assert "Consumer:" in (info.description or ""), (
            f"{name} description must name its consumer (Rule #47 expert)"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_baseline_without_rate_loop():
    """Baseline payload without rate-loop override returns 200 (bit-exact)."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_full_rate_loop_override():
    """Payload with all 8 operator rate-loop overrides returns 200."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "omega_lpf_alpha": 0.5,
        "omega_lpf_cutoff_hz": 10.0,
        "moment_max_roll": 1.0,
        "moment_max_pitch": 10.0,
        "moment_max_yaw": 8.0,
        "integrator_clamp_roll": 2.0,
        "integrator_clamp_pitch": 10.0,
        "integrator_clamp_yaw": 7.5,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_lpf_cutoff_only():
    """Most common workflow — switch to the dt-aware Zarchan cutoff."""
    payload = _baseline_payload()
    payload["control_params"] = {"omega_lpf_cutoff_hz": 20.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_moment_max_pitch_only():
    """Per-axis Vector3 partial override — only pitch axis."""
    payload = _baseline_payload()
    payload["control_params"] = {"moment_max_pitch": 8.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_expert_kaw_back_calc():
    """Expert Kaw_back_calc accepted on the wire without UI exposure."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "kaw_back_calc_pitch": 0.3,
        "kaw_back_calc_yaw": 0.2,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_out_of_range_alpha():
    """omega_lpf_alpha > 1 returns 422."""
    payload = _baseline_payload()
    payload["control_params"] = {"omega_lpf_alpha": 2.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


def test_endpoint_rejects_negative_moment_max():
    """Negative moment_max returns 422."""
    payload = _baseline_payload()
    payload["control_params"] = {"moment_max_pitch": -5.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Factory-level: _apply_pid_gains writes rate-loop fields correctly
# ──────────────────────────────────────────────────────────────────────


def test_factory_applies_rate_loop_partial():
    """Factory writes only set fields, preserving C++ defaults for unset."""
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
            # PH2.2 fields
            self.omega_lpf_alpha = 0.7
            self.omega_lpf_cutoff_hz = 0.0
            self.moment_max = np.array([0.5, 5.0, 5.0])
            self.integrator_clamp = np.array([1.0, 5.0, 5.0])
            self.Kaw_back_calc = np.array([0.0, 0.0, 0.0])

    # Partial: only LPF cutoff
    cfg = _FakeCfg()
    p = schemas.ControlParams(omega_lpf_cutoff_hz=20.0)
    gnc_factories._apply_pid_gains(cfg, p)
    assert cfg.omega_lpf_cutoff_hz == 20.0
    assert cfg.omega_lpf_alpha == 0.7  # untouched
    assert list(cfg.moment_max) == [0.5, 5.0, 5.0]  # untouched (no per-axis set)
    assert list(cfg.integrator_clamp) == [1.0, 5.0, 5.0]  # untouched

    # Vector3 partial: only moment_max pitch
    cfg = _FakeCfg()
    p = schemas.ControlParams(moment_max_pitch=10.0)
    gnc_factories._apply_pid_gains(cfg, p)
    assert list(cfg.moment_max) == [0.5, 10.0, 5.0]  # roll/pitch/yaw order


def test_factory_applies_rate_loop_kaw_orphan_reachable():
    """Regression: the rate-loop Kaw_back_calc was unbound pre-PH2.2.
    The factory now writes it just like Kaw_att_back_calc from PH2.1."""
    import numpy as np

    from m13_py.server import gnc_factories

    class _FakeCfg:
        def __init__(self) -> None:
            for axis in ("pitch", "yaw", "roll"):
                for gain in ("Kp", "Ki", "Kd"):
                    setattr(self, f"{gain}_rate_{axis}", 0.0)
            for attr in (
                "K_att_pitch", "K_att_yaw", "K_att_roll",
                "K_att_i_pitch", "K_att_i_yaw", "K_att_i_roll",
                "omega_lpf_alpha", "omega_lpf_cutoff_hz",
                "att_integrator_leak_hz", "omega_cmd_max",
            ):
                setattr(self, attr, 0.0)
            self.att_integrator_clamp = np.array([1.0, 1.0, 1.0])
            self.Kaw_att_back_calc = np.array([0.0, 0.0, 0.0])
            self.moment_max = np.array([0.5, 5.0, 5.0])
            self.integrator_clamp = np.array([1.0, 5.0, 5.0])
            self.Kaw_back_calc = np.array([0.0, 0.0, 0.0])

    cfg = _FakeCfg()
    p = schemas.ControlParams(kaw_back_calc_pitch=0.3, kaw_back_calc_yaw=0.15)
    gnc_factories._apply_pid_gains(cfg, p)
    assert list(cfg.Kaw_back_calc) == [0.0, 0.3, 0.15]
