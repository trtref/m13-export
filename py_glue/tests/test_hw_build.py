#!/usr/bin/env python3
"""JIHAD — Hardware build orchestrator tests (Sprint 3 Part C).

Exercises the audit + signing pipeline behind `POST /api/hw/build`:

* Happy path: validate → audit row → stub firmware → signature → URL
* Audit chain integrity: prev_hash ↔ entry_hash linkage
* Validation rejection: 400 + NO audit row written (SR-HW-BUILD-001)
* DAL-A guard: rejected when no signing key (SR-HW-BUILD-002)
* Signature verification: artifact .sig verifies against build_signing.pub
* Artifact download endpoints (firmware.bin + firmware.bin.sig)
* Build history listing

@req SR-HW-BUILD-001, SR-HW-BUILD-002
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
pytest.importorskip("cryptography")
from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: E402
    Ed25519PublicKey,
)
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server.hw_catalog import _clear_caches  # noqa: E402
from m13_py.server.hw_compatibility import (  # noqa: E402
    SensorAssignment,
)
from m13_py.server import hw_build  # noqa: E402


# Use a deterministic seed so signature tests are reproducible.
DEV_SEED_B64 = base64.b64encode(b"\x01" * 32).decode("ascii")


def _mock_firmware_for_tests(monkeypatch, builds_dir):
    """Patch the real cross-compile at TEST level (not production).

    Production code has zero stubs — this helper makes the /api/hw/build
    endpoint produce deterministic test bytes without arm-none-eabi-gcc.
    """
    def _fake_produce_real(
        audit_id,
        req,
        schema_pins,
        *,
        hardware_config_source=None,
    ):
        assert hardware_config_source is None
        payload = {
            "test": True,
            "stub": True,
            "audit_id": audit_id,
            "board_id": req.board_id,
        }
        import json as _json
        binary = _json.dumps(payload, sort_keys=True).encode()
        build_dir = builds_dir / audit_id
        build_dir.mkdir(parents=True, exist_ok=True)
        bin_path = build_dir / "firmware.bin"
        bin_path.write_bytes(binary)
        return bin_path, {"mode": "real"}

    monkeypatch.setattr(hw_build, "_produce_firmware_real", _fake_produce_real)


@pytest.fixture(autouse=True)
def _isolate_artifacts(tmp_path, monkeypatch):
    """Each test runs in a fresh tmp dir for audit + builds + keys.

    Also resets the in-process signing key cache so tests that swap
    JIHAD_AUDIT_SIGNING_KEY pick up the new value.
    """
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

    # Reset cached signing key so each test reloads the env var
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


# ─────────────────────── Helpers ─────────────────────────

def _hobby_payload() -> dict:
    """A minimum valid hobby config — clears /api/hw/validate."""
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


def _bad_payload() -> dict:
    """A config that fails validation (unknown sensor)."""
    p = _hobby_payload()
    p["sensors"].append(
        {"sensor_id": "ghost/nope", "bus_kind": "spi", "bus_instance": "SPI2"}
    )
    return p


# ─────────────────────── Happy path ─────────────────────────

def test_build_happy_path_returns_artifact(client: TestClient):
    r = client.post("/api/hw/build", json=_hobby_payload())
    assert r.status_code == 200, r.text
    body = r.json()

    assert "audit_id" in body
    assert len(body["audit_id"]) == 36  # uuid4
    assert body["prev_hash"] == "0" * 64  # genesis row
    assert len(body["entry_hash"]) == 64  # SHA-256 hex
    assert body["actor"] == "system"     # no auth in TestClient default
    assert body["requires_launch_authority"] is False

    artifact = body["artifact"]
    assert artifact["filename"] == "firmware.bin"
    assert len(artifact["sha256"]) == 64
    assert artifact["size_bytes"] > 0
    assert artifact["url"].startswith("/api/hw/builds/")
    assert artifact["url"].endswith("/firmware.bin")
    assert artifact["signature_b64"] is not None  # signing key set


def test_build_writes_audit_row(client: TestClient):
    r = client.post("/api/hw/build", json=_hobby_payload())
    assert r.status_code == 200
    audit_id = r.json()["audit_id"]

    assert hw_build.AUDIT_FILE.is_file()
    rows = [
        json.loads(line)
        for line in hw_build.AUDIT_FILE.read_text("utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row["audit_id"] == audit_id
    assert row["board_id"] == "px4/fmu-v6x"
    assert row["sensor_ids"] == ["tdk/icm-45686", "bosch/bmp388"]
    assert row["mission_class"] == "hobby"
    assert row["target_dal"] == "C"
    assert "schema_pins" in row
    assert "operator_signature" in row
    assert row["operator_signature"] is not None
    assert "validation_summary" in row


def test_build_persists_stub_binary(client: TestClient):
    r = client.post("/api/hw/build", json=_hobby_payload())
    assert r.status_code == 200
    audit_id = r.json()["audit_id"]

    bin_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin"
    assert bin_path.is_file()
    sig_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin.sig"
    assert sig_path.is_file()

    # Stub binary is canonical JSON of the build request
    body = json.loads(bin_path.read_text("utf-8"))
    assert body["stub"] is True
    assert body["audit_id"] == audit_id
    assert body["board_id"] == "px4/fmu-v6x"


# ─────────────────────── Audit chain integrity ───────────────

def test_audit_chain_links_via_prev_hash(client: TestClient):
    r1 = client.post("/api/hw/build", json=_hobby_payload())
    assert r1.status_code == 200
    h1 = r1.json()["entry_hash"]

    r2 = client.post("/api/hw/build", json=_hobby_payload())
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["prev_hash"] == h1
    assert body2["entry_hash"] != h1  # rows differ by audit_id + timestamp


def test_audit_chain_three_rows_form_a_chain(client: TestClient):
    hashes = []
    for _ in range(3):
        r = client.post("/api/hw/build", json=_hobby_payload())
        assert r.status_code == 200
        hashes.append((r.json()["prev_hash"], r.json()["entry_hash"]))

    # Genesis → row 0
    assert hashes[0][0] == "0" * 64
    # Row N's prev_hash == row N-1's entry_hash
    assert hashes[1][0] == hashes[0][1]
    assert hashes[2][0] == hashes[1][1]


# ─────────────────────── Validation rejection ────────────────

def test_invalid_config_rejected_400(client: TestClient):
    """Per SR-HW-BUILD-001: validation failure → 400 + structured detail."""
    r = client.post("/api/hw/build", json=_bad_payload())
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["reason"] == "validation-failed"
    assert any(v["code"] == "unknown-sensor" for v in detail["violations"])


def test_validation_failure_does_not_write_audit_row(client: TestClient):
    """Per SR-HW-BUILD-001: rejection MUST NOT write an audit row."""
    r = client.post("/api/hw/build", json=_bad_payload())
    assert r.status_code == 400
    # JSONL file may not exist OR exist but be empty
    if hw_build.AUDIT_FILE.is_file():
        rows = [
            line for line in
            hw_build.AUDIT_FILE.read_text("utf-8").splitlines()
            if line.strip()
        ]
        assert rows == []


# ─────────────────────── DAL-A guard ───────────────────────

def test_dal_a_requires_signing_key(client: TestClient, monkeypatch):
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    hw_build._SIGNING_KEY = None
    hw_build._PUBLIC_KEY_B64 = None

    payload = _hobby_payload()
    payload["target_dal"] = "A"
    payload["mission_class"] = "tactical"
    # Tactical needs 3 IMU + 2 baro + 1 GPS to clear the redundancy gate
    payload["sensors"] = [
        {"sensor_id": "tdk/icm-45686",  "bus_kind": "spi",  "bus_instance": "SPI1"},
        {"sensor_id": "tdk/icm-42688p", "bus_kind": "spi",  "bus_instance": "SPI2"},
        {"sensor_id": "bosch/bmi088",   "bus_kind": "spi",  "bus_instance": "SPI3"},
        {"sensor_id": "bosch/bmp388",   "bus_kind": "spi",  "bus_instance": "SPI5"},
        {"sensor_id": "tdk/icp-20100",  "bus_kind": "spi",  "bus_instance": "SPI5"},
        {"sensor_id": "ublox/zed-f9p",  "bus_kind": "uart", "bus_instance": "GPS1"},
    ]

    r = client.post("/api/hw/build", json=payload)
    assert r.status_code == 400
    assert "DAL-A" in r.json()["detail"]


def test_dal_a_with_signing_key_sets_launch_authority_flag(client: TestClient):
    """DAL-A build sets requires_launch_authority=True."""
    payload = _hobby_payload()
    payload["target_dal"] = "A"
    payload["mission_class"] = "tactical"
    payload["sensors"] = [
        {"sensor_id": "tdk/icm-45686",  "bus_kind": "spi",  "bus_instance": "SPI1"},
        {"sensor_id": "tdk/icm-42688p", "bus_kind": "spi",  "bus_instance": "SPI2"},
        {"sensor_id": "bosch/bmi088",   "bus_kind": "spi",  "bus_instance": "SPI3"},
        {"sensor_id": "bosch/bmp388",   "bus_kind": "spi",  "bus_instance": "SPI5"},
        {"sensor_id": "tdk/icp-20100",  "bus_kind": "spi",  "bus_instance": "SPI5"},
        {"sensor_id": "ublox/zed-f9p",  "bus_kind": "uart", "bus_instance": "GPS1"},
    ]
    r = client.post("/api/hw/build", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["requires_launch_authority"] is True
    assert body["artifact"]["signature_b64"] is not None


# ─────────────────────── Signature verification ───────────────

def test_artifact_signature_verifies_against_published_pubkey(
    client: TestClient,
):
    """The .sig blob must verify against build_signing.pub."""
    r = client.post("/api/hw/build", json=_hobby_payload())
    assert r.status_code == 200
    body = r.json()
    audit_id = body["audit_id"]

    # Public key was persisted to data/keys/build_signing.pub on first build
    assert hw_build.BUILD_PUBKEY_FILE.is_file()
    pub_b64 = hw_build.BUILD_PUBKEY_FILE.read_text("utf-8").strip()
    pub_bytes = base64.b64decode(pub_b64)
    pub = Ed25519PublicKey.from_public_bytes(pub_bytes)

    sig_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin.sig"
    sig_blob = json.loads(sig_path.read_text("utf-8"))

    bin_path = hw_build.BUILDS_DIR / audit_id / "firmware.bin"
    binary = bin_path.read_bytes()
    binary_sha = hashlib.sha256(binary).hexdigest()
    assert binary_sha == sig_blob["binary_sha256"]

    # Reconstruct the signed payload exactly as the server did
    schema_pins_canonical = json.dumps(
        sig_blob["schema_pins"],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    payload = (
        binary_sha.encode("ascii")
        + b"|" + audit_id.encode("ascii")
        + b"|" + schema_pins_canonical
    )
    sig = base64.b64decode(sig_blob["signature_b64"])
    pub.verify(sig, payload)  # raises on mismatch


def test_audit_row_signature_verifies(client: TestClient):
    """The operator_signature on each audit row must verify against
    build_signing.pub."""
    r = client.post("/api/hw/build", json=_hobby_payload())
    assert r.status_code == 200

    rows = [
        json.loads(line)
        for line in hw_build.AUDIT_FILE.read_text("utf-8").splitlines()
        if line.strip()
    ]
    row = rows[0]

    pub_bytes = base64.b64decode(hw_build.BUILD_PUBKEY_FILE.read_text().strip())
    pub = Ed25519PublicKey.from_public_bytes(pub_bytes)

    # Reconstruct the canonical payload (pre-signing): all keys EXCEPT
    # operator_signature + entry_hash
    canon = {k: v for k, v in row.items()
             if k not in ("operator_signature", "entry_hash")}
    payload = json.dumps(canon, sort_keys=True, separators=(",", ":"),
                          ).encode("utf-8")
    sig = base64.b64decode(row["operator_signature"])
    pub.verify(sig, payload)  # raises on mismatch


# ─────────────────────── Artifact download ────────────────────

def test_download_artifact_endpoint(client: TestClient):
    r = client.post("/api/hw/build", json=_hobby_payload())
    audit_id = r.json()["audit_id"]

    r2 = client.get(f"/api/hw/builds/{audit_id}/firmware.bin")
    assert r2.status_code == 200
    assert r2.headers["content-type"] == "application/octet-stream"
    assert len(r2.content) > 0


def test_download_signature_endpoint(client: TestClient):
    r = client.post("/api/hw/build", json=_hobby_payload())
    audit_id = r.json()["audit_id"]

    r2 = client.get(f"/api/hw/builds/{audit_id}/firmware.bin.sig")
    assert r2.status_code == 200
    sig_blob = r2.json()
    assert "audit_id" in sig_blob
    assert sig_blob["audit_id"] == audit_id


def test_download_unknown_artifact_404(client: TestClient):
    r = client.get(
        "/api/hw/builds/00000000-0000-0000-0000-000000000000/firmware.bin"
    )
    assert r.status_code == 404


def test_download_unknown_signature_404(client: TestClient):
    r = client.get(
        "/api/hw/builds/00000000-0000-0000-0000-000000000000/firmware.bin.sig"
    )
    assert r.status_code == 404


# ─────────────────────── Build history listing ────────────────

def test_list_builds_returns_audit_rows(client: TestClient):
    """`GET /api/hw/builds` returns the audit-chain JSONL contents."""
    for _ in range(3):
        r = client.post("/api/hw/build", json=_hobby_payload())
        assert r.status_code == 200

    r = client.get("/api/hw/builds")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 3
    # Rows are ordered chronologically — last row is the most recent
    assert rows[0]["prev_hash"] == "0" * 64
    assert rows[1]["prev_hash"] == rows[0]["entry_hash"]
    assert rows[2]["prev_hash"] == rows[1]["entry_hash"]


def test_list_builds_empty_when_no_builds(client: TestClient):
    r = client.get("/api/hw/builds")
    assert r.status_code == 200
    assert r.json() == []


# ─────────────────────── Pydantic edge cases ──────────────────

def test_build_rejects_invalid_target_dal(client: TestClient):
    p = _hobby_payload()
    p["target_dal"] = "Z"
    r = client.post("/api/hw/build", json=p)
    assert r.status_code == 422  # Pydantic regex


def test_build_accepts_optional_notes(client: TestClient):
    p = _hobby_payload()
    p["notes"] = "test build for Sprint-3 audit chain"
    r = client.post("/api/hw/build", json=p)
    assert r.status_code == 200

    rows = [
        json.loads(line)
        for line in hw_build.AUDIT_FILE.read_text("utf-8").splitlines()
        if line.strip()
    ]
    assert rows[0]["notes"] == "test build for Sprint-3 audit chain"


# ─────────────────────── Sprint 5: derivative boards ──────────────
#
# Every catalog board (1 Pixhawk 6X + 4 derivatives) must produce a
# valid signed firmware artifact for a hobby config. Adding a 6th
# board to boards.yaml MUST NOT require code changes here.
#
# @req SR-HW-CAT-001 + SR-HW-BUILD-001/002

ALL_BOARDS = [
    "px4/fmu-v6x",
    "px4/fmu-v6c",
    "px4/fmu-v6x-rt",
    "cuav/x7-plus",
    "ark/fmu-v6x",
    "micoair/h743",   # v1.16 dual-board policy — SECONDARY flight target
]


@pytest.mark.parametrize("board_id", ALL_BOARDS)
def test_build_works_for_every_catalog_board(
    client: TestClient, board_id: str
):
    """Each catalog board produces a signed artifact under the same
    hobby payload + audit chain mechanics."""
    payload = {
        "board_id": board_id,
        "mission_class": "hobby",
        "target_dal": "C",
        "sensors": [
            {"sensor_id": "tdk/icm-45686", "bus_kind": "spi", "bus_instance": "SPI1"},
            {"sensor_id": "bosch/bmp388",  "bus_kind": "spi", "bus_instance": "SPI2"},
        ],
        "protocols": ["mavlink-v2"],
    }
    r = client.post("/api/hw/build", json=payload)
    assert r.status_code == 200, (
        f"Board '{board_id}' build failed: {r.text}"
    )
    body = r.json()
    assert body["audit_id"]
    assert body["artifact"]["signature_b64"] is not None
    # The stub binary embeds the requested board_id — sanity-check it.
    bin_path = hw_build.BUILDS_DIR / body["audit_id"] / "firmware.bin"
    binary = json.loads(bin_path.read_text("utf-8"))
    assert binary["board_id"] == board_id
