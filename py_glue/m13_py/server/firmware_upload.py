"""Firmware upload driver supporting multiple flash methods.

No FastAPI dependencies — importable standalone for CLI / test usage.

Supported methods:
  * ``dfu``  — USB DFU via ``dfu-util``
  * ``swd``  — SWD/JTAG via ``st-flash`` (preferred) or ``openocd``
  * ``px4``  — PX4 bootloader via ``px_uploader.py``
  * ``can``  — CAN bootloader (reserved, not yet wired)

Dry-run mode (``JIHAD_UPLOAD_DRY_RUN=1``) logs the command that *would*
execute and returns success without touching hardware.

@req SR-DEP-001  Firmware Build Reproducibility
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]

_DEFAULT_FIRMWARE_FLASH_ADDR = "0x08020000"
_LINKER_REGION_TO_PARTITION: Dict[str, Tuple[str, str]] = {
    "PX4_BOOTLDR": ("bootloader", "protected"),
    "FLASH": ("firmware", "payload"),
    "FLIGHT_GNC_SEC": ("flight_gnc", "payload"),
    # Gain tables are an independently verified companion artifact.  Their
    # production transfer is not wired yet, so expose linker truth without
    # implying that the firmware uploader is allowed to write this sector.
    "GAIN_TBL_SEC": ("gain_schedule", "reserved"),
    "BOARD_EVENT_BINDING_SEC": ("board_event_binding", "payload"),
    "CAL_SECTION": ("calibration", "calibration"),
}

_LINKER_MEMORY_RE = re.compile(
    r"^\s*(?P<region>[A-Z][A-Z0-9_]*)\s*\([^)]*\)\s*:\s*"
    r"ORIGIN\s*=\s*(?P<origin>0x[0-9A-Fa-f]+)\s*,\s*"
    r"LENGTH\s*=\s*(?P<size>\d+)\s*(?P<unit>[KkMm]?)\b",
    re.MULTILINE,
)


def flash_layout_for_board(board_id: Optional[str]) -> Optional[Dict[str, object]]:
    """Read the operator flash map from the selected board linker script.

    The linker script is the authority for addresses and sizes.  Returning
    ``None`` for custom targets is deliberate: those targets have no
    board/linker identity and the UI must say that the layout is unavailable
    instead of borrowing the Pixhawk map.
    """
    if not board_id:
        return None
    linker_path = _REPO_ROOT / "embedded" / "boards" / board_id / "linker.ld"
    if not linker_path.is_file():
        return None
    text = linker_path.read_text(encoding="utf-8")
    partitions: List[Dict[str, object]] = []
    for match in _LINKER_MEMORY_RE.finditer(text):
        region = match.group("region")
        semantic = _LINKER_REGION_TO_PARTITION.get(region)
        if semantic is None:
            continue
        name, role = semantic
        origin = int(match.group("origin"), 16)
        size = int(match.group("size"))
        unit = match.group("unit").upper()
        if unit == "K":
            size *= 1024
        elif unit == "M":
            size *= 1024 * 1024
        if size <= 0:
            continue
        partitions.append({
            "name": name,
            "linker_region": region,
            "address": f"0x{origin:08X}",
            "end_address": f"0x{origin + size - 1:08X}",
            "size_bytes": size,
            "bank": 1 if origin < 0x08100000 else 2,
            "role": role,
            "writable_by_upload": role == "payload",
        })
    partitions.sort(key=lambda item: int(str(item["address"]), 16))
    if not partitions or not any(p["name"] == "firmware" for p in partitions):
        raise RuntimeError(
            f"linker layout for board '{board_id}' has no FLASH partition"
        )
    firmware = next(p for p in partitions if p["name"] == "firmware")
    unsupported = _BOARD_UNSUPPORTED_METHODS.get(board_id, frozenset())
    supported_methods = [
        method for method in ("dfu", "swd", "can")
        if method not in unsupported
    ]
    preferred_method = _BOARD_UPLOAD_TOOL.get(board_id, "swd")
    if preferred_method not in supported_methods:
        preferred_method = (
            "swd" if "swd" in supported_methods
            else supported_methods[0] if supported_methods
            else ""
        )
    flash_base = min(int(str(p["address"]), 16) for p in partitions)
    flash_end = max(int(str(p["end_address"]), 16) for p in partitions)
    return {
        "board_id": board_id,
        "available": True,
        "source": str(linker_path.relative_to(_REPO_ROOT)),
        "total_bytes": flash_end - flash_base + 1,
        "firmware_origin": firmware["address"],
        "preferred_method": preferred_method,
        "supported_methods": supported_methods,
        "automatic_rollback": False,
        "partitions": partitions,
    }


def firmware_flash_address(board_id: Optional[str]) -> str:
    """Return the selected board's application origin from linker truth."""
    layout = flash_layout_for_board(board_id)
    if layout is None:
        return _DEFAULT_FIRMWARE_FLASH_ADDR
    return str(layout["firmware_origin"])


