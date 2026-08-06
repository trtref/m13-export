"""J-R7.RULE66.WIDER-SWEEP — Mission record durability tests (D-MIS-6).

Rule #66 (Durable Evidence Discipline) — every signed mission record
MUST survive a process restart byte-for-byte, AND corruption on load
MUST raise loud (never silent partial load).

Mirrors :file:`test_audit_durability.py` step-for-step (Rule #23 —
Reusability). The audit chain proved the contract in J-R7.RULE66.1
(2026-06-04 founding instance); this file applies the same contract
to mission records, closing the D-MIS-6 silent-skip blind spot.

The catastrophic scenario the new tests pin (regression-locked):

  1. Disk write garbles row "mission-001" overnight (FS error,
     interrupted ``VACUUM``, etc.).
  2. Server reboots — pre-fix ``_load_all_from_db`` logged
     ``skipping corrupt mission row mission-001`` and continued.
  3. Operator opens wizard, mission-001 is "gone" — thinks they
     forgot to sign it, builds a replacement.
  4. The original signed mission (still pinned by a cert pack via
     Rule #67's signedHash) is now unrecoverable. The Rule #75
     chain breaks at the next verify.

Post-fix: step 2 raises ``SimulationScenarioRecordCorruptError`` and the server
refuses to boot until a human inspects the corruption — which is the
correct certification posture (loud > silent).

@req SR-PERSIST-001 + Rule #66 (Durable Evidence) + Rule #13
     (Fail-Loud) + Rule #59 (Test-the-Tester — this file is the
     fault-injection harness for the new ``SimulationScenarioRecordCorruptError``
     branch).
"""
from __future__ import annotations

import json
import os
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

from m13_py.server import audit, auth, missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    """Redirect ``missions._DB_PATH`` to a per-test temp file.

    The production path is module-scope (no env override yet — that's
    a separate Rule #42 follow-up tracked in MOCK_DEBT). We monkeypatch
    the attribute + reset the init sentinel so the next ``_ensure_db()``
    actually reaches our isolated file.
    """
    db_path = tmp_path / "missions.db"
    monkeypatch.setattr(missions, "_DB_PATH", db_path)
    os.environ["JIHAD_USERS"] = _JIHAD_USERS
    audit._reset_for_tests()
    vehicles._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield db_path
    missions._reset_for_tests()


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
    """Create N draft missions, return the server-assigned ids in
    insertion order. We use the minimal valid payload so the test
    isn't coupled to the wizard schema — only the persistence layer
    matters here."""
    posted = []
    for i in range(n):
        r = client.post("/api/design/simulation-scenarios", json={}, headers=_h(token))
        assert r.status_code in (200, 201), r.text
        posted.append(r.json())
    return posted


def _create_signed_vehicle(client: TestClient, token: str) -> str:
    vehicle_payload = {
        "name": "Durability Test Rocket",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "visitedPages": sorted(vehicles.VEHICLE_AUTHORING_PAGES),
        "frame": {
            "lengthM": 1.5,
            "diameterM": 0.13,
            "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 25.0,
                    "solid": {
                        "nominal_thrust_N": 6000.0,
                        "isp_s": 245.0,
                        "burn_time_s": 10.0,
                    },
                },
            }
        ],
        "massProperties": {
            "wet": {
                "mass_kg": 75.0,
                "cg_x_m": 0.75,
                "inertia_kgm2": [1.0, 10.0, 10.0],
            },
            "dry": {
                "mass_kg": 50.0,
                "cg_x_m": 0.70,
                "inertia_kgm2": [0.8, 8.0, 8.0],
            },
        },
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
    }
    created = client.post("/api/vehicles", json=vehicle_payload, headers=_h(token))
    assert created.status_code in (200, 201), created.text
    vid = created.json()["id"]
    signed = client.post(f"/api/vehicles/{vid}/sign", json={"summary": "persist"}, headers=_h(token))
    assert signed.status_code == 200, signed.text
    return vid


# ---------------------------------------------------------------------------
# Tests — happy path (survives restart)
# ---------------------------------------------------------------------------
def test_store_survives_simulated_restart(client, isolated_db):
    """Create 3 missions → drop in-memory cache → reload from disk →
    every id + every draft payload comes back byte-identical."""
    token = _login(client)
    _seed(client, token, 3)

    ids_before = sorted(missions._STORE.keys())
    payloads_before = {
        mid: missions._STORE[mid].model_dump_json(by_alias=True)
        for mid in ids_before
    }

    missions._simulate_restart_for_tests()

    assert sorted(missions._STORE.keys()) == ids_before
    for mid in ids_before:
        assert (
            missions._STORE[mid].model_dump_json(by_alias=True)
            == payloads_before[mid]
        ), f"mission {mid} drifted across restart"


