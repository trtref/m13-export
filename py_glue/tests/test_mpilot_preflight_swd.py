"""Contract tests for the physical mPilot-H753 SWD preflight collector."""

from __future__ import annotations

import hashlib
import struct
import zlib
from pathlib import Path

import pytest

from m13_py.server import mpilot_preflight_swd as swd
from m13_py.server import firmware_upload


_DIGEST = "a" * 64
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _put_string(raw: bytearray, offset: int, capacity: int, value: str) -> None:
    encoded = value.encode("ascii")
    assert len(encoded) + 1 <= capacity
    raw[offset : offset + len(encoded)] = encoded
    raw[offset + len(encoded)] = 0


def _report(*, peripheral_status: int = 0, passed: bool = True) -> bytes:
    raw = bytearray(swd.REPORT_SIZE)
    struct.pack_into(
        "<IHHBBBBIIBBBB",
        raw,
        0,
        0x4D504652,
        2,
        swd.REPORT_SIZE,
        1 if passed else (10 if peripheral_status else 4),
        0,
        0,
        peripheral_status,
        0,
        7,
        8,
        8,
        8 if passed else 0,
        1,
    )
    _put_string(raw, 24, 97, "mpilot-preflight-test")
    _put_string(raw, 121, 65, _DIGEST)
    _put_string(raw, 186, 65, _DIGEST)
    _put_string(raw, 251, 65, _DIGEST)

    devices = (
        (1, 1, 3, 0x4056, 0x0000, "onboard-imu-primary"),
        (2, 2, 3, 0x006F, 0x0000, "onboard-imu-redundant-1"),
        (3, 2, 3, 0x00E9, 0x0000, "onboard-imu-redundant-0"),
        (4, 3, 3, 0x0032, 0x0000, "onboard-mag"),
        (5, 3, 3, 0x0000, 0x0000, "onboard-baro"),
        (6, 4, 3, 0x0228, 0x0000, "onboard-power-monitor-pm1"),
        (7, 4, 3, 0x0228, 0x0000, "onboard-power-monitor-pm2"),
        (8, 5, 3, 0x0004, 0x0000, "onboard-config-fram"),
    )
    for index, (
        device_id,
        identity_kind,
        identity_source,
        expected,
        observed,
        instance_id,
    ) in enumerate(devices):
        offset = 316 + index * 153
        sample_kind = 1 if index < 3 else 2 if index == 3 else 3 if index == 4 else 4 if index in {5, 6} else 5
        struct.pack_into(
            "<BBBBBBBBBBBBHHIQ",
            raw,
            offset,
            device_id,
            5 if passed else 1,
            identity_kind,
            identity_source if passed else 0,
            1,
            1,
            1 if passed else 0,
            sample_kind,
            0,
            0,
            0,
            0,
            expected,
            observed if passed else 0,
            1 if passed else 0,
            100 + index,
        )
        struct.pack_into("<iii", raw, offset + 28, 100 + index, -200 - index, 300 + index)
        struct.pack_into(
            "<iii",
            raw,
            offset + 40,
            1000 + index,
            -2000 - index,
            9800 + index,
        )
        struct.pack_into("<i", raw, offset + 52, 25000 + index)
        _put_string(raw, offset + 56, 97, instance_id)

    struct.pack_into("<I", raw, 1540, zlib.crc32(raw[:1540]) & 0xFFFFFFFF)
    struct.pack_into("<I", raw, 1544, 0x444F4E45)
    return bytes(raw)


def test_decoder_contract_is_pinned_to_target_abi_and_linker() -> None:
    header = (
        _REPO_ROOT
        / "embedded/boards/mpilot-h753/hardware_preflight_report.h"
    ).read_text(encoding="utf-8")
    implementation = (
        _REPO_ROOT / "embedded/boards/mpilot-h753/hardware_preflight.cpp"
    ).read_text(encoding="utf-8")
    linker = (
        _REPO_ROOT / "embedded/boards/mpilot-h753/linker.ld"
    ).read_text(encoding="utf-8")

    assert "MPILOT_PREFLIGHT_REPORT_MAGIC = 0x4D504652U" in header
    assert "MPILOT_PREFLIGHT_REPORT_SCHEMA_VERSION = 2U" in header
    assert "MPILOT_PREFLIGHT_REPORT_COMPLETE = 0x444F4E45U" in header
    assert "MPILOT_PREFLIGHT_DEVICE_COUNT = 8U" in header
    assert "MPILOT_PREFLIGHT_REPORT_CRC_OFFSET = 1540U" in header
    assert "MPILOT_PREFLIGHT_REPORT_COMPLETION_OFFSET = 1544U" in header
    assert "MPILOT_PREFLIGHT_REPORT_SIZE = 1548U" in header
    assert "offsetof(" not in implementation
    assert "SRAM3          (rwx) : ORIGIN = 0x30040000" in linker
    assert "SIZEOF(.mpilot_preflight_report) == 1548" in linker
    assert "SIZEOF(.mpilot_preflight_sram_test) == 256" in linker


