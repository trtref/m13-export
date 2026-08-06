# SPDX-License-Identifier: Apache-2.0
"""Contract tests for tools/write_recommended_mission.py (J-MIS.2.4 + J-AIR).

Locks the catalog-writer's block-building behaviour, with emphasis on the
J-AIR air-launch integration that this session added: a recipe whose verified
RunRequest used an air-drop release (``launch_mode.mode == "air"``) must be
recorded as ``launch.mode: "air"`` with the carrier release pitch, and its
``air_launch_*`` grade label must canonicalise to the catalog ``cep`` metric —
so the block both round-trips the schema AND passes the two CI gates
(``check_recommended_mission_parity`` + ``check_recommended_mission_validated``)
whose contract the gates test already locks.

The writer + gates live in ``tools/`` (not a package), so they are loaded by
file path — the same importlib pattern the gates themselves use.

@req SR-DSN-MIS-CAMPAIGN-001
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


writer = _load_tool("write_recommended_mission")
parity = _load_tool("check_recommended_mission_parity")
validated = _load_tool("check_recommended_mission_validated")

_GEN_AT = "2026-06-01T00:00:00Z"


def _ground_result() -> dict:
    """A ground rail-launch campaign result (M-A intercept shape)."""
    return {
        "rocket": "ground_rocket",
        "overall": "pass",
        "archetype": "M-A",
        "regime": "intercept",
        "metric": "intercept",
        "M1_reach": {"min_range_m": 3.2, "success_radius_m": 10.0},
        "M5_within_envelope": True,
        "request": {
            "dt": 0.02,
            "duration": 60.0,
            "history_min_dt": 0.2,
            "launch_pitch_deg": 40.0,
            "target_pose": {"position_ned": [1500.0, 0.0, -450.0]},
        },
    }


def _air_result(metric: str = "air_launch_glide", down: float = -0.0) -> dict:
    """An air-drop campaign result (M-D glide / M-C cruise shape)."""
    return {
        "rocket": "air_rocket",
        "overall": "pass",
        "archetype": "M-D",
        "regime": "glide",
        "metric": metric,
        "M1_reach": {"min_range_m": 1.2, "success_radius_m": 50.0},
        "M5_within_envelope": True,
        "request": {
            "dt": 0.02,
            "duration": 90.0,
            "history_min_dt": 0.5,
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 12000.0,
                "carrier_speed_mps": 250.0,
                "carrier_pitch_deg": 0.0,
            },
            "target_pose": {"position_ned": [10903.2, 0.0, down]},
        },
    }


# ── _build_launch ────────────────────────────────────────────────────────────
def test_build_launch_ground_records_rail_loft():
    launch = writer._build_launch(_ground_result()["request"])
    assert launch == {"mode": "ground", "elevation_deg": 40.0, "azimuth_deg": 0.0}


def test_build_launch_air_records_carrier_pitch():
    launch = writer._build_launch(_air_result()["request"])
    assert launch == {
        "mode": "air",
        "elevation_deg": 0.0,
        "azimuth_deg": 0.0,
        "carrier_altitude_m": 12000.0,
        "carrier_speed_mps": 250.0,
        "carrier_heading_deg": 0.0,
        "carrier_pitch_deg": 0.0,
        "carrier_bank_deg": 0.0,
        "release_pitch_offset_deg": 0.0,
        "release_heading_offset_deg": 0.0,
        "release_separation_mps": 0.0,
        "drop_delay_s": 0.0,
    }


def test_build_launch_air_requires_executed_altitude_and_speed():
    request = _air_result()["request"]
    del request["launch_mode"]["carrier_altitude_m"]
    with pytest.raises(writer.RecommendedMissionError, match="carrier_altitude_m"):
        writer._build_launch(request)


def test_build_launch_air_nonzero_carrier_pitch_preserved():
    req = _air_result()["request"]
    req["launch_mode"]["carrier_pitch_deg"] = -5.0
    assert writer._build_launch(req)["elevation_deg"] == -5.0


def test_build_launch_preserves_verified_launcher_config(monkeypatch):
    req = _ground_result()["request"]
    req["launch_mode"] = {
        "mode": "ground",
        "launcher_type": "tower",
        "launcher_config": {
            "tower_height_m": 30.0,
            "trigger": {"kind": "time", "threshold": 0.01},
        },
    }
    launch = writer._build_launch(req, "ground_rocket")
    assert launch["launcher_type"] == "tower"
    assert launch["launcher_config"] == req["launch_mode"]["launcher_config"]


# ── _canonical_metric ────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("air_launch_glide", "cep"),
        ("air_launch_cruise", "cep"),
        ("intercept", "intercept"),
        ("cep", "cep"),
        (None, None),
    ],
)
def test_canonical_metric(raw, expected):
    assert writer._canonical_metric(raw) == expected


# ── _build_block: shape + gate compatibility ─────────────────────────────────
def test_build_block_ground_passes_both_gates():
    block = writer._build_block(_ground_result(), _GEN_AT)
    assert block["launch"]["mode"] == "ground"
    assert block["acceptance"]["metric"] == "intercept"
    assert block["simulation"] == {
        "dt_s": 0.02,
        "duration_s": 60.0,
        "history_min_dt_s": 0.2,
    }
    assert parity.validate_block("ground_rocket", block) == []
    assert validated.validate_acceptance("ground_rocket", block) == []


def test_build_block_air_launch_passes_both_gates():
    """The crux: an air-drop result must produce a block that satisfies BOTH
    gates — parity (launch.mode in enum, elevation_deg finite in [-90,90],
    metric in {intercept,cep}) and validated (within_envelope true)."""
    block = writer._build_block(_air_result(), _GEN_AT)
    assert block["launch"] == writer._build_launch(_air_result()["request"])
    assert block["regime"] == "glide"              # air-launch distinction preserved
    assert block["acceptance"]["metric"] == "cep"  # air_launch_glide → cep
    assert block["acceptance"]["within_envelope"] is True
    assert parity.validate_block("air_rocket", block) == []
    assert validated.validate_acceptance("air_rocket", block) == []


def test_build_block_air_cruise_metric_canonicalised():
    block = writer._build_block(_air_result(metric="air_launch_cruise"), _GEN_AT)
    assert block["acceptance"]["metric"] == "cep"
    assert parity.validate_block("air_rocket", block) == []


def test_build_block_missing_request_raises():
    bad = _ground_result()
    del bad["request"]
    with pytest.raises(writer.RecommendedMissionError):
        writer._build_block(bad, _GEN_AT)


def test_build_block_malformed_target_raises():
    bad = _air_result()
    bad["request"]["target_pose"] = {"position_ned": [1.0]}  # too short
    with pytest.raises(writer.RecommendedMissionError):
        writer._build_block(bad, _GEN_AT)


def test_main_rockets_filter_writes_only_requested_status_row(tmp_path, monkeypatch):
    status = tmp_path / "MISSION_STATUS_MAP.json"
    rockets = tmp_path / "rocket_models"
    for rid in ("ground_rocket", "air_rocket"):
        root = rockets / rid
        root.mkdir(parents=True)
        (root / "rocket_properties.yaml").write_text(
            "meta:\n  id: " + rid + "\n",
            encoding="utf-8",
        )
    status.write_text(
        json.dumps(
            {
                "generated_at": _GEN_AT,
                "results": [_ground_result(), _air_result()],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(writer, "STATUS_MAP", status)
    monkeypatch.setattr(writer, "ROCKETS_DIR", rockets)

    assert writer.main(["--write", "--rockets", "ground_rocket"]) == 0

    ground = yaml.safe_load((rockets / "ground_rocket" / "rocket_properties.yaml").read_text())
    air = yaml.safe_load((rockets / "air_rocket" / "rocket_properties.yaml").read_text())
    assert ground["recommended_mission"]["target"]["range_m"] == 1500.0
    assert air == {"meta": {"id": "air_rocket"}}


def test_upsert_repairs_gain_table_parent_after_envelope_rewrite() -> None:
    malformed = """meta:\n  id: sample\n\n# === Mission design campaign recommended mission (auto-generated by tools/write_recommended_mission.py — DO NOT EDIT) ===\nrecommended_mission:\n  status: pass\n\n# === J-GS.5.1 pilot gain schedule (auto-generated by tools/build_gain_schedule.py — DO NOT EDIT) ===\n  control_gain_table:\n    path: gain_table.json\n\n# === Mission envelope (auto-generated by tools/compute_rocket_mission_envelope.py — DO NOT EDIT) ===\nmission_envelope:\n  status: derived\n"""
    repaired = writer._repair_envelope_gain_schedule_order(malformed)
    parsed = yaml.safe_load(repaired)

    assert "control_gain_table" not in parsed["recommended_mission"]
    assert parsed["mission_envelope"]["control_gain_table"]["path"] == "gain_table.json"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
