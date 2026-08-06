"""Physical SWD collector for the mPilot-H753 preflight mailbox.

The target writes a packed 1548-byte report at ``0x30040000`` only after it
has checked dedicated SRAM3 scratch memory, configured the fixed board buses,
and attempted every immutable onboard device probe.
This collector accepts that report as hardware evidence only when:

* two independently-read RAM snapshots are byte-identical;
* magic/schema/size/completion and IEEE CRC-32 are valid;
* configuration/version/catalog/topology match the server-owned record;
* the running target's FLASH prefix hashes to the exact built firmware.bin;
* the STM32H753 96-bit unique-device identifier is readable over the same SWD
  session;
* DBGMCU and CPUID identify STM32H75x silicon with a Cortex-M7 core.

No file-import or caller-supplied report path exists in production. Tests use
the pure decoder directly and cannot promote fixture bytes to hardware.
"""

from __future__ import annotations

import hashlib
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence


REPORT_ADDRESS = 0x30040000
REPORT_SIZE = 1548
FLASH_ADDRESS = 0x08000000
STM32H753_UID_ADDRESS = 0x1FF1E800
STM32_UID_SIZE = 12
STM32H7_DBGMCU_IDCODE_ADDRESS = 0x5C001000
CORTEX_M_CPUID_ADDRESS = 0xE000ED00
STM32H7_EXPECTED_DEVICE_ID = 0x450
CORTEX_M7_EXPECTED_PART_NUMBER = 0xC27

# The target-side preflight image probes the complete source-backed immutable
# RC06 device set for the authority path. Assemble/live reads may additionally
# reset and re-read this same observation-only mailbox, but they do not promote
# external connector equipment or host/SIL bytes to physical evidence.
PREFLIGHT_ENDPOINT_IDS = (
    "endpoint/mpilot-h753/imu_primary",
    "endpoint/mpilot-h753/imu_redundant_1",
    "endpoint/mpilot-h753/imu_redundant_0",
    "endpoint/mpilot-h753/mag",
    "endpoint/mpilot-h753/baro",
    "endpoint/mpilot-h753/power_monitor_pm1",
    "endpoint/mpilot-h753/power_monitor_pm2",
    "endpoint/mpilot-h753/config_fram",
)

_REPORT_MAGIC = 0x4D504652
_REPORT_SCHEMA = 2
_REPORT_COMPLETE = 0x444F4E45
_CRC_OFFSET = 1540
_COMPLETION_OFFSET = 1544
_DEVICE_OFFSET = 316
_DEVICE_SIZE = 153

_DEVICE_TRUTH: dict[int, tuple[str, str, str, str]] = {
    1: (
        "component/imu-lins688bf",
        "endpoint/mpilot-h753/imu_primary",
        "driver/drivers_imu_lins688bf",
        "PROD_ID",
    ),
    2: (
        "component/imu-iim42652",
        "endpoint/mpilot-h753/imu_redundant_1",
        "driver/drivers_imu_iim42652",
        "WHO_AM_I",
    ),
    3: (
        "component/imu-icm45686",
        "endpoint/mpilot-h753/imu_redundant_0",
        "driver/drivers_imu_icm45686",
        "WHO_AM_I",
    ),
    4: (
        "component/mag-bmm150",
        "endpoint/mpilot-h753/mag",
        "driver/drivers_mag_bmm150",
        "CHIP_ID",
    ),
    5: (
        "component/baro-bmp388",
        "endpoint/mpilot-h753/baro",
        "driver/drivers_baro_bmp388",
        "CHIP_ID",
    ),
    6: (
        "component/power-monitor-ina228",
        "endpoint/mpilot-h753/power_monitor_pm1",
        "driver/drivers_power_ina228",
        "DEVICE_ID",
    ),
    7: (
        "component/power-monitor-ina228",
        "endpoint/mpilot-h753/power_monitor_pm2",
        "driver/drivers_power_ina228",
        "DEVICE_ID",
    ),
    8: (
        "component/storage-fm25v05",
        "endpoint/mpilot-h753/config_fram",
        "driver/drivers_storage_fm25v05",
        "FUNCTIONAL_PROBE",
    ),
}

