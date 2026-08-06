"""Authority-separated firmware upload contract.

@req SR-DEP-001 SR-BRD-003 SR-BRD-004
@req Rule #13 Rule #23 Rule #59 Rule #67 Rule #120
"""
from __future__ import annotations

import os
import zlib
from pathlib import Path

import pytest

from m13_py.server.firmware_upload import (
    FirmwareUploader,
    PayloadSetUploadResult,
    _DEFAULT_FIRMWARE_FLASH_ADDR,
    flash_partition_address,
    _section_crc32,
    flash_layout_for_board,
)


@pytest.fixture
def dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    fake = tmp_path / "dfu-util"
    fake.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def test_section_crc32_matches_wire_algorithm() -> None:
    payload = bytes(range(256))
    assert _section_crc32(payload) == (zlib.crc32(payload) & 0xFFFFFFFF)


def test_firmware_preflight_has_one_verified_section(dry_run: None) -> None:
    firmware = b"firmware" * 16
    result = FirmwareUploader().upload_payload_set(
        "dfu", "micoair-h743", board_id="micoair-h743", firmware=firmware
    )
    assert isinstance(result, PayloadSetUploadResult)
    assert result.ok
    assert [row.name for row in result.sections] == ["firmware"]
    assert result.sections[0].address == _DEFAULT_FIRMWARE_FLASH_ADDR
    assert result.sections[0].crc32 == _section_crc32(firmware)
    assert result.sections[0].verify_skipped


def test_release_upload_writes_gnc_and_board_event_binding_sections(dry_run: None) -> None:
    firmware = b"firmware" * 16
    gnc = b"JGNC" + b"g" * 32
    board_event = b"JBEB" + b"b" * 32

    result = FirmwareUploader().upload_payload_set(
        "dfu",
        "micoair-h743",
        board_id="micoair-h743",
        firmware=firmware,
        flight_gnc=gnc,
        board_event_binding=board_event,
    )

    assert result.ok
    assert [row.name for row in result.sections] == [
        "firmware",
        "flight_gnc",
        "board_event_binding",
    ]
    assert result.section_by_name("flight_gnc").address == flash_partition_address(
        "micoair-h743", "flight_gnc"
    )
    assert result.section_by_name(
        "board_event_binding"
    ).address == flash_partition_address("micoair-h743", "board_event_binding")


@pytest.mark.parametrize(
    "unsupported_runtime_argument",
    ["flight_execution", "operational_mission", "release_digest"],
)
def test_retired_runtime_package_arguments_are_absent_before_any_io(
    unsupported_runtime_argument: str,
) -> None:
    kwargs = {unsupported_runtime_argument: b"unsupported"}
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        FirmwareUploader().upload_payload_set(
            "swd", "micoair-h743", firmware=b"firmware", **kwargs
        )


def test_retired_payload_keywords_are_absent_from_api() -> None:
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        FirmwareUploader().upload_payload_set(
            "swd", "micoair-h743", firmware=b"firmware", mission=b"JMSNx"
        )


def test_linker_layout_exposes_only_live_upload_payloads() -> None:
    layout = flash_layout_for_board("pixhawk-6x")
    assert layout is not None
    payload_names = {
        row["name"] for row in layout["partitions"] if row["role"] == "payload"
    }
    assert payload_names == {"firmware", "flight_gnc", "board_event_binding"}
    gnc = next(row for row in layout["partitions"] if row["name"] == "flight_gnc")
    assert gnc["role"] == "payload"
    assert gnc["writable_by_upload"] is True
    board_events = next(
        row for row in layout["partitions"] if row["name"] == "board_event_binding"
    )
    assert board_events["linker_region"] == "BOARD_EVENT_BINDING_SEC"
    assert board_events["role"] == "payload"
    assert board_events["writable_by_upload"] is True
    gains = next(
        row for row in layout["partitions"] if row["name"] == "gain_schedule"
    )
    assert gains["linker_region"] == "GAIN_TBL_SEC"
    assert gains["role"] == "reserved"
    assert gains["writable_by_upload"] is False


def test_unknown_method_returns_failed_firmware_result() -> None:
    result = FirmwareUploader().upload_payload_set(
        "unknown", "micoair-h743", firmware=b"firmware"
    )
    assert not result.ok
    assert [row.name for row in result.sections] == ["firmware"]
    assert "unsupported upload method" in result.detail