def test_decode_report_preserves_target_identity_and_physical_samples() -> None:
    decoded = swd.decode_report(_report())

    assert decoded["configuration_id"] == "mpilot-preflight-test"
    assert decoded["configuration_version"] == 7
    assert decoded["configuration_hash"] == _DIGEST
    assert decoded["catalog_snapshot_sha256"] == _DIGEST
    assert decoded["topology_fingerprint"] == _DIGEST
    assert [row["status"] for row in decoded["devices"]] == ["ready"] * 8
    assert decoded["devices"][0]["device_identity"] == "PROD_ID:driver-verified"
    assert decoded["devices"][1]["device_identity"] == "WHO_AM_I:driver-verified"
    assert [row["sample_count"] for row in decoded["devices"]] == [1] * 8
    assert decoded["devices"][0]["sample"] == {
        "timestamp_us": 100,
        "sample_kind": "imu",
        "gyro_rad_s": [0.1, -0.2, 0.3],
        "accel_m_s2": [1.0, -2.0, 9.8],
        "temperature_c": 25.0,
    }
    assert decoded["devices"][3]["sample"]["sample_kind"] == "mag"
    assert decoded["devices"][3]["sample"]["field_mgauss"] == [0.103, -0.203, 0.303]
    assert decoded["devices"][4]["sample"]["sample_kind"] == "baro"
    assert decoded["devices"][4]["sample"]["pressure_pa"] == 0.104
    assert decoded["devices"][5]["sample"]["sample_kind"] == "power"
    assert decoded["devices"][5]["sample"]["voltage_v"] == 0.105
    assert decoded["memory_self_test_passed"] is True


def test_decode_report_maps_precise_rcc_failure_without_claiming_samples() -> None:
    decoded = swd.decode_report(_report(peripheral_status=3, passed=False))

    assert [row["status"] for row in decoded["devices"]] == [
        "bus_unavailable"
    ] * 8
    assert [row["fault_code"] for row in decoded["devices"]] == [
        "rcc_configuration_failed"
    ] * 8
    assert [row["sample_count"] for row in decoded["devices"]] == [0] * 8


def test_decode_report_distinguishes_observed_identity_mismatch() -> None:
    raw = bytearray(_report())
    first_device = 316
    raw[8] = 4
    raw[22] = 7
    raw[first_device + 1] = 2
    raw[first_device + 3] = 1
    struct.pack_into("<H", raw, first_device + 14, 0x1234)
    struct.pack_into("<I", raw, 1540, zlib.crc32(raw[:1540]) & 0xFFFFFFFF)

    decoded = swd.decode_report(bytes(raw))

    assert decoded["devices"][0]["status"] == "identity_mismatch"
    assert decoded["devices"][0]["fault_code"] == "identity_mismatch"
    assert decoded["devices"][0]["device_identity"] == "PROD_ID:0x1234"


def test_live_board_snapshot_returns_public_device_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_calls = 0

    def reset_target() -> str:
        nonlocal reset_calls
        reset_calls += 1
        return "st-flash reset"

    monkeypatch.setattr(swd, "_reset_target", reset_target)
    monkeypatch.setattr(swd, "_read_committed_report", lambda *, timeout_s: _report())
    monkeypatch.setattr(
        swd,
        "_read_and_validate_processor_identity",
        lambda *, label_prefix: "stm32h75x-dev:fixture",
    )

    snapshot = swd.capture_live_board_snapshot(reset_first=True)

    assert reset_calls == 1
    assert snapshot["source"] == "swd_preflight_mailbox"
    assert snapshot["processor_identity"] == "stm32h75x-dev:fixture"
    assert "_target" not in snapshot["devices"][0]
    assert snapshot["devices"][0]["sample"]["accel_m_s2"] == [1.0, -2.0, 9.8]


def test_decode_report_rejects_torn_or_corrupt_mailbox() -> None:
    corrupt = bytearray(_report())
    corrupt[400] ^= 0x80

    with pytest.raises(swd.MpilotPreflightReportError, match="CRC mismatch"):
        swd.decode_report(bytes(corrupt))