_RCC_FAILURES = frozenset({3, 4, 5, 6})
_GPIO_FAILURES = frozenset({7, 8, 9, 10, 11, 12})


class MpilotPreflightSwdError(RuntimeError):
    """Base class for loud physical-collector failures."""


class MpilotPreflightSwdUnavailable(MpilotPreflightSwdError):
    """No supported read-only SWD tool is installed."""


class MpilotPreflightSwdTransportError(MpilotPreflightSwdError):
    """The installed SWD tool could not read the connected target."""


class MpilotPreflightSwdFlashError(MpilotPreflightSwdError):
    """The exact server-owned preflight artifact could not be flashed/verified."""


class MpilotPreflightReportError(MpilotPreflightSwdError):
    """The target mailbox or its authority binding is invalid."""


def collector_available() -> bool:
    """Return whether a supported SWD reader is installed.

    This is intentionally not a HIL/connection claim. The actual capture
    performs the target reads and fails loudly when no probe/board is present.
    """

    return shutil.which("st-flash") is not None or shutil.which("openocd") is not None


def _read_c_string(raw: bytes, offset: int, capacity: int, label: str) -> str:
    field = raw[offset : offset + capacity]
    terminator = field.find(b"\0")
    if terminator <= 0:
        raise MpilotPreflightReportError(
            f"{label} is empty or lacks a bounded NUL terminator"
        )
    try:
        value = field[:terminator].decode("ascii")
    except UnicodeDecodeError as exc:
        raise MpilotPreflightReportError(f"{label} is not ASCII") from exc
    return value


def _identity(
    *,
    identity_label: str,
    identity_source: int,
    identity_verified: int,
    expected: int,
    observed: int,
) -> str | None:
    if identity_source == 1 and observed != 0:
        return f"{identity_label}:0x{observed:04x}"
    if identity_source == 2 and identity_verified == 1:
        return f"{identity_label}:matched-0x{expected:04x}"
    if identity_source == 3 and identity_verified == 1:
        return f"{identity_label}:driver-verified"
    return None


def _device_outcome(
    stage: int,
    peripheral_status: int,
    identity_source: int,
    expected_identity: int,
    observed_identity: int,
) -> tuple[str, str]:
    if stage == 5:
        return "ready", "none"
    if stage == 1:
        if peripheral_status in _RCC_FAILURES:
            return "bus_unavailable", "rcc_configuration_failed"
        if peripheral_status in _GPIO_FAILURES:
            return "bus_unavailable", "gpio_configuration_failed"
        return "bus_unavailable", "bus_open_failed"
    if stage == 2:
        if (
            identity_source == 1
            and observed_identity != 0
            and observed_identity != expected_identity
        ):
            return "identity_mismatch", "identity_mismatch"
        return "probe_failed", "driver_init_failed"
    if stage == 3:
        return "probe_failed", "sample_read_failed"
    if stage == 4:
        return "sample_invalid", "sample_nonfinite"
    if stage == 6:
        return "probe_failed", "bus_close_failed"
    raise MpilotPreflightReportError(f"unsupported target device stage {stage}")


