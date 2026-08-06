"""J-AUH Phase 5 — signing-mode aggregator + dashboard endpoint.

The Compliance Dashboard exposes a 3-bucket signing-mode timeline so the
operator can spot calibration records that were signed by anything other
than the post-Phase-4 server path.

Buckets:
  * green  — ``server_ed25519`` (the only path reachable after J-AUH Phase 4
             removed the client-supplied ``signatureHex`` field).
  * yellow — ``ed25519_provided_via_upload`` (the deferred
             ``/upload-presigned`` air-gapped path; needs fingerprint
             allow-list approval, which Phase 5 visualises).
  * red    — ``ed25519_provided`` and ``none`` (legacy / pre-provisioning
             modes that should not appear in current traffic — surfaced so
             the operator can reconcile them).

This file drives the aggregator BOTH directly (with handcrafted entries)
AND through the FastAPI route (with real ``_audit_cal_flash`` writes), so
a regression in either layer fails honestly.

@req J-AUH Phase 5 (HARDWARE_STAGE6_AUDIT §53 compliance widget)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_SRC = "alice:alpass:engineer|operator|flight_director|approver|viewer"
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_SRC)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.compliance import (  # noqa: E402
    _SIGNING_MODE_CATEGORIES,
    _signing_mode_from_notes,
    _signing_mode_summary_from_entries,
)


# ---------------------------------------------------------------------------
# 1. Notes-string parser — covers the J-AUH Phase 3 prefix `ip=` precedent.
# ---------------------------------------------------------------------------


def test_signing_mode_from_notes_extracts_token_after_ip_prefix() -> None:
    notes = "ip=203.0.113.7 mode=ed25519 signature_mode=server_ed25519 key_fingerprint=abc"
    assert _signing_mode_from_notes(notes) == "server_ed25519"


def test_signing_mode_from_notes_handles_missing_token() -> None:
    assert _signing_mode_from_notes("ip=10.0.0.1 verdict=pass") is None


def test_signing_mode_from_notes_handles_empty_and_none() -> None:
    assert _signing_mode_from_notes(None) is None
    assert _signing_mode_from_notes("") is None


def test_signing_mode_from_notes_handles_provided_via_upload() -> None:
    assert _signing_mode_from_notes("signature_mode=ed25519_provided_via_upload key_fingerprint=xx") == "ed25519_provided_via_upload"


# ---------------------------------------------------------------------------
# 2. Aggregator bucket math — handcrafted entries.
# ---------------------------------------------------------------------------


class _StubEntry:
    """Minimal stand-in for `audit.AuditEntry` — only the fields the
    aggregator reads (id/ts/actor/pageNumber/summary/notes). Lets the
    bucket test run without a real FastAPI client."""

    def __init__(self, mode: str, *, actor: str = "alice", idx: int = 0) -> None:
        self.id = f"audit-{idx}"
        self.ts = f"2026-06-21T12:0{idx}:00Z"
        self.actor = actor
        self.pageNumber = "6.3"
        self.summary = "calibration.flash"
        self.notes = f"ip=203.0.113.{idx} signature_mode={mode} key_fingerprint=abc"


def test_aggregator_buckets_three_categories() -> None:
    entries = [
        _StubEntry("server_ed25519", idx=1),
        _StubEntry("server_ed25519", idx=2),
        _StubEntry("ed25519_provided_via_upload", idx=3),
        _StubEntry("ed25519_provided", idx=4),
        _StubEntry("none", idx=5),
    ]
    out = _signing_mode_summary_from_entries(entries)
    assert out["totals"] == {"green": 2, "yellow": 1, "red": 2}
    assert out["total_signed_rows"] == 5
    assert out["by_mode"]["server_ed25519"] == 2
    assert out["unknown_modes"] == []


def test_aggregator_unknown_mode_defaults_to_red_and_is_surfaced() -> None:
    entries = [_StubEntry("future_quantum_signer", idx=1)]
    out = _signing_mode_summary_from_entries(entries)
    assert out["totals"]["red"] == 1
    assert out["unknown_modes"] == ["future_quantum_signer"]


def test_aggregator_ignores_non_signing_rows() -> None:
    class _PlainEntry:
        id = "audit-x"
        ts = "2026-06-21T12:00:00Z"
        actor = "alice"
        pageNumber = "6.3"
        summary = "hw.probe"
        notes = "ip=10.0.0.1 source=hardware verdict=pass"

    out = _signing_mode_summary_from_entries([_PlainEntry()])
    assert out["totals"] == {"green": 0, "yellow": 0, "red": 0}
    assert out["total_signed_rows"] == 0
    assert out["timeline"] == []


def test_aggregator_timeline_is_newest_first() -> None:
    entries = [
        _StubEntry("server_ed25519", idx=1),
        _StubEntry("server_ed25519", idx=2),
        _StubEntry("server_ed25519", idx=3),
    ]
    out = _signing_mode_summary_from_entries(entries)
    ids = [e["audit_id"] for e in out["timeline"]]
    assert ids == ["audit-3", "audit-2", "audit-1"], (
        "timeline must be newest-first to match the rest of the audit UI"
    )


def test_legend_covers_every_documented_mode() -> None:
    # Locks the category map so a regression dropping a documented mode
    # surfaces as a test failure rather than silent re-bucketing.
    assert _SIGNING_MODE_CATEGORIES == {
        "server_ed25519":              "green",
        "ed25519_provided_via_upload": "yellow",
        "ed25519_provided":            "red",
        "none":                        "red",
    }


# ---------------------------------------------------------------------------
# 3. End-to-end: /api/compliance/signing_mode_summary + real audit writes.
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_SRC
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def test_endpoint_returns_empty_summary_with_no_rows(client: TestClient) -> None:
    out = client.get("/api/compliance/signing_mode_summary").json()
    assert out["totals"] == {"green": 0, "yellow": 0, "red": 0}
    assert out["timeline"] == []
    assert out["total_signed_rows"] == 0


def test_endpoint_reflects_audit_chain_writes(client: TestClient) -> None:
    audit.append_internal(
        actor="alice",
        stageId="calibration",
        pageNumber="6.3",
        action="approve",
        summary="calibration.flash",
        notes="ip=203.0.113.5 signature_mode=server_ed25519 key_fingerprint=xyz",
    )
    audit.append_internal(
        actor="bob",
        stageId="calibration",
        pageNumber="6.3",
        action="approve",
        summary="calibration.flash",
        notes="ip=198.51.100.9 signature_mode=ed25519_provided_via_upload key_fingerprint=def",
    )
    out = client.get("/api/compliance/signing_mode_summary").json()
    assert out["totals"] == {"green": 1, "yellow": 1, "red": 0}
    assert out["total_signed_rows"] == 2
    actors = {e["actor"] for e in out["timeline"]}
    assert actors == {"alice", "bob"}


def test_endpoint_does_not_require_auth(client: TestClient) -> None:
    # Mirrors the other /api/compliance/* read-only endpoints (e.g.
    # /aiaa_g077, /traceability). Read-only standards data has the same
    # public-shape policy — flipping this to a guarded surface would be
    # a Rule #84 inconsistency. Locking the contract here.
    r = client.get("/api/compliance/signing_mode_summary")
    assert r.status_code == 200, r.text