def test_capture_binds_ram_report_uid_and_running_flash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = b"exact-mpilot-firmware-bytes"
    artifact_path = tmp_path / "firmware.bin"
    artifact_path.write_bytes(artifact)
    raw_report = _report()
    uid = bytes.fromhex("00112233445566778899aabb")
    idcode = (0x10000450).to_bytes(4, "little")
    cpuid = (0x410FC271).to_bytes(4, "little")

    def read_memory(_address: int, _size: int, label: str) -> bytes:
        return {
            "report_a": raw_report,
            "running_firmware": artifact,
            "running_dbgmcu_idcode": idcode,
            "running_cpuid": cpuid,
            "running_device_uid": uid,
            "report_b": raw_report,
        }[label]

    monkeypatch.setattr(swd, "_read_memory", read_memory)
    result = swd.capture_physical_preflight(
        configuration_id="mpilot-preflight-test",
        configuration_version=7,
        configuration_hash=_DIGEST,
        catalog_snapshot_sha256=_DIGEST,
        topology_fingerprint=_DIGEST,
        build_audit_id="audit-7",
        artifact_sha256=hashlib.sha256(artifact).hexdigest(),
        elf_sha256="b" * 64,
        materialization_hash="c" * 64,
        hardware_config_source_sha256="d" * 64,
        artifact_path=artifact_path,
        channel_ids=("edge/imu-primary", "edge/imu-redundant-1"),
    )

    assert result["producer"]["implementation_id"] == "mpilot-h753-swd-mailbox-v2"
    assert (
        result["producer"]["device_identity"]
        == "stm32h75x-dev:0x450-rev:0x1000-cortex-m7:0xc27-"
        "uid:00112233445566778899aabb"
    )
    assert result["producer"]["sample_count"] == 1
    assert result["payload"]["measurement_source"] == "physical_sensor_bus"
    assert result["payload"]["artifact_sha256"] == hashlib.sha256(artifact).hexdigest()
    assert result["payload"]["boot_id"].startswith("swd-report-sha256:")
    assert result["payload"]["processor_identity"] == result["producer"]["device_identity"]
    assert result["payload"]["target_overall_status"] == 1
    assert result["payload"]["memory_self_test_passed"] is True
    assert result["payload"]["peripheral_bringup_status"] == 0
    assert result["payload"]["probe_channel_ids"] == [
        "edge/imu-primary",
        "edge/imu-redundant-1",
    ]


def test_capture_rejects_foreign_flash_even_when_mailbox_is_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = b"expected-firmware"
    artifact_path = tmp_path / "firmware.bin"
    artifact_path.write_bytes(artifact)
    raw_report = _report()

    def read_memory(_address: int, _size: int, label: str) -> bytes:
        if label in {"report_a", "report_b"}:
            return raw_report
        if label == "running_dbgmcu_idcode":
            return (0x10000450).to_bytes(4, "little")
        if label == "running_cpuid":
            return (0x410FC271).to_bytes(4, "little")
        if label == "running_device_uid":
            return b"\x01" * 12
        return b"foreign-firmware"

    monkeypatch.setattr(swd, "_read_memory", read_memory)
    with pytest.raises(
        swd.MpilotPreflightReportError,
        match="target FLASH does not match",
    ):
        swd.capture_physical_preflight(
            configuration_id="mpilot-preflight-test",
            configuration_version=7,
            configuration_hash=_DIGEST,
            catalog_snapshot_sha256=_DIGEST,
            topology_fingerprint=_DIGEST,
            build_audit_id="audit-7",
            artifact_sha256=hashlib.sha256(artifact).hexdigest(),
            elf_sha256="b" * 64,
            materialization_hash="c" * 64,
            hardware_config_source_sha256="d" * 64,
            artifact_path=artifact_path,
            channel_ids=("edge/imu-primary", "edge/imu-redundant-1"),
        )


