from __future__ import annotations

import json

import tools.gnc_design_campaign as campaign


def _blocked(rocket: str, note: str) -> dict:
    return {
        "rocket": rocket,
        "archetype": "test",
        "overall": "blocked",
        "note": note,
    }


def test_status_map_merge_preserves_unrelated_rockets_and_updates_target(
    tmp_path, monkeypatch
) -> None:
    """A targeted campaign rerun must never erase the other catalog records."""
    status_json = tmp_path / "GNC_STATUS_MAP.json"
    status_md = tmp_path / "GNC_STATUS_MAP.md"
    status_json.write_text(
        json.dumps(
            {
                "results": [
                    _blocked("keep_me", "existing"),
                    _blocked("rerun_me", "stale"),
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(campaign, "STATUS_JSON", status_json)
    monkeypatch.setattr(campaign, "STATUS_MD", status_md)
    monkeypatch.setattr(
        campaign,
        "gain_schedule_status",
        lambda _rocket: {"summary": "not_attempted"},
    )

    campaign.write_status_map(
        [_blocked("rerun_me", "fresh")], merge_existing=True
    )

    rows = {
        row["rocket"]: row
        for row in json.loads(status_json.read_text(encoding="utf-8"))["results"]
    }
    assert sorted(rows) == ["keep_me", "rerun_me"]
    assert rows["keep_me"]["note"] == "existing"
    assert rows["rerun_me"]["note"] == "fresh"
