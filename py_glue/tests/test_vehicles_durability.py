"""J-R7.RULE66.WIDER-SWEEP — Vehicle record durability tests (D-MIS-6 mirror).

Rule #66 (Durable Evidence Discipline) — every signed vehicle record
MUST survive a process restart byte-for-byte, AND corruption on load
MUST raise loud.

Mirror of :file:`test_missions_durability.py` (Rule #23 — Reusability).
The pattern is identical because the contract is identical: a
certification record store with a single corrupt row at boot must
refuse to load the cache, not silently skip the row.

The catastrophic scenario the new tests pin (regression-locked):

  1. Disk corruption garbles vehicle "veh-007".
  2. Server reboots — pre-fix logged ``skipping corrupt vehicle row
     veh-007`` + continued with an empty / partial store.
  3. Rule #75 cross-stage chain: every mission that pinned veh-007
     via ``dependency_pins['vehicle']`` now references a missing
     record. The Rule #75 ``verify-chain`` endpoint reports a broken
     pin with no upstream cause — operator chases the symptom for
     hours.
  4. Rule #80 ``vehicle_id`` binding: every cached run snapshot that
     identified the run by ``vehicle_id="veh-007"`` is now an
     orphan, the snapshot Banner falsely claims "signed" when the
     underlying record is gone.

Post-fix: step 2 raises ``VehicleRecordCorruptError``, the server
refuses to boot, the operator triages the disk failure before any
chain breaks.

@req SR-PERSIST-001 + Rule #66 + Rule #13 + Rule #59.
"""
from __future__ import annotations

import os
import json
import sqlite3
import sys
from pathlib import Path
from typing import Iterator

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "vehicles.db"
    monkeypatch.setattr(vehicles, "_DB_PATH", db_path)
    os.environ["JIHAD_USERS"] = _JIHAD_USERS
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield db_path
    vehicles._reset_for_tests()


@pytest.fixture()
def client(isolated_db) -> TestClient:  # noqa: ARG001
    return TestClient(create_app())


def _login(client: TestClient, user: str = "alice", password: str = "passa") -> str:
    r = client.post(
        "/api/auth/login", json={"username": user, "password": password}
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed(client: TestClient, token: str, n: int) -> list:
    posted = []
    for _ in range(n):
        r = client.post("/api/vehicles", json={}, headers=_h(token))
        assert r.status_code in (200, 201), r.text
        posted.append(r.json())
    return posted


# ---------------------------------------------------------------------------
# Tests — happy path
# ---------------------------------------------------------------------------
def test_store_survives_simulated_restart(client, isolated_db):
    """Create 3 vehicles → drop in-memory cache → reload from disk →
    every id + payload comes back byte-identical."""
    token = _login(client)
    _seed(client, token, 3)

    ids_before = sorted(vehicles._STORE.keys())
    payloads_before = {
        vid: vehicles._STORE[vid].model_dump_json(by_alias=True)
        for vid in ids_before
    }

    vehicles._simulate_restart_for_tests()

    assert sorted(vehicles._STORE.keys()) == ids_before
    for vid in ids_before:
        assert (
            vehicles._STORE[vid].model_dump_json(by_alias=True)
            == payloads_before[vid]
        ), f"vehicle {vid} drifted across restart"


def test_legacy_vehicle_stage_timing_loads_without_reintroducing_old_schema(
    isolated_db,
):
    """Retired Vehicle timing is consumed only by the restart adapter.

    The loaded API model is clean, so a later PATCH/persist cannot resurrect
    the old parallel authority beside GNC discrete commands.
    """

    record = vehicles.VehicleRecord.model_validate(
        {
            "id": "legacy-stage-record",
            "ownerActor": "alice",
            "draft": {
                "name": "legacy-stage-record",
                "stages": [
                    {"index": 1, "name": "booster", "finCount": 4},
                    {"index": 2, "name": "sustainer", "finCount": 4},
                ],
            },
        }
    )
    vehicles._persist(record)
    vehicle_id = record.id

    with sqlite3.connect(str(isolated_db)) as conn:
        raw = json.loads(
            conn.execute(
                "SELECT data FROM vehicles WHERE id = ?",
                (vehicle_id,),
            ).fetchone()[0]
        )
        raw["draft"]["stages"][0].update(
            {
                "separationTimeS": 75.57,
                "separationDelayS": 0.08,
                "ignitionDelayS": 0.226,
                "coastDurationS": 0.0,
            }
        )
        raw["draft"]["stages"][0]["separationDevice"] = {
            "enabled": True,
            "thrusterCount": 4,
            "forcePerThrusterN": 100.0,
            "durationS": 0.05,
            "axialCantDeg": 0.0,
            "ringStationFromNoseM": 1.0,
            "ringRadiusM": 0.1,
            "clockingOffsetDeg": 0.0,
            "startTimeS": 75.57,
        }
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            (json.dumps(raw), vehicle_id),
        )

    vehicles._simulate_restart_for_tests()
    clean = vehicles._STORE[vehicle_id].model_dump(
        mode="json",
        by_alias=True,
    )
    stage = clean["draft"]["stages"][0]
    assert "separationTimeS" not in stage
    assert "separationDelayS" not in stage
    assert "ignitionDelayS" not in stage
    assert "coastDurationS" not in stage
    assert "startTimeS" not in stage["separationDevice"]