def test_flash_writes_server_artifact_reads_exact_sha_and_resets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = b"signed-mpilot-preflight-image"
    artifact_path = tmp_path / "firmware.bin"
    artifact_path.write_bytes(artifact)
    artifact_sha256 = hashlib.sha256(artifact).hexdigest()
    uid = bytes.fromhex("102132435465768798a9bacb")
    idcode = (0x10000450).to_bytes(4, "little")
    cpuid = (0x410FC271).to_bytes(4, "little")
    calls: list[tuple[object, ...]] = []

    class Uploader:
        def upload_payload_set(self, *args: object, **kwargs: object):
            calls.append((*args, kwargs))
            return firmware_upload.PayloadSetUploadResult(
                ok=True,
                method="swd",
                tool="st-flash",
                dry_run=False,
                sections=[
                    firmware_upload.SectionUploadResult(
                        name="firmware",
                        address="0x08000000",
                        bytes_written=len(artifact),
                        crc32=zlib.crc32(artifact) & 0xFFFFFFFF,
                        ok=True,
                        verify_ok=True,
                        verify_skipped=False,
                        tool="st-flash",
                    )
                ],
            )

    monkeypatch.setattr(firmware_upload, "FirmwareUploader", Uploader)
    monkeypatch.setattr(
        firmware_upload,
        "firmware_flash_address",
        lambda board_id: "0x08000000" if board_id == "mpilot-h753" else "foreign",
    )
    monkeypatch.setattr(
        swd,
        "_read_memory",
        lambda _address, _size, label: {
            "flashed_firmware": artifact,
            "flashed_dbgmcu_idcode": idcode,
            "flashed_cpuid": cpuid,
            "flashed_device_uid": uid,
        }[label],
    )
    monkeypatch.setattr(swd, "_reset_target", lambda: "st-flash")

    result = swd.flash_physical_preflight(
        artifact_path=artifact_path,
        artifact_sha256=artifact_sha256,
    )

    assert calls == [
        (
            "swd",
            "board/mpilot-h753",
            {
                "firmware": artifact,
                "board_id": "mpilot-h753",
                "verify_after_write": True,
            },
        )
    ]
    assert result == {
        "tool": "st-flash",
        "flash_address": "0x08000000",
        "bytes_written": len(artifact),
        "artifact_sha256": artifact_sha256,
        "readback_sha256": artifact_sha256,
        "device_identity": (
            "stm32h75x-dev:0x450-rev:0x1000-cortex-m7:0xc27-"
            f"uid:{uid.hex()}"
        ),
    }


def test_processor_identity_rejects_wrong_silicon_or_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = {
        "probe_dbgmcu_idcode": (0x10000451).to_bytes(4, "little"),
        "probe_cpuid": (0x410FC271).to_bytes(4, "little"),
        "probe_device_uid": b"\x01" * 12,
    }
    monkeypatch.setattr(
        swd, "_read_memory", lambda _address, _size, label: values[label]
    )
    with pytest.raises(swd.MpilotPreflightReportError, match="not STM32H74x/H75x"):
        swd._read_and_validate_processor_identity(label_prefix="probe")

    values["probe_dbgmcu_idcode"] = (0x10000450).to_bytes(4, "little")
    values["probe_cpuid"] = (0x410FC241).to_bytes(4, "little")
    with pytest.raises(swd.MpilotPreflightReportError, match="not the required ARM Cortex-M7"):
        swd._read_and_validate_processor_identity(label_prefix="probe")


def test_flash_rejects_dry_run_as_physical_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact_path = tmp_path / "firmware.bin"
    artifact_path.write_bytes(b"preflight")

    class DryRunUploader:
        def upload_payload_set(self, *_args: object, **_kwargs: object):
            return firmware_upload.PayloadSetUploadResult(
                ok=True,
                method="swd",
                tool="st-flash",
                dry_run=True,
                sections=[],
            )

    monkeypatch.setattr(firmware_upload, "FirmwareUploader", DryRunUploader)
    monkeypatch.setattr(
        firmware_upload, "firmware_flash_address", lambda _board: "0x08000000"
    )

    with pytest.raises(swd.MpilotPreflightSwdFlashError, match="dry-run"):
        swd.flash_physical_preflight(
            artifact_path=artifact_path,
            artifact_sha256=hashlib.sha256(b"preflight").hexdigest(),
        )


def test_flash_sha_mismatch_prevents_target_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact = b"preflight"
    artifact_path = tmp_path / "firmware.bin"
    artifact_path.write_bytes(artifact)
    reset_called = False

    class Uploader:
        def upload_payload_set(self, *_args: object, **_kwargs: object):
            return firmware_upload.PayloadSetUploadResult(
                ok=True,
                method="swd",
                tool="st-flash",
                dry_run=False,
                sections=[
                    firmware_upload.SectionUploadResult(
                        name="firmware",
                        address="0x08000000",
                        bytes_written=len(artifact),
                        crc32=0,
                        ok=True,
                        verify_ok=True,
                        verify_skipped=False,
                        tool="st-flash",
                    )
                ],
            )

    def reset() -> str:
        nonlocal reset_called
        reset_called = True
        return "st-flash"

    monkeypatch.setattr(firmware_upload, "FirmwareUploader", Uploader)
    monkeypatch.setattr(
        firmware_upload, "firmware_flash_address", lambda _board: "0x08000000"
    )
    monkeypatch.setattr(swd, "_read_memory", lambda *_args: b"foreign")
    monkeypatch.setattr(swd, "_reset_target", reset)

    with pytest.raises(
        swd.MpilotPreflightSwdFlashError,
        match="independent SWD SHA-256",
    ):
        swd.flash_physical_preflight(
            artifact_path=artifact_path,
            artifact_sha256=hashlib.sha256(artifact).hexdigest(),
        )
    assert reset_called is False
