"""Wire-level tests for J-UI-REACH-PH3.1 — INDI operator-tunable knobs.

Mirrors:
  - ``test_run_endpoint_three_loop_accel_wire.py`` (PH2.3 — three-loop)
  - ``test_run_endpoint_rate_loop_wire.py`` (PH2.2 — PID rate-loop)

INDI is the Sieberling-Chu-Mulder inner-loop autopilot. Pre-PH3.1 the
factory ``_make_indi(dt)`` ignored every operator field entirely —
hard-coded ``default_dt`` from the runner + identity G. The 3×3
control-effectiveness matrix stays design-time (IndiInspectorPane
R3.3.9 SVD preview, NOT operator-tunable per plan); PH3.1 adds the 5
run-time operator knobs that complement the design-time G preview +
2 expert numeric/replay knobs reachable via API.

Covered:
- 5 operator + 2 expert fields accepted by Pydantic.
- Endpoint POST /api/runs accepts payloads with INDI overrides on the
  ``dynamic-inversion`` backend.
- Omitted fields fall through to C++ canonical defaults (Rule #20).
- Audience tagging correct (5 operator + 2 expert with Consumer:).
- Out-of-range rejected at Pydantic envelope.
- Factory writes scalars 1:1 + Vector3 with defensive guard.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    """Minimal RunRequest payload that runs to completion on INDI."""
    return {
        "preset": "Qabthah1",
        "duration": 0.5,
        "dt": 0.01,
        "control_backend": "dynamic-inversion",
    }


OPERATOR_FIELDS = [
    "indi_omega_dot_cutoff_hz",
    "indi_throw_on_singular_g",
    "indi_moment_max_roll",
    "indi_moment_max_pitch",
    "indi_moment_max_yaw",
]
EXPERT_FIELDS = [
    "indi_g_pinv_damping",
    "indi_default_dt",
]


# ──────────────────────────────────────────────────────────────────────
# Pydantic-level
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_indi_fields_default_none():
    """All 5 operator + 2 expert INDI fields default to None."""
    p = schemas.ControlParams()
    for field in OPERATOR_FIELDS + EXPERT_FIELDS:
        assert getattr(p, field) is None, (
            f"{field} default should be None to preserve bit-exact "
            "pre-PH3.1 (Rule #20)"
        )


def test_pydantic_indi_accepts_full_set():
    """All INDI fields accept finite numeric / bool overrides."""
    p = schemas.ControlParams(
        indi_omega_dot_cutoff_hz=200.0,
        indi_throw_on_singular_g=True,
        indi_moment_max_roll=1.0,
        indi_moment_max_pitch=10.0,
        indi_moment_max_yaw=8.0,
        indi_g_pinv_damping=1e-4,
        indi_default_dt=0.005,
    )
    assert p.indi_omega_dot_cutoff_hz == 200.0
    assert p.indi_throw_on_singular_g is True
    assert p.indi_moment_max_pitch == 10.0
    assert p.indi_g_pinv_damping == 1e-4
    assert p.indi_default_dt == 0.005


def test_pydantic_indi_envelope_rejects_negative_or_zero():
    """Envelope rejection: cutoff > 0, moments ≥ 0, default_dt > 0."""
    with pytest.raises(Exception):  # noqa: BLE001
        schemas.ControlParams(indi_omega_dot_cutoff_hz=0.0)  # ge=1.0
    with pytest.raises(Exception):
        schemas.ControlParams(indi_moment_max_pitch=-1.0)
    with pytest.raises(Exception):
        schemas.ControlParams(indi_default_dt=0.0)  # gt=0


def test_pydantic_indi_envelope_caps_at_upper():
    """Upper caps prevent obvious-typo payloads from reaching the C++."""
    with pytest.raises(Exception):
        schemas.ControlParams(indi_omega_dot_cutoff_hz=5000.0)  # le=1000
    with pytest.raises(Exception):
        schemas.ControlParams(indi_moment_max_pitch=99999.0)  # le=1000
    with pytest.raises(Exception):
        schemas.ControlParams(indi_g_pinv_damping=2.0)  # le=1.0


# ──────────────────────────────────────────────────────────────────────
# Audience tagging (Rule #47)
# ──────────────────────────────────────────────────────────────────────


def test_audience_tagging_operator_fields():
    """The 5 INDI fields surfaced on Page 3.4 are tagged ``operator``."""
    fields = schemas.ControlParams.model_fields
    for name in OPERATOR_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict), f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name}: audience tag should be 'operator', got "
            f"{extra.get('audience')!r}"
        )


def test_audience_tagging_expert_fields():
    """The 2 numeric/replay INDI knobs are tagged ``expert`` with
    Consumer: tokens per Rule #47 discipline."""
    fields = schemas.ControlParams.model_fields
    for name in EXPERT_FIELDS:
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict)
        assert extra.get("audience") == "expert", (
            f"{name}: audience tag should be 'expert', got "
            f"{extra.get('audience')!r}"
        )
        assert "Consumer:" in (info.description or ""), (
            f"{name} description must name its consumer (Rule #47)"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_baseline_without_indi_overrides():
    """Baseline INDI payload without operator overrides ⇒ 200 (bit-exact)."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_pn_biased_indi_before_cpp_tick():
    """PN-biased offers accel/attitude; INDI requires angular acceleration.

    The mismatch used to survive request parsing and fail inside the first C++
    control tick as HTTP 500. It must now be a deterministic request-boundary
    422 naming both contracts.
    """
    payload = _baseline_payload()
    payload.update(
        {
            "guidance_backend": "pn-biased",
            "target_pose": {"position_ned": [1000.0, 0.0, -100.0]},
        }
    )
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422, resp.text
    text = resp.text
    assert "pn-biased" in text
    assert "dynamic-inversion" in text
    assert "angular_acceleration_body" in text


def test_endpoint_accepts_igc_indi_contract_pair():
    """IGC explicitly offers angular_acceleration_body, so INDI stays valid."""
    payload = _baseline_payload()
    payload.update(
        {
            "guidance_backend": "igc",
            "target_pose": {"position_ned": [1000.0, 0.0, -100.0]},
        }
    )
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_full_indi_override():
    """Payload with all 5 operator INDI overrides ⇒ 200."""
    payload = _baseline_payload()
    payload["control_params"] = {
        "indi_omega_dot_cutoff_hz": 200.0,
        "indi_throw_on_singular_g": False,  # explicit sandbox mode
        "indi_moment_max_roll": 1.0,
        "indi_moment_max_pitch": 10.0,
        "indi_moment_max_yaw": 8.0,
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_partial_cutoff_only():
    """Most common workflow — tune just the ω̇ cutoff for the airframe."""
    payload = _baseline_payload()
    payload["control_params"] = {"indi_omega_dot_cutoff_hz": 300.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_dal_b_fail_loud_toggle():
    """DAL-B switch: `throw_on_singular_g=True` flips the safety policy.
    With identity G (the factory default) the matrix is not singular, so
    the autopilot still runs successfully — the toggle just changes the
    policy, not the steady-state output."""
    payload = _baseline_payload()
    payload["control_params"] = {"indi_throw_on_singular_g": True}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_expert_pinv_damping():
    """Expert g_pinv_damping accepted on wire without UI exposure."""
    payload = _baseline_payload()
    payload["control_params"] = {"indi_g_pinv_damping": 1e-4}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200, resp.text


def test_endpoint_rejects_out_of_range_cutoff():
    """ω̇ cutoff above 1 kHz returns 422 (clearly nonsensical)."""
    payload = _baseline_payload()
    payload["control_params"] = {"indi_omega_dot_cutoff_hz": 5000.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


def test_endpoint_rejects_zero_default_dt():
    """default_dt must be strictly positive (division-by-0 hazard)."""
    payload = _baseline_payload()
    payload["control_params"] = {"indi_default_dt": 0.0}
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Factory-level: _apply_indi_params writes fields correctly
# ──────────────────────────────────────────────────────────────────────


def test_factory_applies_indi_overrides_partial():
    """Factory writes only set fields, preserving C++ defaults (Rule #20)."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    # Partial: only ω̇ cutoff
    cfg = gnc.IndiAutopilotParams()
    p = schemas.ControlParams(indi_omega_dot_cutoff_hz=300.0)
    gnc_factories._apply_indi_params(cfg, p)
    assert cfg.omega_dot_cutoff_hz == 300.0
    assert cfg.throw_on_singular_g is False  # untouched
    assert cfg.g_pinv_damping == 1e-6  # untouched
    assert list(cfg.moment_max) == [0.5, 5.0, 5.0]  # untouched

    # Vector3 partial: only pitch saturation
    cfg = gnc.IndiAutopilotParams()
    p = schemas.ControlParams(indi_moment_max_pitch=10.0)
    gnc_factories._apply_indi_params(cfg, p)
    assert list(cfg.moment_max) == [0.5, 10.0, 5.0]


def test_factory_defensive_guard_no_vector3_write_on_scalars_only():
    """When only the scalar knobs are set (no per-axis moment override),
    the factory does NOT touch the Vector3 field — preserves the
    pre-PH3.1 binding path bit-exact (defensive same as PH2.2)."""
    from m13_py import gnc
    from m13_py.server import gnc_factories

    cfg = gnc.IndiAutopilotParams()
    p = schemas.ControlParams(
        indi_omega_dot_cutoff_hz=300.0,
        indi_throw_on_singular_g=True,
        indi_g_pinv_damping=1e-4,
        indi_default_dt=0.005,
    )
    gnc_factories._apply_indi_params(cfg, p)
    assert cfg.omega_dot_cutoff_hz == 300.0
    assert cfg.throw_on_singular_g is True
    assert cfg.g_pinv_damping == 1e-4
    assert cfg.default_dt == 0.005
    # Vector3 untouched ⇒ defaults intact ⇒ no Vector3 write triggered
    assert list(cfg.moment_max) == [0.5, 5.0, 5.0]


def test_factory_make_indi_routes_params_end_to_end():
    """``_make_indi(dt, params)`` actually plumbs the operator overrides
    through to the C++ ``IndiAutopilot`` instance."""
    from m13_py.server import gnc_factories

    p = schemas.ControlParams(
        indi_omega_dot_cutoff_hz=200.0,
        indi_throw_on_singular_g=True,
    )
    autopilot = gnc_factories._make_indi(0.01, p)
    assert autopilot.params.omega_dot_cutoff_hz == 200.0
    assert autopilot.params.throw_on_singular_g is True
