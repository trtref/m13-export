"""J-UI-REACH-PH1.2 (Rule #16 F12 closure) — wire-level proof that the Page 3.4
"Per-axis tuning" panel reaches the PIDCascade backend with the correct
two-stage precedence:

  1. Broadcast triple ``pid_kp/ki/kd`` → all 3 axes (pre-PH1.2 behaviour).
  2. Per-axis override ``{kp,ki,kd}_{pitch,yaw,roll}`` → WINS on its axis.

Pre-fix: ``ControlParams`` exposed only the broadcast triple; the C++
``PIDCascadeParams`` per-axis fields (``Kp_rate_pitch`` etc.) were
unreachable from the wire. ``_apply_pid_gains`` collapsed the operator's
single ``(kp, ki, kd)`` onto every axis.

Post-fix:
  • ``schemas.ControlParams`` carries 9 new ``Optional[float]`` fields
    (``kp_pitch / ki_pitch / kd_pitch / kp_yaw / ki_yaw / kd_yaw /
     kp_roll / ki_roll / kd_roll``) all ``**audience("operator")`` +
    Rule #32 envelope ge=0 le=1000.
  • ``gnc_factories._apply_pid_gains`` applies the broadcast first, then
    layers per-axis overrides on top — per-axis WINS.
  • ``web/src/api/sim.ts::ControlParamsRequest`` mirrors the 9 fields.
  • ``web/src/types/gnc.ts::ControlSpec.perAxisGains`` stores the operator's
    overrides; ``useSimStore`` forwards only the set ones (omitted ⇒ wire
    field absent ⇒ broadcast wins on that axis ⇒ C++ default if broadcast
    also absent — 3-level precedence preserved end-to-end).
  • Page 3.4 surfaces a collapsible "Per-axis tuning (advanced)" panel
    below the canonical Kp/Ki/Kd block when ``controlBackend ===
    'pid-cascade'``, via a collapsible section with 9 inline inputs.

Proven via FastAPI TestClient + direct factory introspection — no mock
for the schema seam (Rule #14 wire-level + Rule #29 essential #4).

@req SR-CTL-WIRE-001 Rule #16 Rule #20 Rule #29 Rule #47
"""
from __future__ import annotations

from typing import Any, Dict

import pytest


# ---------------------------------------------------------------------------
# Pydantic + factory unit tests (no FastAPI dependency)
# ---------------------------------------------------------------------------


def test_pydantic_accepts_per_axis_fields_with_audience_operator() -> None:
    from m13_py.server import schemas

    p = schemas.ControlParams(
        pid_kp=2.0,
        kp_pitch=5.0,
        ki_yaw=0.3,
        kd_roll=0.15,
    )
    assert p.kp_pitch == 5.0
    assert p.ki_yaw == 0.3
    assert p.kd_roll == 0.15
    assert p.pid_kp == 2.0

    schema = schemas.ControlParams.model_json_schema()
    for name in (
        "kp_pitch", "ki_pitch", "kd_pitch",
        "kp_yaw", "ki_yaw", "kd_yaw",
        "kp_roll", "ki_roll", "kd_roll",
    ):
        assert name in schema["properties"], f"missing field: {name}"
        prop = schema["properties"][name]
        assert prop.get("audience") == "operator", (
            f"{name}: expected audience=operator, got {prop.get('audience')!r}"
        )
        # Rule #32 envelope mirrors the broadcast triple.
        assert prop["anyOf"][0].get("minimum") == 0.0
        assert prop["anyOf"][0].get("maximum") == 1000.0


@pytest.mark.parametrize("bad_value", [-1.0, 1001.0])
def test_pydantic_rejects_out_of_envelope_per_axis_values(bad_value: float) -> None:
    """Rule #32 — out-of-range PID gain must 422 (NOT silently clamp)."""
    from m13_py.server import schemas
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        schemas.ControlParams(kp_pitch=bad_value)


def test_factory_broadcast_triple_only_broadcasts_legacy_path() -> None:
    """Stage 1 alone (no per-axis) ⇒ broadcast-to-all-3-axes (pre-PH1.2)."""
    from m13_py.server import gnc_factories, schemas

    class _FakeCfg:
        def __init__(self) -> None:
            self.Kp_rate_pitch = 0.0
            self.Kp_rate_yaw = 0.0
            self.Kp_rate_roll = 0.0
            self.Ki_rate_pitch = 0.0
            self.Ki_rate_yaw = 0.0
            self.Ki_rate_roll = 0.0
            self.Kd_rate_pitch = 0.0
            self.Kd_rate_yaw = 0.0
            self.Kd_rate_roll = 0.0

    cfg = _FakeCfg()
    p = schemas.ControlParams(pid_kp=2.0, pid_ki=0.5, pid_kd=0.1)
    gnc_factories._apply_pid_gains(cfg, p)
    assert cfg.Kp_rate_pitch == cfg.Kp_rate_yaw == cfg.Kp_rate_roll == 2.0
    assert cfg.Ki_rate_pitch == cfg.Ki_rate_yaw == cfg.Ki_rate_roll == 0.5
    assert cfg.Kd_rate_pitch == cfg.Kd_rate_yaw == cfg.Kd_rate_roll == 0.1


