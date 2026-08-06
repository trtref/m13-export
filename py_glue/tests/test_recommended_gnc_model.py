#!/usr/bin/env python3
"""J-GNC.2.1 — RecommendedGnc model + endpoint tests.

Covers the backend half of the per-rocket recommended GNC stack:

1. ``RecommendedGnc`` Pydantic round-trip from a dict (model_validate →
   model_dump → re-validate), with the snake_case wire-field contract that
   Rule #14 parity depends on (``web/src/types/gnc.ts::RecommendedGnc``).
2. ``_build_recommended_gnc`` loader — parses the nested
   guidance/engagement/acceptance blocks, and is permissive on garbage.
3. ``GET /api/rockets/{id}/recommended-gnc``:
   * 404 for a rocket that carries no ``recommended_gnc`` block (Rule #13
     fail-loud — no silent empty 200).
   * 404 for an unknown rocket id.
   * 200 + the block when one is present (exercised via a monkeypatched
     meta-block read, since no catalog rocket ships the block yet).

Read-only against the live SSOT tree; the 200-path test injects its block
through ``_load_meta_block`` rather than mutating disk.

@req SR-GNC-RECOMMEND-SCHEMA-001
"""
from __future__ import annotations

from copy import deepcopy
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.rockets import (  # noqa: E402
    RecommendedGnc,
    RecommendedGncAcceptance,
    RecommendedGncActuatorModel,
    RecommendedGncEngagement,
    RecommendedGncFinServoModel,
    RecommendedGncGuidance,
    RecommendedGncGuidanceTuning,
    _build_recommended_gnc,
)
from m13_py.server.rockets import _build_control_tuning  # noqa: E402


# Canonical snake_case wire contract — must stay identical to the TS
# interface ``RecommendedGnc`` in ``web/src/types/gnc.ts`` (Rule #14).
# ``control_gain_table`` was added in J-GS.2.1 as an additive Rule #24
# optional field; the J-GNC.2.x payloads in this module never populate it,
# but it must appear in the dump shape as ``null`` so every pre-J-GS
# rocket round-trips with a stable wire schema (no key disappears under
# the TS side).
_EXPECTED_TOP_FIELDS = {
    "derived",
    "derived_at",
    "derived_by",
    "status",
    "navigation",
    "control",
    "allocation",
    "gnc_mode",
    "guidance",
    "engagement",
    "acceptance",
    "navigation_tuning",
    "guidance_tuning",
    "actuator_model",
    "control_gain_table",
    "control_tuning",
    "control_tuning_contract",
    "allocation_tuning",
}

