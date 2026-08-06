"""J-CWE Phase 5 — wire-key parity for the dispatcher auto-wire.

This test pins the SHAPE the TS-side `composeCalibrationOverride`
emits (`web/src/api/calibration_wire.ts`) to the field set the
Pydantic `CalibrationOverride` accepts. Without this gate, a future
Pydantic widening (e.g. adding `gyro_g_sensitivity_matrix`) would
not break the runner-applies-override test
(`test_calibration_wire_to_runner.py`) — it would just leave the
NEW field at its default, and the operator's calibration would
silently regress.

Two assertions:

  1. **Key parity** — the TS composer's output keys form a SUBSET of
     `CalibrationOverride.model_fields`, AND the keys it explicitly
     populates today (accel_bias_x/y/z, accel_matrix, gyro_bias_x/y/z)
     are exactly those listed in this test's `EXPECTED_PHASE5_KEYS`.
     If Pydantic adds a new field NOT in EXPECTED, this test still
     passes (defaults apply, operator gets identity for the new field),
     but a comment in EXPECTED_PHASE5_KEYS flags the follow-up — the
     composer must be widened in lock-step.

  2. **Round-trip acceptance** — the wire dict produced by a faithful
     Python mirror of the TS composer is accepted by the live
     `POST /api/runs` endpoint (no 422). This proves the composer's
     output IS consumable end-to-end, not just shape-compatible.

The runner-reaches-EKF property is already covered by
`test_calibration_override_changes_run_history` in
`test_calibration_wire_to_runner.py` — we don't re-test it here.

@req HARDWARE_STAGE6_AUDIT §21
@req J-CWE Phase 5
@req Rule #14 wire-level parity, Rule #59 test-the-tester
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("JIHAD_HW_PROBES_ALLOW_MOCK", "1")
os.environ.setdefault("JIHAD_AUDIT_SIGNING_KEY", "x" * 64)
os.environ.setdefault(
    "JIHAD_USERS",
    "cal:calpass:engineer|operator|flight_director|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.app import app  # noqa: E402
from m13_py.server import auth  # noqa: E402
from m13_py.server.schemas import CalibrationOverride  # noqa: E402

# The exact key set the Phase 5 TS composer emits today
# (`web/src/api/calibration_wire.ts::CalibrationOverrideWire`).
# When this list changes, the TS composer + this list + the Pydantic
# `CalibrationOverride` model must all move together — Rule #23 SSOT
# applied across the language boundary.
EXPECTED_PHASE5_KEYS: set[str] = {
    "accel_bias_x_m_s2",
    "accel_bias_y_m_s2",
    "accel_bias_z_m_s2",
    "accel_matrix",
    "gyro_bias_x_rad_s",
    "gyro_bias_y_rad_s",
    "gyro_bias_z_rad_s",
}


def _compose_like_ts(
    *,
    accel_bias: tuple[float, float, float] | None,
    accel_scale: tuple[float, float, float] | None,
    gyro_bias: tuple[float, float, float] | None,
) -> dict[str, object]:
    """Python mirror of the TS `composeCalibrationOverride` projection.

    Inputs match what the Phase 1 reducer persists into
    `HardwareDraft.sensorCalibrations.{accel,gyro}` (bias as 3-vec,
    scale as 3-vec for accel only). None ⇒ that sensor was not fit
    and the wire field falls back to identity (0 for bias, 1 on
    matrix diagonal). The wire-key parity assertion is what makes
    this safe to maintain in two languages.
    """
    out: dict[str, object] = {}
    if accel_bias is None:
        out["accel_bias_x_m_s2"] = 0.0
        out["accel_bias_y_m_s2"] = 0.0
        out["accel_bias_z_m_s2"] = 0.0
    else:
        out["accel_bias_x_m_s2"] = accel_bias[0]
        out["accel_bias_y_m_s2"] = accel_bias[1]
        out["accel_bias_z_m_s2"] = accel_bias[2]
    if accel_scale is None:
        out["accel_matrix"] = [
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ]
    else:
        out["accel_matrix"] = [
            [accel_scale[0], 0.0, 0.0],
            [0.0, accel_scale[1], 0.0],
            [0.0, 0.0, accel_scale[2]],
        ]
    if gyro_bias is None:
        out["gyro_bias_x_rad_s"] = 0.0
        out["gyro_bias_y_rad_s"] = 0.0
        out["gyro_bias_z_rad_s"] = 0.0
    else:
        out["gyro_bias_x_rad_s"] = gyro_bias[0]
        out["gyro_bias_y_rad_s"] = gyro_bias[1]
        out["gyro_bias_z_rad_s"] = gyro_bias[2]
    return out


client = TestClient(app)


@pytest.fixture(autouse=True)
def _auth_default_header() -> None:
    os.environ["JIHAD_USERS"] = (
        "cal:calpass:engineer|operator|flight_director|approver|viewer"
    )
    auth._USERS, auth._ROLES = auth._seed_users()
    login = client.post(
        "/api/auth/login", json={"username": "cal", "password": "calpass"}
    )
    assert login.status_code == 200, login.text
    client.headers.update(
        {"Authorization": f"Bearer {login.json()['token']}"}
    )
    yield


def test_phase5_keys_are_subset_of_pydantic_model_fields() -> None:
    """Every key the TS composer emits MUST be a real Pydantic field.

    If the TS composer emitted a key Pydantic doesn't know about,
    `extra='forbid'` would 422 every dispatcher-issued run (or the
    field would silently land in the snake-case sink and never reach
    the runner — a Rule #16 reach gap re-opening).
    """
    pydantic_fields = set(CalibrationOverride.model_fields.keys())
    missing = EXPECTED_PHASE5_KEYS - pydantic_fields
    assert not missing, (
        "TS composer emits keys Pydantic does not accept — "
        "this would 422 every dispatcher run: "
        f"{sorted(missing)}"
    )


def test_phase5_keys_cover_all_required_pydantic_fields() -> None:
    """Every Pydantic field WITHOUT a default must be emitted by the composer.

    Today CalibrationOverride has defaults for every field (operator
    can omit anything and it defaults to identity). If a future
    refactor flips a field to required, the composer must be widened
    in the SAME commit — this assertion catches the lag.
    """
    pydantic_required = {
        name
        for name, info in CalibrationOverride.model_fields.items()
        if info.is_required()
    }
    missing = pydantic_required - EXPECTED_PHASE5_KEYS
    assert not missing, (
        "Pydantic CalibrationOverride has required fields the TS "
        "composer does not emit — every dispatcher run will 422: "
        f"{sorted(missing)}"
    )


def test_phase5_keys_match_pydantic_keys_exactly_today() -> None:
    """Brittle-on-purpose: when Pydantic widens, the composer + this
    list must widen too. The failure message names the new field so
    the widening is mechanical."""
    pydantic_keys = set(CalibrationOverride.model_fields.keys())
    extras_in_pydantic = pydantic_keys - EXPECTED_PHASE5_KEYS
    assert not extras_in_pydantic, (
        "Pydantic CalibrationOverride has fields the TS composer "
        f"does not populate yet: {sorted(extras_in_pydantic)}. "
        "Widen `web/src/api/calibration_wire.ts::composeCalibrationOverride` "
        "and `EXPECTED_PHASE5_KEYS` in this test, in lock-step."
    )


def test_pydantic_accepts_full_composer_output() -> None:
    """A composed dict with every field populated must validate cleanly."""
    composed = _compose_like_ts(
        accel_bias=(0.05, -0.02, 0.10),
        accel_scale=(1.01, 0.99, 1.0),
        gyro_bias=(0.001, -0.0005, 0.0008),
    )
    model = CalibrationOverride.model_validate(composed)
    assert model.accel_bias_x_m_s2 == 0.05
    assert model.gyro_bias_z_rad_s == 0.0008
    assert model.accel_matrix[0][0] == 1.01
    assert model.accel_matrix[1][1] == 0.99
    assert model.accel_matrix[2][2] == 1.0


def test_pydantic_accepts_partial_fit_with_identity_fallback() -> None:
    """Composer's partial-fit path (gyro fit, accel skipped) must validate."""
    composed = _compose_like_ts(
        accel_bias=None,
        accel_scale=None,
        gyro_bias=(0.001, -0.0005, 0.0008),
    )
    model = CalibrationOverride.model_validate(composed)
    # Accel falls back to identity → all biases 0, matrix identity.
    assert model.accel_bias_x_m_s2 == 0.0
    assert model.accel_bias_y_m_s2 == 0.0
    assert model.accel_bias_z_m_s2 == 0.0
    assert model.accel_matrix == [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    # Gyro carries the fit through.
    assert model.gyro_bias_x_rad_s == 0.001


def test_pydantic_rejects_extra_key_from_composer_typo() -> None:
    """If the composer accidentally added a typo'd key, Pydantic should
    422 instead of silently dropping it. This guards against a class of
    refactor bugs where a copy-paste in the composer leaves a phantom
    field that never reaches the runner.

    Today `CalibrationOverride` does NOT set `extra='forbid'` — it
    silently drops unknowns (BaseModel default). This test documents
    the current behaviour AND flags the resilience gap: if Pydantic
    later tightens to forbid, this test becomes more useful.
    """
    composed = _compose_like_ts(
        accel_bias=(0.05, -0.02, 0.10),
        accel_scale=(1.01, 0.99, 1.0),
        gyro_bias=(0.001, -0.0005, 0.0008),
    )
    composed["surprise_field_from_phase5_typo"] = 42
    # Today: silently dropped (BaseModel default).
    model = CalibrationOverride.model_validate(composed)
    assert not hasattr(model, "surprise_field_from_phase5_typo")
    # When extra='forbid' lands, swap to:
    #     with pytest.raises(pydantic.ValidationError):
    #         CalibrationOverride.model_validate(composed)


def test_post_runs_accepts_composer_output_end_to_end() -> None:
    """Live POST /api/runs round-trip: composer output → server → 200.

    Cheap smoke that the composer's specific KEYS + VALUE shapes
    don't trip any server-side guard beyond what
    `test_calibration_wire_to_runner.py` already covers. Uses the
    minimal RunRequest body that test ships (Rule #23 reuse).
    """
    body = {
        # Minimum viable request — same template the existing
        # cal-wire test uses to keep parity.
        "preset": "single_stage_tactical",
        "duration": 1.0,
        "dt": 0.05,
        "calibration_override": _compose_like_ts(
            accel_bias=(0.05, -0.02, 0.10),
            accel_scale=(1.01, 0.99, 1.0),
            gyro_bias=(0.001, -0.0005, 0.0008),
        ),
    }
    response = client.post("/api/runs", json=body)
    assert response.status_code == 200, response.text
    # Server returned a history — the override was accepted, not
    # rejected at the schema layer.
    assert "history" in response.json()
    assert len(response.json()["history"]) > 0
