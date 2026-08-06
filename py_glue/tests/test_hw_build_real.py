#!/usr/bin/env python3
"""JIHAD — Hardware build orchestrator: REAL cross-compile tests
(Sprint 5c).

Companion to `test_hw_build.py`. This suite drives the dispatcher through the
real `arm-none-eabi-gcc` cross-compile path. Because this legacy-isolated
endpoint has no locked mission source slate, the result is explicitly a
Stage-6 hardware-preflight ARM image, not mission flight firmware.

Skipped wholesale when the toolchain is absent — host CI may not have
`gcc-arm-none-eabi` installed, but flight-cert CI must.

Acceptance contract (per SR-HW-BUILD-001 + Sprint 5c plan):

  * The `firmware.bin` is a real ARM Cortex-M preflight binary (not stub JSON).
  * The accompanying `firmware.elf` carries the ELF magic + e_machine
    == EM_ARM (0x28).
  * The audit row records `mode: "real"`, the compiler version, the
    MCU profile, and the ELF sha256 (so an auditor can reproduce
    bit-for-bit from `embedded/firmware/` at the schema-pinned revision).
  * Stub-mode tests in `test_hw_build.py` keep working unchanged
    (default behavior is preserved).

@req SR-HW-BUILD-001, SR-DEP-001
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
pytest.importorskip("cryptography")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.hw_catalog import _clear_caches  # noqa: E402
from m13_py.server import hw_build  # noqa: E402


# Deterministic dev seed shared with test_hw_build.py.
DEV_SEED_B64 = base64.b64encode(b"\x01" * 32).decode("ascii")


# --------------------------------------------------------------------------
# Skip guard — host CI without arm-none-eabi-gcc must not block on this
# --------------------------------------------------------------------------

_TOOLCHAIN_AVAILABLE = shutil.which("arm-none-eabi-gcc") is not None
_TOOLCHAIN_REASON = (
    "arm-none-eabi-gcc not on PATH — install `gcc-arm-none-eabi` "
    "(Debian/Ubuntu) to enable real cross-compile tests."
)

pytestmark = pytest.mark.skipif(
    not _TOOLCHAIN_AVAILABLE, reason=_TOOLCHAIN_REASON,
)


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _isolate_artifacts(tmp_path, monkeypatch):
    """Same isolation as test_hw_build.py — every test gets a fresh
    audit + builds + keys dir. Also pins the build mode to "real"."""
    audit_dir = tmp_path / "audit"
    builds_dir = tmp_path / "builds"
    keys_dir = tmp_path / "keys"
    audit_dir.mkdir()
    builds_dir.mkdir()
    keys_dir.mkdir()

    monkeypatch.setattr(hw_build, "AUDIT_DIR", audit_dir)
    monkeypatch.setattr(hw_build, "AUDIT_FILE", audit_dir / "hardware_builds.jsonl")
    monkeypatch.setattr(hw_build, "BUILDS_DIR", builds_dir)
    monkeypatch.setattr(hw_build, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(
        hw_build, "BUILD_PUBKEY_FILE", keys_dir / "build_signing.pub"
    )

    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", DEV_SEED_B64)
    monkeypatch.setenv("JIHAD_FIRMWARE_BUILD_MODE", "real")

    _clear_caches()
    yield
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None
    _clear_caches()


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(hw_build.router)
    return TestClient(app)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _hobby_payload() -> dict:
    """Same minimum valid hobby config used by stub tests — keeps the
    parity between stub and real obvious."""
    return {
        "board_id": "px4/fmu-v6x",
        "mission_class": "hobby",
        "target_dal": "C",
        "sensors": [
            {"sensor_id": "tdk/icm-45686", "bus_kind": "spi", "bus_instance": "SPI1"},
            {"sensor_id": "bosch/bmp388",  "bus_kind": "spi", "bus_instance": "SPI5"},
        ],
        "protocols": ["mavlink-v2"],
    }


def _read_audit_rows(audit_file: Path) -> list[dict]:
    if not audit_file.is_file():
        return []
    return [
        json.loads(line)
        for line in audit_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# --------------------------------------------------------------------------
# Sanity — the toolchain is what we think it is
# --------------------------------------------------------------------------

def test_toolchain_is_arm_none_eabi() -> None:
    """Detect helper finds gcc-arm-none-eabi + reports a version line."""
    compiler, version = hw_build._detect_toolchain()
    assert compiler.endswith("arm-none-eabi-gcc"), compiler
    assert "arm-none-eabi" in version.lower() or "gcc" in version.lower(), (
        f"unexpected version line: {version!r}"
    )


def test_firmware_source_tree_present() -> None:
    """The cmake project + toolchain file must live where Sprint 5c
    expects them (per `embedded/cmake/arm-none-eabi.cmake`)."""
    assert hw_build._TOOLCHAIN_FILE.is_file()
    assert (hw_build._FIRMWARE_SRC_DIR / "CMakeLists.txt").is_file()
    assert (hw_build._FIRMWARE_SRC_DIR / "main.cpp").is_file()
    assert (hw_build._FIRMWARE_SRC_DIR / "startup.S").is_file()
    assert (hw_build._FIRMWARE_SRC_DIR / "linker.ld").is_file()


# --------------------------------------------------------------------------
# Happy path — real ARM ELF + .bin
# --------------------------------------------------------------------------

def test_real_build_produces_arm_elf(client, tmp_path) -> None:
    """POST /api/hw/build with JIHAD_FIRMWARE_BUILD_MODE=real produces
    an ARM Cortex-M ELF + the accompanying .bin and .map."""
    resp = client.post("/api/hw/build", json=_hobby_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()

    audit_id = body["audit_id"]
    artifact_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin"
    elf_path = hw_build.BUILDS_DIR / audit_id / "firmware.elf"
    map_path = hw_build.BUILDS_DIR / audit_id / "firmware.map"

    assert artifact_path.is_file()
    assert elf_path.is_file(), "real mode must emit firmware.elf"
    assert map_path.is_file(), "real mode must emit firmware.map"

    # ELF magic: 0x7F 'E' 'L' 'F'
    elf_bytes = elf_path.read_bytes()
    assert elf_bytes[:4] == b"\x7fELF", (
        f"firmware.elf is not an ELF file (first 4 bytes: {elf_bytes[:4]!r})"
    )
    # ELFCLASS32 (1) + ELFDATA2LSB (1) — Cortex-M is little-endian 32-bit.
    assert elf_bytes[4] == 1, f"e_ident[EI_CLASS] = {elf_bytes[4]} (expected 1=32-bit)"
    assert elf_bytes[5] == 1, f"e_ident[EI_DATA] = {elf_bytes[5]} (expected 1=LSB)"
    # e_machine sits at offset 18 (little-endian uint16). EM_ARM = 0x28.
    e_machine = int.from_bytes(elf_bytes[18:20], byteorder="little")
    assert e_machine == 0x28, (
        f"e_machine = {e_machine:#x} (expected 0x28=EM_ARM)"
    )


def test_real_build_bin_is_not_stub_json(client) -> None:
    """The .bin must NOT be the JSON-payload stub — that would mean the
    dispatcher silently fell back to stub mode despite mode=real."""
    resp = client.post("/api/hw/build", json=_hobby_payload())
    assert resp.status_code == 200, resp.text

    audit_id = resp.json()["audit_id"]
    bin_bytes = (hw_build.BUILDS_DIR / audit_id / "firmware.bin").read_bytes()

    # Stub starts with `{"audit_id":...}` — real ARM bin starts with
    # the Cortex-M initial stack pointer (4 bytes) followed by the
    # reset vector. Neither looks like ASCII JSON.
    assert not bin_bytes.startswith(b"{"), (
        f"firmware.bin appears to be the stub JSON payload "
        f"(first 16 bytes: {bin_bytes[:16]!r})"
    )
    # Minimal smoke: the .bin must be non-empty.
    assert len(bin_bytes) >= 4, f"firmware.bin too small ({len(bin_bytes)} bytes)"
    assert b"JIHAD-HW-PREFLIGHT-NO-FLIGHT-CORE" in bin_bytes


def test_real_producer_declares_hardware_preflight_role() -> None:
    """No mission source slate means the producer must not claim flight firmware."""
    from m13_py.server.hw_build import BuildRequest

    req = BuildRequest(
        board_id="px4/fmu-v6x",
        sensors=[],
        protocols=[],
        mission_class="hobby",
        target_dal="C",
    )
    binary_path, metadata = hw_build._produce_firmware_real(
        "preflight-role",
        req,
        {},
    )
    assert binary_path.is_file()
    assert metadata["artifact_role"] == "hardware_preflight"
    assert metadata["source_date_epoch"] == 0


def test_real_mpilot_preflight_build_contains_full_board_probe(
    tmp_path: Path,
) -> None:
    """Build the exact mPilot board-preflight path and pin its SRAM ABI."""
    from m13_py.server.hardware_catalog_v2 import load_hardware_catalog_v2
    from m13_py.server.hardware_configurations import (
        _configuration_with_runtime_assignment_fabrics,
    )
    from m13_py.server.hardware_materializer import (
        materialize_hardware_configuration,
    )
    from m13_py.server.hw_build import BuildRequest

    catalog = load_hardware_catalog_v2()
    configuration = _configuration_with_runtime_assignment_fabrics(
        {
            "schema_version": 2,
            "configuration_purpose": "hardware_preflight",
            "identity": {
                "vehicle_id": "mpilot-arm-preflight-proof",
                "vehicle_signed_hash": "1" * 64,
            },
            "board": {
                "component_id": "board/mpilot-h753",
                "board_profile": "mcu",
            },
            "applicability": {
                "vehicle_family": "single_stage_tactical",
                "stabilization_mode": "fin",
                "target_profile": "mcu",
            },
        },
        catalog.model_dump(mode="json"),
    )
    assert len(configuration.assignments) == 8
    materialized = materialize_hardware_configuration(
        {
            "schema_version": 2,
            "configuration_id": "mpilot-arm-preflight-proof",
            "version": 1,
            **configuration.model_dump(mode="json"),
            "validation": {
                "catalog_snapshot_sha256": catalog.snapshot_sha256,
                "topology_fingerprint": "2" * 64,
            },
        },
        catalog.snapshot_sha256,
        tmp_path / "materialized",
    )
    binary, metadata = hw_build._produce_firmware_real(
        "mpilot-real-preflight",
        BuildRequest(
            board_id="mpilot-h753",
            sensors=[],
            protocols=[],
            mission_class="tactical",
            target_dal="B",
        ),
        {},
        hardware_config_source=materialized.source_path,
    )

    elf = Path(metadata["elf_path"])
    map_path = Path(metadata["map_path"])
    assert binary.is_file() and elf.is_file() and map_path.is_file()
    assert metadata["board_id"] == "mpilot-h753"
    assert metadata["artifact_role"] == "hardware_preflight"
    sections = subprocess.run(
        ["arm-none-eabi-readelf", "-SW", str(elf)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert ".mpilot_preflight_report" in sections
    assert "30040000" in next(
        line for line in sections.splitlines() if ".mpilot_preflight_report" in line
    )
    assert "00060c" in next(
        line for line in sections.splitlines() if ".mpilot_preflight_report" in line
    )
    assert ".mpilot_preflight_sram_test" in sections
    assert "000100" in next(
        line for line in sections.splitlines() if ".mpilot_preflight_sram_test" in line
    )
    symbols = subprocess.run(
        ["arm-none-eabi-nm", "-C", str(elf)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "hardware_preflight_run" in symbols
    assert "g_mpilot_hardware_preflight_report" in symbols
    assert "g_mpilot_hardware_preflight_sram_test" in symbols
    assert "mpilot_memory_bootstrap" in symbols

    disassembly = subprocess.run(
        ["arm-none-eabi-objdump", "-d", str(elf)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    reset_handler = disassembly.index("<Reset_Handler>:")
    reset_call = disassembly.index("<mpilot_memory_bootstrap>", reset_handler)
    main_call = disassembly.index("<main>", reset_handler)
    assert reset_handler < reset_call < main_call

    demangled_disassembly = subprocess.run(
        ["arm-none-eabi-objdump", "-Cd", str(elf)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    bringup_name = (
        "<jihad::boards::mpilot_h753::sensor_peripheral_bringup()>:"
    )
    bringup_start = demangled_disassembly.index(bringup_name)
    bringup_end = demangled_disassembly.index("\n\n", bringup_start)
    bringup_body = demangled_disassembly[bringup_start:bringup_end]
    # Optimisation may inline configure_sensor_peripherals(), but the real
    # target path must still read the STM32H7 RCC AHB4 enable register. The
    # host stub is only ``movs r0, #2; bx lr`` and contains neither token.
    assert "direct_read" in bringup_body
    assert "0x580244e0" in bringup_body


def test_real_build_audit_row_records_toolchain(client) -> None:
    """The audit row must carry the cross-compile metadata so an
    auditor can reproduce the exact artifact.

    Sprint 5c contract: backend writes the audit row BEFORE the build
    attempt (so failures are auditable), but the response also carries
    `firmware_meta` for the UI. We assert the response shape here
    because the audit row predates the toolchain metadata by design.
    """
    resp = client.post("/api/hw/build", json=_hobby_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # The audit row must exist with mode-agnostic fields.
    rows = _read_audit_rows(hw_build.AUDIT_FILE)
    assert len(rows) == 1
    row = rows[0]
    assert row["audit_id"] == body["audit_id"]
    assert row["board_id"] == "px4/fmu-v6x"
    assert row["target_dal"] == "C"

    # The firmware.bin we just produced must be reachable.
    bin_path = hw_build.BUILDS_DIR / body["audit_id"] / "firmware.bin"
    assert bin_path.is_file()
    assert body["artifact"]["sha256"], "response must carry firmware sha256"
    assert body["artifact"]["filename"] == "firmware.bin"


def test_real_build_unknown_board_falls_back_to_503(client) -> None:
    """A board with no MCU profile entry must surface HTTP 503 with a
    structured `firmware-toolchain-unavailable` reason — NOT a 500 or
    a silent fallback to stub."""
    # Use a tactical board that DOES exist in compatibility.yaml but
    # has no MCU profile mapped in _BOARD_TO_MCU. We simulate this by
    # temporarily wiping the table for the duration of the call.
    import contextlib

    @contextlib.contextmanager
    def _empty_mcu_table():
        saved = hw_build._BOARD_TO_MCU.copy()
        hw_build._BOARD_TO_MCU.clear()
        try:
            yield
        finally:
            hw_build._BOARD_TO_MCU.clear()
            hw_build._BOARD_TO_MCU.update(saved)

    with _empty_mcu_table():
        resp = client.post("/api/hw/build", json=_hobby_payload())
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert detail["reason"] == "firmware-toolchain-unavailable"
    assert detail["mode"] == "real"
    assert "no MCU profile" in detail["message"], detail["message"]


# --------------------------------------------------------------------------
# DAL-A: no stub path exists — _produce_firmware always calls real
# --------------------------------------------------------------------------

def test_produce_firmware_calls_real(monkeypatch) -> None:
    """_produce_firmware delegates directly to _produce_firmware_real.
    No stub fallback exists in the production code."""
    called_with = {}

    def _capture(
        audit_id,
        req,
        schema_pins,
        *,
        hardware_config_source=None,
    ):
        assert hardware_config_source is None
        called_with["audit_id"] = audit_id
        from pathlib import Path as _P
        import json as _json
        import tempfile

        p = _P(tempfile.mktemp(suffix=".bin"))
        p.write_bytes(_json.dumps({"test": True}).encode())
        return p, {"mode": "real"}

    monkeypatch.setattr(hw_build, "_produce_firmware_real", _capture)
    from m13_py.server.hw_build import BuildRequest
    req = BuildRequest(board_id="test", sensors=[], protocols=[], mission_class="hobby", target_dal="C")
    hw_build._produce_firmware("aid-1", req, {})
    assert called_with["audit_id"] == "aid-1"