_FULL_BLOCK = {
    "derived": True,
    "derived_at": "2026-06-01T10:00:00Z",
    "derived_by": "tools/gnc_design_campaign.py",
    "status": "pass",
    "navigation": "ekf15",
    "control": "three-loop",
    "allocation": "fins",
    "gnc_mode": "separated",
    "guidance": {"boost": "pitch-program", "coast": None, "terminal": "apn"},
    "guidance_tuning": {
        "pn_gain": 4.0,
        "accel_cmd_max": 200.0,
        "los_rate_filter_cutoff_hz": 5.0,
    },
    "actuator_model": {
        "has_tvc": False,
        "has_rcs": False,
        "rcs_config": None,
        "fin_servo_model": {
            "tau_servo_s": 0.025,
            "delta_max_deg": 15.0,
            "delta_min_deg": -15.0,
            "rate_max_dps": 300.0,
        },
    },
    "engagement": {
        "launch_pitch_deg": 80.0,
        "target_ned": [12000.0, 0.0, -50.0],
        "success_radius_m": 10.0,
    },
    "acceptance": {
        "intercept": "pass",
        # F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME): canonical field
        # name is `miss_m` (achieved closest-approach miss). The
        # endpoint loader (`rockets._build_recommended_gnc`) also
        # accepts the legacy `min_range_m` for back-compat — exercised
        # in `_recommended_gnc_back_compat_fallback` below.
        "miss_m": 800.0,
        "gain_margin_db": 9.5,
        "phase_margin_deg": 42.0,
        "note": "request_sha256=abc; physical_hit=null",
    },
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _flush_caches() -> None:
    rockets_mod._invalidate_cache()
    yield
    rockets_mod._invalidate_cache()


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# 1. Model round-trip
# ---------------------------------------------------------------------------

def test_recommended_gnc_round_trip_from_dict() -> None:
    """``RecommendedGnc`` validates from a dict and round-trips losslessly."""
    model = RecommendedGnc.model_validate(_FULL_BLOCK)

    # Top-level scalars.
    assert model.derived is True
    assert model.derived_by == "tools/gnc_design_campaign.py"
    assert model.status == "pass"
    assert model.navigation == "ekf15"
    assert model.control == "three-loop"
    assert model.allocation == "fins"
    assert model.gnc_mode == "separated"

    # Nested objects parsed into their typed models.
    assert isinstance(model.guidance, RecommendedGncGuidance)
    assert model.guidance.boost == "pitch-program"
    assert model.guidance.coast is None
    assert model.guidance.terminal == "apn"
    assert isinstance(model.guidance_tuning, RecommendedGncGuidanceTuning)
    assert model.guidance_tuning.pn_gain == pytest.approx(4.0)
    assert model.guidance_tuning.accel_cmd_max == pytest.approx(200.0)
    assert model.guidance_tuning.los_rate_filter_cutoff_hz == pytest.approx(5.0)
    assert isinstance(model.actuator_model, RecommendedGncActuatorModel)
    assert model.actuator_model.has_tvc is False
    assert model.actuator_model.has_rcs is False
    assert isinstance(model.actuator_model.fin_servo_model, RecommendedGncFinServoModel)
    assert model.actuator_model.fin_servo_model.tau_servo_s == pytest.approx(0.025)
    assert model.actuator_model.fin_servo_model.delta_max_deg == pytest.approx(15.0)
    assert model.actuator_model.fin_servo_model.delta_min_deg == pytest.approx(-15.0)
    assert model.actuator_model.fin_servo_model.rate_max_dps == pytest.approx(300.0)
    assert isinstance(model.engagement, RecommendedGncEngagement)
    assert model.engagement.launch_pitch_deg == pytest.approx(80.0)
    assert model.engagement.target_ned == [12000.0, 0.0, -50.0]
    assert model.engagement.success_radius_m == pytest.approx(10.0)
    assert isinstance(model.acceptance, RecommendedGncAcceptance)
    assert model.acceptance.intercept == "pass"
    assert model.acceptance.gain_margin_db == pytest.approx(9.5)
    assert model.acceptance.phase_margin_deg == pytest.approx(42.0)
    assert model.acceptance.note == "request_sha256=abc; physical_hit=null"

    # Round-trip: dump → re-validate → structurally equal.
    dumped = model.model_dump()
    again = RecommendedGnc.model_validate(dumped)
    assert again == model

    # Wire contract: the on-the-wire field names are pure snake_case and
    # match the TS interface field-for-field (Rule #14 parity anchor).
    assert set(dumped.keys()) == _EXPECTED_TOP_FIELDS


def test_recommended_gnc_rejects_hit_as_accuracy_verdict_name() -> None:
    """The catalog verdict vocabulary is pass/partial/fail, never collision."""
    block = deepcopy(_FULL_BLOCK)
    block["acceptance"]["intercept"] = "hit"
    with pytest.raises(ValidationError):
        RecommendedGnc.model_validate(block)


def test_recommended_gnc_round_trip_partial_block() -> None:
    """A partial stack (null margins, missing phases) still round-trips."""
    partial = {
        "derived": True,
        "status": "partial",
        "navigation": "ekf15",
        "control": "lqr",
        "allocation": "fins",
        "acceptance": {
            "intercept": "partial",
            "miss_m": None,
            "gain_margin_db": None,
            "phase_margin_deg": None,
        },
    }
    model = RecommendedGnc.model_validate(partial)
    assert model.status == "partial"
    assert model.guidance is None
    assert model.engagement is None
    assert model.acceptance is not None
    assert model.acceptance.miss_m is None
    assert RecommendedGnc.model_validate(model.model_dump()) == model


def test_recommended_gnc_guidance_tuning_bounds_are_enforced() -> None:
    """The typed model rejects performance tuning outside run-wire bounds."""
    block = {
        **_FULL_BLOCK,
        "guidance_tuning": {"pn_gain": 2.0, "accel_cmd_max": -1.0},
    }
    with pytest.raises(ValidationError):
        RecommendedGnc.model_validate(block)


def test_recommended_gnc_actuator_model_bounds_are_enforced() -> None:
    """The typed model rejects actuator plants outside run-wire bounds."""
    block = {
        **_FULL_BLOCK,
        "actuator_model": {
            "has_tvc": False,
            "has_rcs": False,
            "fin_servo_model": {
                "tau_servo_s": 0.0,
                "delta_max_deg": 15.0,
                "delta_min_deg": -15.0,
                "rate_max_dps": 300.0,
            },
        },
    }
    with pytest.raises(ValidationError):
        RecommendedGnc.model_validate(block)


# ---------------------------------------------------------------------------
# 2. Loader
# ---------------------------------------------------------------------------

def test_build_recommended_gnc_parses_nested_blocks() -> None:
    """``_build_recommended_gnc`` builds the full nested model from a dict."""
    rec = _build_recommended_gnc(_FULL_BLOCK)
    assert rec is not None
    assert rec.control == "three-loop"
    assert rec.gnc_mode == "separated"
    assert rec.guidance is not None and rec.guidance.boost == "pitch-program"
    assert rec.guidance_tuning is not None
    assert rec.guidance_tuning.accel_cmd_max == pytest.approx(200.0)
    assert rec.engagement is not None
    assert rec.engagement.target_ned == [12000.0, 0.0, -50.0]
    assert rec.acceptance is not None and rec.acceptance.gain_margin_db == pytest.approx(9.5)
    # F-7: the canonical name carried through end-to-end.
    assert rec.acceptance.miss_m == pytest.approx(800.0)


def test_build_recommended_gnc_preserves_fused_mode_and_rejects_unknown_mode() -> None:
    fused = _build_recommended_gnc(
        {
            "status": "pass",
            "navigation": "truth",
            "gnc_mode": "fused_reserve",
        }
    )
    assert fused is not None
    assert fused.gnc_mode == "fused_reserve"
    assert fused.control is None
    assert fused.allocation is None
    assert fused.guidance is None

    unknown = _build_recommended_gnc({"gnc_mode": "future-mode"})
    assert unknown is not None
    assert unknown.gnc_mode is None


def test_build_recommended_gnc_drops_invalid_guidance_tuning_values() -> None:
    """The permissive YAML loader keeps GET robust on hand-edited bad scalars."""
    block = {
        **_FULL_BLOCK,
        "guidance_tuning": {
            "pn_gain": 2.0,
            "accel_cmd_max": -1.0,
            "los_rate_filter_cutoff_hz": 5.0,
            "optimal_pn_n_prime": 11.0,
        },
    }
    rec = _build_recommended_gnc(block)
    assert rec is not None and rec.guidance_tuning is not None
    assert rec.guidance_tuning.pn_gain is None
    assert rec.guidance_tuning.accel_cmd_max is None
    assert rec.guidance_tuning.los_rate_filter_cutoff_hz == pytest.approx(5.0)
    assert rec.guidance_tuning.optimal_pn_n_prime is None


def test_build_recommended_gnc_parses_actuator_model() -> None:
    """The permissive YAML loader keeps valid actuator catalog data intact."""
    rec = _build_recommended_gnc(_FULL_BLOCK)
    assert rec is not None and rec.actuator_model is not None
    assert rec.actuator_model.has_tvc is False
    assert rec.actuator_model.has_rcs is False
    assert rec.actuator_model.rcs_config is None
    assert rec.actuator_model.fin_servo_model is not None
    assert rec.actuator_model.fin_servo_model.tau_servo_s == pytest.approx(0.025)
    assert rec.actuator_model.fin_servo_model.delta_max_deg == pytest.approx(15.0)
    assert rec.actuator_model.fin_servo_model.delta_min_deg == pytest.approx(-15.0)
    assert rec.actuator_model.fin_servo_model.rate_max_dps == pytest.approx(300.0)


def test_build_recommended_gnc_drops_invalid_actuator_model_values() -> None:
    """Bad actuator scalars drop to None instead of crashing catalog GET."""
    block = {
        **_FULL_BLOCK,
        "actuator_model": {
            "has_tvc": "yes",
            "has_rcs": False,
            "fin_servo_model": {
                "tau_servo_s": 0.0,
                "delta_max_deg": 15.0,
                "delta_min_deg": 0.0,
                "rate_max_dps": -1.0,
            },
        },
    }
    rec = _build_recommended_gnc(block)
    assert rec is not None and rec.actuator_model is not None
    assert rec.actuator_model.has_tvc is None
    assert rec.actuator_model.has_rcs is False
    assert rec.actuator_model.fin_servo_model is not None
    assert rec.actuator_model.fin_servo_model.tau_servo_s is None
    assert rec.actuator_model.fin_servo_model.delta_max_deg == pytest.approx(15.0)
    assert rec.actuator_model.fin_servo_model.delta_min_deg is None
    assert rec.actuator_model.fin_servo_model.rate_max_dps is None


def test_recommended_gnc_acceptance_legacy_min_range_m_fallback() -> None:
    """F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05) — the
    endpoint loader accepts the legacy pre-J-F7 field name
    ``min_range_m`` as a fallback when ``miss_m`` is missing, mapping
    it to the canonical ``RecommendedGncAcceptance.miss_m`` slot. This
    keeps the endpoint compatible with external / cloned catalog YAMLs
    that have not yet been regenerated through
    ``tools/write_recommended_gnc.py --write``. The post-J-F7 canonical
    catalog publishes ``miss_m`` directly — exercised in
    ``test_build_recommended_gnc_parses_nested_blocks`` above."""
    legacy_block = dict(_FULL_BLOCK)
    legacy_block["acceptance"] = {
        "intercept": "pass",
        "min_range_m": 5.5,   # legacy pre-J-F7 field name
        "gain_margin_db": 9.5,
        "phase_margin_deg": 42.0,
    }
    rec = _build_recommended_gnc(legacy_block)
    assert rec is not None
    assert rec.acceptance is not None
    assert rec.acceptance.miss_m == pytest.approx(5.5)


def test_recommended_gnc_acceptance_miss_m_wins_over_legacy() -> None:
    """When both ``miss_m`` and the legacy ``min_range_m`` are present
    in the raw block, the canonical ``miss_m`` wins — the legacy
    fallback only kicks in when ``miss_m`` is absent or ``None``."""
    block = dict(_FULL_BLOCK)
    block["acceptance"] = {
        "intercept": "pass",
        "miss_m": 4.2,
        "min_range_m": 9.9,   # ignored (legacy)
        "gain_margin_db": 9.5,
        "phase_margin_deg": 42.0,
    }
    rec = _build_recommended_gnc(block)
    assert rec is not None and rec.acceptance is not None
    assert rec.acceptance.miss_m == pytest.approx(4.2)


def test_build_recommended_gnc_permissive_on_garbage() -> None:
    """Absent / non-mapping input yields ``None`` (mirrors _build_stability)."""
    assert _build_recommended_gnc(None) is None
    assert _build_recommended_gnc("not-a-dict") is None
    assert _build_recommended_gnc([1, 2, 3]) is None
    # A non-dict nested block is dropped to None rather than raising.
    rec = _build_recommended_gnc({"navigation": "ekf15", "guidance": "garbage"})
    assert rec is not None
    assert rec.navigation == "ekf15"
    assert rec.guidance is None
    # target_ned with mixed garbage drops non-numerics, keeps floats.
    rec2 = _build_recommended_gnc(
        {"engagement": {"target_ned": [1.0, "x", 3.0, None]}}
    )
    assert rec2 is not None and rec2.engagement is not None
    assert rec2.engagement.target_ned == [1.0, 3.0]


# ---------------------------------------------------------------------------
# 3. Endpoint
# ---------------------------------------------------------------------------

def test_endpoint_404_for_rocket_without_block(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A catalog rocket with no recommended_gnc yields a structured 404.

    Rule #13: the endpoint must 404 (not 200 with an empty body) so the
    wizard can fall back to canonical GNC defaults explicitly.

    The "no block" condition is forced via a monkeypatched meta-block read
    that strips any ``recommended_gnc`` key — the catalog is being populated
    in parallel (J-GNC.2.4 writes real blocks), so this test must not depend
    on which rockets currently carry one. Stripping the key exercises the
    Rule #13 fail-loud path deterministically.
    """
    real_load = rockets_mod._load_meta_block

    def _strip(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        data.pop("recommended_gnc", None)
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _strip)

    r = client.get("/api/rockets/Qabthah1/recommended-gnc")
    assert r.status_code == 404, r.text
    assert "recommended_gnc" in r.json().get("detail", "")


def test_endpoint_404_for_unknown_rocket(client: TestClient) -> None:
    """Unknown rocket ids yield a 404 that names the offending id."""
    r = client.get("/api/rockets/zzzzz_definitely_not_real/recommended-gnc")
    assert r.status_code == 404, r.text
    assert "zzzzz_definitely_not_real" in r.json().get("detail", "")


def test_endpoint_200_when_block_present(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a rocket carries a recommended_gnc block, the endpoint serves it.

    No catalog rocket ships the block yet, so the YAML read is monkeypatched
    to return one for Qabthah1 (proving the 200 path + body shape without
    mutating disk). The block crosses the wire as snake_case, matching the
    schema + the TS interface (Rule #14).
    """
    real_load = rockets_mod._load_meta_block

    def _fake_load(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        if "Qabthah1" in str(yaml_path):
            data["recommended_gnc"] = _FULL_BLOCK
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _fake_load)

    r = client.get("/api/rockets/Qabthah1/recommended-gnc")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == _EXPECTED_TOP_FIELDS
    assert body["navigation"] == "ekf15"
    assert body["control"] == "three-loop"
    assert body["guidance"]["terminal"] == "apn"
    assert body["engagement"]["target_ned"] == [12000.0, 0.0, -50.0]
    assert body["acceptance"]["gain_margin_db"] == pytest.approx(9.5)
    assert body["acceptance"]["note"] == "request_sha256=abc; physical_hit=null"
    # Round-trips back through the model (server contract == client contract).
    RecommendedGnc.model_validate(body)


def test_build_control_tuning_preserves_direct_fin_flag_as_wire_float() -> None:
    """J-CTRL-ALT-HOLD-MIGRATION — the ``alt_hold_direct_fin_output`` OUTPUT-MODE
    flag is the only boolean in ``control_tuning``. It must survive the
    ``Dict[str, float]`` wire as its 0.0/1.0 form so the frontend
    ``gncSpecToDraft`` (``directFinOutput = raw !== 0``) can re-hydrate the
    control-card checkbox from the catalog. Pre-fix a ``not isinstance(bool)``
    guard DROPPED it, so the migrated Qabthah1 direct-fin checkbox never
    auto-enabled (the user-reported regression). Numeric keys still pass
    through unchanged."""
    out = _build_control_tuning(
        {
            "alt_hold_kp_per_qbar": 0.2,
            "alt_hold_cmd_limit_rad": 0.087,
            "alt_hold_direct_fin_output": True,
        }
    )
    assert out is not None
    assert out["alt_hold_direct_fin_output"] == 1.0
    assert out["alt_hold_kp_per_qbar"] == pytest.approx(0.2)
    assert out["alt_hold_cmd_limit_rad"] == pytest.approx(0.087)
    # A False flag round-trips as 0.0 (feature explicitly OFF, not dropped).
    off = _build_control_tuning({"alt_hold_direct_fin_output": False})
    assert off == {"alt_hold_direct_fin_output": 0.0}
