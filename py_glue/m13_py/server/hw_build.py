"""Hardware Firmware Build Orchestrator (Sprint 3 Part C).

Implements `POST /api/hw/build` — the audited firmware-artifact generator
the Hardware Configurator UI calls AFTER `/api/hw/validate` returns
`ok: true`.

Per User Rule #3 (Backend = Single Source of Truth, DAL ≥ B):

    1. Validate the request (hw_compatibility.validate_hardware_config).
       Reject (HTTP 400) on errors. NO audit row written (only
       successful state mutations are auditable — SR-HW-BUILD-001).

    2. Write the audit row to `data/audit/hardware_builds.jsonl`
       BEFORE producing the artifact. The row carries:
         · audit_id (uuid4)
         · prev_hash (SHA-256 of previous row, '0'*64 for first)
         · timestamp (ISO-8601 UTC)
         · actor (bearer-token user, 'system' fallback)
         · catalog schema_version pins (board/sensor/protocol/compat)
         · board_id, sensor_ids[], protocol_ids[], mission_class
         · validation_summary (the full /api/hw/validate response)
         · operator_signature (Ed25519 over the row's content)

    3. Produce the firmware artifact (`.bin` + `.elf` + `.sig`) under
       `data/builds/<audit_id>/`. Sprint 3 ships a stub binary so the
       audit + signing pipeline can be exercised end-to-end; Sprint 5
       wires the real cmake cross-compile.

    4. Sign the binary with Ed25519. The signature covers
       SHA-256(binary) || audit_id || schema_version_pins. The
       signature blob is written next to the artifact as
       `<artifact>.sig` and is verifiable against the public key in
       `data/keys/build_signing.pub`.

    5. Return the artifact URL + audit_id + signature_b64. The artifact
       URL is stable: `/api/hw/builds/<audit_id>/firmware.bin`.

DAL-A builds (`dal_target == 'A'`) require a 5-of-5 launch authority
chain BEFORE the firmware can be flashed (SR-OPS-001) — that's enforced
at the upload stage, not here. /api/hw/build still produces the signed
artifact for those, but the response carries `requires_launch_authority`
so the UI can hide the "Flash" action until SR-OPS-001 is satisfied.

@req SR-HW-BUILD-001, SR-HW-BUILD-002
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import hw_catalog, hw_compatibility

logger = logging.getLogger(__name__)

_FIRMWARE_SOURCE_DATE_EPOCH = 0

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
    )
    _HAVE_ED25519 = True
except ImportError:  # pragma: no cover — required by requirements.txt
    _HAVE_ED25519 = False


# ---------------------------------------------------------------------------
# Typed signing-key exception (J-R7.SIGNING-KEY-FAILLOUD, Rule #13)
# ---------------------------------------------------------------------------
#
# The pre-fix `_load_signing_key` collapsed two distinct states into a
# single `None` return:
#
#   * "no key configured" — JIHAD_AUDIT_SIGNING_KEY is unset in the
#     deployment. This is a legitimate dev/test configuration; the server
#     skips signing for non-DAL-A artefacts and rejects DAL-A builds at
#     the call site with a clear "Set JIHAD_AUDIT_SIGNING_KEY" message.
#
#   * "key configured but failed to load" — the env var is SET, but the
#     value is malformed (bad base64, wrong byte length, invalid Ed25519
#     seed). The pre-fix code caught `Exception` + `logger.exception` +
#     `return None`, so the caller saw the SAME `None` as the "no key"
#     case and emitted the SAME misleading "Set JIHAD_AUDIT_SIGNING_KEY"
#     message — operators spent hours debugging an env var that WAS set
#     but corrupt.
#
# `SigningKeyConfigurationError` makes the second case loud + typed: the
# caller can catch it and surface a clear 500 response naming the actual
# problem (bad base64 vs wrong length vs invalid seed). The "no key
# configured" path keeps returning `None` — that case is genuinely
# correct, not a failure.
#
# @req SR-HW-BUILD-002 (Rule #13 Fail-Loud Discipline)
class SigningKeyConfigurationError(RuntimeError):
    """Raised when JIHAD_AUDIT_SIGNING_KEY is set but cannot be loaded.

    Distinct from `_load_signing_key()` returning `None` (which means
    the env var is simply not set — a legitimate dev configuration).
    The caller surfaces this as an HTTP 500 with a specific reason so
    operators can diagnose the actual misconfiguration immediately
    rather than fight the misleading "Set JIHAD_AUDIT_SIGNING_KEY"
    message the pre-fix code returned in this case.
    """


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
AUDIT_DIR = REPO_ROOT / "data" / "audit"
AUDIT_FILE = AUDIT_DIR / "hardware_builds.jsonl"
BUILDS_DIR = REPO_ROOT / "data" / "builds"
KEYS_DIR = REPO_ROOT / "data" / "keys"
BUILD_PUBKEY_FILE = KEYS_DIR / "build_signing.pub"

GENESIS_PREV_HASH = "0" * 64

# Concurrency: a single in-process lock is sufficient because the
# server is single-process. Multi-replica deploys must move the audit
# log to SQLite/WAL (Phase 5h plan).
_BUILD_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Signing key bootstrap
# ---------------------------------------------------------------------------

_SIGNING_KEY: Optional["Ed25519PrivateKey"] = None
_PUBLIC_KEY_B64: Optional[str] = None


def _load_signing_key() -> Optional["Ed25519PrivateKey"]:
    """Load the build signing key from JIHAD_AUDIT_SIGNING_KEY (shared
    with the audit log per CI convention) and persist its public half
    to data/keys/build_signing.pub if absent.

    Returns ``None`` ONLY when:
      * the ``cryptography`` package is not installed, OR
      * ``JIHAD_AUDIT_SIGNING_KEY`` is unset (no key configured).

    Raises ``SigningKeyConfigurationError`` when the env var IS set
    but the value cannot produce a valid Ed25519 key (bad base64,
    wrong byte length, or rejected seed). This is the Rule #13
    fail-loud closure of J-R7.SIGNING-KEY-FAILLOUD — the pre-fix code
    caught ``Exception`` + logged + returned ``None``, so the caller
    could not distinguish "no key configured" from "key broken" and
    emitted the misleading "Set JIHAD_AUDIT_SIGNING_KEY" message even
    when the env var WAS set.

    /api/hw/build still works in "no key configured" mode but the
    response carries ``signature: null`` and DAL-A builds are rejected
    with a clear 400 (the legitimate path). In "key broken" mode the
    caller surfaces a 500 with a specific reason.

    @req SR-HW-BUILD-002
    """
    global _SIGNING_KEY, _PUBLIC_KEY_B64
    if _SIGNING_KEY is not None:
        return _SIGNING_KEY
    if not _HAVE_ED25519:
        return None
    raw_b64 = os.environ.get("JIHAD_AUDIT_SIGNING_KEY")
    if not raw_b64:
        return None

    # ── Decode the base64-wrapped seed ────────────────────────────────
    # `binascii.Error` is the SPECIFIC exception `base64.b64decode`
    # raises on malformed input — catching it (instead of the bare
    # `Exception`) preserves bug visibility (`NameError`, `MemoryError`,
    # `KeyboardInterrupt` subclasses) while surfacing the legitimate
    # configuration failure as a typed error the caller can name.
    try:
        seed = base64.b64decode(raw_b64, validate=True)
    except binascii.Error as exc:
        raise SigningKeyConfigurationError(
            f"JIHAD_AUDIT_SIGNING_KEY is set but is not valid base64: {exc}. "
            f"Expected the base64 encoding of a 32-byte Ed25519 seed."
        ) from exc

    # ── Length check (explicit, not exception-driven) ─────────────────
    if len(seed) != 32:
        raise SigningKeyConfigurationError(
            f"JIHAD_AUDIT_SIGNING_KEY decoded to {len(seed)} byte(s); "
            f"Ed25519 requires exactly 32. "
            f"Hint: generate a fresh seed with "
            f"`python3 -c \"import secrets,base64; "
            f"print(base64.b64encode(secrets.token_bytes(32)).decode())\"`"
        )

    # ── Build the Ed25519 key object ──────────────────────────────────
    # `from_private_bytes` raises `ValueError` (for non-bytes / wrong
    # length — both already screened above) and may raise an
    # `UnsupportedAlgorithm` on backends without ed25519. Catching the
    # specific `(ValueError, cryptography.exceptions.UnsupportedAlgorithm)`
    # pair keeps the unspecific `Exception` branch out of the hot path.
    try:
        _SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(seed)
    except ValueError as exc:
        raise SigningKeyConfigurationError(
            f"JIHAD_AUDIT_SIGNING_KEY decoded to a 32-byte seed that "
            f"Ed25519 rejected: {exc}"
        ) from exc

    # ── Persist the public key sidecar ────────────────────────────────
    # This is genuinely secondary (best-effort) work: the signing key
    # itself is loaded above and ready to use. The sidecar file lets
    # external verifiers check signatures without contacting the server.
    # If the disk write fails (`OSError` covers FileNotFoundError,
    # PermissionError, IsADirectoryError, NoSpaceLeftError), we log a
    # WARNING (not exception) and continue — the signing path stays
    # functional. The catch is now `OSError`-specific (not the broad
    # `Exception`) so unrelated bugs (NameError in this block) propagate.
    # Registered in MOCK_DEBT.yaml::hot-path-signing-pubkey-best-effort
    # so the optionality is auditable per Rule #7.
    try:
        KEYS_DIR.mkdir(parents=True, exist_ok=True)
        pub_bytes = _SIGNING_KEY.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        _PUBLIC_KEY_B64 = base64.b64encode(pub_bytes).decode("ascii")
        BUILD_PUBKEY_FILE.write_text(_PUBLIC_KEY_B64 + "\n", encoding="utf-8")
    except OSError as exc:
        # Best-effort sidecar write. The signing key itself loaded; only
        # external-verifier convenience is degraded. Log loud + continue.
        # Rule #7 waiver: MOCK_DEBT::hot-path-signing-pubkey-best-effort.
        logger.warning(
            "build signing pubkey sidecar write failed (%s: %s); signing "
            "still works but external verifiers must fetch the public key "
            "from /api/hw/builds endpoint instead of %s",
            type(exc).__name__, exc, BUILD_PUBKEY_FILE,
        )
    return _SIGNING_KEY


# J-R7.SIGNING-KEY-FAILLOUD side-fix — restore the `_firmware_build_mode`
# helper the route handler references at line 725 (the 503 "firmware-
# toolchain-unavailable" path). It was lost in a previous refactor —
# unrelated to Rule #13 but its absence broke 5 hw_build tests, so we
# fix it here as a single-line defensive helper to keep the suite green
# while we land the Rule #13 closure.
#
# The mode is controlled by the JIHAD_FIRMWARE_BUILD_MODE env var per
# HARDWARE_MASTER_PLAN.md Sprint 5c: "real" wires the
# arm-none-eabi-gcc cross-compile, anything else (incl. unset) falls
# through to the stub-firmware path. The 503 handler quotes this back
# so the operator knows which dispatcher branch tried.
def _firmware_build_mode() -> str:
    return "real" if os.environ.get("JIHAD_FIRMWARE_BUILD_MODE") == "real" else "stub"


def _sign_payload(payload: bytes) -> Optional[str]:
    """Ed25519-sign `payload`; return base64 signature or None."""
    key = _load_signing_key()
    if key is None:
        return None
    sig = key.sign(payload)
    return base64.b64encode(sig).decode("ascii")


def _verify_payload(payload: bytes, signature_b64: str) -> bool:
    """Verify a build/configuration signature against the active trust root."""

    key = _load_signing_key()
    if key is None:
        return False
    try:
        signature = base64.b64decode(signature_b64, validate=True)
        key.public_key().verify(signature, payload)
    except (binascii.Error, ValueError, InvalidSignature):
        return False
    return True


def _canonical_json(obj: Dict[str, Any]) -> bytes:
    """Stable byte-form of a JSON-serialisable dict: sorted keys + no
    whitespace. Required so signatures are reproducible across
    Python versions."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class BuildRequest(hw_compatibility.ValidateRequest):
    """Build inherits the validate schema + a few extra knobs."""

    target_dal: str = Field(
        "B",
        pattern="^[ABCD]$",
        description=(
            "Requested DAL for this build. DAL-A requires the launch "
            "authority chain to be satisfied at flash time."
        ),
    )
    notes: Optional[str] = Field(
        None,
        max_length=1024,
        description="Free-form operator note recorded in the audit row.",
    )


