from __future__ import annotations

import pytest
from pydantic import ValidationError

from m13_py.server.schemas import RunRequest


def test_level_air_release_accepts_zero_flat_launch_pitch() -> None:
    request = RunRequest(
        preset="Qabthah1",
        launch_pitch_deg=0.0,
        launch_mode={
            "mode": "air",
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 220.0,
            "carrier_pitch_deg": 0.0,
        },
    )
    assert request.launch_pitch_deg == 0.0


def test_ground_launch_still_rejects_zero_pitch() -> None:
    with pytest.raises(ValidationError, match="ground launch_pitch_deg"):
        RunRequest(
            preset="Qabthah1",
            launch_pitch_deg=0.0,
            launch_mode={"mode": "ground"},
        )
