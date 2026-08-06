"""Rule #13 + Rule #36 — synthetic-probe signing gate must fail CLOSED.

Founding context (J-CERT-SYNPROBE-FAILLOUD, 2026-06-29)
-------------------------------------------------------

``cert_pack._find_synthetic_hardware_probes()`` is the Rule #36 gate that
refuses to *sign* a certification pack when any Stage-6 hardware probe was
resolved with ``source=synthetic`` (fake/dev data). Its only caller treats
an EMPTY return as "clean → safe to sign". The pre-fix helper did::

        try:
            from . import audit as _audit
            entries = _audit.entries()        # ← audit has NO `entries()`
        except Exception:
            return []                         # ← fail-OPEN: read fault == clean

Two compounding defects (Rule #15 root-cause):

  1. ``audit.entries`` does not exist → every call raised ``AttributeError``
     → swallowed → the gate was permanently DEAD (never scanned anything).
  2. Even a transient audit-chain read fault (corruption / disk / lock)
     was swallowed into ``[]``, which the caller reads as "no synthetic
     probes → sign it". A DAL-A signing gate that cannot read the evidence
     it is supposed to vet must BLOCK, not pass (Rule #13 fail-loud).

The fix walks the real ``stageId="hardware"`` rows via the canonical
internal reader ``audit.iter_entries_by_stage`` and re-raises any read
failure as ``HTTPException(503)`` so the sign endpoint refuses, loudly.

These tests pin the contract: read failure → raises (never ``[]``),
synthetic present → non-empty (caller 422-blocks), clean → ``[]`` (allowed).
The headline regression is ``test_audit_corruption_fails_closed_503`` —
if the helper ever returns ``[]`` on a read error again, the gate is
fail-open and that test goes red.

@req Rule #13 (Fail-Loud), Rule #36 (Output Provenance), Rule #29 essential
     test #6 (fault-injection), Rule #59 (test-the-tester).
"""
from __future__ import annotations

import base64
import os
import tempfile
import types
from pathlib import Path

import pytest

# Pin signing key + users + cert-pack dir BEFORE app modules import, so the
# env-driven singletons (audit signing key, auth user table) pick them up —
# mirrors test_cert_pack_endpoint.py.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(b"\x00" * 32).decode("ascii"),
)
os.environ["JIHAD_USERS"] = (
    "eng:passe:engineer|viewer,"
    "viewer1:passv:viewer,"
    "apv:passa:approver|engineer|viewer"
)
_TMP_DIR = Path(tempfile.mkdtemp(prefix="jihad_certpack_synprobe_test_"))
os.environ["JIHAD_CERT_PACK_DIR"] = str(_TMP_DIR)

from fastapi import HTTPException  # noqa: E402

from m13_py.server import audit, auth, cert_pack  # noqa: E402
from m13_py.server.audit import AuditChainCorruptError  # noqa: E402

# The full app pulls the FastAPI router graph (and, in some builds, the
# pybind sim module). Guard the import so the helper-level fail-loud tests
# stay runnable even where the app cannot be constructed.
try:
    from fastapi.testclient import TestClient  # noqa: E402
    from m13_py.server.app import create_app  # noqa: E402

    _APP_AVAILABLE = True
    _APP_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - environment-dependent
    _APP_AVAILABLE = False
    _APP_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

_needs_app = pytest.mark.skipif(
    not _APP_AVAILABLE,
    reason=f"create_app unavailable: {_APP_IMPORT_ERROR}",
)


def _probe_row(summary: str, notes: str, counter: int) -> types.SimpleNamespace:
    """Stub the subset of ``AuditEntry`` the helper reads via ``getattr``
    (``summary`` / ``notes`` / ``counter``) — no pybind, no real chain."""
    return types.SimpleNamespace(summary=summary, notes=notes, counter=counter)


# ---------------------------------------------------------------------------
# Direct helper contract (always runnable — no app / pybind needed)
# ---------------------------------------------------------------------------
def test_clean_chain_returns_empty_allows_sign(monkeypatch) -> None:
    """Real hardware probes only → no synthetic → ``[]`` → sign allowed."""
    monkeypatch.setattr(
        audit,
        "iter_entries_by_stage",
        lambda stage: [
            _probe_row("hw.calibrate.imu: PASS", "duration=4.5s source=hardware", 91),
            _probe_row("hw.power: V=12V cap=98%", "source=hardware", 92),
        ],
    )
    assert cert_pack._find_synthetic_hardware_probes() == []


def test_synthetic_probe_detected_blocks_sign(monkeypatch) -> None:
    """A ``source=synthetic`` hardware probe is detected → non-empty list,
    which the caller turns into a 422 block. Also pins that the gate now
    matches the real ``hw.*`` rows (the pre-fix ``and "hardware" in
    combined`` clause never did)."""
    monkeypatch.setattr(
        audit,
        "iter_entries_by_stage",
        lambda stage: [
            _probe_row("hw.actuator.sweep: max_err=0.3deg", "amplitude=5deg source=synthetic", 93),
            _probe_row("hw.power: V=12V", "source=hardware", 94),
        ],
    )
    probes = cert_pack._find_synthetic_hardware_probes()
    assert len(probes) == 1
    assert "source=synthetic" in probes[0]
    assert "actuator" in probes[0]
    assert "#93" in probes[0]


