from __future__ import annotations

import tools.gnc_design_campaign as campaign


def test_determinism_replays_selected_search_request(monkeypatch) -> None:
    default_body = {"preset": "sample", "target_pose": {"position_ned": [1, 0, 0]}}
    selected_body = {"preset": "sample", "target_pose": {"position_ned": [2, 0, 0]}}

    monkeypatch.setattr(campaign, "thrust_to_weight", lambda _rid: 2.0)
    monkeypatch.setattr(campaign, "_read_mission_envelope", lambda _rid: {"status": "derived", "launch_modes": ["ground"]})
    monkeypatch.setattr(campaign, "build_body", lambda *_args, **_kwargs: default_body)
    monkeypatch.setattr(campaign, "_post", lambda *_args, **_kwargs: ({"which": "default"}, None))
    monkeypatch.setattr(campaign, "_flew", lambda _data: True)

    def grade(_rid, _recipe, data):
        distance = 100.0 if data["which"] == "default" else 4.0
        return {
            "rocket": "sample",
            "overall": "pass" if distance < 10.0 else "fail",
            "C1_intercept": {"status": "pass" if distance < 10.0 else "fail", "min_range_m": distance},
        }

    monkeypatch.setattr(campaign, "grade_run", grade)
    monkeypatch.setattr(
        campaign,
        "search_scenario",
        lambda *_args, **_kwargs: {
            "rocket": "sample",
            "overall": "pass",
            "C1_intercept": {"status": "pass", "min_range_m": 4.0},
            "request": selected_body,
        },
    )

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"which": "selected"}

    class Client:
        replayed = None

        def post(self, _url, json):
            self.replayed = json
            return Response()

    client = Client()
    result = campaign.run_one(
        client,
        "sample",
        {"archetype": "A6", "recommended": {}},
        quick=True,
        determinism=True,
        search=True,
    )

    assert client.replayed is selected_body
    assert result["C5_determinism"]["status"] == "pass"
    assert result["overall"] == "pass"
