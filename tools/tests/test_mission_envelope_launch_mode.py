from __future__ import annotations

import tools.compute_rocket_mission_envelope as envelope


def test_declared_ground_launch_is_not_reclassified_from_low_thrust_weight(
    monkeypatch,
) -> None:
    """A shallow rail/tube departure is not a vertical T/W>1 problem."""

    class _Preset:
        pass

    monkeypatch.setattr(
        "m13_py.server.presets.get_preset", lambda _rocket_id: _Preset()
    )
    monkeypatch.setattr(envelope, "_family_of", lambda _rocket_id: "single_stage_tactical")
    monkeypatch.setattr(envelope, "thrust_to_weight", lambda _preset: 0.4)
    monkeypatch.setattr(
        envelope,
        "_declared_launch",
        lambda _rocket_id: {"mode": "ground", "launcher_type": "rail"},
    )
    monkeypatch.setattr(
        envelope,
        "_declared_measurement_context",
        lambda _rocket_id: {
            "duration_s": 500.0,
            "atmosphere_profile_id": "test_atmosphere",
            "launch_site": {},
        },
    )
    monkeypatch.setattr(
        envelope,
        "_ballistic",
        lambda _client, _rocket_id, loft, _declared_launch=None, **_kwargs: {
            "downrange_m": 1000.0 + loft,
            "apogee_m": 200.0,
            "loft_deg": loft,
            "tof_s": 10.0,
        },
    )

    result = envelope.derive_envelope(object(), "ground_rail_test")

    assert result["status"] == "derived"
    assert result["launch_modes"] == ["ground"]
    assert result["atmosphere_profile_id"] == "test_atmosphere"
    assert "air_launch" not in result