def test_signed_mission_survives_simulated_restart(client, isolated_db):
    token = _login(client)
    vehicle_id = _create_signed_vehicle(client, token)
    payload = {
        "missionType": "ballistic",
        "launchSite": {
            "country": "SA",
            "siteName": "T1",
            "latDeg": 24.0,
            "lonDeg": 45.0,
            "altM": 600.0,
        },
        "launchSetup": {
            "elevationDeg": 5.0,
            "azimuthDeg": 90.0,
            "windowStart": None,
            "windowEnd": None,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary",
            "latDeg": 26.0,
            "lonDeg": 46.0,
            "altM": 0.0,
            "radiusM": 100.0,
            "cepM": 50.0,
        },
        "visitedPages": sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES),
        "vehicleId": vehicle_id,
    }
    created = client.post("/api/design/simulation-scenarios", json=payload, headers=_h(token))
    assert created.status_code in (200, 201), created.text
    mid = created.json()["id"]
    signed = client.post(
        f"/api/design/simulation-scenarios/{mid}/sign", json={"summary": "persist"}, headers=_h(token)
    )
    assert signed.status_code == 200, signed.text

    missions._simulate_restart_for_tests()

    reread = client.get(f"/api/design/simulation-scenarios/{mid}", headers=_h(token))
    assert reread.status_code == 200, reread.text
    body = reread.json()
    assert body["signedAt"] is not None
    assert body["signedHash"] is not None


def test_legacy_fixed_choice_id_replays_without_breaking_signed_hash(
    isolated_db,
):
    """The retired algorithm label is a loader concern, never live schema."""
    draft = missions.SimulationScenarioDraft.model_validate(
        {
            "trajectory": {
                "referenceGeneratorSettings": {
                    "algorithmId": "fixed_choice3_v1",
                }
            },
            "visitedPages": sorted(
                missions.SIMULATION_SCENARIO_AUTHORING_PAGES
            ),
        }
    )
    hash_version = missions._hash_stability.CURRENT_MANIFEST_HASH_VERSION
    manifest = missions._build_simulation_scenario_sign_manifest(
        draft,
        vehicle_signed_hash="a" * 64,
        completion_ratio=missions._build_completion_ratio(draft),
        build_environment=missions._provenance.BuildEnvironment(
            server_version="test-server+sha256:" + "b" * 64,
            cpp_binary_sha="c" * 64,
            wasm_blob_sha="d" * 64,
            python_version="3.10.12",
        ),
    )
    record = missions.SimulationScenarioRecord(
        id="legacy-fixed-choice",
        owner_actor="alice",
        draft=draft,
        signed_at=missions._now(),
        signed_by="alice",
        signed_manifest=manifest,
        signed_hash_algorithm_version=hash_version,
        signed_hash=missions._manifest_hash(
            manifest,
            version=hash_version,
        ),
    )
    missions._persist(record)

    with sqlite3.connect(str(isolated_db)) as conn:
        raw = json.loads(
            conn.execute(
                "SELECT data FROM missions WHERE id = ?", (record.id,)
            ).fetchone()[0]
        )
        raw["draft"]["trajectory"]["referenceGeneratorSettings"][
            "algorithmId"
        ] = "raj_choice3_v4"
        legacy_payload = draft.model_dump(
            by_alias=True,
            mode="json",
            exclude_none=True,
        )
        legacy_payload["trajectory"]["referenceGeneratorSettings"][
            "algorithmId"
        ] = "raj_choice3_v4"
        legacy_draft_hash = missions._hash_stability.dispatch_draft_hash(
            legacy_payload,
            exclude_keys=missions._HASH_EXCLUDE,
            version=hash_version,
        )
        raw["signedManifest"]["draftHash"] = legacy_draft_hash
        legacy_manifest = (
            missions.SimulationScenarioSignManifest.model_validate(
                raw["signedManifest"]
            )
        )
        raw["signedHash"] = missions._manifest_hash(
            legacy_manifest,
            version=hash_version,
        )
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            (json.dumps(raw), record.id),
        )

    missions._simulate_restart_for_tests()
    loaded = missions._STORE[record.id]
    assert (
        loaded.draft.trajectory["referenceGeneratorSettings"]["algorithmId"]
        == "fixed_choice3_v1"
    )
    assert missions._signed_record_provenance_issues(loaded) == []