def flash_partition_address(board_id: Optional[str], name: str) -> str:
    """Return a writable package partition address from linker truth."""
    layout = flash_layout_for_board(board_id)
    if layout is None:
        raise RuntimeError(f"no linker layout is available for partition {name!r}")
    for row in layout["partitions"]:
        if row["name"] == name:
            if not row.get("writable_by_upload"):
                raise RuntimeError(f"partition {name!r} is not writable by upload")
            return str(row["address"])
    raise RuntimeError(f"linker layout has no partition {name!r}")

# J-BPI.7.5.CAL-K3-WRITER — CAL partition base address.
# Sector 7 bank 2 on STM32H7 → 0x081E0000. This partition is NOT part
# of the build-key signed payload set (Axiom 3b); calibration writes are
# post-flash lab operations signed/audited through the calibration path.
_CAL_FLASH_ADDR = "0x081E0000"

_BOARD_UPLOAD_TOOL: Dict[str, str] = {
    "pixhawk-6x": "px4",
    "micoair-h743": "swd",
    # J-BUA Phase 1: badr3-h753 board.yaml is bootloader.kind=jtag-only,
    # flash_method=stlink-swd → the only supported method is SWD. Previously
    # absent, so an operator picking DFU got a cryptic dfu-util subprocess
    # error instead of a structured pre-flight refusal (HARDWARE_STAGE6_AUDIT
    # §45).
    "badr3-h753": "swd",
}

# J-BUA Phase 1 — per-board methods the bootloader physically cannot accept.
# Derived from each board.yaml `bootloader.kind` (Rule #3, board.yaml is the
# SSOT): px4-bootloader boards (pixhawk-6x, micoair-h743) expose USB-DFU +
# px4 + an SWD port but have no CAN bootloader wired ("can" is reserved per
# this module's docstring); the jtag-only badr3-h753 accepts SWD only — it
# has no application bootloader (vendor_managed=false), so DFU, CAN and the
# PX4 uploader all fail. Picking an unsupported method now raises
# UnsupportedUploadMethodError BEFORE any subprocess fork.
_BOARD_UNSUPPORTED_METHODS: Dict[str, "frozenset[str]"] = {
    "pixhawk-6x": frozenset({"can"}),
    "micoair-h743": frozenset({"can"}),
    "badr3-h753": frozenset({"dfu", "can", "px4"}),
}

_PX4_UPLOADER_REL = "PX4-Autopilot/Tools/px_uploader.py"


def _dry_run() -> bool:
    return os.environ.get("JIHAD_UPLOAD_DRY_RUN", "0").strip() in (
        "1", "true", "yes",
    )


@dataclass
class UploadResult:
    ok: bool
    method: str
    tool: str
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    dry_run: bool = False
    detail: str = ""
    cmd: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Per-section result tracking for firmware and the independent calibration
# writer. Runtime-package sections are not accepted by this module in Phase 0B.
# ---------------------------------------------------------------------------

@dataclass
class SectionUploadResult:
    """Per-section flash outcome — one entry per partition in the
    multi-artifact upload.

    Fields:
        name:           canonical section name (firmware or calibration)
        address:        flash address string (hex, e.g. "0x08100000")
        bytes_written:  payload size sent to the flasher
        crc32:          IEEE CRC32 over the unpadded payload
        ok:             True if the flash subprocess returned 0
        verify_ok:      True if verify-after-write passed (or N/A in
                        dry-run / px4 path / can path)
        verify_skipped: True if verify was skipped (px4/can/dry-run)
        detail:         human-readable summary, audit-row-friendly
        tool:           which flash tool executed this section
        audit_id:       optional caller-owned audit identity
    """
    name: str
    address: str
    bytes_written: int
    crc32: int
    ok: bool
    verify_ok: bool = True
    verify_skipped: bool = False
    detail: str = ""
    tool: str = "none"
    audit_id: Optional[str] = None


