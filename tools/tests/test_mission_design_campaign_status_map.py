from __future__ import annotations

import json
from pathlib import Path

import tools.mission_design_campaign as campaign


def _row(rocket: str, overall: str = "pass") -> dict:
    if overall in {"error", "blocked", "air_launch_required", "no_envelope"}:
        return {
            "rocket": rocket,
            "archetype": "M-B",
            "regime": "ballistic",
            "overall": overall,
            "note": "not runnable",
        }
    return {
        "rocket": rocket,
        "archetype": "M-B",
        "regime": "ballistic",
        "metric": "cep",
        "overall": overall,
        "M1_reach": {
            "status": "pass",
            "min_range_m": 4.0,
            "target_range_m": 1000.0,
        },
        "M4_flew": {"status": "pass", "steps": 100, "max_altitude_m": 100.0},
    }


def test_partial_write_merges_existing_status_rows(tmp_path, monkeypatch):
    status_json = tmp_path / "MISSION_STATUS_MAP.json"
    status_md = tmp_path / "MISSION_STATUS_MAP.md"
    status_json.write_text(
        json.dumps(
            {
                "generated_by": "tools/mission_design_campaign.py",
                "generated_at": "2026-01-01T00:00:00Z",
                "count": 1,
                "results": [_row("Qabthah1")],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(campaign, "STATUS_JSON", status_json)
    monkeypatch.setattr(campaign, "STATUS_MD", status_md)

    campaign.write_status_map([_row("rocket_canard_warhead_raj", "no_envelope")], merge_existing=True)

    payload = json.loads(status_json.read_text(encoding="utf-8"))
    assert [row["rocket"] for row in payload["results"]] == [
        "Qabthah1",
        "rocket_canard_warhead_raj",
    ]
    assert payload["count"] == 2
    text = status_md.read_text(encoding="utf-8")
    assert "| Qabthah1 |" in text
    assert "| rocket_canard_warhead_raj |" in text


def test_full_write_replaces_existing_status_rows(tmp_path, monkeypatch):
    status_json = tmp_path / "MISSION_STATUS_MAP.json"
    status_md = tmp_path / "MISSION_STATUS_MAP.md"
    status_json.write_text(
        json.dumps({"results": [_row("Qabthah1")]}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(campaign, "STATUS_JSON", status_json)
    monkeypatch.setattr(campaign, "STATUS_MD", status_md)

    campaign.write_status_map([_row("rocket_canard_warhead_raj", "no_envelope")])

    payload = json.loads(status_json.read_text(encoding="utf-8"))
    assert [row["rocket"] for row in payload["results"]] == ["rocket_canard_warhead_raj"]


def test_ballistic_probe_uses_passive_chain_not_removed_per_phase(monkeypatch):
    captured = {}

    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {"history": [{"pos_ned": [300.0, 400.0, 123.0]}]}

    class _Client:
        @staticmethod
        def post(_url, json):
            captured.update(json)
            return _Response()

    assert campaign._ballistic_probe_impact(
        _Client(),
        "rocket_canard_warhead_raj",
        45.0,
        60.0,
        {"navigation": "truth", "control": "passthrough", "allocation": "ballistic-passthrough"},
    ) == {
        "target_ned": [300.0, 400.0, 0.0],
        "range_m": 500.0,
        "loft_deg": 45.0,
        "final_time_s": 0.0,
        "final_down_m": 123.0,
        "impacted": False,
    }
    assert "guidance_per_phase" not in captured
    assert "guidance_program" not in captured
    assert captured["launch_heading_deg"] == 0.0
    assert captured["guidance_backend"] == "passthrough"
    assert captured["control_backend"] == "passthrough"
    assert captured["allocation_backend"] == "ballistic-passthrough"
