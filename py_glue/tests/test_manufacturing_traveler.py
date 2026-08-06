"""J-R2.8.5 + J-R2.8.6 — Manufacturing traveler API contract tests.

The audit chain MUST be:
  * Genesis-rooted (prev_hash == "0"*64 only for the very first row of
    the global log).
  * Hash-chained (every row's entry_hash == sha256(canonical_json(content
    || prev_hash))).
  * Append-only (no edits, terminal states block further events).
  * Per-unit folded into a stable rollup state.

The tests below isolate every chain by redirecting the audit file to a
``tmp_path`` so the global log is never touched.

@req SR-MFG-001
@req SR-MFG-002
@req SR-MFG-003
@req SR-MFG-004
@req SR-MFG-005
@req SR-MFG-006
@req SR-MAN-001
@req SR-MAN-002
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import manufacturing_traveler as mt


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Fresh TestClient with the audit log redirected into tmp_path so
    parallel tests don't see each other's writes."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_file = audit_dir / "manufacturing_travelers.jsonl"
    monkeypatch.setattr(mt, "AUDIT_DIR", audit_dir)
    monkeypatch.setattr(mt, "AUDIT_FILE", audit_file)

    app = create_app()
    return TestClient(app)


def _serialize(client: TestClient, kind: str = "pixhawk_6x", **kwargs) -> Dict[str, Any]:
    body = {
        "unit_kind":       kind,
        "vendor_serial":   "HB-PX6X-VS-0001",
        "pcb_revision":    "v6X-R4",
        "firmware_lock":   "deadbeef",
        "batch_qc_passed": True,
        "batch_qc_notes":  "",
        "received_by":     "tech-alice",
        "bom_csv_sha256":  "",
    }
    body.update(kwargs)
    r = client.post("/api/manufacturing/serialize", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _event(client: TestClient, serial: str, action: str, **payload) -> Dict[str, Any]:
    body = {
        "action":  action,
        "actor":   payload.pop("_actor", "tech-bob"),
        "notes":   payload.pop("_notes", ""),
        "payload": payload,
    }
    r = client.post(f"/api/manufacturing/traveler/{serial}/event", json=body)
    return {"status": r.status_code, "body": r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text}


# ---------------------------------------------------------------------------
# /serialize — genesis row contract
# ---------------------------------------------------------------------------


def test_serialize_assigns_unique_jihad_serial(client):
    a = _serialize(client, vendor_serial="VS-A")
    b = _serialize(client, vendor_serial="VS-B")
    assert a["jihad_serial"] != b["jihad_serial"]
    assert mt.JIHAD_SERIAL_RE.match(a["jihad_serial"])
    assert mt.JIHAD_SERIAL_RE.match(b["jihad_serial"])


def test_serialize_jihad_serial_uses_kind_abbreviation(client):
    px = _serialize(client, kind="pixhawk_6x")
    fw = _serialize(client, kind="featherweight_pyro")
    assert "-PX-" in px["jihad_serial"]
    assert "-FW-" in fw["jihad_serial"]


def test_serialize_counter_is_monotone_per_kind(client):
    a = _serialize(client, kind="pixhawk_6x")
    b = _serialize(client, kind="pixhawk_6x")
    n_a = int(a["jihad_serial"].rsplit("-", 1)[-1])
    n_b = int(b["jihad_serial"].rsplit("-", 1)[-1])
    assert n_b == n_a + 1


def test_serialize_rejects_unknown_unit_kind(client):
    r = client.post("/api/manufacturing/serialize", json={
        "unit_kind":       "nonexistent_kind",
        "vendor_serial":   "VS",
        "received_by":     "tech-a",
        "batch_qc_passed": True,
    })
    assert r.status_code == 422   # pydantic validation error


def test_serialize_rejects_bad_bom_hash(client):
    r = client.post("/api/manufacturing/serialize", json={
        "unit_kind":       "pixhawk_6x",
        "vendor_serial":   "VS",
        "received_by":     "tech-a",
        "batch_qc_passed": True,
        "bom_csv_sha256":  "not-64-hex",
    })
    assert r.status_code == 422


def test_serialize_accepts_lowercase_bom_hash(client):
    bom_hash = "a" * 64
    r = _serialize(client, bom_csv_sha256=bom_hash)
    assert r["row"]["payload"]["bom_csv_sha256"] == bom_hash


def test_serialize_uses_x_actor_id_header_when_present(client):
    body = {
        "unit_kind":       "pixhawk_6x",
        "vendor_serial":   "VS",
        "received_by":     "body-default",
        "batch_qc_passed": True,
    }
    r = client.post(
        "/api/manufacturing/serialize",
        json=body,
        headers={"X-Actor-Id": "header-alice"},
    )
    assert r.status_code == 201
    assert r.json()["row"]["actor"] == "header-alice"


# ---------------------------------------------------------------------------
# /event — append contract
# ---------------------------------------------------------------------------


def test_append_event_validates_serial_format(client):
    r = client.post(
        "/api/manufacturing/traveler/INVALID-SERIAL/event",
        json={"action": "incoming_qc", "actor": "tech", "payload": {}},
    )
    assert r.status_code == 400


def test_append_event_rejects_unknown_serial(client):
    r = client.post(
        "/api/manufacturing/traveler/JH-PX-2026-9999/event",
        json={"action": "incoming_qc", "actor": "tech", "payload": {}},
    )
    assert r.status_code == 404


def test_append_event_records_full_chain(client):
    s = _serialize(client)
    serial = s["jihad_serial"]
    r1 = _event(client, serial, "incoming_qc", result="pass")
    r2 = _event(client, serial, "atp_start", atp_file="ATP.md")
    assert r1["status"] == 200 and r2["status"] == 200

    h = client.get(f"/api/manufacturing/traveler/{serial}").json()
    assert len(h["rows"]) == 3
    assert [row["action"] for row in h["rows"]] == ["receive", "incoming_qc", "atp_start"]
    # seq numbers are monotone from 0.
    assert [row["seq"] for row in h["rows"]] == [0, 1, 2]


def test_atp_step_payload_schema_enforced(client):
    s = _serialize(client)
    serial = s["jihad_serial"]
    # Missing required keys.
    r = client.post(
        f"/api/manufacturing/traveler/{serial}/event",
        json={"action": "atp_step", "actor": "tech", "payload": {}},
    )
    assert r.status_code == 400

    # Bad result value.
    r = client.post(
        f"/api/manufacturing/traveler/{serial}/event",
        json={
            "action": "atp_step",
            "actor": "tech",
            "payload": {"atp_id": "ATP-001", "result": "maybe", "severity": "critical"},
        },
    )
    assert r.status_code == 400

    # Valid.
    r = client.post(
        f"/api/manufacturing/traveler/{serial}/event",
        json={
            "action": "atp_step",
            "actor": "tech",
            "payload": {"atp_id": "ATP-001", "result": "pass", "severity": "critical"},
        },
    )
    assert r.status_code == 200


def test_terminal_scrap_blocks_further_events(client):
    s = _serialize(client)
    serial = s["jihad_serial"]
    _event(client, serial, "quarantine", reason="bad smoke")
    _event(client, serial, "scrap", reason="non-repairable")
    r = _event(client, serial, "atp_step", atp_id="ATP-001", result="pass", severity="critical")
    assert r["status"] == 409


# ---------------------------------------------------------------------------
# Hash-chain integrity (auditable immutability)
# ---------------------------------------------------------------------------


def test_chain_links_via_prev_hash(client, tmp_path):
    s = _serialize(client)
    serial = s["jihad_serial"]
    _event(client, serial, "incoming_qc", result="pass")
    _event(client, serial, "atp_step", atp_id="ATP-001", result="pass", severity="critical")

    rows = mt._read_log()
    assert len(rows) == 3
    assert rows[0]["prev_hash"] == mt.GENESIS_PREV_HASH
    for prev, cur in zip(rows, rows[1:]):
        assert cur["prev_hash"] == prev["entry_hash"]


def test_each_entry_hash_is_canonical_sha256(client):
    s = _serialize(client)
    rows = mt._read_log()
    for row in rows:
        content = {k: v for k, v in row.items() if k != "entry_hash"}
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
        expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        assert row["entry_hash"] == expected


# ---------------------------------------------------------------------------
# Rollup classifier (state machine)
# ---------------------------------------------------------------------------


def test_rollup_in_progress_after_receive_only(client):
    s = _serialize(client)
    h = client.get(f"/api/manufacturing/traveler/{s['jihad_serial']}").json()
    assert h["current_state"] == "in_progress"
    assert h["in_quarantine"] is False
    assert h["is_shipped"] is False


def test_rollup_quarantined_after_quarantine_event(client):
    s = _serialize(client)
    _event(client, s["jihad_serial"], "quarantine", reason="bad continuity bias")
    h = client.get(f"/api/manufacturing/traveler/{s['jihad_serial']}").json()
    assert h["current_state"] == "quarantined"
    assert h["in_quarantine"] is True


def test_rollup_release_clears_quarantine(client):
    s = _serialize(client)
    _event(client, s["jihad_serial"], "quarantine", reason="x")
    _event(client, s["jihad_serial"], "release", _notes="reviewer-bob signed")
    h = client.get(f"/api/manufacturing/traveler/{s['jihad_serial']}").json()
    assert h["in_quarantine"] is False
    assert h["current_state"] == "in_progress"


def test_rollup_ship_then_scrap_resolves_to_scrapped(client):
    s = _serialize(client)
    _event(client, s["jihad_serial"], "atp_ship")
    _event(client, s["jihad_serial"], "scrap", reason="post-ship discovery")
    h = client.get(f"/api/manufacturing/traveler/{s['jihad_serial']}").json()
    assert h["current_state"] == "scrapped"
    assert h["is_scrapped"] is True
    assert h["is_shipped"] is False


def test_rollup_minor_failure_counter(client):
    s = _serialize(client)
    serial = s["jihad_serial"]
    for i in range(2):
        _event(
            client, serial, "atp_step",
            atp_id=f"ATP-{i+50:03d}", result="fail", severity="minor",
        )
    _event(
        client, serial, "atp_step",
        atp_id="ATP-052", result="pass", severity="critical",
    )
    h = client.get(f"/api/manufacturing/traveler/{serial}").json()
    assert h["minor_failure_count"] == 2


# ---------------------------------------------------------------------------
# /travelers list view
# ---------------------------------------------------------------------------


def test_list_travelers_returns_one_row_per_unit(client):
    a = _serialize(client, vendor_serial="VS-A")
    b = _serialize(client, vendor_serial="VS-B")
    _event(client, a["jihad_serial"], "incoming_qc", result="pass")
    _event(client, a["jihad_serial"], "atp_ship")
    _event(client, b["jihad_serial"], "quarantine", reason="bad solder")

    r = client.get("/api/manufacturing/travelers").json()
    assert r["total"] == 2
    by_serial = {u["jihad_serial"]: u for u in r["units"]}
    assert by_serial[a["jihad_serial"]]["current_state"] == "shipped"
    assert by_serial[b["jihad_serial"]]["current_state"] == "quarantined"
    # Event counts: a has receive+qc+ship = 3, b has receive+quarantine = 2.
    assert by_serial[a["jihad_serial"]]["event_count"] == 3
    assert by_serial[b["jihad_serial"]]["event_count"] == 2


def test_list_travelers_empty_when_no_log(client):
    r = client.get("/api/manufacturing/travelers").json()
    assert r["total"] == 0
    assert r["units"] == []


# ---------------------------------------------------------------------------
# 404 + 400 surfaces
# ---------------------------------------------------------------------------


def test_get_history_unknown_serial_is_404(client):
    r = client.get("/api/manufacturing/traveler/JH-PX-2026-9999")
    assert r.status_code == 404


def test_get_history_bad_serial_format_is_400(client):
    r = client.get("/api/manufacturing/traveler/not-a-real-serial")
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# Cross-event integration: a full ATP cycle ending in ship
# ---------------------------------------------------------------------------


def test_full_atp_cycle_ends_shipped(client):
    s = _serialize(client, kind="integrated_flight_unit", vendor_serial="N/A")
    serial = s["jihad_serial"]
    _event(client, serial, "incoming_qc", result="pass")
    _event(client, serial, "atp_start", atp_file="ATP.md")
    for i in range(1, 11):
        _event(
            client, serial, "atp_step",
            atp_id=f"ATP-{i:03d}", result="pass", severity="critical",
        )
    _event(client, serial, "atp_ship")

    h = client.get(f"/api/manufacturing/traveler/{serial}").json()
    assert h["current_state"] == "shipped"
    assert h["is_shipped"] is True
    assert h["minor_failure_count"] == 0
    assert len(h["rows"]) == 1 + 1 + 1 + 10 + 1  # receive + qc + atp_start + 10 steps + ship