def test_multiple_synthetic_probes_all_reported(monkeypatch) -> None:
    """Every synthetic Stage-6 row surfaces so the operator sees the full
    set to re-probe (not just the first)."""
    monkeypatch.setattr(
        audit,
        "iter_entries_by_stage",
        lambda stage: [
            _probe_row("hw.power: V=12V", "source=synthetic", 95),
            _probe_row("hw.comms: rssi=-60dBm", "source=synthetic", 96),
            _probe_row("hw.wiring: 8/8 OK", "board=x source=hardware", 97),
        ],
    )
    probes = cert_pack._find_synthetic_hardware_probes()
    assert len(probes) == 2
    assert any("power" in p for p in probes)
    assert any("comms" in p for p in probes)


def test_audit_corruption_fails_closed_503(monkeypatch) -> None:
    """HEADLINE REGRESSION: a corrupt/unreadable audit chain must BLOCK the
    sign, not silently return ``[]`` (= clean = allowed). The helper raises
    HTTPException(503); it must NEVER return a list on a read failure."""
    def boom(stage):
        raise AuditChainCorruptError("row audit-000093: entryHash drift")

    monkeypatch.setattr(audit, "iter_entries_by_stage", boom)

    with pytest.raises(HTTPException) as ei:
        cert_pack._find_synthetic_hardware_probes()
    assert ei.value.status_code == 503
    detail = ei.value.detail
    assert isinstance(detail, dict)
    assert "Rule #13" in detail["rule"] and "Rule #36" in detail["rule"]
    assert "AuditChainCorruptError" in detail["reason"]


def test_generic_audit_read_failure_fails_closed_503(monkeypatch) -> None:
    """ANY read fault (sqlite lock, disk error, …) — not just corruption —
    fails closed. We don't get to assume the failure mode; an unreadable
    chain is "cannot determine → refuse"."""
    def locked(stage):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(audit, "iter_entries_by_stage", locked)

    with pytest.raises(HTTPException) as ei:
        cert_pack._find_synthetic_hardware_probes()
    assert ei.value.status_code == 503
    assert "audit_read_failed" in ei.value.detail["reason"]


def test_read_failure_never_returns_clean_empty(monkeypatch) -> None:
    """Belt-and-suspenders pin on the exact fail-open shape: on a read
    error the helper must RAISE — it must not produce the ``[]`` the caller
    reads as 'safe to sign'."""
    monkeypatch.setattr(
        audit,
        "iter_entries_by_stage",
        lambda stage: (_ for _ in ()).throw(OSError("I/O error reading audit_chain.db")),
    )
    try:
        result = cert_pack._find_synthetic_hardware_probes()
    except HTTPException:
        result = "RAISED"
    assert result == "RAISED", (
        "fail-OPEN regression: read error fell through to a value the "
        f"caller treats as clean (got {result!r})"
    )


# ---------------------------------------------------------------------------
# Sign endpoint surfaces the block (not a pass) — end-to-end gate proof
# ---------------------------------------------------------------------------
def _reset_state() -> None:
    os.environ["JIHAD_USERS"] = (
        "eng:passe:engineer|viewer,"
        "viewer1:passv:viewer,"
        "apv:passa:approver|engineer|viewer"
    )
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()


def _login(client, user: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@_needs_app
def test_sign_endpoint_returns_503_when_audit_unreadable(monkeypatch) -> None:
    """The fail-closed block propagates all the way to the operator: a
    signed-generate request whose audit chain cannot be read returns 503
    with the Rule #13/#36 envelope — the gate fires BEFORE any bundle is
    built, so no half-written artifact escapes."""
    _reset_state()
    assert audit.signing_available(), "signing key must be configured for this test"

    def boom(stage):
        raise AuditChainCorruptError("row audit-000099: prevHash mismatch")

    monkeypatch.setattr(audit, "iter_entries_by_stage", boom)

    client = TestClient(create_app())
    tok = _login(client, "eng", "passe")
    r = client.post(
        "/api/cert_pack/generate",
        json={"project": "qabthah1", "sign": True},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r.status_code == 503, r.text
    detail = r.json()["detail"]
    # Distinguish the fail-closed 503 from the "signing key missing" 503
    # (which carries a plain-string detail).
    assert isinstance(detail, dict), detail
    assert "Rule #13" in detail["rule"]


@_needs_app
def test_sign_endpoint_returns_422_when_synthetic_probe_present(monkeypatch) -> None:
    """Positive path: a real synthetic probe in the chain → 422 block with
    the offending probes listed for the operator."""
    _reset_state()
    assert audit.signing_available()

    monkeypatch.setattr(
        audit,
        "iter_entries_by_stage",
        lambda stage: [
            _probe_row("hw.calibrate.imu: PASS", "duration=4.5s source=synthetic", 100),
        ],
    )

    client = TestClient(create_app())
    tok = _login(client, "eng", "passe")
    r = client.post(
        "/api/cert_pack/generate",
        json={"project": "qabthah1", "sign": True},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["synthetic_probes"], detail
    assert any("source=synthetic" in p for p in detail["synthetic_probes"])
