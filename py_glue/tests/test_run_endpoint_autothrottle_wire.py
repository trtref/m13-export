"""Wire-level tests for J-UI-REACH-PH3.4 — Autothrottle envelope + deadband.

The existing ``AutothrottleParams`` (J-ATH) carried 4 operator fields
(``enabled``, ``target_mach``, ``kp``, ``ki``). PH3.4 adds 3 more:
``throttle_min`` / ``throttle_max`` (LIVE — C++ struct carried them
since J-ATH but app.py silently dropped them on the operator API) and
``deadband_mach`` (STAGED honest-disclosure — the C++
``AutothrottleConfig`` does NOT yet carry a deadband, so non-zero
values get HTTP 422 per Rule #13 + Rule #36 until MOCK_DEBT::
simulator-autothrottle-deadband-pending closes.

Covered:
- 3 new fields accepted by Pydantic.
- Endpoint accepts throttle_min/max overrides ⇒ 200.
- Endpoint rejects non-zero deadband_mach ⇒ 422 with structured detail.
- Omitted ⇒ C++ defaults (Rule #20 bit-exact).
- Audience tagging (3 operator).
- Envelope rejection at Pydantic.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server import schemas
from m13_py.server.app import app

client = TestClient(app)


def _baseline_payload() -> dict:
    return {"preset": "Qabthah1", "duration": 0.5, "dt": 0.01}


def _with_ath(**overrides) -> dict:
    payload = _baseline_payload()
    payload["autothrottle"] = {
        "enabled": True, "target_mach": 0.8, "kp": 2.0, "ki": 0.5,
        **overrides,
    }
    return payload


# ──────────────────────────────────────────────────────────────────────
# Pydantic
# ──────────────────────────────────────────────────────────────────────


def test_pydantic_accepts_new_fields():
    """All 3 PH3.4 fields accept finite numeric overrides."""
    p = schemas.AutothrottleParams(
        throttle_min=0.3, throttle_max=0.85, deadband_mach=0.02,
    )
    assert p.throttle_min == 0.3
    assert p.throttle_max == 0.85
    assert p.deadband_mach == 0.02


def test_pydantic_defaults_match_cpp_canonical():
    """Omitting the 3 PH3.4 fields uses C++ canonical defaults
    (0.0 / 1.0 / 0.0). NOTE: PH3.4 follows the existing AutothrottleParams
    convention of ``float = <default>`` (not ``Optional[float] = None``)
    because all 3 defaults already match the C++ canonical values, so a
    "missing = canonical" payload round-trips bit-exact (Rule #20)."""
    p = schemas.AutothrottleParams()
    assert p.throttle_min == 0.0
    assert p.throttle_max == 1.0
    assert p.deadband_mach == 0.0


def test_pydantic_envelope_rejects_out_of_range():
    """throttle_min/max ∈ [0, 1]; deadband_mach ∈ [0, 5]."""
    with pytest.raises(Exception):  # noqa: BLE001
        schemas.AutothrottleParams(throttle_min=-0.1)
    with pytest.raises(Exception):
        schemas.AutothrottleParams(throttle_min=1.5)
    with pytest.raises(Exception):
        schemas.AutothrottleParams(throttle_max=2.0)
    with pytest.raises(Exception):
        schemas.AutothrottleParams(deadband_mach=-0.1)
    with pytest.raises(Exception):
        schemas.AutothrottleParams(deadband_mach=10.0)


# ──────────────────────────────────────────────────────────────────────
# Audience
# ──────────────────────────────────────────────────────────────────────


def test_audience_tags_operator():
    """All 3 PH3.4 fields are operator-tagged per plan."""
    fields = schemas.AutothrottleParams.model_fields
    for name in ("throttle_min", "throttle_max", "deadband_mach"):
        info = fields[name]
        extra = info.json_schema_extra
        assert isinstance(extra, dict), f"{name} missing json_schema_extra"
        assert extra.get("audience") == "operator", (
            f"{name}: should be 'operator', got {extra.get('audience')!r}"
        )


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire — LIVE fields (throttle_min/max)
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_baseline_no_autothrottle():
    """Baseline payload without autothrottle ⇒ 200 (bit-exact)."""
    resp = client.post("/api/runs", json=_baseline_payload())
    assert resp.status_code == 200


def test_endpoint_accepts_throttle_limits_live():
    """throttle_min/throttle_max are LIVE — C++ carries them."""
    resp = client.post("/api/runs", json=_with_ath(
        throttle_min=0.3, throttle_max=0.85,
    ))
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_throttle_min_only():
    """Partial — only floor set, ceiling at C++ default 1.0."""
    resp = client.post("/api/runs", json=_with_ath(throttle_min=0.3))
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_deadband_zero():
    """Explicit deadband=0 is the bit-exact-default path (no 422)."""
    resp = client.post("/api/runs", json=_with_ath(deadband_mach=0.0))
    assert resp.status_code == 200, resp.text


# ──────────────────────────────────────────────────────────────────────
# Endpoint wire — LIVE deadband (J-SIM-AUTOTHROTTLE-DEADBAND 2026-06-03)
# ──────────────────────────────────────────────────────────────────────


def test_endpoint_accepts_nonzero_deadband():
    """J-SIM-AUTOTHROTTLE-DEADBAND: deadband > 0 is now LIVE in the C++
    AutothrottleConfig. The honest-disclosure 422 gate that this test
    used to assert (PH3.4) is REMOVED — the field flows end-to-end to
    compute() each tick (hard-deadband short-circuit on |err| <= deadband
    when deadband > 0; default 0 preserves Rule #20 bit-exact)."""
    resp = client.post("/api/runs", json=_with_ath(deadband_mach=0.02))
    assert resp.status_code == 200, resp.text


def test_endpoint_accepts_deadband_with_throttle_limits():
    """J-SIM-AUTOTHROTTLE-DEADBAND: all three operator knobs combined
    are now LIVE (no 422)."""
    resp = client.post("/api/runs", json=_with_ath(
        throttle_min=0.3, throttle_max=0.85, deadband_mach=0.05,
    ))
    assert resp.status_code == 200, resp.text


def test_endpoint_envelope_rejects_throttle_above_one():
    """Pydantic-level envelope: throttle_min > 1 ⇒ 422 (not 200)."""
    resp = client.post("/api/runs", json=_with_ath(throttle_min=1.5))
    assert resp.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# Factory wire — C++ struct receives the limits
# ──────────────────────────────────────────────────────────────────────


def test_cpp_struct_receives_throttle_min_max():
    """Direct C++ smoke: AutothrottleConfig has throttle_min/max and
    accepts the values written by the factory path."""
    from m13_py import gnc

    cfg = gnc.AutothrottleConfig()
    assert cfg.throttle_min == 0.0
    assert cfg.throttle_max == 1.0
    cfg.throttle_min = 0.3
    cfg.throttle_max = 0.85
    assert cfg.throttle_min == 0.3
    assert cfg.throttle_max == 0.85


def test_cpp_struct_receives_deadband_mach():
    """J-SIM-AUTOTHROTTLE-DEADBAND: AutothrottleConfig now carries
    deadband_mach + the pybind binding exposes it read/write. Default
    is 0.0 (Rule #20 bit-exact preserved)."""
    from m13_py import gnc

    cfg = gnc.AutothrottleConfig()
    assert cfg.deadband_mach == 0.0
    cfg.deadband_mach = 0.05
    assert cfg.deadband_mach == 0.05


def test_cpp_autothrottle_deadband_freezes_throttle():
    """J-SIM-AUTOTHROTTLE-DEADBAND end-to-end: a controller built with
    deadband > 0 freezes throttle when |err| <= deadband (proves the
    field actually reaches compute()'s hard-deadband short-circuit)."""
    from m13_py import gnc

    cfg = gnc.AutothrottleConfig()
    cfg.target_mach = 0.8
    cfg.kp = 2.0
    cfg.ki = 0.5
    cfg.deadband_mach = 0.05  # 5% Mach deadband
    at = gnc.Autothrottle(cfg)

    # Wind up the integral with a big error so last_throttle_ is non-zero.
    for _ in range(50):
        at.compute(0.4, 0.02)
    trim = at.last_throttle  # exposed as a property by the pybind binding
    assert trim > 0.0

    # Sit inside the deadband — controller MUST hold last_throttle.
    for _ in range(20):
        u = at.compute(0.78, 0.02)  # err = +0.02 < 0.05
        assert u == trim, f"deadband must freeze throttle; got {u} vs trim {trim}"