def test_first_boot_with_no_db_returns_empty(tmp_path, monkeypatch):
    """Fresh deployment (no DB file yet) MUST boot cleanly with an
    empty store — ``_load_all_from_db`` distinguishes 'file missing'
    (= first boot) from 'file corrupt' (= raise loud).

    Note: ``missions._reset_for_tests()`` opens a connection (which
    creates the file even if empty), so we monkeypatch + manually
    delete to simulate "really truly first boot, the file doesn't
    exist yet" — the scenario the ``if not _DB_PATH.exists(): return``
    early-out in ``_load_all_from_db`` protects.
    """
    target = tmp_path / "fresh-missions.db"
    monkeypatch.setattr(missions, "_DB_PATH", target)
    with missions._LOCK:
        missions._STORE.clear()
    missions._DB_INITIALIZED = False
    if target.exists():
        target.unlink()
    assert not target.exists()

    # The load early-out must NOT create the file (first-boot semantics):
    loaded = missions._load_all_from_db()
    assert loaded == {}
    assert not target.exists(), (
        "first-boot load must NOT touch the disk — the early-out kicks in "
        "before any sqlite3.connect() that would auto-create the file"
    )

    # And the full ensure_db pipeline still boots cleanly (it DOES create
    # the file via _init_db, that's the expected post-condition).
    missions._ensure_db()
    assert missions._STORE == {}


def test_ensure_db_is_idempotent(client, isolated_db):
    """Multiple ``_ensure_db()`` calls MUST be a no-op after the first
    (the ``_DB_INITIALIZED`` sentinel). Otherwise every endpoint hit
    would re-read the whole DB."""
    token = _login(client)
    _seed(client, token, 2)

    snapshot = dict(missions._STORE)
    missions._ensure_db()  # second call
    missions._ensure_db()  # third call
    assert missions._STORE == snapshot


# ---------------------------------------------------------------------------
# Tests — corruption MUST raise (D-MIS-6 regression lock)
# ---------------------------------------------------------------------------
def test_corrupt_json_row_raises_on_load(client, isolated_db):
    """A row whose ``data`` column is invalid JSON MUST raise
    ``SimulationScenarioRecordCorruptError`` at load — silent skipping would let
    the server boot with a missing signed mission (the exact D-MIS-6
    scenario)."""
    token = _login(client)
    posted = _seed(client, token, 2)
    victim_id = posted[0]["id"]

    # Tamper with the on-disk row directly (bypass the cache).
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ("not-valid-json{", victim_id),
        )

    with pytest.raises(missions.SimulationScenarioRecordCorruptError) as exc_info:
        missions._simulate_restart_for_tests()
    assert victim_id in str(exc_info.value)
    # The message must include the underlying error type so an operator
    # reading the server log knows what to investigate.
    assert "failed JSON validation" in str(exc_info.value)


def test_pydantic_schema_drift_raises_on_load(client, isolated_db):
    """A row whose JSON parses but fails Pydantic validation
    (required field missing, wrong type, etc.) MUST raise. This is
    the schema-drift case: an older row written by a previous
    schema version that no longer round-trips."""
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]

    # Valid JSON, but the structure no longer matches SimulationScenarioRecord
    # (missing the required ``id`` field, draft is wrong shape, etc.).
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ('{"not_a_mission": true}', victim_id),
        )

    with pytest.raises(missions.SimulationScenarioRecordCorruptError) as exc_info:
        missions._simulate_restart_for_tests()
    assert victim_id in str(exc_info.value)


def test_corruption_is_a_subclass_of_shared_base(client, isolated_db):
    """``SimulationScenarioRecordCorruptError`` MUST inherit from the shared
    ``RecordCorruptError`` so a generic ``except RecordCorruptError``
    catches every certification-store corruption uniformly (Rule #23 —
    shared contract). Without this, each store's caller would have to
    enumerate the per-store exception classes individually."""
    from m13_py.server import _record_durability

    assert issubclass(
        missions.SimulationScenarioRecordCorruptError, _record_durability.RecordCorruptError
    )

    # And the runtime exception itself catches as the base class.
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ("not-valid-json{", victim_id),
        )

    with pytest.raises(_record_durability.RecordCorruptError):
        missions._simulate_restart_for_tests()


# ---------------------------------------------------------------------------
# Tests — DB-wide I/O failure MUST propagate (not silently empty)
# ---------------------------------------------------------------------------
def test_db_io_failure_propagates(client, isolated_db, monkeypatch):
    """If the DB read itself fails (file unreadable, schema mismatch,
    locked beyond timeout, etc.) the ``sqlite3.Error`` MUST propagate.
    Pre-fix, the outer ``except Exception: pass`` wrapped this into a
    silent empty store — the operator saw 'no missions yet' instead
    of 'the disk just died'.
    """
    token = _login(client)
    _seed(client, token, 1)

    # Force the next read to fail by patching `_db_conn` to raise.
    def _broken_conn():
        raise sqlite3.OperationalError("simulated I/O failure (test)")

    monkeypatch.setattr(missions, "_db_conn", _broken_conn)
    # Force a reload — the I/O error must surface (NOT a silent empty
    # store, NOT a wrapped SimulationScenarioRecordCorruptError — the raw OperationalError
    # because that's what an operator triaging a real disk failure needs to see).
    missions._DB_INITIALIZED = False
    with missions._LOCK:
        missions._STORE.clear()

    with pytest.raises(sqlite3.OperationalError) as exc_info:
        missions._ensure_db()
    assert "simulated I/O failure" in str(exc_info.value)