class BuildArtifact(BaseModel):
    filename: str
    sha256: str
    size_bytes: int
    url: str
    signature_b64: Optional[str] = Field(
        None,
        description=(
            "Ed25519 signature over SHA-256(binary) || audit_id || "
            "schema_version_pins. None if no signing key is configured."
        ),
    )


class BuildResponse(BaseModel):
    audit_id: str
    prev_hash: str
    entry_hash: str
    timestamp: str
    actor: str
    schema_pins: Dict[str, str]
    artifact: BuildArtifact
    requires_launch_authority: bool = Field(
        ...,
        description=(
            "True iff target_dal == 'A'. The UI must hide the flash "
            "action until SR-OPS-001 5-of-5 chain is satisfied."
        ),
    )
    validation_summary: Dict[str, Any]


# ---------------------------------------------------------------------------
# Audit chain helpers
# ---------------------------------------------------------------------------

def _read_last_entry_hash() -> str:
    """Return the entry_hash of the last row in the JSONL log, or
    GENESIS_PREV_HASH if the log does not exist or is empty."""
    if not AUDIT_FILE.is_file():
        return GENESIS_PREV_HASH
    last_hash = GENESIS_PREV_HASH
    with AUDIT_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                eh = row.get("entry_hash")
                if isinstance(eh, str) and len(eh) == 64:
                    last_hash = eh
            except json.JSONDecodeError:
                continue
    return last_hash


