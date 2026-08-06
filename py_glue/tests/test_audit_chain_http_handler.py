"""Regression — corrupt audit chain surfaces 503 (not opaque 500) on sign."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, create_app, vehicles  # noqa: E402
from m13_py.server.audit import AuditChainCorruptError  # noqa: E402

app_module = importlib.import_module("m13_py.server.app")

_VEHICLE_DRAFT: dict[str, Any] = {
    "name": "Audit corrupt probe rocket",
    "family": "single_stage_tactical",
    "source": "clone",
    "cloneSource": "Qabthah1",
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5,
        "diameterM": 0.13,
        "finenessRatio": 11.5,
        "wallThicknessMm": 2.0,
    },
    "stages": [{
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
    }],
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


def _login(client: TestClient) -> str:
    os.environ["JIHAD_USERS"] = "eng:passe:engineer|approver|viewer"
    auth._USERS, auth._ROLES = auth._seed_users()
    r = client.post("/api/auth/login", json={"username": "eng", "password": "passe"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_runtime_startup_hydrates_audit_ledger(monkeypatch) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(app_module.auth, "_auth_mode", lambda: "production")
    monkeypatch.setattr(app_module.audit, "_ensure_db", lambda: calls.append(True))

    app_module._hydrate_audit_ledger_at_startup()

    assert calls == [True]


def test_test_mode_defers_to_isolated_audit_fixture(monkeypatch) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(app_module.auth, "_auth_mode", lambda: "test")
    monkeypatch.setattr(app_module.audit, "_ensure_db", lambda: calls.append(True))

    app_module._hydrate_audit_ledger_at_startup()

    assert calls == []


@pytest.fixture()
def isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    monkeypatch.setattr(vehicles, "_DB_PATH", tmp_path / "vehicles.db")
    audit._reset_for_tests()
    vehicles._reset_for_tests()
    audit._load_signing_key(force=True)
    yield tmp_path
    audit._reset_for_tests()
    vehicles._reset_for_tests()


def test_vehicle_sign_returns_503_when_audit_chain_corrupt(
    isolated_stores, monkeypatch,
) -> None:
    """Page 1.9 Sign must fail loud with remediation, not HTTP 500."""
    real_append = audit.append_internal

    def corrupt_append(**kwargs):
        raise AuditChainCorruptError("row audit-000008: prevHash mismatch")

    monkeypatch.setattr(audit, "append_internal", corrupt_append)

    client = TestClient(create_app())
    tok = _login(client)

    create = client.post(
        "/api/vehicles",
        json=_VEHICLE_DRAFT,
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert create.status_code == 201, create.text
    vid = create.json()["id"]

    sign = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "probe corrupt audit chain", "acknowledgePartial": True},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert sign.status_code == 503, sign.text
    detail = sign.json()["detail"]
    assert isinstance(detail, dict)
    assert "Rule #13" in detail["rule"]
    assert "audit_chain.db" in detail["remediation"]
    assert "AuditChainCorruptError" in detail["reason"]
    # Workflow atomicity: failure to append evidence restores the unsigned
    # record instead of leaving a frozen vehicle behind.
    stored = client.get(
        f"/api/vehicles/{vid}",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert stored.status_code == 200
    assert stored.json()["signedAt"] is None
    assert stored.json()["signedHash"] is None

    monkeypatch.setattr(audit, "append_internal", real_append)
    retry = client.post(
        f"/api/vehicles/{vid}/sign",
        json={
            "summary": "retry after audit recovery",
            "acknowledgePartial": True,
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["signedHash"]


def test_vehicle_sign_power_loss_is_reconciled_as_unsigned(
    isolated_stores, monkeypatch,
) -> None:
    """A crash between the two durable stores cannot grant authority."""

    class SimulatedPowerLoss(BaseException):
        pass

    client = TestClient(create_app())
    tok = _login(client)
    create = client.post(
        "/api/vehicles",
        json=_VEHICLE_DRAFT,
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert create.status_code == 201, create.text
    vid = create.json()["id"]

    def power_loss(**kwargs):
        raise SimulatedPowerLoss

    monkeypatch.setattr(audit, "append_internal", power_loss)
    with pytest.raises(SimulatedPowerLoss):
        vehicles.sign_vehicle(
            vid,
            vehicles.SignRequest(
                summary="simulate process loss",
                acknowledgePartial=True,
            ),
            actor="eng",
        )

    # The live store was never allowed to publish the unapproved candidate.
    assert vehicles._STORE[vid].signed_at is None

    # Disk did contain the candidate at the interruption point. Restart
    # reconciliation must prove the audit binding is absent and roll it back.
    vehicles._simulate_restart_for_tests()
    recovered = vehicles.vehicle_record_snapshot(vid)
    assert recovered is not None
    assert recovered.signed_at is None
    assert recovered.signed_hash is None
    with vehicles._db_conn() as conn:
        archive_rows = conn.execute(
            "SELECT COUNT(*) FROM vehicle_catalog_artifacts "
            "WHERE vehicle_id = ?",
            (vid,),
        ).fetchone()[0]
    assert archive_rows == 0


def test_vehicle_sign_reuses_audit_commit_after_interrupted_publish(
    isolated_stores, monkeypatch,
) -> None:
    """Retry after audit commit is idempotent, not a second decision."""

    class SimulatedPowerLoss(BaseException):
        pass

    client = TestClient(create_app())
    tok = _login(client)
    create = client.post(
        "/api/vehicles",
        json=_VEHICLE_DRAFT,
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert create.status_code == 201, create.text
    vid = create.json()["id"]

    real_append = audit.append_internal

    def append_then_power_loss(**kwargs):
        real_append(**kwargs)
        raise SimulatedPowerLoss

    monkeypatch.setattr(audit, "append_internal", append_then_power_loss)
    with pytest.raises(SimulatedPowerLoss):
        vehicles.sign_vehicle(
            vid,
            vehicles.SignRequest(
                summary="commit evidence then lose process",
                acknowledgePartial=True,
            ),
            actor="eng",
        )
    assert vehicles._STORE[vid].signed_at is None

    monkeypatch.setattr(audit, "append_internal", real_append)
    retry = vehicles.sign_vehicle(
        vid,
        vehicles.SignRequest(
            summary="idempotent recovery",
            acknowledgePartial=True,
        ),
        actor="eng",
    )
    assert retry.signed_hash is not None
    matching = [
        entry
        for entry in audit.iter_entries_by_stage("vehicle", "1.9")
        if entry.artifactHash == retry.signed_hash
        and f"vehicle_id={vid}" in (entry.notes or "").split()
    ]
    assert len(matching) == 1