def test_missing_table_raises_loud_not_silent(client, isolated_db):
    """If the schema is wrong (table renamed, DB file from a different
    project) the SELECT MUST raise ``sqlite3.OperationalError``.

    Pre-fix this was silently turned into 'empty store' — the operator
    would log into a server full of certification evidence and see an
    empty mission list with no warning."""
    token = _login(client)
    _seed(client, token, 1)

    # Drop the table to simulate a schema mismatch / wrong-DB scenario.
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute("DROP TABLE missions")

    # Force a reload WITHOUT re-running _init_db (which would recreate
    # the table). Real schema drift looks exactly like this: the file
    # exists, the table does not.
    missions._DB_INITIALIZED = False
    with missions._LOCK:
        missions._STORE.clear()
    with pytest.raises(sqlite3.OperationalError):
        # `_load_all_from_db` runs the SELECT directly — that's what raises.
        missions._load_all_from_db()


# ---------------------------------------------------------------------------
# Tests — corruption diagnostics are operator-actionable
# ---------------------------------------------------------------------------
def test_corruption_message_includes_row_id_and_exception_type(
    client, isolated_db
):
    """The exception message MUST identify the offending row (by id)
    AND the underlying exception type so an operator reading
    ``stderr`` knows exactly which record to investigate without
    grepping the whole DB."""
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ("clearly-not-json", victim_id),
        )

    with pytest.raises(missions.SimulationScenarioRecordCorruptError) as exc_info:
        missions._simulate_restart_for_tests()
    msg = str(exc_info.value)
    assert victim_id in msg, f"row id missing from message: {msg!r}"
    # The underlying validation error type is included so the operator
    # can disambiguate JSON parse failure from Pydantic validation.
    assert "ValidationError" in msg or "ValueError" in msg or "JSONDecodeError" in msg, (
        f"underlying exception type missing from message: {msg!r}"
    )


def test_corruption_chains_underlying_exception(client, isolated_db):
    """The ``SimulationScenarioRecordCorruptError`` MUST chain the underlying
    cause via ``raise ... from exc`` so a stack-trace reader sees BOTH
    the high-level 'corrupt mission row' message AND the low-level
    'expecting value: line 1 column 1' — the latter is what tells the
    on-call engineer whether to grep for JSON parse vs schema drift."""
    token = _login(client)
    posted = _seed(client, token, 1)
    victim_id = posted[0]["id"]
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ("[", victim_id),  # opens a list, never closes — JSON parse error
        )

    with pytest.raises(missions.SimulationScenarioRecordCorruptError) as exc_info:
        missions._simulate_restart_for_tests()
    assert exc_info.value.__cause__ is not None, (
        "corruption error must chain the underlying exception (use "
        "`raise ... from exc`) so stack traces show the root cause"
    )


def test_one_good_one_corrupt_still_raises_not_partial_load(
    client, isolated_db
):
    """The most catastrophic scenario: 5 missions on disk, 1 row
    corrupt. Pre-fix, the load returned the 4 good ones silently —
    the operator saw 'mission-003 is gone' but the other 4 looked
    fine, so the partial load went unnoticed for weeks.

    Post-fix: the WHOLE load aborts. The 4 'good' rows never reach
    the cache. The server refuses to serve any request until a human
    inspects the corruption.

    This is intentional: silent partial load IS the bug we are
    closing. A loud refusal to boot is the correct posture for
    certification storage (any signed record, lost = unrecoverable).
    """
    token = _login(client)
    posted = _seed(client, token, 5)
    victim_id = posted[2]["id"]  # middle row, the one that vanished pre-fix
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE missions SET data = ? WHERE id = ?",
            ("BROKEN", victim_id),
        )

    with pytest.raises(missions.SimulationScenarioRecordCorruptError):
        missions._simulate_restart_for_tests()
    # The cache is unchanged from the pre-restart state: NONE of the
    # 5 rows reaches the cache because the load raised before the
    # `_STORE.update(loaded)` step. (The simulate-restart helper
    # already cleared the cache before the failing reload, so the
    # post-state is empty — which is correct: a corrupt boot must NOT
    # serve a partial cache.)
    assert missions._STORE == {}