def test_factory_per_axis_override_wins_over_broadcast() -> None:
    """Stage 2 (per-axis) layered AFTER Stage 1 (broadcast) — per-axis wins."""
    from m13_py.server import gnc_factories, schemas

    class _FakeCfg:
        def __init__(self) -> None:
            for axis in ("pitch", "yaw", "roll"):
                for gain in ("Kp", "Ki", "Kd"):
                    setattr(self, f"{gain}_rate_{axis}", 0.0)

    cfg = _FakeCfg()
    p = schemas.ControlParams(
        pid_kp=2.0,           # broadcast Kp → 2.0 on all axes
        pid_ki=0.5,           # broadcast Ki → 0.5 on all axes
        kp_pitch=5.0,         # WINS on pitch
        ki_yaw=0.3,           # WINS on yaw
        kd_roll=0.15,         # ONLY axis with Kd
    )
    gnc_factories._apply_pid_gains(cfg, p)

    # Pitch: Kp surgically overridden, Ki broadcast wins, Kd untouched.
    assert cfg.Kp_rate_pitch == 5.0
    assert cfg.Ki_rate_pitch == 0.5
    assert cfg.Kd_rate_pitch == 0.0
    # Yaw: Kp broadcast, Ki surgically overridden, Kd untouched.
    assert cfg.Kp_rate_yaw == 2.0
    assert cfg.Ki_rate_yaw == 0.3
    assert cfg.Kd_rate_yaw == 0.0
    # Roll: Kp + Ki broadcast, Kd surgically overridden.
    assert cfg.Kp_rate_roll == 2.0
    assert cfg.Ki_rate_roll == 0.5
    assert cfg.Kd_rate_roll == 0.15


def test_factory_per_axis_only_no_broadcast() -> None:
    """Stage 2 alone (no Stage 1) ⇒ untouched axes stay at C++ default."""
    from m13_py.server import gnc_factories, schemas

    class _FakeCfg:
        def __init__(self) -> None:
            for axis in ("pitch", "yaw", "roll"):
                for gain in ("Kp", "Ki", "Kd"):
                    setattr(self, f"{gain}_rate_{axis}", 0.0)

    cfg = _FakeCfg()
    p = schemas.ControlParams(kp_pitch=3.0, ki_yaw=0.2)
    gnc_factories._apply_pid_gains(cfg, p)
    assert cfg.Kp_rate_pitch == 3.0
    assert cfg.Ki_rate_yaw == 0.2
    # All other axes/gains untouched ⇒ stay at the seeded zero (which in
    # real PIDCascadeParams construction is the C++ default).
    assert cfg.Kp_rate_yaw == 0.0
    assert cfg.Kp_rate_roll == 0.0
    assert cfg.Ki_rate_pitch == 0.0


def test_factory_no_params_no_changes_legacy_bit_exact() -> None:
    """All None ⇒ NO writes — bit-exact legacy path (Rule #20)."""
    from m13_py.server import gnc_factories, schemas

    class _FakeCfg:
        def __init__(self) -> None:
            self.Kp_rate_pitch = 42.0  # sentinel
            self.Ki_rate_yaw = 99.0

    cfg = _FakeCfg()
    gnc_factories._apply_pid_gains(cfg, schemas.ControlParams())
    # Sentinels survive ⇒ factory wrote nothing.
    assert cfg.Kp_rate_pitch == 42.0
    assert cfg.Ki_rate_yaw == 99.0


# ---------------------------------------------------------------------------
# Wire-level — FastAPI TestClient (Rule #14 + #29 essential #4)
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app
    return TestClient(create_app())


def _payload(control_params: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 2.0,
        "control_backend": "pid-cascade",
        "control_params": control_params,
    }


def test_wire_broadcast_only_run_succeeds(client) -> None:
    """Stage 1 alone — wire still works (pre-PH1.2 behaviour)."""
    resp = client.post("/api/runs", json=_payload({"pid_kp": 2.0, "pid_ki": 0.5}))
    assert resp.status_code == 200, resp.text


def test_wire_per_axis_only_run_succeeds(client) -> None:
    """Stage 2 alone — new wire path with no broadcast triple."""
    resp = client.post("/api/runs", json=_payload({
        "kp_pitch": 3.0, "ki_yaw": 0.2,
    }))
    assert resp.status_code == 200, resp.text


def test_wire_broadcast_plus_per_axis_run_succeeds(client) -> None:
    """Stages 1 + 2 mixed — operator's surgical override coexists with broadcast."""
    resp = client.post("/api/runs", json=_payload({
        "pid_kp": 2.0, "pid_ki": 0.5, "pid_kd": 0.1,
        "kp_pitch": 5.0,
        "ki_yaw": 0.3,
        "kd_roll": 0.15,
    }))
    assert resp.status_code == 200, resp.text


def test_wire_envelope_violation_rejected_with_422(client) -> None:
    """Rule #32 envelope at the wire level (NOT silently clamped)."""
    resp = client.post("/api/runs", json=_payload({"kp_pitch": 9999.0}))
    assert resp.status_code == 422, resp.text


def test_wire_camelcase_silently_dropped_documents_pre_existing_drift(client) -> None:
    """ControlParams is a bare ``BaseModel`` (NOT ``CamelAliasModel``) and
    does NOT carry ``extra='forbid'``. Pydantic's default ``extra='ignore'``
    silently drops unknown fields, so ``{"kpPitch": 5.0}`` is dropped and
    the run proceeds with the C++ defaults — pre-existing F10 drift.

    Tracked as ``MOCK_DEBT::schemas-controlparams-no-extra-forbid`` —
    promoting ``ControlParams`` to ``CamelAliasModel`` is its own session
    (Rule #14 — every cross-boundary input model SHOULD have ``extra=forbid``
    + camelCase alias generator). NOT a P1.2 regression; the per-axis
    wire works correctly for the documented snake_case contract."""
    resp = client.post("/api/runs", json=_payload({"kpPitch": 5.0}))
    # Current behaviour (NOT desired long-term): silently ignored.
    assert resp.status_code == 200, resp.text
    # Document the drift so a future ControlParams promotion to
    # CamelAliasModel flips this assertion intentionally.
    body = resp.json()
    assert body.get("preset") == "single_stage_tactical"