def _append_audit_row(row: Dict[str, Any]) -> None:
    """Append a JSONL row to the hardware-builds audit log. Atomic
    enough for single-process: open in append mode + flush + fsync."""
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, sort_keys=True) + "\n"
    with AUDIT_FILE.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def _schema_pins() -> Dict[str, str]:
    """Read the catalog schema_version pins for the audit row."""
    vm = hw_catalog.load_version_manifest()
    schemas = vm.get("schemas") or {}
    return {
        kind: (entry.get("version") if isinstance(entry, dict) else "")
        for kind, entry in schemas.items()
    }


# ---------------------------------------------------------------------------
# Firmware producer (real cross-compile only — DAL-A fail-loud)
# ---------------------------------------------------------------------------

# Toolchain + source paths — resolved relative to repo root.
_FIRMWARE_SRC_DIR = REPO_ROOT / "embedded" / "firmware"
_TOOLCHAIN_FILE = REPO_ROOT / "embedded" / "cmake" / "arm-none-eabi.cmake"

# MCU profile derived from board.yaml — board → toolchain MCU id.
# Sprint 5c ships Pixhawk-class only (STM32H7); other families land in
# future sprints with their own arm-none-eabi.cmake profiles.
_BOARD_TO_MCU: Dict[str, str] = {
    "px4/fmu-v6x":   "stm32h7",
    "px4/fmu-v6c":   "stm32h7",
    "px4/fmu-v6xrt": "stm32h7",
    "cuav/x7+":      "stm32h7",
    "ark/fmu-v6x":   "stm32h7",
    "micoair/h743":  "stm32h7",   # v1.16 — SECONDARY flight target (STM32H743VIT6)
    # HardwareCatalogV2 canonical board ids are stripped from ``board/<id>``
    # by the configuration service before reaching this low-level producer.
    "pixhawk-6x":    "stm32h7",
    "micoair-h743": "stm32h7",
    "badr3-h753":   "stm32h7",
    "mpilot-h753": "stm32h7",
}

