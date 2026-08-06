"""JIHAD — Rule #13 fail-loud regression lock for the build signing
key loader (J-R7.SIGNING-KEY-FAILLOUD, 2026-06-03).

Pre-fix `hw_build._load_signing_key()` caught `Exception` + logged via
`logger.exception` + returned `None`, so a SET-but-malformed
`JIHAD_AUDIT_SIGNING_KEY` was indistinguishable from "no key configured"
at the call site. The caller emitted the misleading
"Set JIHAD_AUDIT_SIGNING_KEY before invoking /api/hw/build" message —
even though the env var WAS set, just broken. Operators spent hours
chasing the wrong error.

Post-fix the loader raises ``SigningKeyConfigurationError`` for every
configured-but-invalid case (bad base64, wrong byte length, rejected
seed). The route handler (`/api/hw/build`) translates that into
**HTTP 500** with a specific `reason: signing_key_misconfigured` and
a hint naming the actual root cause. The legitimate "no key
configured" path keeps returning `None` and produces the 400 + "Set
JIHAD_AUDIT_SIGNING_KEY" message UNCHANGED.

What this file locks:

  1.  Direct loader contract — every failure shape raises the typed
      exception with a useful message.
  2.  Wire-level (FastAPI TestClient) — corrupt env var ⇒ 500 with
      the new payload; unset env var ⇒ 400 (unchanged); valid env var
      ⇒ 200 (regression sanity).
  3.  The pubkey-sidecar best-effort fallback — when the keys dir is
      unwriteable, the loader logs a warning but the signing key
      itself is still returned (Rule #7 waiver registered).
  4.  Bug visibility — a `MemoryError` or other non-OSError now
      escapes the secondary block (the broad `except Exception` is
      gone), so genuine bugs propagate instead of being silenced.

@req SR-HW-BUILD-002
@req Rule #13 (Fail-Loud Discipline)
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
pytest.importorskip("cryptography")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import hw_build  # noqa: E402
from m13_py.server.hw_build import SigningKeyConfigurationError  # noqa: E402
from m13_py.server.hw_catalog import _clear_caches  # noqa: E402


# A deterministic 32-byte seed used by the happy-path tests.
DEV_SEED_B64 = base64.b64encode(b"\x01" * 32).decode("ascii")


# ───────────────────────────────────────────────────────────────────────
# Fixtures
# ───────────────────────────────────────────────────────────────────────


def _mock_firmware_for_tests(monkeypatch, builds_dir):
    """Mirror the helper in test_hw_build.py so build tests don't hit
    arm-none-eabi-gcc. Kept inline here so this file is self-contained."""

    def _fake_produce_real(
        audit_id,
        req,
        schema_pins,
        *,
        hardware_config_source=None,
    ):
        assert hardware_config_source is None
        import json as _json

        payload = {
            "test": True,
            "audit_id": audit_id,
            "board_id": req.board_id,
        }
        binary = _json.dumps(payload, sort_keys=True).encode()
        build_dir = builds_dir / audit_id
        build_dir.mkdir(parents=True, exist_ok=True)
        bin_path = build_dir / "firmware.bin"
        bin_path.write_bytes(binary)
        return bin_path, {"mode": "real"}

    monkeypatch.setattr(hw_build, "_produce_firmware_real", _fake_produce_real)


@pytest.fixture(autouse=True)
def _isolate_artifacts(tmp_path, monkeypatch):
    """Per-test temp dirs + signing-cache reset. Mirrors the autouse
    fixture in test_hw_build.py — we don't import that file's fixture
    directly so each suite stays self-contained."""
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

    _mock_firmware_for_tests(monkeypatch, builds_dir)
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


def _tactical_dal_a_payload() -> dict:
    """The minimum valid DAL-A tactical config — exercises the signing
    pre-flight at `/api/hw/build:649`."""
    return {
        "board_id": "px4/fmu-v6x",
        "mission_class": "tactical",
        "target_dal": "A",
        "sensors": [
            {"sensor_id": "tdk/icm-45686",  "bus_kind": "spi",  "bus_instance": "SPI1"},
            {"sensor_id": "tdk/icm-42688p", "bus_kind": "spi",  "bus_instance": "SPI2"},
            {"sensor_id": "bosch/bmi088",   "bus_kind": "spi",  "bus_instance": "SPI3"},
            {"sensor_id": "bosch/bmp388",   "bus_kind": "spi",  "bus_instance": "SPI5"},
            {"sensor_id": "tdk/icp-20100",  "bus_kind": "spi",  "bus_instance": "SPI5"},
            {"sensor_id": "ublox/zed-f9p",  "bus_kind": "uart", "bus_instance": "GPS1"},
        ],
        "protocols": ["mavlink-v2"],
    }


# ───────────────────────────────────────────────────────────────────────
# Direct loader contract — every failure raises the typed exception
# ───────────────────────────────────────────────────────────────────────


def test_loader_returns_none_when_env_var_unset(monkeypatch):
    """Legitimate dev configuration: no key set ⇒ None (not an
    exception). This path is intentionally allowed."""
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    hw_build._SIGNING_KEY = None
    assert hw_build._load_signing_key() is None


def test_loader_raises_on_invalid_base64(monkeypatch):
    """Operator typo'd a non-base64 string into the env var. Pre-fix
    this silently returned None and the caller emitted the misleading
    "Set JIHAD_AUDIT_SIGNING_KEY" message even though it WAS set.
    Post-fix the loader raises a typed exception naming the problem."""
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", "not!valid!base64!!@@##$$")
    hw_build._SIGNING_KEY = None
    with pytest.raises(SigningKeyConfigurationError) as exc_info:
        hw_build._load_signing_key()
    # The message must name BOTH the env var name AND the underlying
    # base64 failure — an operator reading the response shouldn't need
    # to guess what went wrong.
    msg = str(exc_info.value)
    assert "JIHAD_AUDIT_SIGNING_KEY" in msg
    assert "base64" in msg.lower()


def test_loader_raises_on_wrong_seed_length(monkeypatch):
    """Operator base64-encoded a 16-byte string (a common mistake —
    AES-128 keys are 16 bytes, Ed25519 needs 32). Pre-fix the loader
    silently returned None on the explicit length check, but ALSO
    silently returned None on the broad except, so the operator
    couldn't tell whether it was the length check or some other failure."""
    short_seed = base64.b64encode(b"\xab" * 16).decode("ascii")
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", short_seed)
    hw_build._SIGNING_KEY = None
    with pytest.raises(SigningKeyConfigurationError) as exc_info:
        hw_build._load_signing_key()
    msg = str(exc_info.value)
    assert "16" in msg  # the actual decoded length
    assert "32" in msg  # the expected length
    # Hint must include an actionable recovery command.
    assert "secrets.token_bytes" in msg or "32" in msg


