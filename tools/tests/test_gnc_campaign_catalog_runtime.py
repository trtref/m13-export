from __future__ import annotations

import yaml

import tools.gnc_design_campaign as campaign


def test_catalog_reference_runtime_attaches_complete_sensor_suite(
    tmp_path, monkeypatch,
) -> None:
    root = tmp_path / "rockets"
    rocket = root / "demo"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(
        yaml.safe_dump(
            {
                "reference_scenario": {
                    "sensors": {
                        "mode": "library",
                        "imu": {"chip_ref": "bmi088"},
                        "baro": {"chip_ref": "bmp388"},
                        "mag": {"chip_ref": "bmm150"},
                        "gps": {"chip_ref": "ublox-zed-f9p"},
                        "noise_multipliers": {
                            "imu": 1.0,
                            "gps": 1.0,
                            "baro": 1.0,
                            "mag": 1.0,
                        },
                        "per_phase": {
                            phase: {
                                "imu": True,
                                "gps": phase != "boost",
                                "baro": phase != "terminal",
                                "mag": phase == "coast",
                            }
                            for phase in ("boost", "coast", "terminal")
                        },
                    },
                    "seeker": {"enabled": False},
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(campaign, "CATALOG_ROOT", root)

    body = campaign._attach_catalog_reference_runtime(
        {
            "preset": "demo",
            "seeker_override": {"kind": "IR"},
            "seeker_los_noise": {"angle_noise_sigma_mrad": 0.5},
        },
        "demo",
    )

    assert body["sensors"]["mode"] == "library"
    assert body["sensors"]["baro"]["chip_ref"] == "bmp388"
    assert body["sensors"]["per_phase"]["boost"]["baro"] is True
    assert "seeker_override" not in body
    assert "seeker_los_noise" not in body


def test_catalog_reference_runtime_rejects_enabled_seeker_without_config(
    tmp_path, monkeypatch,
) -> None:
    root = tmp_path / "rockets"
    rocket = root / "demo"
    rocket.mkdir(parents=True)
    (rocket / "rocket_properties.yaml").write_text(
        "reference_scenario:\n  seeker:\n    enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(campaign, "CATALOG_ROOT", root)

    try:
        campaign._attach_catalog_reference_runtime({}, "demo")
    except RuntimeError as exc:
        assert "enabled reference seeker requires a config" in str(exc)
    else:
        raise AssertionError("enabled seeker without config must fail closed")
