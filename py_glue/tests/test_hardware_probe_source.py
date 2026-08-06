"""Canonical HAL-evidence provenance contract for Stage 6."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from m13_py.server import bridge_service
from m13_py.server import mpilot_preflight_swd
from m13_py.server.hardware_configurations import HardwareEvidenceCaptureRequest


@pytest.mark.parametrize(
    ("alive", "scope", "expected"),
    [
        (False, bridge_service.REAL_HAL_SOURCE_SCOPE, False),
        (True, "host-process counters + mock HAL", False),
        (True, bridge_service.REAL_HAL_SOURCE_SCOPE, True),
    ],
)
def test_hardware_source_requires_alive_exact_device_hal_scope(
    monkeypatch: pytest.MonkeyPatch,
    alive: bool,
    scope: str,
    expected: bool,
) -> None:
    monkeypatch.setattr(
        bridge_service,
        "get_status",
        lambda: SimpleNamespace(alive=alive, source_scope=scope),
    )
    assert bridge_service.has_real_hal_evidence() is expected


def test_operator_can_request_a_measurement_but_cannot_supply_its_body() -> None:
    request = HardwareEvidenceCaptureRequest.model_validate(
        {
            "kind": "inventory",
            "configuration_version": 3,
            "topology_fingerprint": "a" * 64,
        }
    )
    assert request.kind == "inventory"

    with pytest.raises(ValidationError):
        HardwareEvidenceCaptureRequest.model_validate(
            {
                "kind": "inventory",
                "configuration_version": 3,
                "topology_fingerprint": "a" * 64,
                "source": "hardware",
                "passed": True,
                "producer": {"kind": "hal"},
                "payload": {"fabricated": True},
            }
        )


def test_host_without_device_hal_cannot_capture_authority() -> None:
    bridge_service._reset_for_tests()
    assert bridge_service.capture_real_hal_evidence(
        kind="inventory",
        configuration_id="cfg-host",
        configuration_version=1,
        topology_fingerprint="b" * 64,
        channel_ids=("edge/one",),
    ) is None


def test_physical_preflight_never_falls_back_to_generic_bridge_hal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, ...]] = []

    class _PhysicalDaemon:
        @staticmethod
        def running() -> bool:
            return True

        @staticmethod
        def capture_hardware_evidence(*args: object) -> dict[str, object]:
            calls.append(args)
            return {"mailbox": "physical"}

    monkeypatch.setattr(bridge_service, "_DAEMON", _PhysicalDaemon())
    monkeypatch.setattr(
        bridge_service,
        "get_status",
        lambda: SimpleNamespace(
            alive=True,
            source_scope=bridge_service.REAL_HAL_SOURCE_SCOPE,
        ),
    )
    monkeypatch.setattr(
        bridge_service,
        "has_mpilot_preflight_swd",
        lambda: False,
    )

    with pytest.raises(
        mpilot_preflight_swd.MpilotPreflightSwdUnavailable,
        match="generic bridge HAL cannot substitute",
    ):
        bridge_service.capture_real_hal_evidence(
            kind="hardware_preflight",
            configuration_id="cfg-preflight",
            configuration_version=7,
            configuration_hash="a" * 64,
            catalog_snapshot_sha256="b" * 64,
            topology_fingerprint="c" * 64,
            build_audit_id="audit-7",
            artifact_sha256="d" * 64,
            elf_sha256="e" * 64,
            materialization_hash="f" * 64,
            hardware_config_source_sha256="0" * 64,
            channel_ids=("1" * 24, "2" * 24),
        )
    assert calls == []


def test_physical_preflight_capture_fails_without_complete_build_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _PhysicalDaemon:
        @staticmethod
        def running() -> bool:
            return True

        @staticmethod
        def capture_hardware_evidence(*_args: object) -> dict[str, object]:
            raise AssertionError("capture must not run with incomplete identity")

    monkeypatch.setattr(bridge_service, "_DAEMON", _PhysicalDaemon())
    monkeypatch.setattr(
        bridge_service,
        "get_status",
        lambda: SimpleNamespace(
            alive=True,
            source_scope=bridge_service.REAL_HAL_SOURCE_SCOPE,
        ),
    )
    monkeypatch.setattr(
        bridge_service,
        "has_mpilot_preflight_swd",
        lambda: True,
    )

    with pytest.raises(RuntimeError, match="missing current build identity fields"):
        bridge_service.capture_real_hal_evidence(
            kind="hardware_preflight",
            configuration_id="cfg-preflight",
            configuration_version=7,
            topology_fingerprint="c" * 64,
            channel_ids=("1" * 24,),
        )


def test_mpilot_swd_collector_is_a_physical_path_without_live_bridge_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def collect(**kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {"mailbox": "swd-verified"}

    monkeypatch.setattr(bridge_service, "_DAEMON", None)
    monkeypatch.setattr(bridge_service, "has_mpilot_preflight_swd", lambda: True)
    monkeypatch.setattr(mpilot_preflight_swd, "capture_physical_preflight", collect)

    result = bridge_service.capture_real_hal_evidence(
        kind="hardware_preflight",
        configuration_id="cfg-preflight",
        configuration_version=7,
        configuration_hash="a" * 64,
        catalog_snapshot_sha256="b" * 64,
        topology_fingerprint="c" * 64,
        build_audit_id="audit-7",
        artifact_sha256="d" * 64,
        elf_sha256="e" * 64,
        materialization_hash="f" * 64,
        hardware_config_source_sha256="0" * 64,
        artifact_path=Path("/authority/firmware.bin"),
        channel_ids=("1" * 24, "2" * 24),
    )

    assert result == {"mailbox": "swd-verified"}
    assert captured["artifact_path"] == Path("/authority/firmware.bin")
    assert captured["configuration_hash"] == "a" * 64
