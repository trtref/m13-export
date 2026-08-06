"""SR-HIL-015: host/mock bridge liveness never opens evidence authority."""

from types import SimpleNamespace

import pytest

from m13_py.server import bridge_service


def test_absent_bridge_has_no_real_hal_evidence() -> None:
    bridge_service._reset_for_tests()
    assert bridge_service.is_alive() is False
    assert bridge_service.has_real_hal_evidence() is False


def test_live_mock_bridge_is_still_not_physical_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bridge_service,
        "get_status",
        lambda: SimpleNamespace(
            alive=True,
            source_scope="host-process counters + mock HAL",
        ),
    )
    assert bridge_service.has_real_hal_evidence() is False


def test_capture_without_target_adapter_fails_closed() -> None:
    bridge_service._reset_for_tests()
    result = bridge_service.capture_real_hal_evidence(
        kind="wiring",
        configuration_id="cfg-no-hal",
        configuration_version=1,
        topology_fingerprint="c" * 64,
        channel_ids=("edge/one",),
    )
    assert result is None