@dataclass
class PayloadSetUploadResult:
    """Aggregate result of upload_payload_set — covers ALL sections.

    `ok` is True iff every section's `ok` AND `verify_ok` are True.
    """
    ok: bool
    method: str
    tool: str
    dry_run: bool
    sections: List[SectionUploadResult] = field(default_factory=list)
    detail: str = ""
    cmd: List[str] = field(default_factory=list)

    def section_by_name(self, name: str) -> Optional[SectionUploadResult]:
        """Lookup a section by its canonical name (None if absent)."""
        for sec in self.sections:
            if sec.name == name:
                return sec
        return None

    @property
    def failed_sections(self) -> List[SectionUploadResult]:
        """Sections that failed either the flash step or the verify step."""
        return [s for s in self.sections if not (s.ok and s.verify_ok)]


def _section_crc32(payload: bytes) -> int:
    """IEEE CRC32 over the unpadded section bytes."""
    return zlib.crc32(payload) & 0xFFFFFFFF


class ToolNotFoundError(Exception):
    """Raised when the required flash tool is not on PATH."""

    def __init__(self, tool: str, install_hint: str) -> None:
        self.tool = tool
        self.install_hint = install_hint
        super().__init__(f"{tool} not found — {install_hint}")


class UploadFailedError(Exception):
    """Raised when the flash subprocess returns non-zero."""

    def __init__(self, result: UploadResult) -> None:
        self.result = result
        super().__init__(f"upload failed (rc={result.returncode}): {result.stderr[:200]}")


class UnsupportedUploadMethodError(Exception):
    """J-BUA Phase 1 — raised when an upload method is incompatible with the
    selected board's bootloader (e.g. DFU on the jtag-only badr3-h753).

    Carries the structured fields a router needs to return an HTTP 400 with a
    body the operator can act on (which method to use instead). Raised BEFORE
    any subprocess fork, so the operator gets a clear pre-flight refusal
    instead of a cryptic ``dfu-util``/``st-flash`` failure (Rule #13).
    """

    def __init__(
        self,
        board_id: str,
        requested_method: str,
        preferred_method: str,
        unsupported_for_board: List[str],
    ) -> None:
        self.board_id = board_id
        self.requested_method = requested_method
        self.preferred_method = preferred_method
        self.unsupported_for_board = unsupported_for_board
        super().__init__(
            f"upload method '{requested_method}' is unsupported on board "
            f"'{board_id}'; preferred is '{preferred_method}' "
            f"(unsupported: {', '.join(unsupported_for_board)})"
        )

    def as_detail(self) -> Dict[str, object]:
        """Structured body for an HTTP 400 (router-friendly)."""
        return {
            "error": "unsupported_upload_method",
            "board_id": self.board_id,
            "requested_method": self.requested_method,
            "preferred_method": self.preferred_method,
            "unsupported_for_board": self.unsupported_for_board,
        }


def validate_upload_method(board_id: Optional[str], method: str) -> None:
    """J-BUA Phase 1 — refuse a board/method combination the hardware cannot
    accept, BEFORE the subprocess fork.

    No-op when ``board_id`` is falsy or unknown (no board context ⇒ the
    caller's method choice stands). Raises ``UnsupportedUploadMethodError``
    when ``method`` is in the board's unsupported set.
    """
    if not board_id:
        return
    unsupported = _BOARD_UNSUPPORTED_METHODS.get(board_id, frozenset())
    if method in unsupported:
        raise UnsupportedUploadMethodError(
            board_id=board_id,
            requested_method=method,
            preferred_method=_BOARD_UPLOAD_TOOL.get(board_id, "unknown"),
            unsupported_for_board=sorted(unsupported),
        )


