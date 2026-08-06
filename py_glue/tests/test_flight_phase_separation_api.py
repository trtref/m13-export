# SPDX-License-Identifier: Apache-2.0
"""FlightPhaseManager consumes, but never authorizes, GNC separation."""

from __future__ import annotations

import pytest

from m13_py import flight_phase


def _manager() -> "flight_phase.FlightPhaseManager":
    return flight_phase.FlightPhaseManager(auto_arm=True)


def test_executed_gnc_separation_resets_phase_classification() -> None:
    manager = _manager()
    assert manager.notify_stage_separation(10.0, 3.0) is True
    assert manager.phase == flight_phase.FlightPhase.PoweredAscent


def test_invalid_consumed_separation_event_fails_loudly() -> None:
    manager = _manager()
    with pytest.raises((ValueError, RuntimeError)):
        manager.notify_stage_separation(float("nan"), 3.0)
    with pytest.raises((ValueError, RuntimeError)):
        manager.notify_stage_separation(10.0, 0.0)