def _sample(
    *,
    sample_count: int,
    timestamp_us: int,
    sample_kind: int,
    gyro_millirad_s: tuple[int, int, int],
    accel_millimeter_s2: tuple[int, int, int],
    temperature_millicelsius: int,
) -> dict[str, Any] | None:
    if sample_count <= 0:
        return None
    base: dict[str, Any] = {
        "timestamp_us": timestamp_us,
        "sample_kind": {
            1: "imu",
            2: "mag",
            3: "baro",
            4: "power",
            5: "storage",
        }.get(sample_kind, "unknown"),
    }
    if sample_kind == 1:
        base["gyro_rad_s"] = [axis / 1000.0 for axis in gyro_millirad_s]
        base["accel_m_s2"] = [axis / 1000.0 for axis in accel_millimeter_s2]
        base["temperature_c"] = temperature_millicelsius / 1000.0
    elif sample_kind == 2:
        base["field_mgauss"] = [axis / 1000.0 for axis in gyro_millirad_s]
        base["temperature_c"] = temperature_millicelsius / 1000.0
    elif sample_kind == 3:
        base["pressure_pa"] = gyro_millirad_s[0] / 1000.0
        base["altitude_m"] = gyro_millirad_s[1] / 1000.0
        base["temperature_c"] = temperature_millicelsius / 1000.0
    elif sample_kind == 4:
        base["voltage_v"] = gyro_millirad_s[0] / 1000.0
        base["current_a"] = gyro_millirad_s[1] / 1000.0
        base["power_w"] = gyro_millirad_s[2] / 1000.0
        base["shunt_voltage_v"] = accel_millimeter_s2[0] / 1000.0
    return base


def decode_report(raw: bytes) -> dict[str, Any]:
    """Decode and verify one exact target mailbox image."""

    if len(raw) != REPORT_SIZE:
        raise MpilotPreflightReportError(
            f"preflight report size mismatch: expected {REPORT_SIZE}, got {len(raw)}"
        )
    magic, schema, report_size = struct.unpack_from("<IHH", raw, 0)
    if magic != _REPORT_MAGIC:
        raise MpilotPreflightReportError(
            f"preflight magic mismatch: 0x{magic:08x}"
        )
    if schema != _REPORT_SCHEMA or report_size != REPORT_SIZE:
        raise MpilotPreflightReportError(
            f"preflight ABI mismatch: schema={schema}, size={report_size}"
        )
    completion = struct.unpack_from("<I", raw, _COMPLETION_OFFSET)[0]
    if completion != _REPORT_COMPLETE:
        raise MpilotPreflightReportError("preflight report is not committed")
    expected_crc = struct.unpack_from("<I", raw, _CRC_OFFSET)[0]
    actual_crc = zlib.crc32(raw[:_CRC_OFFSET]) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise MpilotPreflightReportError(
            "preflight report CRC mismatch "
            f"(expected=0x{expected_crc:08x}, actual=0x{actual_crc:08x})"
        )

    (
        overall_status,
        validation_code,
        validation_table,
        peripheral_status,
        validation_index,
        configuration_version,
        required_devices,
        attempted_devices,
        sampled_devices,
        memory_self_test_status,
    ) = struct.unpack_from("<BBBBIIBBBB", raw, 8)
    if overall_status not in range(1, 11):
        raise MpilotPreflightReportError(
            f"unsupported target overall status {overall_status}"
        )
    if required_devices != len(_DEVICE_TRUTH):
        raise MpilotPreflightReportError(
            "target required-device count drifted to "
            f"{required_devices}; expected {len(_DEVICE_TRUTH)}"
        )
    if memory_self_test_status not in {1, 2}:
        raise MpilotPreflightReportError(
            f"unsupported target SRAM self-test status {memory_self_test_status}"
        )

    devices: list[dict[str, Any]] = []
    for index in range(required_devices):
        offset = _DEVICE_OFFSET + index * _DEVICE_SIZE
        (
            device_id,
            stage,
            identity_kind,
            identity_source,
            selected,
            probe_attempted,
            identity_verified,
            sample_kind,
            init_status,
            sample_status,
            close_status,
            _reserved1,
            expected_identity,
            observed_identity,
            sample_count,
            timestamp_us,
        ) = struct.unpack_from("<BBBBBBBBBBBBHHIQ", raw, offset)
        gyro_millirad_s = struct.unpack_from("<iii", raw, offset + 28)
        accel_millimeter_s2 = struct.unpack_from("<iii", raw, offset + 40)
        temperature_millicelsius = struct.unpack_from("<i", raw, offset + 52)[0]
        truth = _DEVICE_TRUTH.get(device_id)
        if truth is None:
            raise MpilotPreflightReportError(
                f"unsupported preflight device id {device_id}"
            )
        if selected != 1 or probe_attempted != 1:
            raise MpilotPreflightReportError(
                f"device {device_id} was not physically selected and attempted"
            )
        catalog_id, endpoint_id, driver_id, identity_label = truth
        status, fault_code = _device_outcome(
            stage,
            peripheral_status,
            identity_source,
            expected_identity,
            observed_identity,
        )
        devices.append(
            {
                "component_instance_id": _read_c_string(
                    raw,
                    offset + 56,
                    97,
                    f"device[{index}].component_instance_id",
                ),
                "catalog_id": catalog_id,
                "endpoint_id": endpoint_id,
                "driver_id": driver_id,
                "device_identity": _identity(
                    identity_label=identity_label,
                    identity_source=identity_source,
                    identity_verified=identity_verified,
                    expected=expected_identity,
                    observed=observed_identity,
                ),
                "status": status,
                "fault_code": fault_code,
                "probe_attempt_count": 1,
                "sample_count": sample_count,
                "sample": _sample(
                    sample_count=sample_count,
                    timestamp_us=timestamp_us,
                    sample_kind=sample_kind,
                    gyro_millirad_s=gyro_millirad_s,
                    accel_millimeter_s2=accel_millimeter_s2,
                    temperature_millicelsius=temperature_millicelsius,
                ),
                "_target": {
                    "identity_kind": identity_kind,
                    "identity_source": identity_source,
                    "identity_verified": identity_verified,
                    "init_status": init_status,
                    "sample_status": sample_status,
                    "close_status": close_status,
                    "timestamp_us": timestamp_us,
                },
            }
        )

    if attempted_devices != len(_DEVICE_TRUTH):
        raise MpilotPreflightReportError(
            "target attempted-device count is "
            f"{attempted_devices}, expected {len(_DEVICE_TRUTH)}"
        )
    actual_sampled = sum(row["status"] == "ready" for row in devices)
    if sampled_devices != actual_sampled:
        raise MpilotPreflightReportError(
            "target sampled-device count does not match device rows"
        )

    return {
        "overall_status": overall_status,
        "memory_self_test_passed": memory_self_test_status == 1,
        "configuration_validation_code": validation_code,
        "configuration_validation_table": validation_table,
        "configuration_validation_index": validation_index,
        "peripheral_bringup_status": peripheral_status,
        "configuration_version": configuration_version,
        "configuration_id": _read_c_string(raw, 24, 97, "configuration_id"),
        "configuration_hash": _read_c_string(
            raw, 121, 65, "configuration_sha256"
        ),
        "catalog_snapshot_sha256": _read_c_string(
            raw, 186, 65, "catalog_snapshot_sha256"
        ),
        "topology_fingerprint": _read_c_string(
            raw, 251, 65, "topology_fingerprint"
        ),
        "devices": devices,
        "report_sha256": hashlib.sha256(raw).hexdigest(),
    }


