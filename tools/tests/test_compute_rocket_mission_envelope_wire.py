from __future__ import annotations

import yaml

import tools.compute_rocket_mission_envelope as envelope


def test_ballistic_envelope_probe_uses_passive_passthrough_chain(monkeypatch):
    captured = {}

    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "max_altitude": 123.0,
                "final_time": 9.0,
                "impact_event": {"kind": "ground_impact"},
                "history": [{"pos_ned": [300.0, 400.0, 0.0]}],
            }

    class _Client:
        @staticmethod
        def post(_url, json):
            captured.update(json)
            return _Response()

    result = envelope._ballistic(_Client(), "rocket_canard_warhead_raj", 55.0)

    assert result == {
        "apogee_m": 123.0,
        "downrange_m": 500.0,
        "loft_deg": 55.0,
        "tof_s": 9.0,
    }
    assert captured["guidance_backend"] == "passthrough"
    assert captured["control_backend"] == "passthrough"
    assert captured["allocation_backend"] == "ballistic-passthrough"
    assert "guidance_program" not in captured


def test_ballistic_horizon_is_retried_and_never_cached_as_range():
    durations = []

    class _Response:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _Client:
        @staticmethod
        def post(_url, json):
            durations.append(json["duration"])
            if len(durations) == 1:
                return _Response({
                    "max_altitude": 1000.0,
                    "final_time": json["duration"],
                    "impact_event": {"kind": "horizon"},
                    "history": [{"pos_ned": [999999.0, 0.0, -1000.0]}],
                })
            return _Response({
                "max_altitude": 1200.0,
                "final_time": 390.0,
                "impact_event": {"kind": "ground_impact"},
                "history": [{"pos_ned": [560000.0, 0.0, 0.0]}],
            })

    result = envelope._ballistic(
        _Client(),
        "rocket_canard_warhead_raj",
        65.0,
        initial_duration_s=240.0,
        atmosphere_profile_id="raj_v4_bl5t1_legacy",
        launch_site={"lat_deg": 15.333333, "lon_deg": 44.183333, "alt_m": 2274.0},
    )

    assert durations == [240.0, 480.0]
    assert result is not None
    assert result["downrange_m"] == 560000.0
    assert result["tof_s"] == 390.0


def test_ballistic_rejects_non_impact_terminal_state():
    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "max_altitude": 100.0,
                "final_time": 10.0,
                "impact_event": {"kind": "failed"},
                "history": [{"pos_ned": [1234.0, 0.0, -100.0]}],
            }

    class _Client:
        @staticmethod
        def post(_url, json):
            return _Response()

    assert envelope._ballistic(_Client(), "test", 45.0) is None


def test_measurement_context_uses_declared_duration_and_atmosphere(
    monkeypatch, tmp_path
):
    rocket_dir = tmp_path / "raj"
    rocket_dir.mkdir()
    (rocket_dir / envelope.PROPERTIES_FILENAME).write_text(
        yaml.safe_dump({
            "recommended_mission": {
                "launch": {
                    "atmosphere_profile_id": "raj_v4_bl5t1_legacy",
                    "site": {
                        "lat_deg": 15.333333,
                        "lon_deg": 44.183333,
                        "alt_m": 2274.0048,
                    },
                },
                "simulation": {"duration_s": 500.0},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(envelope, "ROCKETS_DIR", tmp_path)

    assert envelope._declared_measurement_context("raj") == {
        "duration_s": 500.0,
        "atmosphere_profile_id": "raj_v4_bl5t1_legacy",
        "launch_site": {
            "lat_deg": 15.333333,
            "lon_deg": 44.183333,
            "alt_m": 2274.0048,
        },
    }
