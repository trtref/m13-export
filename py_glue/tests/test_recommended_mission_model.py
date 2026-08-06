#!/usr/bin/env python3
"""J-MIS.2.1 — RecommendedMission model + endpoint tests.

Covers the backend half of the per-rocket recommended mission profile:

1. ``RecommendedMission`` Pydantic round-trip from a dict (model_validate →
   model_dump → re-validate), with the snake_case wire-field contract that
   Rule #14 parity depends on (``web/src/types/mission.ts::RecommendedMission``).
2. ``_build_recommended_mission`` loader — parses the nested
   target/launch/acceptance blocks, and is permissive on garbage.
3. ``GET /api/rockets/{id}/recommended-mission``:
   * 404 for a rocket that carries no ``recommended_mission`` block (Rule #13
     fail-loud — no silent empty 200).
   * 404 for an unknown rocket id.
   * 200 + the block when one is present (exercised via a monkeypatched
     meta-block read, since the catalog blocks are written in parallel by
     ``tools/mission_design_campaign.py``).

Read-only against the live SSOT tree; the 200-path test injects its block
through ``_load_meta_block`` rather than mutating disk.

@req SR-MISSION-RECOMMEND-SCHEMA-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import rockets as rockets_mod  # noqa: E402
from m13_py.server.rockets import (  # noqa: E402
    RecommendedMission,
    RecommendedMissionAcceptance,
    RecommendedMissionLaunch,
    RecommendedMissionSimulation,
    RecommendedMissionTarget,
    _build_recommended_mission,
)
from pydantic import ValidationError  # noqa: E402


# Canonical snake_case wire contract — must stay identical to the TS
# interface ``RecommendedMission`` in ``web/src/types/mission.ts`` (Rule #14).
_EXPECTED_TOP_FIELDS = {
    "derived",
    "derived_at",
    "derived_by",
    "status",
    "archetype",
    "regime",
    "target",
    "launch",
    "simulation",
    "acceptance",
}

_FULL_BLOCK = {
    "derived": True,
    "derived_at": "2026-06-01T10:00:00Z",
    "derived_by": "tools/mission_design_campaign.py",
    "status": "pass",
    "archetype": "M-A",
    "regime": "intercept",
    "target": {
        "range_m": 12000.0,
        "cross_m": 0.0,
        "altitude_m": 8000.0,
    },
    "launch": {
        "mode": "ground",
        "elevation_deg": 80.0,
        "azimuth_deg": 45.0,
    },
    "simulation": {
        "dt_s": 0.02,
        "duration_s": 60.0,
        "history_min_dt_s": 0.2,
    },
    "acceptance": {
        "metric": "intercept",
        "miss_m": 4.2,
        "success_radius_m": 10.0,
        "within_envelope": True,
    },
}


def test_recommended_mission_launch_requires_canonical_compass_azimuth() -> None:
    with pytest.raises(ValidationError, match="azimuth_deg"):
        RecommendedMissionLaunch(
            mode="air",
            elevation_deg=-26.4,
            azimuth_deg=-0.06,
            carrier_heading_deg=-0.06,
            carrier_pitch_deg=-26.4,
        )

    launch = RecommendedMissionLaunch(
        mode="air",
        elevation_deg=-26.4,
        azimuth_deg=359.94,
        carrier_heading_deg=-0.06,
        carrier_pitch_deg=-26.4,
    )
    assert launch.azimuth_deg == pytest.approx(359.94)
    assert launch.carrier_heading_deg == pytest.approx(-0.06)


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

def test_recommended_mission_round_trip_from_dict() -> None:
    """``RecommendedMission`` validates from a dict and round-trips losslessly."""
    model = RecommendedMission.model_validate(_FULL_BLOCK)

    # Top-level scalars.
    assert model.derived is True
    assert model.derived_by == "tools/mission_design_campaign.py"
    assert model.status == "pass"
    assert model.archetype == "M-A"
    assert model.regime == "intercept"

    # Nested objects parsed into their typed models.
    assert isinstance(model.target, RecommendedMissionTarget)
    assert model.target.range_m == pytest.approx(12000.0)
    assert model.target.cross_m == pytest.approx(0.0)
    assert model.target.altitude_m == pytest.approx(8000.0)
    assert isinstance(model.launch, RecommendedMissionLaunch)
    assert model.launch.mode == "ground"
    assert model.launch.elevation_deg == pytest.approx(80.0)
    assert model.launch.azimuth_deg == pytest.approx(45.0)
    assert isinstance(model.simulation, RecommendedMissionSimulation)
    assert model.simulation.duration_s == pytest.approx(60.0)
    assert isinstance(model.acceptance, RecommendedMissionAcceptance)
    assert model.acceptance.metric == "intercept"
    assert model.acceptance.miss_m == pytest.approx(4.2)
    assert model.acceptance.success_radius_m == pytest.approx(10.0)
    assert model.acceptance.within_envelope is True

    # Round-trip: dump → re-validate → structurally equal.
    dumped = model.model_dump()
    again = RecommendedMission.model_validate(dumped)
    assert again == model

    # Wire contract: the on-the-wire field names are pure snake_case and
    # match the TS interface field-for-field (Rule #14 parity anchor).
    assert set(dumped.keys()) == _EXPECTED_TOP_FIELDS


def test_recommended_mission_round_trip_partial_block() -> None:
    """A partial profile (null miss, missing launch) still round-trips."""
    partial = {
        "derived": True,
        "status": "partial",
        "archetype": "M-B",
        "regime": "ballistic",
        "target": {"range_m": 300000.0, "cross_m": 0.0, "altitude_m": 0.0},
        "acceptance": {
            "metric": "cep",
            "miss_m": None,
            "success_radius_m": 50.0,
            "within_envelope": False,
        },
    }
    model = RecommendedMission.model_validate(partial)
    assert model.status == "partial"
    assert model.regime == "ballistic"
    assert model.launch is None
    assert model.target is not None
    assert model.acceptance is not None
    assert model.acceptance.miss_m is None
    assert model.acceptance.within_envelope is False
    assert RecommendedMission.model_validate(model.model_dump()) == model


# ---------------------------------------------------------------------------
# 2. Loader
# ---------------------------------------------------------------------------

def test_build_recommended_mission_parses_nested_blocks() -> None:
    """``_build_recommended_mission`` builds the full nested model from a dict."""
    rec = _build_recommended_mission(_FULL_BLOCK)
    assert rec is not None
    assert rec.archetype == "M-A"
    assert rec.regime == "intercept"
    assert rec.target is not None and rec.target.range_m == pytest.approx(12000.0)
    assert rec.launch is not None and rec.launch.mode == "ground"
    assert rec.simulation is not None
    assert rec.simulation.dt_s == pytest.approx(0.02)
    assert rec.acceptance is not None
    assert rec.acceptance.metric == "intercept"
    assert rec.acceptance.miss_m == pytest.approx(4.2)
    assert rec.acceptance.within_envelope is True


def test_build_recommended_mission_permissive_on_garbage() -> None:
    """Absent / non-mapping input yields ``None`` (mirrors _build_recommended_gnc)."""
    assert _build_recommended_mission(None) is None
    assert _build_recommended_mission("not-a-dict") is None
    assert _build_recommended_mission([1, 2, 3]) is None
    # A non-dict nested block is dropped to None rather than raising.
    rec = _build_recommended_mission({"archetype": "M-A", "target": "garbage"})
    assert rec is not None
    assert rec.archetype == "M-A"
    assert rec.target is None
    # A non-bool within_envelope drops to None (permissive _optional_bool).
    rec2 = _build_recommended_mission(
        {"acceptance": {"metric": "cep", "within_envelope": "yes"}}
    )
    assert rec2 is not None and rec2.acceptance is not None
    assert rec2.acceptance.metric == "cep"
    assert rec2.acceptance.within_envelope is None


# ---------------------------------------------------------------------------
# J-MIS-LAUNCHER-BASELINE-DEFAULT (2026-06-05) — launcher_type round-trip
# ---------------------------------------------------------------------------

def test_recommended_mission_launch_carries_launcher_type() -> None:
    """``RecommendedMissionLaunch`` carries the optional ``launcher_type``.

    User screenshot 2026-06-05: pre-fix the Stage 2.3 diff panel showed a
    false-positive ``launcher_type: <unset> → free_body`` for the rocket's
    catalog default because the Pydantic wire shape did not carry the
    field. This test pins the new optional field's round-trip + enum
    validation through model_validate / model_dump.
    """
    block = {
        **_FULL_BLOCK,
        "launch": {
            "mode": "ground",
            "elevation_deg": 55.0,
            "azimuth_deg": 0.0,
            "launcher_type": "free_body",
        },
    }
    model = RecommendedMission.model_validate(block)
    assert isinstance(model.launch, RecommendedMissionLaunch)
    assert model.launch.launcher_type == "free_body"
    # Round-trip: dump → re-validate → structural equality.
    again = RecommendedMission.model_validate(model.model_dump())
    assert again.launch == model.launch


def test_recommended_mission_launch_launcher_type_optional() -> None:
    """Legacy rec blocks without ``launcher_type`` still validate (None)."""
    # Backward compat — every test fixture pre-dating this fix has no
    # launcher_type; the field MUST be optional or every legacy YAML
    # would crash the loader.
    model = RecommendedMission.model_validate(_FULL_BLOCK)
    assert model.launch is not None
    assert model.launch.launcher_type is None


def test_recommended_mission_launch_carries_launcher_config() -> None:
    block = {
        **_FULL_BLOCK,
        "launch": {
            "mode": "ground",
            "elevation_deg": 55.0,
            "azimuth_deg": 0.0,
            "launcher_type": "tower",
            "launcher_config": {
                "tower_height_m": 30.0,
                "trigger": {"kind": "time", "threshold": 0.01},
            },
        },
    }
    model = RecommendedMission.model_validate(block)
    assert model.launch is not None
    assert model.launch.launcher_config == block["launch"]["launcher_config"]


def test_recommended_mission_loader_carries_complete_air_release_state() -> None:
    block = {
        **_FULL_BLOCK,
        "launch": {
            "mode": "air",
            "elevation_deg": 0.0,
            "azimuth_deg": 0.0,
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 280.0,
            "carrier_heading_deg": 0.0,
            "carrier_pitch_deg": 0.0,
            "carrier_bank_deg": 0.0,
            "release_pitch_offset_deg": 0.0,
            "release_heading_offset_deg": 0.0,
            "release_separation_mps": 0.0,
            "drop_delay_s": 0.0,
        },
    }
    rec = _build_recommended_mission(block)
    assert rec is not None and rec.launch is not None
    assert rec.launch.carrier_altitude_m == pytest.approx(8000.0)
    assert rec.launch.carrier_speed_mps == pytest.approx(280.0)
    assert rec.launch.carrier_heading_deg == pytest.approx(0.0)
    assert rec.launch.release_separation_mps == pytest.approx(0.0)
    assert rec.launch.drop_delay_s == pytest.approx(0.0)


def test_build_recommended_mission_parses_launcher_type() -> None:
    """``_build_recommended_mission`` extracts ``launch.launcher_type``."""
    rec = _build_recommended_mission({
        **_FULL_BLOCK,
        "launch": {
            "mode": "ground",
            "elevation_deg": 55.0,
            "azimuth_deg": 0.0,
            "launcher_type": "soft_tube",
        },
    })
    assert rec is not None and rec.launch is not None
    assert rec.launch.launcher_type == "soft_tube"


def test_build_recommended_mission_drops_unknown_launcher_type() -> None:
    """Permissive policy: unknown launcher_type silently drops to None.

    Rule #36 honest absence — never fabricate an archetype. Mirrors the
    behaviour of ``_build_launch`` for the top-level ``launch:`` block.
    """
    rec = _build_recommended_mission({
        **_FULL_BLOCK,
        "launch": {
            "mode": "ground",
            "elevation_deg": 55.0,
            "azimuth_deg": 0.0,
            "launcher_type": "imaginary_archetype",
        },
    })
    assert rec is not None and rec.launch is not None
    assert rec.launch.launcher_type is None
    # The rest of the block is still parsed normally.
    assert rec.launch.mode == "ground"
    assert rec.launch.elevation_deg == pytest.approx(55.0)


# ---------------------------------------------------------------------------
# 3. Endpoint
# ---------------------------------------------------------------------------

def test_endpoint_404_for_rocket_without_block(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A catalog rocket with no recommended_mission yields a structured 404.

    Rule #13: the endpoint must 404 (not 200 with an empty body) so the
    wizard can fall back to manual mission authoring explicitly.

    The "no block" condition is forced via a monkeypatched meta-block read
    that strips any ``recommended_mission`` key — the catalog is being
    populated in parallel (mission_design_campaign.py writes real blocks),
    so this test must not depend on which rockets currently carry one.
    Stripping the key exercises the Rule #13 fail-loud path deterministically.
    """
    real_load = rockets_mod._load_meta_block

    def _strip(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        data.pop("recommended_mission", None)
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _strip)

    r = client.get("/api/rockets/Qabthah1/recommended-mission")
    assert r.status_code == 404, r.text
    assert "recommended_mission" in r.json().get("detail", "")