def capture_live_board_snapshot(*, reset_first: bool = True) -> Mapping[str, Any]:
    """Read one observation-only live snapshot from the mPilot SWD mailbox.

    This is intentionally weaker than ``capture_physical_preflight``: it does
    not sign evidence, does not require a server-owned build binding, and does
    not prove FLASH identity.  It is the Assemble/bench "make the board feel
    alive" path.  When ``reset_first`` is true the target re-runs the preflight
    once so moving the board between refreshes produces fresh IMU samples.
    """

    if reset_first:
        _reset_target()
    raw = _read_committed_report(timeout_s=5.0)
    report = decode_report(raw)
    devices = []
    for row in report["devices"]:
        public_row = dict(row)
        public_row.pop("_target", None)
        devices.append(public_row)
    processor_identity = _read_and_validate_processor_identity(
        label_prefix="live"
    )
    return {
        **report,
        "source": "swd_preflight_mailbox",
        "processor_identity": processor_identity,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "devices": devices,
    }


def _tool() -> tuple[str, str]:
    st_flash = shutil.which("st-flash")
    if st_flash is not None:
        return "st-flash", st_flash
    openocd = shutil.which("openocd")
    if openocd is not None:
        return "openocd", openocd
    raise MpilotPreflightSwdUnavailable(
        "no SWD reader found; install stlink-tools or openocd"
    )


