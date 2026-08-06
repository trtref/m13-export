"""Board/linker truth tests for Stage 8.4 flash delivery."""
from __future__ import annotations

import pytest

from m13_py.server.firmware_upload import (
    FirmwareUploader,
    flash_layout_for_board,
    firmware_flash_address,
)


def test_all_real_board_layouts_are_read_from_linker_scripts() -> None:
    pixhawk = flash_layout_for_board("pixhawk-6x")
    micoair = flash_layout_for_board("micoair-h743")
    badr3 = flash_layout_for_board("badr3-h753")
    mpilot = flash_layout_for_board("mpilot-h753")
    assert all(layout is not None for layout in (pixhawk, micoair, badr3, mpilot))
    assert pixhawk["firmware_origin"] == "0x08020000"
    assert micoair["firmware_origin"] == "0x08020000"
    assert badr3["firmware_origin"] == "0x08000000"
    assert mpilot["firmware_origin"] == "0x08000000"
    required = {"firmware", "flight_gnc", "gain_schedule", "calibration"}
    for layout in (pixhawk, micoair, badr3, mpilot):
        names = {partition["name"] for partition in layout["partitions"]}
        assert required <= names
        assert names <= required | {"bootloader"}
    assert len(pixhawk["partitions"]) == 5
    assert len(badr3["partitions"]) == 4
    assert not any(p["name"] == "bootloader" for p in badr3["partitions"])
    assert pixhawk["source"] == "embedded/boards/pixhawk-6x/linker.ld"
    for layout in (pixhawk, micoair, badr3, mpilot):
        for reserved_name in ("flight_gnc", "gain_schedule"):
            reserved = next(
                partition for partition in layout["partitions"]
                if partition["name"] == reserved_name
            )
            assert reserved["role"] == "reserved"
            assert reserved["writable_by_upload"] is False


def test_legacy_target_layout_is_explicitly_unavailable() -> None:
    assert flash_layout_for_board("stm32-h7") is None
    assert firmware_flash_address("stm32-h7") == "0x08020000"


def test_badr3_swd_write_and_verify_use_application_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    monkeypatch.setattr(
        "m13_py.server.firmware_upload.shutil.which",
        lambda name: "/usr/bin/st-flash" if name == "st-flash" else None,
    )
    result = FirmwareUploader().upload_payload_set(
        method="swd", target="badr3-h753", board_id="badr3-h753",
        firmware=b"\xA5" * 64,
    )
    assert result.ok
    assert result.method == "swd"
    assert result.sections[0].address == "0x08000000"
    assert "0x08000000" in result.cmd
    assert result.sections[0].verify_skipped


def test_explicit_pixhawk_swd_is_not_rewritten_to_px4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIHAD_UPLOAD_DRY_RUN", "1")
    monkeypatch.setattr(
        "m13_py.server.firmware_upload.shutil.which",
        lambda name: "/usr/bin/st-flash" if name == "st-flash" else None,
    )
    result = FirmwareUploader().upload_payload_set(
        method="swd", target="pixhawk-6x", board_id="pixhawk-6x",
        firmware=b"\x5A" * 64,
    )
    assert result.ok
    assert result.method == "swd"
    assert result.tool == "st-flash"
    assert result.sections[0].address == "0x08020000"
