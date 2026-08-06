from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from legacy_m397_harness import run_m397_modern_reference_comparison as subject


def test_m397_position_dat_comparison_uses_trace_not_target_shell() -> None:
    history = [
        SimpleNamespace(
            t=30.0,
            pos_ned=[300.0, 400.0, -120.0],
            vel_ned=[30.0, 40.0, -12.0],
            altitude=120.0,
        ),
        SimpleNamespace(
            t=31.0,
            pos_ned=[360.0, 480.0, -144.0],
            vel_ned=[36.0, 48.0, -14.4],
            altitude=144.0,
        ),
    ]
    source = SimpleNamespace(
        legacy_reference=SimpleNamespace(
            position_samples=[
                SimpleNamespace(
                    time_s=30.5,
                    legacy_x_m=550.0,
                    legacy_y_m=132.0,
                    speed_m_s=56.1,
                )
            ]
        )
    )
    trace = subject.compare_position_trace(SimpleNamespace(history=history), source)
    assert trace["samples"] == 1
    assert trace["first_time_s"] == pytest.approx(30.5)
    assert trace["last_time_s"] == pytest.approx(30.5)
    row = trace["preview_rows"][0]
    assert row["modern_downrange_m"] == pytest.approx(550.0)
    assert row["modern_altitude_m"] == pytest.approx(132.0)
    assert row["modern_speed_m_s"] == pytest.approx((55.0**2 + 13.2**2) ** 0.5)
    assert trace["pass"] is True