def _read_memory(address: int, size: int, label: str) -> bytes:
    tool_name, executable = _tool()
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f"jihad_mpilot_{label}_", suffix=".bin", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
        if tool_name == "st-flash":
            command = [
                executable,
                "read",
                str(temporary_path),
                f"0x{address:08x}",
                str(size),
            ]
        else:
            command = [
                executable,
                "-f",
                "interface/stlink.cfg",
                "-f",
                "target/stm32h7x.cfg",
                "-c",
                (
                    "init; halt; "
                    f"dump_image {temporary_path} 0x{address:08x} {size}; "
                    "shutdown"
                ),
            ]
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()[-1000:]
            raise MpilotPreflightSwdTransportError(
                f"{tool_name} failed reading {label}: {detail or 'no detail'}"
            )
        raw = temporary_path.read_bytes()
        if len(raw) != size:
            raise MpilotPreflightSwdTransportError(
                f"{tool_name} returned {len(raw)} bytes for {label}, expected {size}"
            )
        return raw
    except subprocess.TimeoutExpired as exc:
        raise MpilotPreflightSwdTransportError(
            f"SWD read timed out while reading {label}"
        ) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _read_and_validate_processor_identity(*, label_prefix: str) -> str:
    """Read immutable silicon/core identity from the connected SWD target."""

    idcode_raw = _read_memory(
        STM32H7_DBGMCU_IDCODE_ADDRESS, 4, f"{label_prefix}_dbgmcu_idcode"
    )
    cpuid_raw = _read_memory(CORTEX_M_CPUID_ADDRESS, 4, f"{label_prefix}_cpuid")
    uid = _read_memory(
        STM32H753_UID_ADDRESS, STM32_UID_SIZE, f"{label_prefix}_device_uid"
    )
    idcode = int.from_bytes(idcode_raw, "little")
    cpuid = int.from_bytes(cpuid_raw, "little")
    device_id = idcode & 0xFFF
    implementer = (cpuid >> 24) & 0xFF
    architecture = (cpuid >> 16) & 0xF
    part_number = (cpuid >> 4) & 0xFFF
    if device_id != STM32H7_EXPECTED_DEVICE_ID:
        raise MpilotPreflightReportError(
            "connected SWD target is not STM32H74x/H75x silicon: "
            f"DBGMCU.DEV_ID=0x{device_id:03x}"
        )
    if (
        implementer != 0x41
        or architecture != 0xF
        or part_number != CORTEX_M7_EXPECTED_PART_NUMBER
    ):
        raise MpilotPreflightReportError(
            "connected SWD target is not the required ARM Cortex-M7 core: "
            f"CPUID=0x{cpuid:08x}"
        )
    if uid in {bytes(STM32_UID_SIZE), b"\xff" * STM32_UID_SIZE}:
        raise MpilotPreflightReportError(
            "connected STM32 target returned an invalid all-zero/all-one UID"
        )
    revision_id = (idcode >> 16) & 0xFFFF
    return (
        f"stm32h75x-dev:0x{device_id:03x}-rev:0x{revision_id:04x}-"
        f"cortex-m7:0x{part_number:03x}-uid:{uid.hex()}"
    )