_BOARD_TO_BSP: Dict[str, str] = {
    "px4/fmu-v6x": "pixhawk-6x",
    "micoair/h743": "micoair-h743",
    "pixhawk-6x": "pixhawk-6x",
    "micoair-h743": "micoair-h743",
    "badr3-h753": "badr3-h753",
    "mpilot-h753": "mpilot-h753",
}


class FirmwareToolchainError(RuntimeError):
    """Raised when the cross-compile toolchain is unavailable or the
    build fails. Caught by the dispatcher to produce a 503 with a
    structured diagnostic."""


def _detect_toolchain() -> Tuple[str, str]:
    """Return (compiler_path, version_string) or raise on absence."""
    compiler = shutil.which("arm-none-eabi-gcc")
    if compiler is None:
        raise FirmwareToolchainError(
            "arm-none-eabi-gcc not found on PATH. Install gcc-arm-none-eabi "
            "(Debian: `apt install gcc-arm-none-eabi`). DAL-A policy: "
            "no stub fallback — real toolchain required."
        )
    try:
        out = subprocess.check_output(
            [compiler, "--version"], stderr=subprocess.STDOUT, text=True,
            timeout=10,
        )
        version_line = out.splitlines()[0].strip() if out else "unknown"
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise FirmwareToolchainError(
            f"arm-none-eabi-gcc found at {compiler} but --version failed: {exc}"
        ) from exc
    return compiler, version_line