def test_endpoint_404_for_unknown_rocket(client: TestClient) -> None:
    """Unknown rocket ids yield a 404 that names the offending id."""
    r = client.get("/api/rockets/zzzzz_definitely_not_real/recommended-mission")
    assert r.status_code == 404, r.text
    assert "zzzzz_definitely_not_real" in r.json().get("detail", "")


def test_endpoint_200_when_block_present(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a rocket carries a recommended_mission block, the endpoint serves it.

    The YAML read is monkeypatched to return a block for Qabthah1 (proving
    the 200 path + body shape without mutating disk). The block crosses the
    wire as snake_case, matching the schema + the TS interface (Rule #14).
    """
    real_load = rockets_mod._load_meta_block

    def _fake_load(yaml_path: Path) -> dict:
        data = dict(real_load(yaml_path))
        if "Qabthah1" in str(yaml_path):
            data["recommended_mission"] = _FULL_BLOCK
        return data

    monkeypatch.setattr(rockets_mod, "_load_meta_block", _fake_load)

    r = client.get("/api/rockets/Qabthah1/recommended-mission")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body.keys()) == _EXPECTED_TOP_FIELDS
    assert body["archetype"] == "M-A"
    assert body["regime"] == "intercept"
    assert body["target"]["range_m"] == pytest.approx(12000.0)
    assert body["launch"]["mode"] == "ground"
    assert body["acceptance"]["metric"] == "intercept"
    assert body["acceptance"]["within_envelope"] is True
    # Round-trips back through the model (server contract == client contract).
    RecommendedMission.model_validate(body)


def test_endpoint_resolves_ground_site_to_authoritative_terrain(
    client: TestClient,
) -> None:
    """The baseline/apply endpoint must match from-catalog site physics."""

    r = client.get("/api/rockets/Qabthah1/recommended-mission")
    assert r.status_code == 200, r.text
    site = r.json()["launch"]["site"]
    assert site["altitude_mode"] == "ground"
    assert site["alt_m"] == pytest.approx(2274.004798560012)
    provenance = site["elevation_provenance"]
    assert provenance["authoritative"] is True
    assert provenance["sampledHeightM"] == pytest.approx(site["alt_m"])
    assert provenance["sourceTile"] == "N15E044"