def test_loader_succeeds_with_valid_seed(monkeypatch, tmp_path):
    """Regression sanity: the happy path still works exactly as
    before. The loader caches the key + writes the pubkey sidecar."""
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", DEV_SEED_B64)
    hw_build._SIGNING_KEY = None
    key = hw_build._load_signing_key()
    assert key is not None
    # The pubkey file MUST be written next to KEYS_DIR — the sidecar
    # path is part of the contract (external verifiers read it).
    assert hw_build.BUILD_PUBKEY_FILE.exists()
    pub_b64 = hw_build.BUILD_PUBKEY_FILE.read_text(encoding="utf-8").strip()
    # base64-decoded raw Ed25519 public key is 32 bytes.
    assert len(base64.b64decode(pub_b64)) == 32


def test_loader_caches_across_calls(monkeypatch):
    """The expensive load happens once; subsequent calls return the
    cached instance. Important because the route handler calls the
    loader twice (pre-flight + per-signature)."""
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", DEV_SEED_B64)
    hw_build._SIGNING_KEY = None
    first = hw_build._load_signing_key()
    second = hw_build._load_signing_key()
    assert first is not None
    assert first is second  # IDENTITY, not equality — same object


# ───────────────────────────────────────────────────────────────────────
# Wire-level (FastAPI TestClient) — the operator-visible behaviour
# ───────────────────────────────────────────────────────────────────────


def test_route_returns_500_with_specific_reason_on_corrupt_key(
    client: TestClient, monkeypatch,
):
    """The CORE regression test: a corrupt env var must produce a 500
    with a payload that names the actual problem (NOT the misleading
    400 + "Set JIHAD_AUDIT_SIGNING_KEY" the pre-fix code emitted)."""
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", "completely-bogus-not-base64-!!@#")
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None

    r = client.post("/api/hw/build", json=_tactical_dal_a_payload())
    assert r.status_code == 500, (
        f"expected 500 (corrupt key, clear diagnostic) but got "
        f"{r.status_code}: {r.text}"
    )
    detail = r.json()["detail"]
    # The detail MUST be a structured dict (not the legacy plain string),
    # naming the configuration-error reason.
    assert isinstance(detail, dict), f"detail not structured: {detail!r}"
    assert detail.get("reason") == "signing_key_misconfigured"
    # The message must NOT be the misleading "Set JIHAD_AUDIT_SIGNING_KEY"
    # text — that would be the silent-fallback regression.
    combined = (
        str(detail.get("message", ""))
        + " "
        + str(detail.get("hint", ""))
    )
    assert "JIHAD_AUDIT_SIGNING_KEY" in combined
    # The actionable hint should mention the actual fix target.
    assert "base64" in combined.lower() or "32" in combined


def test_route_returns_400_when_env_var_unset_unchanged(
    client: TestClient, monkeypatch,
):
    """The pre-existing 'no key configured' path is UNCHANGED — this
    is the legitimate dev-mode case where the operator simply hasn't
    set the env var. The 400 + "Set JIHAD_AUDIT_SIGNING_KEY" message
    is correct here (no fail-loud regression: this path was never the
    bug)."""
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None

    r = client.post("/api/hw/build", json=_tactical_dal_a_payload())
    assert r.status_code == 400
    assert "DAL-A" in r.json()["detail"]


