"""J-CAT-SCEN.2 — Scenario storage durability and audit boundary tests.

Scenarios are operator-authored replay/compare units. Losing them on
restart makes "Save scenario" a UX-only promise, so the backend store must
write through to durable storage and fail loudly on corrupt rows.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #13 Rule #66 Rule #59
"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402

from m13_py.server import _record_durability, audit, scenarios  # noqa: E402


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", db_path)
    scenarios._reset_for_tests()
    yield db_path
    scenarios._reset_for_tests()


@pytest.fixture()
def isolated_audit_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "audit_chain.db"
    monkeypatch.setattr(audit, "_DB_PATH", db_path)
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    yield db_path
    audit._reset_for_tests()


def _create(name: str = "alpha") -> scenarios.Scenario:
    return scenarios.create_scenario(
        scenarios.ScenarioCreate(
            name=name,
            notes="",
            vehicleDraft={"name": "TestRocket1", "source": "new"},
            missionDraft={"missionType": "ballistic"},
            gncDraft={},
            simDraft={"config": {"preset": "Qabthah1"}},
        )
    )


def _locked_reference() -> scenarios.Scenario:
    now = datetime.now(timezone.utc)
    scenario = scenarios.Scenario(
        id="locked-reference",
        name="Locked reference",
        notes="",
        kind="catalog-reference",
        source_rocket_id="agm88_lite",
        locked=True,
        catalog_completeness=scenarios.CatalogCompleteness(
            ok=False,
            gaps=["missing-catalog-input: launch site"],
        ),
        created_at=now,
        updated_at=now,
        last_run_id=None,
        vehicle_draft={"name": "AGM-88", "cloneSource": "agm88_lite"},
        mission_draft={},
        gnc_draft={},
        sim_draft=None,
    )
    scenarios._persist(scenario)
    with scenarios._store.lock:
        scenarios._store.data[scenario.id] = scenario
    return scenario


def test_store_survives_simulated_restart(isolated_db) -> None:
    created = [_create("alpha"), _create("beta")]
    payloads_before = {
        s.id: scenarios.get_scenario(s.id).model_dump_json(by_alias=True)
        for s in created
    }

    scenarios._simulate_restart_for_tests()

    assert sorted(scenarios._store.data.keys()) == sorted(payloads_before.keys())
    for sid, payload in payloads_before.items():
        assert scenarios.get_scenario(sid).model_dump_json(by_alias=True) == payload


def test_update_survives_simulated_restart(isolated_db) -> None:
    scenario = _create("alpha")
    updated = scenarios.update_scenario(
        scenario.id,
        scenarios.ScenarioUpdate(notes="updated notes"),
    )

    scenarios._simulate_restart_for_tests()

    fetched = scenarios.get_scenario(scenario.id)
    assert fetched.notes == "updated notes"
    assert fetched.updated_at == updated.updated_at


def test_delete_survives_simulated_restart(isolated_db) -> None:
    scenario = _create("alpha")
    scenarios.delete_scenario(scenario.id)

    scenarios._simulate_restart_for_tests()

    with pytest.raises(Exception) as caught:
        scenarios.get_scenario(scenario.id)
    assert getattr(caught.value, "status_code", None) == 404


def test_template_load_survives_simulated_restart(isolated_db) -> None:
    scenario = scenarios.load_template(scenarios.BALLISTIC_BASELINE_TEMPLATE_ID)

    scenarios._simulate_restart_for_tests()

    fetched = scenarios.get_scenario(scenario.id)
    assert fetched.kind == "template"
    assert fetched.id == scenario.id


def test_first_boot_with_no_db_returns_empty(tmp_path, monkeypatch) -> None:
    target = tmp_path / "missing-scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", target)
    scenarios._DB_INITIALIZED = False
    with scenarios._store.lock:
        scenarios._store.data.clear()

    loaded = scenarios._load_all_from_db()

    assert loaded == {}
    assert not target.exists()


def test_corrupt_json_row_raises_on_load(isolated_db) -> None:
    scenario = _create("alpha")
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE scenarios SET data = ? WHERE id = ?",
            ("not-valid-json{", scenario.id),
        )

    with pytest.raises(scenarios.ScenarioRecordCorruptError) as exc_info:
        scenarios._simulate_restart_for_tests()
    assert scenario.id in str(exc_info.value)
    assert "failed JSON validation" in str(exc_info.value)


def test_pydantic_schema_drift_raises_on_load(isolated_db) -> None:
    scenario = _create("alpha")
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE scenarios SET data = ? WHERE id = ?",
            ('{"not_a_scenario": true}', scenario.id),
        )

    with pytest.raises(scenarios.ScenarioRecordCorruptError):
        scenarios._simulate_restart_for_tests()


def test_corruption_is_a_subclass_of_shared_base(isolated_db) -> None:
    assert issubclass(
        scenarios.ScenarioRecordCorruptError,
        _record_durability.RecordCorruptError,
    )

    scenario = _create("alpha")
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute(
            "UPDATE scenarios SET data = ? WHERE id = ?",
            ("not-valid-json{", scenario.id),
        )

    with pytest.raises(_record_durability.RecordCorruptError):
        scenarios._simulate_restart_for_tests()


def test_db_io_failure_propagates(isolated_db, monkeypatch) -> None:
    _create("alpha")

    def _broken_conn():
        raise sqlite3.OperationalError("simulated I/O failure")

    monkeypatch.setattr(scenarios, "_db_conn", _broken_conn)
    scenarios._DB_INITIALIZED = False
    with scenarios._store.lock:
        scenarios._store.data.clear()

    with pytest.raises(sqlite3.OperationalError) as exc_info:
        scenarios._ensure_db()
    assert "simulated I/O failure" in str(exc_info.value)


def test_missing_table_raises_loud_not_silent(isolated_db) -> None:
    _create("alpha")
    with sqlite3.connect(str(isolated_db)) as conn:
        conn.execute("DROP TABLE scenarios")

    scenarios._DB_INITIALIZED = False
    with scenarios._store.lock:
        scenarios._store.data.clear()

    with pytest.raises(sqlite3.OperationalError):
        scenarios._load_all_from_db()


def test_locked_mutation_rejection_appends_audit_row(
    isolated_db,
    isolated_audit_db,
) -> None:
    scenario = _locked_reference()

    with pytest.raises(Exception) as caught:
        scenarios.update_scenario(
            scenario.id,
            scenarios.ScenarioUpdate(vehicleDraft={"name": "tampered"}),
        )
    assert getattr(caught.value, "status_code", None) == 409

    with audit._LOCK:
        rows = list(audit._ENTRIES)
    assert rows
    latest = rows[-1]
    assert latest.stageId == "system"
    assert latest.action == "reject"
    assert latest.summary == "Locked scenario draft mutation rejected"
    assert f"scenario_id={scenario.id}" in (latest.notes or "")
    assert "vehicle_draft" in (latest.notes or "")