def test_first_boot_with_no_db_returns_empty(tmp_path, monkeypatch):
    """Mirror of ``test_missions_durability.test_first_boot_with_no_db_returns_empty``.

    The ``vehicles._reset_for_tests()`` helper opens a connection (which
    creates the file as a side-effect), so we wipe + delete manually to
    simulate truly first boot.
    """
    target = tmp_path / "fresh-vehicles.db"
    monkeypatch.setattr(vehicles, "_DB_PATH", target)
    with vehicles._LOCK:
        vehicles._STORE.clear()
    vehicles._DB_INITIALIZED = False
    if target.exists():
        target.unlink()
    assert not target.exists()

    loaded = vehicles._load_all_from_db()
    assert loaded == {}
    assert not target.exists(), (
        "first-boot load must NOT touch the disk — the early-out kicks in "
        "before any sqlite3.connect() that would auto-create the file"
    )

    vehicles._ensure_db()
    assert vehicles._STORE == {}


def test_ensure_db_is_idempotent(client, isolated_db):
    token = _login(client)
    _seed(client, token, 2)

    snapshot = dict(vehicles._STORE)
    vehicles._ensure_db()
    vehicles._ensure_db()
    assert vehicles._STORE == snapshot


# ---------------------------------------------------------------------------
# Tests — corruption MUST raise
# ---------------------------------------------------------------------------
def test_corrupt_json_row_raises_on_load(client, isolated_db):
    token = _login(client)
    posted = _seed(client, token, 2)
    victim_id = posted[0]["id"]

    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ("not-valid-json{", victim_id),
        )

    with pytest.raises(vehicles.VehicleRecordCorruptError) as exc_info:
        vehicles._simulate_restart_for_tests()
    assert victim_id in str(exc_info.value)
    assert "failed JSON validation" in str(exc_info.value)


def test_pydantic_schema_drift_raises_on_load(client, isolated_db):
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]

    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ('{"not_a_vehicle": true}', victim_id),
        )

    with pytest.raises(vehicles.VehicleRecordCorruptError) as exc_info:
        vehicles._simulate_restart_for_tests()
    assert victim_id in str(exc_info.value)


def test_corruption_is_a_subclass_of_shared_base(client, isolated_db):
    """The wider-sweep contract: every store's corruption class
    inherits from the same ``RecordCorruptError`` base so the caller
    can catch all certification corruption uniformly (Rule #23)."""
    from m13_py.server import _record_durability

    assert issubclass(
        vehicles.VehicleRecordCorruptError,
        _record_durability.RecordCorruptError,
    )

    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ("not-valid-json{", victim_id),
        )

    with pytest.raises(_record_durability.RecordCorruptError):
        vehicles._simulate_restart_for_tests()


# ---------------------------------------------------------------------------
# Tests — DB-wide I/O failure MUST propagate
# ---------------------------------------------------------------------------
def test_db_io_failure_propagates(client, isolated_db, monkeypatch):
    token = _login(client)
    _seed(client, token, 1)

    def _broken_conn():
        raise sqlite3.OperationalError("simulated I/O failure (test)")

    monkeypatch.setattr(vehicles, "_db_conn", _broken_conn)
    vehicles._DB_INITIALIZED = False
    with vehicles._LOCK:
        vehicles._STORE.clear()

    with pytest.raises(sqlite3.OperationalError) as exc_info:
        vehicles._ensure_db()
    assert "simulated I/O failure" in str(exc_info.value)


def test_missing_table_raises_loud_not_silent(client, isolated_db):
    token = _login(client)
    _seed(client, token, 1)

    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute("DROP TABLE vehicles")

    vehicles._DB_INITIALIZED = False
    with vehicles._LOCK:
        vehicles._STORE.clear()
    with pytest.raises(sqlite3.OperationalError):
        vehicles._load_all_from_db()


# ---------------------------------------------------------------------------
# Tests — operator-actionable diagnostics
# ---------------------------------------------------------------------------
def test_corruption_message_includes_row_id_and_exception_type(
    client, isolated_db
):
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ("clearly-not-json", victim_id),
        )

    with pytest.raises(vehicles.VehicleRecordCorruptError) as exc_info:
        vehicles._simulate_restart_for_tests()
    msg = str(exc_info.value)
    assert victim_id in msg, f"row id missing from message: {msg!r}"
    assert (
        "ValidationError" in msg
        or "ValueError" in msg
        or "JSONDecodeError" in msg
    ), f"underlying exception type missing from message: {msg!r}"


def test_corruption_chains_underlying_exception(client, isolated_db):
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ("[", victim_id),
        )

    with pytest.raises(vehicles.VehicleRecordCorruptError) as exc_info:
        vehicles._simulate_restart_for_tests()
    assert exc_info.value.__cause__ is not None, (
        "corruption error must chain the underlying exception"
    )


def test_one_good_one_corrupt_still_raises_not_partial_load(
    client, isolated_db
):
    """Mirror of the missions test — silent partial load IS the bug
    we're closing. A loud refusal to boot is the correct posture for
    certification storage."""
    token = _login(client)
    posted = _seed(client, token, 5)
    victim_id = posted[2]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE vehicles SET data = ? WHERE id = ?",
            ("BROKEN", victim_id),
        )

    with pytest.raises(vehicles.VehicleRecordCorruptError):
        vehicles._simulate_restart_for_tests()
    assert vehicles._STORE == {}