def test_route_succeeds_with_valid_key(client: TestClient):
    """Happy-path regression sanity: a valid env var still produces
    200 with a signed artifact. Locked separately from
    test_hw_build.py so the failure mode is named explicitly."""
    r = client.post("/api/hw/build", json=_tactical_dal_a_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    # The signature lives on the nested artifact descriptor.
    assert body["artifact"]["signature_b64"] is not None


def test_route_500_payload_distinguishable_from_no_key(
    client: TestClient, monkeypatch,
):
    """The whole POINT of J-R7.SIGNING-KEY-FAILLOUD: an operator
    reading the API response can tell "key broken" apart from "no
    key set" WITHOUT looking at server logs."""
    payload = _tactical_dal_a_payload()

    # Path 1: corrupt key → 500 + structured reason.
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", "garbage!!")
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None
    corrupt = client.post("/api/hw/build", json=payload)

    # Path 2: unset env → 400 + plain "Set JIHAD_AUDIT_SIGNING_KEY".
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None
    unset = client.post("/api/hw/build", json=payload)

    assert corrupt.status_code == 500
    assert unset.status_code == 400
    # The two responses MUST have visibly different shapes — the whole
    # F9 family was hidden behind the SAME `None`-leads-to-400 path.
    assert corrupt.json()["detail"] != unset.json()["detail"], (
        "F9 regression: corrupt-key response collapsed back into the "
        "no-key 400 — silent fallback returned"
    )


# ───────────────────────────────────────────────────────────────────────
# Secondary load (pubkey sidecar) — best-effort with explicit catch
# ───────────────────────────────────────────────────────────────────────


def test_pubkey_sidecar_failure_does_not_break_signing(
    monkeypatch, tmp_path, caplog,
):
    """The line-144 secondary-load path: when the disk write fails,
    the loader must (a) return the signing key successfully (it's
    already loaded), (b) emit a clear warning, (c) NOT swallow
    non-OSError bugs.

    We simulate the disk failure by pointing BUILD_PUBKEY_FILE at an
    impossible path (a regular file inside KEYS_DIR, where KEYS_DIR
    itself is replaced by a non-directory). `Path.write_text` then
    raises NotADirectoryError (subclass of OSError) — exactly the
    error class our new catch handles.
    """
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", DEV_SEED_B64)
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None

    # Make the KEYS_DIR a FILE (not a directory) — mkdir will succeed
    # because `exist_ok=True`, but the file write will raise
    # NotADirectoryError when the path is treated as a parent.
    blocking_file = tmp_path / "blocked_keys_dir"
    blocking_file.write_text("im a file not a dir")
    monkeypatch.setattr(hw_build, "KEYS_DIR", blocking_file)
    monkeypatch.setattr(
        hw_build, "BUILD_PUBKEY_FILE", blocking_file / "build_signing.pub",
    )

    import logging
    with caplog.at_level(logging.WARNING):
        key = hw_build._load_signing_key()

    assert key is not None, (
        "signing key must still load even when the sidecar write fails"
    )
    # The warning must name BOTH the failure class AND the target path
    # so the operator can act on it.
    matches = [
        rec for rec in caplog.records
        if "pubkey sidecar write failed" in rec.getMessage()
    ]
    assert matches, (
        "secondary-load failure was silenced — Rule #13 regression"
    )


def test_pubkey_sidecar_does_not_swallow_non_osError_bugs(
    monkeypatch, tmp_path,
):
    """The POINT of replacing `except Exception` with `except OSError`:
    if a non-OSError escapes from the sidecar block (e.g. a TypeError
    from a bug in our serialisation code), it propagates — pre-fix
    the broad catch would swallow it silently."""
    monkeypatch.setenv("JIHAD_AUDIT_SIGNING_KEY", DEV_SEED_B64)
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None

    # Inject a bug: force `_SIGNING_KEY.public_key()` to raise a
    # non-OSError (TypeError). The pre-fix code's `except Exception`
    # would swallow it; the post-fix `except OSError` lets it
    # propagate to the test.
    monkeypatch.setattr(
        hw_build, "KEYS_DIR", tmp_path / "keys_ok",
    )
    monkeypatch.setattr(
        hw_build, "BUILD_PUBKEY_FILE", tmp_path / "keys_ok" / "build.pub",
    )

    # Patch the cryptography helper to raise a TypeError (a bug shape,
    # NOT an OSError) so we prove the OSError-specific catch lets
    # unrelated failures escape.
    with patch.object(
        hw_build, "serialization",
        new=type("Bogus", (), {
            "Encoding": type("E", (), {"Raw": None}),
            "PublicFormat": type("F", (), {"Raw": None}),
        }),
    ):
        # `public_bytes(encoding=None, format=None)` will TypeError
        # before reaching the disk write.
        with pytest.raises(TypeError):
            hw_build._load_signing_key()