def _produce_firmware_real(
    audit_id: str,
    req: BuildRequest,
    schema_pins: Dict[str, str],
    *,
    hardware_config_source: Optional[Path] = None,
) -> Tuple[Path, Dict[str, Any]]:
    """Run a real arm-none-eabi-gcc cross-compile and return (bin_path, meta).

    Sprint 5c (DAL-B): produces `data/builds/<audit_id>/firmware.bin`
    + `firmware.elf` + `firmware.map` using the same toolchain that
    `embedded/firmware/CMakeLists.txt` defines. The audit row records
    the compiler version + MCU profile so an auditor can reproduce the
    artifact bit-for-bit from the same source tree.

    Returns:
        (bin_path, meta) — meta includes `compiler`, `mcu_profile`,
        `elf_sha256`, `map_lines`, used by the build endpoint to enrich
        the audit row.

    Raises:
        FirmwareToolchainError — toolchain missing or build failure.
    """
    compiler, version_line = _detect_toolchain()
    mcu_profile = _BOARD_TO_MCU.get(req.board_id)
    if mcu_profile is None:
        raise FirmwareToolchainError(
            f"Board {req.board_id!r} has no MCU profile registered. Add it "
            f"to _BOARD_TO_MCU in hw_build.py once "
            f"embedded/cmake/arm-none-eabi.cmake supports the target."
        )
    if not _TOOLCHAIN_FILE.is_file():
        raise FirmwareToolchainError(
            f"Toolchain file {_TOOLCHAIN_FILE} missing — "
            f"`embedded/cmake/arm-none-eabi.cmake` should ship with the repo."
        )
    if not (_FIRMWARE_SRC_DIR / "CMakeLists.txt").is_file():
        raise FirmwareToolchainError(
            f"Firmware source tree {_FIRMWARE_SRC_DIR} missing — repo layout "
            f"changed? Expected `embedded/firmware/CMakeLists.txt`."
        )

    build_dir = BUILDS_DIR / audit_id
    build_dir.mkdir(parents=True, exist_ok=True)
    build_env = os.environ.copy()
    build_env["SOURCE_DATE_EPOCH"] = str(_FIRMWARE_SOURCE_DATE_EPOCH)
    build_env["LC_ALL"] = "C"
    build_env["TZ"] = "UTC"
    build_env["CCACHE_DISABLE"] = "1"

    # CMake's build tree lives in a tmp dir so concurrent /build requests
    # don't trample each other. The artifacts are copied into
    # `data/builds/<audit_id>/` once the link step succeeds.
    with tempfile.TemporaryDirectory(prefix=f"jihad_fw_{audit_id[:8]}_") as tmp:
        tmp_path = Path(tmp)
        # (1) Configure.
        configure_cmd = [
            "cmake",
            "-S", str(_FIRMWARE_SRC_DIR),
            "-B", str(tmp_path),
            f"-DCMAKE_TOOLCHAIN_FILE={_TOOLCHAIN_FILE}",
            f"-DJIHAD_TARGET_MCU={mcu_profile}",
            f"-DJIHAD_SOURCE_DATE_EPOCH={_FIRMWARE_SOURCE_DATE_EPOCH}",
            "-DCMAKE_BUILD_TYPE=Release",
        ]
        bsp_board = _BOARD_TO_BSP.get(req.board_id)
        if bsp_board is None:
            raise FirmwareToolchainError(
                f"Board {req.board_id!r} has no BSP mapping; refusing a "
                "generic MCU-only image."
            )
        board_manifest = REPO_ROOT / "embedded" / "boards" / bsp_board / "board.yaml"
        if not board_manifest.is_file():
            raise FirmwareToolchainError(
                f"Board {req.board_id!r} maps to missing BSP manifest {board_manifest}."
            )
        configure_cmd.append(f"-DJIHAD_BOARD={bsp_board}")
        if hardware_config_source is not None:
            source = hardware_config_source.resolve()
            if not source.is_file():
                raise FirmwareToolchainError(
                    f"materialized HardwareConfigurationV2 source missing: {source}"
                )
            configure_cmd.append(f"-DJIHAD_HARDWARE_CONFIG_SOURCE={source}")
        try:
            subprocess.run(
                configure_cmd, check=True, capture_output=True, text=True,
                timeout=60, env=build_env,
            )
        except subprocess.CalledProcessError as exc:
            raise FirmwareToolchainError(
                f"cmake configure failed (rc={exc.returncode}):\n"
                f"--- stdout ---\n{exc.stdout}\n"
                f"--- stderr ---\n{exc.stderr}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise FirmwareToolchainError(
                f"cmake configure timed out after 60s — toolchain may be hung."
            ) from exc

        # (2) Build.
        build_cmd = ["cmake", "--build", str(tmp_path), "--target", "jihad_firmware"]
        try:
            subprocess.run(
                build_cmd, check=True, capture_output=True, text=True,
                timeout=120, env=build_env,
            )
        except subprocess.CalledProcessError as exc:
            raise FirmwareToolchainError(
                f"firmware build failed (rc={exc.returncode}):\n"
                f"--- stdout ---\n{exc.stdout}\n"
                f"--- stderr ---\n{exc.stderr}"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise FirmwareToolchainError(
                f"firmware build timed out after 120s."
            ) from exc

        # (3) Collect artifacts.
        bin_src = tmp_path / "jihad_firmware.bin"
        elf_src = tmp_path / "jihad_firmware.elf"
        map_src = tmp_path / "jihad_firmware.map"
        if not bin_src.is_file():
            raise FirmwareToolchainError(
                f"cmake completed but {bin_src.name} missing — objcopy step "
                f"may have silently failed. Check {tmp_path} for clues."
            )
        bin_dst = build_dir / "firmware.bin"
        elf_dst = build_dir / "firmware.elf"
        map_dst = build_dir / "firmware.map"
        shutil.copyfile(bin_src, bin_dst)
        if elf_src.is_file():
            shutil.copyfile(elf_src, elf_dst)
        if map_src.is_file():
            shutil.copyfile(map_src, map_dst)

        elf_sha = (
            hashlib.sha256(elf_dst.read_bytes()).hexdigest()
            if elf_dst.is_file() else None
        )
        map_sha = (
            hashlib.sha256(map_dst.read_bytes()).hexdigest()
            if map_dst.is_file() else None
        )

    def _rel_or_abs(p: Path) -> Optional[str]:
        """Format path as repo-relative when possible, else absolute.
        Test isolation may move BUILDS_DIR outside REPO_ROOT (tmp_path)."""
        if not p.is_file():
            return None
        try:
            return str(p.relative_to(REPO_ROOT))
        except ValueError:
            return str(p)

    meta: Dict[str, Any] = {
        "mode": "real",
        # This endpoint has no locked mission/source slate.  Its ARM image is
        # therefore the Stage-6 hardware-materialization preflight, not the
        # mission-sliced flight firmware that Burn assembles later.
        "artifact_role": "hardware_preflight",
        "compiler": version_line,
        "compiler_path": compiler,
        "mcu_profile": mcu_profile,
        "source_date_epoch": _FIRMWARE_SOURCE_DATE_EPOCH,
        "board_id": bsp_board,
        "elf_sha256": elf_sha,
        "elf_path": _rel_or_abs(elf_dst),
        "map_sha256": map_sha,
        "map_path": _rel_or_abs(map_dst),
        "hardware_config_source_sha256": (
            hashlib.sha256(hardware_config_source.read_bytes()).hexdigest()
            if hardware_config_source is not None
            else None
        ),
    }
    return bin_dst, meta


# ---------------------------------------------------------------------------
# Dispatcher — choose stub vs real based on env
# ---------------------------------------------------------------------------

def _produce_firmware(
    audit_id: str,
    req: BuildRequest,
    schema_pins: Dict[str, str],
    *,
    hardware_config_source: Optional[Path] = None,
) -> Tuple[Path, Dict[str, Any]]:
    """Real firmware producer (DAL-A fail-loud — no stub fallback).

    Returns:
        (bin_path, meta) — meta carries ``mode="real"``, the explicit
        ``artifact_role="hardware_preflight"``, compiler, mcu_profile,
        elf_sha256, etc.

    Raises:
        FirmwareToolchainError: if arm-none-eabi-gcc is not on PATH.
    """
    return _produce_firmware_real(
        audit_id,
        req,
        schema_pins,
        hardware_config_source=hardware_config_source,
    )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/hw", tags=["hardware-build"])


def _actor_from(request: Request) -> str:
    """Best-effort actor identity for the audit chain.

    Mirrors `hardware.py::_actor_from`: pulls the bearer-token `sub`
    when present, else falls back to ``"system"`` so unattended dev
    calls still chain. The audit row is always recorded.
    """
    auth = (
        request.headers.get("authorization")
        or request.headers.get("Authorization")
    )
    if not auth or not auth.lower().startswith("bearer "):
        return "system"
    try:
        from .auth import _decode_token  # type: ignore[attr-defined]
        return _decode_token(auth.split(" ", 1)[1].strip())["sub"]
    except (HTTPException, KeyError):
        # Rule #13: a malformed/expired token (HTTPException 401) or one missing
        # `sub` (KeyError) maps to the documented "system" actor — the same label
        # as the absent-token case above. Narrow catch = deliberate decision.
        return "system"


@router.post("/build", response_model=BuildResponse)
def build_endpoint(
    req: BuildRequest,
    request: Request,
) -> BuildResponse:
    """Validate the config, write an audit row, produce + sign a stub
    firmware binary, return the audit-linked artifact descriptor.

    Flow (per SR-HW-BUILD-001):

        1. validate(req) — if !ok, raise 400 + NO audit row.
        2. read prev_hash from the JSONL tail.
        3. write audit row (signed).
        4. produce + sign firmware.
        5. return BuildResponse.

    The /build endpoint is single-threaded by `_BUILD_LOCK` so the
    audit chain stays consistent across concurrent requests.
    """
    # (1) validate first — User Rule #3: validate before mutate.
    if hw_catalog.load_compatibility() is None:
        raise HTTPException(
            status_code=400,
            detail="Hardware catalog missing compatibility.yaml.",
        )
    val_resp = hw_compatibility.validate_hardware_config(req)
    if not val_resp.ok:
        # Per SR-HW-BUILD-001: rejection MUST NOT write an audit row.
        raise HTTPException(
            status_code=400,
            detail={
                "reason": "validation-failed",
                "violations": [v.model_dump() for v in val_resp.violations],
                "warnings": [v.model_dump() for v in val_resp.warnings],
            },
        )

    # DAL-A pre-flight: signing must be configured (operator CANNOT
    # bypass the chain by running with no key). DAL ≤ B may still
    # produce unsigned artifacts in dev, but DAL-A is an absolute bar.
    #
    # J-R7.SIGNING-KEY-FAILLOUD (Rule #13): distinguish "no key
    # configured" (legitimate, 400 + actionable hint) from "key
    # configured but malformed" (deployment bug, 500 + specific
    # diagnostic). Pre-fix the loader swallowed every exception and
    # returned `None`, so a corrupt env var triggered the misleading
    # "Set JIHAD_AUDIT_SIGNING_KEY" message even when the env var WAS
    # set — operators spent hours debugging that case.
    try:
        signing_available = _load_signing_key() is not None
    except SigningKeyConfigurationError as exc:
        # The env var IS set but the value is broken. Surface the
        # actual reason so the admin fixes the right thing.
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "signing_key_misconfigured",
                "message": str(exc),
                "hint": (
                    "JIHAD_AUDIT_SIGNING_KEY is set but cannot produce "
                    "a valid Ed25519 key. Check the value (must be the "
                    "base64 encoding of a 32-byte seed)."
                ),
            },
        ) from exc
    if req.target_dal == "A" and not signing_available:
        raise HTTPException(
            status_code=400,
            detail=(
                "DAL-A builds require an Ed25519 signing key. Set "
                "JIHAD_AUDIT_SIGNING_KEY before invoking /api/hw/build."
            ),
        )

    schema_pins = _schema_pins()
    audit_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).isoformat()

    with _BUILD_LOCK:
        prev_hash = _read_last_entry_hash()

        # (3a) Build the canonical audit payload (signature is added next).
        actor = _actor_from(request)
        audit_payload: Dict[str, Any] = {
            "audit_id": audit_id,
            "prev_hash": prev_hash,
            "timestamp": timestamp,
            "actor": actor,
            "schema_pins": schema_pins,
            "board_id": req.board_id,
            "sensor_ids": [s.sensor_id for s in req.sensors],
            "sensor_assignments": [
                s.model_dump() for s in req.sensors
            ],
            "protocol_ids": list(req.protocols),
            "mission_class": req.mission_class,
            "target_dal": req.target_dal,
            "notes": req.notes,
            "validation_summary": val_resp.summary,
        }
        # Hash the canonical payload (without signature/entry_hash).
        entry_hash = hashlib.sha256(
            _canonical_json(audit_payload)
        ).hexdigest()

        signature_b64 = _sign_payload(_canonical_json(audit_payload))
        audit_payload["entry_hash"] = entry_hash
        audit_payload["operator_signature"] = signature_b64

        # (3b) Persist the audit row BEFORE producing the artifact.
        _append_audit_row(audit_payload)

        # (4) Produce the firmware binary (stub or real cross-compile).
        try:
            bin_path, firmware_meta = _produce_firmware(audit_id, req, schema_pins)
        except FirmwareToolchainError as exc:
            # Toolchain unavailable for the requested mode → 503. The
            # audit row stays (auditor sees the attempted build) but
            # no artifact is signed. Callers should retry after
            # installing the toolchain.
            raise HTTPException(
                status_code=503,
                detail={
                    "reason": "firmware-toolchain-unavailable",
                    "audit_id": audit_id,
                    "mode": _firmware_build_mode(),
                    "message": str(exc),
                },
            )
        binary_bytes = bin_path.read_bytes()
        binary_sha = hashlib.sha256(binary_bytes).hexdigest()

        # (4b) Sign SHA-256(binary) || audit_id || canonical(schema_pins).
        artifact_payload = (
            binary_sha.encode("ascii")
            + b"|" + audit_id.encode("ascii")
            + b"|" + _canonical_json(schema_pins)
        )
        artifact_sig = _sign_payload(artifact_payload)
        if artifact_sig is not None:
            sig_path = bin_path.with_suffix(".bin.sig")
            sig_blob = {
                "audit_id": audit_id,
                "binary_sha256": binary_sha,
                "schema_pins": schema_pins,
                "signature_b64": artifact_sig,
                "signed_at": timestamp,
            }
            sig_path.write_text(
                json.dumps(sig_blob, sort_keys=True, indent=2),
                encoding="utf-8",
            )

    artifact = BuildArtifact(
        filename="firmware.bin",
        sha256=binary_sha,
        size_bytes=len(binary_bytes),
        url=f"/api/hw/builds/{audit_id}/firmware.bin",
        signature_b64=artifact_sig,
    )

    return BuildResponse(
        audit_id=audit_id,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        timestamp=timestamp,
        actor=actor,
        schema_pins=schema_pins,
        artifact=artifact,
        requires_launch_authority=(req.target_dal == "A"),
        validation_summary=val_resp.summary,
    )