def _reset_target() -> str:
    """Reset the connected target into run mode with a bounded command."""

    tool_name, executable = _tool()
    if tool_name == "st-flash":
        command = [executable, "reset"]
    else:
        command = [
            executable,
            "-f",
            "interface/stlink.cfg",
            "-f",
            "target/stm32h7x.cfg",
            "-c",
            "init; reset run; shutdown",
        ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise MpilotPreflightSwdTransportError(
            "SWD reset timed out after flashing hardware preflight"
        ) from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()[-1000:]
        raise MpilotPreflightSwdTransportError(
            f"{tool_name} failed resetting target: {detail or 'no detail'}"
        )
    return tool_name


def _read_committed_report(*, timeout_s: float = 20.0) -> bytes:
    """Poll until the freshly booted target commits a valid report.

    A reset invalidates the retained SRAM mailbox before peripheral bring-up.
    Invalid magic/completion/CRC during that bounded interval therefore means
    "not ready yet", not evidence.  The final error remains loud and retains
    the last decoder/transport reason.
    """

    deadline = time.monotonic() + timeout_s
    last_error: BaseException | None = None
    while True:
        try:
            raw = _read_memory(REPORT_ADDRESS, REPORT_SIZE, "report_a")
            decode_report(raw)
            return raw
        except (MpilotPreflightReportError, MpilotPreflightSwdTransportError) as exc:
            last_error = exc
        if time.monotonic() >= deadline:
            raise MpilotPreflightSwdTransportError(
                "target did not commit a valid hardware-preflight mailbox "
                f"within {timeout_s:g} s: {last_error}"
            ) from last_error
        time.sleep(0.2)


def flash_physical_preflight(
    *,
    artifact_path: Path,
    artifact_sha256: str,
) -> Mapping[str, Any]:
    """Flash, reset, and independently SHA-256 read back one mPilot image.

    The path and digest are server-owned build bindings.  There is no caller
    supplied address, tool, target, or binary.  The shared FirmwareUploader
    performs the SWD write plus its CRC read-back; this collector then performs
    a second exact-byte SWD read and SHA-256 comparison before allowing boot.
    """

    from . import firmware_upload

    local_artifact = artifact_path.read_bytes()
    local_sha256 = hashlib.sha256(local_artifact).hexdigest()
    if local_sha256 != artifact_sha256:
        raise MpilotPreflightSwdFlashError(
            "server firmware.bin no longer matches its durable build binding"
        )
    flash_address = firmware_upload.firmware_flash_address("mpilot-h753")
    if int(flash_address, 16) != FLASH_ADDRESS:
        raise MpilotPreflightSwdFlashError(
            "mPilot linker FLASH origin disagrees with the SWD collector address"
        )

    uploader = firmware_upload.FirmwareUploader()
    upload = uploader.upload_payload_set(
        "swd",
        "board/mpilot-h753",
        firmware=local_artifact,
        board_id="mpilot-h753",
        verify_after_write=True,
    )
    firmware_section = upload.section_by_name("firmware")
    if upload.dry_run:
        raise MpilotPreflightSwdFlashError(
            "dry-run upload cannot become physical preflight evidence"
        )
    if (
        not upload.ok
        or firmware_section is None
        or not firmware_section.ok
        or not firmware_section.verify_ok
        or firmware_section.verify_skipped
    ):
        detail = firmware_section.detail if firmware_section is not None else upload.detail
        raise MpilotPreflightSwdFlashError(
            f"hardware-preflight SWD write/read-back failed: {detail or 'no detail'}"
        )
    if (
        int(firmware_section.address, 16) != FLASH_ADDRESS
        or firmware_section.bytes_written != len(local_artifact)
    ):
        raise MpilotPreflightSwdFlashError(
            "SWD uploader did not report the exact linker origin and artifact size"
        )

    read_back = _read_memory(FLASH_ADDRESS, len(local_artifact), "flashed_firmware")
    readback_sha256 = hashlib.sha256(read_back).hexdigest()
    if readback_sha256 != artifact_sha256:
        raise MpilotPreflightSwdFlashError(
            "independent SWD SHA-256 read-back does not match the built artifact"
        )
    processor_identity = _read_and_validate_processor_identity(
        label_prefix="flashed"
    )
    reset_tool = _reset_target()
    if reset_tool != upload.tool:
        raise MpilotPreflightSwdFlashError(
            "SWD tool changed between write and reset; refusing mixed-tool authority"
        )
    return {
        "tool": upload.tool,
        "flash_address": f"0x{FLASH_ADDRESS:08x}",
        "bytes_written": len(local_artifact),
        "artifact_sha256": artifact_sha256,
        "readback_sha256": readback_sha256,
        "device_identity": processor_identity,
    }


def capture_physical_preflight(
    *,
    configuration_id: str,
    configuration_version: int,
    configuration_hash: str,
    catalog_snapshot_sha256: str,
    topology_fingerprint: str,
    build_audit_id: str,
    artifact_sha256: str,
    elf_sha256: str,
    materialization_hash: str,
    hardware_config_source_sha256: str,
    artifact_path: Path,
    channel_ids: Sequence[str],
) -> Mapping[str, Any]:
    """Read target FLASH/RAM/UID and return the existing evidence wire shape."""

    local_artifact = artifact_path.read_bytes()
    local_sha256 = hashlib.sha256(local_artifact).hexdigest()
    if local_sha256 != artifact_sha256:
        raise MpilotPreflightReportError(
            "server firmware.bin no longer matches its durable build binding"
        )

    first_report = _read_committed_report()
    flashed_artifact = _read_memory(
        FLASH_ADDRESS, len(local_artifact), "running_firmware"
    )
    processor_identity = _read_and_validate_processor_identity(label_prefix="running")
    second_report = _read_memory(REPORT_ADDRESS, REPORT_SIZE, "report_b")
    if first_report != second_report:
        raise MpilotPreflightReportError(
            "preflight mailbox changed during SWD capture"
        )
    flashed_sha256 = hashlib.sha256(flashed_artifact).hexdigest()
    if flashed_sha256 != artifact_sha256:
        raise MpilotPreflightReportError(
            "connected target FLASH does not match the current firmware artifact"
        )

    report = decode_report(first_report)
    expected_target_identity = {
        "configuration_id": configuration_id,
        "configuration_version": configuration_version,
        "configuration_hash": configuration_hash,
        "catalog_snapshot_sha256": catalog_snapshot_sha256,
        "topology_fingerprint": topology_fingerprint,
    }
    mismatched = sorted(
        key
        for key, expected in expected_target_identity.items()
        if report[key] != expected
    )
    if mismatched:
        raise MpilotPreflightReportError(
            "connected target report is stale or foreign for fields "
            f"{mismatched}"
        )

    devices = []
    for row in report["devices"]:
        public_row = dict(row)
        public_row.pop("_target", None)
        devices.append(public_row)
    max_samples = max(row["sample_count"] for row in devices)
    report_id = f"swd-report-sha256:{report['report_sha256']}"
    return {
        "producer": {
            "kind": "hal",
            "implementation_id": "mpilot-h753-swd-mailbox-v2",
            "device_identity": processor_identity,
            "sample_count": max_samples,
        },
        "payload": {
            "schema_version": 1,
            "kind": "hardware_preflight",
            "configuration_id": configuration_id,
            "configuration_version": configuration_version,
            "topology_fingerprint": topology_fingerprint,
            "probe_channel_ids": list(channel_ids),
            "configuration_purpose": "hardware_preflight",
            "measurement_source": "physical_sensor_bus",
            "board_id": "board/mpilot-h753",
            "configuration_hash": configuration_hash,
            "catalog_snapshot_sha256": catalog_snapshot_sha256,
            "build_audit_id": build_audit_id,
            "artifact_role": "hardware_preflight",
            "artifact_sha256": artifact_sha256,
            "elf_sha256": elf_sha256,
            "materialization_hash": materialization_hash,
            "hardware_config_source_sha256": hardware_config_source_sha256,
            "boot_id": report_id,
            "processor_identity": processor_identity,
            "target_overall_status": report["overall_status"],
            "memory_self_test_passed": report["memory_self_test_passed"],
            "peripheral_bringup_status": report["peripheral_bringup_status"],
            "devices": devices,
        },
        "measured_at": datetime.now(timezone.utc).isoformat(),
    }