class FirmwareUploader:
    """Firmware-only uploader plus an independent calibration writer."""

    def upload(
        self,
        method: str,
        binary: bytes,
        target: str,
        board_id: Optional[str] = None,
        *,
        port: str = "/dev/ttyACM0",
    ) -> UploadResult:
        """Flash a firmware-only image.

        The section-aware :meth:`upload_payload_set` path provides firmware
        read-back evidence only. Runtime-package and design-era payloads are
        absent from the function signature.
        """
        # J-BUA Phase 1: refuse a board/method the bootloader cannot accept
        # BEFORE any subprocess fork (e.g. DFU on the jtag-only badr3-h753).
        validate_upload_method(board_id, method)

        # The requested method is an operator command, not a hint.  In
        # particular, SWD on Pixhawk must remain SWD; silently replacing it
        # with PX4 makes the explicit radio choice and server behaviour lie.
        effective_method = method

        dispatch = {
            "dfu": self._upload_dfu,
            "swd": self._upload_swd,
            "px4": self._upload_px4,
            "can": self._upload_can,
        }
        handler = dispatch.get(effective_method)
        if handler is None:
            return UploadResult(
                ok=False, method=effective_method, tool="none",
                detail=f"unsupported upload method: {effective_method}",
            )

        return handler(binary, target, board_id, port=port)

    def _upload_section(
        self, blob: bytes, addr: str, section_name: str,
        *, method: str, target: str,
        board_id: Optional[str], port: str,
    ) -> UploadResult:
        """Generic FLASH-section writer.

        Single low-level writer for typed flash sections.  Reaching this helper
        does not make a schema an active authority; callers must pass the
        containment/release gate first.

        Supported methods:
          * ``dfu``  — explicit start address via ``dfu-util``
          * ``swd``  — explicit start address via ``st-flash`` /
                       ``openocd``
          * ``px4``  — NOT SUPPORTED (returns ok=False with clear
                       reason — the PX4 bootloader only writes the
                       firmware region; sections must use SWD/DFU
                       out-of-band OR wait for Phase 3f)
          * ``can``  — NOT SUPPORTED yet
        """
        tmp_prefix = f"jihad_{section_name}_"
        writers = {
            "dfu": lambda: self._upload_section_dfu(blob, addr, tmp_prefix),
            "swd": lambda: self._upload_section_swd(blob, addr, tmp_prefix),
            "px4": lambda: UploadResult(
                ok=False,
                method="px4",
                tool="px_uploader.py",
                detail=(
                    f"PX4 bootloader cannot reach {section_name.upper()} "
                    f"partition at {addr}. Use --method=swd for this "
                    "build OR wait for Phase 3f JIHAD-native bootloader "
                    "(tracked as a hardware bootloader capability gap)."
                ),
            ),
            "can": lambda: UploadResult(
                ok=False,
                method="can",
                tool="none",
                detail=f"CAN bootloader {section_name} flash not yet implemented",
            ),
        }
        writer = writers.get(method)
        if writer is None:
            return UploadResult(
                ok=False,
                method=method,
                tool="none",
                detail=f"unsupported method '{method}' for section flash",
            )
        return writer()

    def _upload_section_dfu(
        self,
        blob: bytes,
        addr: str,
        tmp_prefix: str,
    ) -> UploadResult:
        tool = "dfu-util"
        _require_tool(tool, "apt install dfu-util")
        tmp = _write_temp(blob, prefix=tmp_prefix)
        try:
            # NB: do NOT add `:leave` — we may have more sections behind us;
            # stay in DFU mode until the LAST section (the caller orchestrates).
            cmd = [tool, "-a", "0", "-s", addr, "-D", tmp]
            return _run(cmd, method="dfu", tool=tool)
        finally:
            _cleanup(tmp)

    def _upload_section_swd(
        self,
        blob: bytes,
        addr: str,
        tmp_prefix: str,
    ) -> UploadResult:
        st_flash = shutil.which("st-flash")
        if st_flash:
            tmp = _write_temp(blob, prefix=tmp_prefix)
            try:
                cmd = [st_flash, "write", tmp, addr]
                return _run(cmd, method="swd", tool="st-flash")
            finally:
                _cleanup(tmp)
        openocd = shutil.which("openocd")
        if openocd:
            tmp = _write_temp(blob, prefix=tmp_prefix)
            try:
                cmd = [
                    openocd,
                    "-f", "interface/stlink.cfg",
                    "-f", "target/stm32h7x.cfg",
                    "-c", f"program {tmp} {addr} verify reset exit",
                ]
                return _run(cmd, method="swd", tool="openocd")
            finally:
                _cleanup(tmp)
        raise ToolNotFoundError(
            "st-flash or openocd",
            "apt install stlink-tools  OR  apt install openocd",
        )

    def _upload_dfu(
        self, binary: bytes, target: str,
        board_id: Optional[str], *, port: str,
    ) -> UploadResult:
        tool = "dfu-util"
        _require_tool(tool, "apt install dfu-util")
        tmp = _write_temp(binary)
        try:
            cmd = [
                tool, "-a", "0",
                "-s", f"{firmware_flash_address(board_id)}:leave",
                "-D", tmp,
            ]
            return _run(cmd, method="dfu", tool=tool)
        finally:
            _cleanup(tmp)

    def _upload_swd(
        self, binary: bytes, target: str,
        board_id: Optional[str], *, port: str,
    ) -> UploadResult:
        st_flash = shutil.which("st-flash")
        if st_flash:
            tmp = _write_temp(binary)
            try:
                cmd = [st_flash, "write", tmp, firmware_flash_address(board_id)]
                return _run(cmd, method="swd", tool="st-flash")
            finally:
                _cleanup(tmp)

        openocd = shutil.which("openocd")
        if openocd:
            tmp = _write_temp(binary)
            try:
                cmd = [
                    openocd,
                    "-f", "interface/stlink.cfg",
                    "-f", "target/stm32h7x.cfg",
                    "-c", (
                        f"program {tmp} {firmware_flash_address(board_id)} "
                        "verify reset exit"
                    ),
                ]
                return _run(cmd, method="swd", tool="openocd")
            finally:
                _cleanup(tmp)

        raise ToolNotFoundError(
            "st-flash or openocd",
            "apt install stlink-tools  OR  apt install openocd",
        )

    def _upload_px4(
        self, binary: bytes, target: str,
        board_id: Optional[str], *, port: str,
    ) -> UploadResult:
        uploader = _find_px4_uploader()
        if uploader is None:
            raise ToolNotFoundError(
                "px_uploader.py",
                f"expected at {_REPO_ROOT / _PX4_UPLOADER_REL}",
            )
        tmp = _write_temp(binary)
        try:
            cmd = ["python3", str(uploader), "--port", port, tmp]
            return _run(cmd, method="px4", tool="px_uploader.py")
        finally:
            _cleanup(tmp)

    def _upload_can(
        self, binary: bytes, target: str,
        board_id: Optional[str], *, port: str,
    ) -> UploadResult:
        return UploadResult(
            ok=False, method="can", tool="none",
            detail="CAN bootloader upload not yet implemented",
        )

    def upload_calibration_record(
        self,
        method: str,
        target: str,
        *,
        calibration: bytes,
        board_id: Optional[str] = None,
        port: str = "/dev/ttyACM0",
        verify_after_write: bool = True,
    ) -> SectionUploadResult:
        """Flash one CalibrationRecord to the CAL partition.

        This is intentionally separate from upload_payload_set(): CAL is
        writable after the signed build lands and uses a different key
        authority (Axiom 3b). The method does NOT auto-switch Pixhawk to
        the PX4 bootloader preference because PX4 cannot address CAL; the
        caller must choose dfu/swd for real CAL writes.
        """
        if not calibration:
            return SectionUploadResult(
                name="calibration",
                address=_CAL_FLASH_ADDR,
                bytes_written=0,
                crc32=0,
                ok=False,
                verify_ok=False,
                detail="calibration payload is empty",
                tool="none",
            )

        crc = _section_crc32(calibration)
        sec_upload = self._upload_section(
            calibration, _CAL_FLASH_ADDR, "calibration",
            method=method, target=target, board_id=board_id, port=port,
        )

        verify_ok = True
        verify_skipped = False
        verify_detail = ""
        if sec_upload.ok and verify_after_write:
            verify_ok, verify_skipped, verify_detail = (
                self._verify_section_after_write(
                    calibration, _CAL_FLASH_ADDR, "calibration",
                    method=method,
                    expected_crc32=crc,
                    port=port,
                )
            )

        return SectionUploadResult(
            name="calibration",
            address=_CAL_FLASH_ADDR,
            bytes_written=len(calibration),
            crc32=crc,
            ok=sec_upload.ok,
            verify_ok=verify_ok,
            verify_skipped=verify_skipped,
            detail=_combine_section_detail(
                sec_upload.detail
                or f"calibration flashed @ {_CAL_FLASH_ADDR} ({len(calibration)} bytes)",
                verify_detail,
            ),
            tool=sec_upload.tool,
        )

    # ──────────────────────────────────────────────────────────────────
    # Section-aware firmware-preflight protocol
    #
    # upload_payload_set() retains firmware and signed runtime package
    # write/read-back evidence for the active authority-separated workflow.
    # Retired FlightExecution-v2/JMSN/JCAT payload arguments remain absent.
    # It:
    #   (a) Computes per-section IEEE CRC32 before flashing
    #   (b) Performs verify-after-write per section (read-back +
    #       CRC re-compute) on supported methods (DFU/SWD)
    #   (c) Returns PayloadSetUploadResult with firmware-section detail.
    #
    def upload_payload_set(
        self,
        method: str,
        target: str,
        *,
        firmware: bytes,
        flight_gnc: Optional[bytes] = None,
        board_event_binding: Optional[bytes] = None,
        board_id: Optional[str] = None,
        port: str = "/dev/ttyACM0",
        verify_after_write: bool = True,
    ) -> PayloadSetUploadResult:
        """Flash one authority-separated release image with read-back evidence.

        Flash sequence:
          1. FIRMWARE   @ board linker ``FLASH`` origin (binary)
          2. FLIGHT_GNC @ board linker ``FLIGHT_GNC_SEC`` (JGNC envelope)
          3. BOARD_EVENT_BINDING @ ``BOARD_EVENT_BINDING_SEC`` (JBEB envelope)

        Per-section verify-after-write semantics:
          * DFU: dfu-util -U (upload-from-device) reads back the
                 flashed region, the helper recomputes CRC32, compares.
          * SWD: st-flash read OR openocd dump_image, same compare.
          * PX4: verify skipped (px_uploader.py has its own internal
                 verify but cannot read back to host); verify_skipped=True
                 with detail noting the limitation.
          * CAN: verify skipped (not yet implemented).
          * Dry-run: verify skipped (no hardware), verify_skipped=True.

        Returns PayloadSetUploadResult with sections[] = one SectionUploadResult
        per attempted partition. ok=True iff every attempted section's ok AND
        verify_ok are True.
        """
        # J-BUA Phase 1: refuse a board/method the bootloader cannot accept
        # BEFORE any subprocess fork (e.g. DFU on the jtag-only badr3-h753).
        validate_upload_method(board_id, method)

        effective_method = method
        firmware_addr = firmware_flash_address(board_id)

        dispatch = {
            "dfu": self._upload_dfu,
            "swd": self._upload_swd,
            "px4": self._upload_px4,
            "can": self._upload_can,
        }
        handler = dispatch.get(effective_method)
        if handler is None:
            failed_firmware = SectionUploadResult(
                name="firmware",
                address=firmware_addr,
                bytes_written=len(firmware),
                crc32=_section_crc32(firmware),
                ok=False,
                verify_ok=False,
                detail=f"unsupported upload method: {effective_method}",
            )
            return PayloadSetUploadResult(
                ok=False,
                method=effective_method,
                tool="none",
                dry_run=_dry_run(),
                sections=[failed_firmware],
                detail=f"unsupported upload method: {effective_method}",
            )

        result = PayloadSetUploadResult(
            ok=True,  # flipped to False if any section fails
            method=effective_method,
            tool="none",  # filled in from firmware result below
            dry_run=_dry_run(),
        )

        # ── Section 1: firmware (mandatory, dispatches via method-
        #               specific helper at the board linker origin) ──
        firmware_crc = _section_crc32(firmware)
        fw_upload = (
            handler(firmware, target, board_id, port=port)
            if effective_method == "px4"
            else self._upload_section(
                firmware, firmware_addr, "firmware",
                method=effective_method, target=target,
                board_id=board_id, port=port,
            )
        )
        result.tool = fw_upload.tool  # propagate tool name
        result.cmd = fw_upload.cmd

        fw_verify_ok = True
        fw_verify_skipped = False
        fw_verify_detail = ""
        if fw_upload.ok and verify_after_write:
            fw_verify_ok, fw_verify_skipped, fw_verify_detail = (
                self._verify_section_after_write(
                    firmware, firmware_addr, "firmware",
                    method=effective_method,
                    expected_crc32=firmware_crc,
                    port=port,
                )
            )

        firmware_section = SectionUploadResult(
            name="firmware",
            address=firmware_addr,
            bytes_written=len(firmware),
            crc32=firmware_crc,
            ok=fw_upload.ok,
            verify_ok=fw_verify_ok,
            verify_skipped=fw_verify_skipped,
            detail=_combine_section_detail(
                fw_upload.detail or "firmware flashed",
                fw_verify_detail,
            ),
            tool=fw_upload.tool,
        )
        result.sections.append(firmware_section)
        if not (firmware_section.ok and firmware_section.verify_ok):
            result.ok = False
            # Firmware is the prerequisite for all other sections.
            # If the firmware write itself failed (not just verify),
            # short-circuit — the board has no usable image. If only
            # verify failed, continue so the operator sees the full
            # picture.
            if not firmware_section.ok:
                result.detail = (
                    f"firmware FAILED: {firmware_section.detail}"
                )
                return result

        runtime_sections: List[Tuple[str, bytes]] = []
        if flight_gnc is not None:
            runtime_sections.append(("flight_gnc", flight_gnc))
        if board_event_binding is not None:
            runtime_sections.append(("board_event_binding", board_event_binding))

        for section_name, blob in runtime_sections:
            if not blob:
                result.sections.append(
                    SectionUploadResult(
                        name=section_name,
                        address="unresolved",
                        bytes_written=0,
                        crc32=0,
                        ok=False,
                        verify_ok=False,
                        detail=f"{section_name} payload is empty",
                        tool="none",
                    )
                )
                result.ok = False
                continue

            section_addr = flash_partition_address(board_id, section_name)
            section_crc = _section_crc32(blob)
            section_upload = self._upload_section(
                blob, section_addr, section_name,
                method=effective_method, target=target,
                board_id=board_id, port=port,
            )
            section_verify_ok = True
            section_verify_skipped = False
            section_verify_detail = ""
            if section_upload.ok and verify_after_write:
                section_verify_ok, section_verify_skipped, section_verify_detail = (
                    self._verify_section_after_write(
                        blob, section_addr, section_name,
                        method=effective_method,
                        expected_crc32=section_crc,
                        port=port,
                    )
                )
            section_result = SectionUploadResult(
                name=section_name,
                address=section_addr,
                bytes_written=len(blob),
                crc32=section_crc,
                ok=section_upload.ok,
                verify_ok=section_verify_ok,
                verify_skipped=section_verify_skipped,
                detail=_combine_section_detail(
                    section_upload.detail
                    or f"{section_name} flashed @ {section_addr} ({len(blob)} bytes)",
                    section_verify_detail,
                ),
                tool=section_upload.tool,
            )
            result.sections.append(section_result)
            if not (section_result.ok and section_result.verify_ok):
                result.ok = False

        # ── Aggregate detail ──
        detail_parts: List[str] = []
        for sec in result.sections:
            status = "OK" if (sec.ok and sec.verify_ok) else "FAIL"
            verify_tag = ""
            if sec.verify_skipped:
                verify_tag = " (verify skipped)"
            elif not sec.verify_ok:
                verify_tag = " (VERIFY FAILED)"
            detail_parts.append(
                f"{sec.name}:{status}@{sec.address} "
                f"crc=0x{sec.crc32:08x} {sec.bytes_written}B{verify_tag}"
            )
        result.detail = " | ".join(detail_parts)
        return result

    def _verify_section_after_write(
        self, blob: bytes, addr: str, section_name: str,
        *, method: str, expected_crc32: int, port: str,
    ) -> Tuple[bool, bool, str]:
        """Read back the flashed region + compare CRC32.

        Returns (verify_ok, verify_skipped, detail). verify_skipped=True
        means the verify could not be performed (px4/can/dry-run);
        verify_ok=True in that case (the flasher may have its own
        internal verify which we trust).

        DFU read-back uses ``dfu-util -U`` (upload from device).
        SWD read-back uses ``st-flash read`` or ``openocd dump_image``.
        """
        if _dry_run():
            return (True, True, "verify skipped (dry-run)")

        verifiers = {
            "dfu": self._verify_section_dfu,
            "swd": self._verify_section_swd,
            "px4": lambda *_args: (
                True,
                True,
                f"verify skipped ({section_name}): PX4 bootloader "
                "performs its own internal verify but cannot read back to host",
            ),
            "can": lambda *_args: (
                True,
                True,
                f"verify skipped ({section_name}): CAN bootloader "
                "verify not yet implemented",
            ),
        }
        verifier = verifiers.get(method)
        if verifier is None:
            return (
                True,
                True,
                f"verify skipped ({section_name}): unsupported method "
                f"'{method}'",
            )
        return verifier(blob, addr, section_name, expected_crc32)

    def _verify_section_dfu(
        self,
        blob: bytes,
        addr: str,
        section_name: str,
        expected_crc32: int,
    ) -> Tuple[bool, bool, str]:
        tool = "dfu-util"
        if shutil.which(tool) is None:
            return (
                False,
                False,
                f"verify FAILED ({section_name}): {tool} not on PATH",
            )
        tmp = _alloc_temp_path(prefix=f"jihad_verify_{section_name}_")
        cmd = [
            tool,
            "-a",
            "0",
            "-s",
            addr,
            "-U",
            tmp,
            # Limit read to the unpadded payload length so the CRC compare is
            # byte-aligned.
            "--upload-size",
            str(len(blob)),
        ]
        return self._verify_section_readback(
            blob,
            section_name,
            expected_crc32,
            tmp,
            cmd,
            "dfu read-back",
        )

    def _verify_section_swd(
        self,
        blob: bytes,
        addr: str,
        section_name: str,
        expected_crc32: int,
    ) -> Tuple[bool, bool, str]:
        st_flash = shutil.which("st-flash")
        if st_flash:
            tmp = _alloc_temp_path(prefix=f"jihad_verify_{section_name}_")
            return self._verify_section_readback(
                blob,
                section_name,
                expected_crc32,
                tmp,
                [st_flash, "read", tmp, addr, str(len(blob))],
                "st-flash read",
            )
        openocd = shutil.which("openocd")
        if openocd:
            tmp = _alloc_temp_path(prefix=f"jihad_verify_{section_name}_")
            return self._verify_section_readback(
                blob,
                section_name,
                expected_crc32,
                tmp,
                [
                    openocd,
                    "-f",
                    "interface/stlink.cfg",
                    "-f",
                    "target/stm32h7x.cfg",
                    "-c",
                    f"dump_image {tmp} {addr} {len(blob)}; exit",
                ],
                "openocd dump_image",
            )
        return (
            False,
            False,
            f"verify FAILED ({section_name}): no st-flash or openocd on PATH",
        )

    def _verify_section_readback(
        self,
        blob: bytes,
        section_name: str,
        expected_crc32: int,
        tmp: str,
        cmd: List[str],
        operation: str,
    ) -> Tuple[bool, bool, str]:
        try:
            ok, stderr_tail = _run_quiet(cmd)
            if not ok:
                return (
                    False,
                    False,
                    f"verify FAILED ({section_name}): {operation} "
                    f"returned non-zero: {stderr_tail[:120]}",
                )
            read_back = Path(tmp).read_bytes()[:len(blob)]
            if _section_crc32(read_back) != expected_crc32:
                return (
                    False,
                    False,
                    f"verify FAILED ({section_name}): CRC mismatch — expected "
                    f"0x{expected_crc32:08x}",
                )
            return (
                True,
                False,
                f"verify OK ({section_name}, crc=0x{expected_crc32:08x})",
            )
        finally:
            _cleanup(tmp)