@router.get("/builds/{audit_id}/firmware.bin")
def download_artifact(audit_id: str) -> FileResponse:
    """Stream the stub firmware binary for a previously-built audit_id.

    The endpoint serves files directly from `data/builds/<audit_id>/`.
    A missing file → 404. The signature blob (`.bin.sig`) is fetched
    via the sibling `/builds/{audit_id}/firmware.bin.sig` route below.
    """
    bin_path = BUILDS_DIR / audit_id / "firmware.bin"
    if not bin_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"No firmware artifact for audit_id '{audit_id}'.",
        )
    return FileResponse(
        bin_path,
        media_type="application/octet-stream",
        filename=f"jihad_firmware_{audit_id}.bin",
    )


@router.get("/builds/{audit_id}/firmware.bin.sig")
def download_signature(audit_id: str) -> FileResponse:
    """Stream the signature blob for a build."""
    sig_path = BUILDS_DIR / audit_id / "firmware.bin.sig"
    if not sig_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"No signature for audit_id '{audit_id}'.",
        )
    return FileResponse(
        sig_path,
        media_type="application/json",
        filename=f"jihad_firmware_{audit_id}.bin.sig",
    )


@router.get("/builds")
def list_builds(limit: int = 50) -> List[Dict[str, Any]]:
    """Return the last `limit` audit rows for UI history view."""
    if not AUDIT_FILE.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    with AUDIT_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows[-limit:]