def _require_tool(name: str, install_hint: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ToolNotFoundError(name, install_hint)
    return path


def _find_px4_uploader() -> Optional[Path]:
    # PX4-Autopilot uploader may live alongside the JIHAD repo (vendored
    # directly), or in the user's PX4 fork (commonly under ~/PX4-Autopilot).
    candidates = [
        _REPO_ROOT / _PX4_UPLOADER_REL,
        Path.home() / "PX4-Autopilot" / _PX4_UPLOADER_REL,
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _write_temp(data: bytes, prefix: str = "jihad_fw_") -> str:
    fd, path = tempfile.mkstemp(suffix=".bin", prefix=prefix)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return path


def _alloc_temp_path(prefix: str = "jihad_verify_") -> str:
    """Allocate an empty temp file path (for verify-read-back).

    Differs from _write_temp() which writes bytes immediately. The
    flash tool (dfu-util -U / st-flash read / openocd dump_image)
    writes the read-back data into this path; the caller then reads
    the bytes and compares CRC.
    """
    fd, path = tempfile.mkstemp(suffix=".bin", prefix=prefix)
    os.close(fd)
    return path


def _cleanup(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _combine_section_detail(write_detail: str, verify_detail: str) -> str:
    """Compose a single human-readable detail string from a flash-write
    detail + an optional verify detail. Drops empty parts cleanly."""
    parts = [p.strip() for p in (write_detail, verify_detail) if p and p.strip()]
    return " — ".join(parts)


def _run_quiet(cmd: List[str]) -> Tuple[bool, str]:
    """Run a subprocess for verify-read-back, suppress stdout, return
    (ok, last_stderr_tail). Honours JIHAD_UPLOAD_DRY_RUN by simulating
    success without execution (caller still does the file read; in
    dry-run the caller bypasses this entire path)."""
    if _dry_run():
        # Dry-run callers should not reach here (the verify helper
        # short-circuits at the top). Defensive fallback anyway.
        log.info("DRY-RUN verify-read: %s", " ".join(cmd))
        return (True, "")
    log.debug("Verify read-back: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd, capture_output=True, text=True, timeout=120,
    )
    return (proc.returncode == 0, proc.stderr or "")


def _run(cmd: List[str], *, method: str, tool: str) -> UploadResult:
    if _dry_run():
        log.info("DRY-RUN upload: %s", " ".join(cmd))
        return UploadResult(
            ok=True, method=method, tool=tool,
            dry_run=True, cmd=cmd,
            detail="dry-run: no hardware flashed",
        )

    log.info("Uploading firmware: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd, capture_output=True, text=True, timeout=120,
    )
    return UploadResult(
        ok=proc.returncode == 0,
        method=method,
        tool=tool,
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        cmd=cmd,
        detail="upload succeeded" if proc.returncode == 0 else "flash tool returned non-zero",
    )
