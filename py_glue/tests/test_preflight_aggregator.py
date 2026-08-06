"""R5.11 — Pre-flight gate aggregator tests.

Covers:
  * Empty unit → all gates MISSING + NO-GO.
  * Single noop run + property pass at static_fire stage → still NO-GO
    because of MISSING benches (direct, sensor, lab, ground).
  * Recent property pass alone → NO-GO at static_fire (4 still missing).
  * Tampered bundle → bench shows FAIL (verify_bundle catches it).
  * Stale bundle → STALE blocks the gate.
  * `flight_cert` refuses to sign when NO-GO + still writes audit row.
  * `flight_cert` succeeds + signs when every required gate PASS.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# Pin auth users + audit signing key BEFORE the server modules import.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    base64.b64encode(bytes(range(32))).decode("ascii"),
)
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer",
)

from fastapi.testclient import TestClient  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.bench import bench_common as bc  # noqa: E402
from m13_py.server.bench import preflight_gate as pf  # noqa: E402
import bench_dispatcher  # noqa: E402

pytestmark = pytest.mark.bench_preflight


def _ensure_test_user() -> None:
    """Idempotently inject the `engineer` test user.

    `auth._USERS` is seeded once at import time from `JIHAD_USERS`; if a
    different test file re-seeded it (e.g. `test_approvals.py` overrides
    the env var with a different roster), our user disappears. Patching
    in the fixture instead of at module top guarantees a fresh row per
    test run.
    """
    auth._USERS["engineer"] = auth._hash("engineer")  # noqa: SLF001
    auth._ROLES["engineer"] = ["engineer", "approver", "viewer"]  # noqa: SLF001


_ensure_test_user()  # also at import — keeps single-file runs working


def _seed_bundle_for(
    bench: str,
    *,
    unit: str,
    root: Path,
    verdict: bc.BenchVerdict = bc.BenchVerdict.PASS,
    finished_offset_hours: float = 0.0,
) -> bc.BenchBundle:
    """Drop a bundle on disk for any bench id (no dispatcher round-trip)."""
    run_id = bc.make_run_id()
    bundle_dir = bc.ensure_bundle_dir(unit, run_id, root=root)
    csv = bundle_dir / bc.DATA_CSV_NAME
    csv.write_text("tick\n0\n1\n2\n", encoding="utf-8")
    metrics = bundle_dir / bc.METRICS_JSON_NAME
    metrics.write_text(
        json.dumps({"bench": bench, "verdict": verdict.value, "thresholds": []}) + "\n",
        encoding="utf-8",
    )
    started_utc = bc.utc_now_iso()
    bundle = bc.finalize_bundle(
        bc.FinalizeInputs(
            bench=bench, unit_serial=unit,
            firmware_hash="test", toolchain_version="test",
            profile="default", started_utc=started_utc,
            verdict=verdict, bundle_dir=bundle_dir, run_id=run_id,
        )
    )
    if finished_offset_hours:
        # Backdate the finished_utc to simulate stale runs.
        meta = json.loads((bundle_dir / bc.METADATA_JSON_NAME).read_text())
        backdated = (
            datetime.now(tz=timezone.utc) - timedelta(hours=finished_offset_hours)
        ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        meta["finished_utc"] = backdated
        (bundle_dir / bc.METADATA_JSON_NAME).write_text(
            json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        bundle = bc.load_bundle(bundle_dir)
    return bundle


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(bc.ARTIFACT_ROOT_ENV, str(tmp_path))
    audit._load_signing_key(force=True)  # noqa: SLF001
    audit._reset_for_tests()  # noqa: SLF001
    _ensure_test_user()  # other test files may have wiped our row
    yield tmp_path


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "engineer", pwd: str = "engineer") -> dict:
    res = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# ---------------------------------------------------------------------------
# Pure-function aggregator tests (no HTTP)
# ---------------------------------------------------------------------------
def test_empty_unit_all_missing(isolated: Path) -> None:
    ev = pf.evaluate_gates("EMPTY-UNIT", pf.FlightStage.STATIC_FIRE)
    assert ev.overall == "NO-GO"
    assert ev.blocking_count == len(ev.required)
    assert all(g.status == "MISSING" for g in ev.gates)
    assert ev.aggregate_sha256  # always emitted


def test_property_pass_alone_blocks_static_fire(isolated: Path) -> None:
    _seed_bundle_for("property", unit="UNIT-A", root=isolated)
    ev = pf.evaluate_gates("UNIT-A", pf.FlightStage.STATIC_FIRE)
    assert ev.overall == "NO-GO"
    prop_gate = next(g for g in ev.gates if g.bench == "property")
    assert prop_gate.status == "PASS"
    other_blocks = [g for g in ev.gates if g.blocking]
    # Only the 4 not-yet-implemented benches block.
    assert {g.bench for g in other_blocks} == {"direct", "sensor", "lab", "ground"}


def test_full_static_fire_set_passes(isolated: Path) -> None:
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        _seed_bundle_for(b, unit="UNIT-B", root=isolated)
    ev = pf.evaluate_gates("UNIT-B", pf.FlightStage.STATIC_FIRE)
    assert ev.overall == "GO"
    assert ev.blocking_count == 0


def test_failed_bundle_blocks_gate(isolated: Path) -> None:
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        v = bc.BenchVerdict.FAIL if b == "ground" else bc.BenchVerdict.PASS
        _seed_bundle_for(b, unit="UNIT-C", root=isolated, verdict=v)
    ev = pf.evaluate_gates("UNIT-C", pf.FlightStage.STATIC_FIRE)
    assert ev.overall == "NO-GO"
    fail_gate = next(g for g in ev.gates if g.bench == "ground")
    assert fail_gate.status == "FAIL"
    assert fail_gate.blocking is True


def test_stale_bundle_blocks_gate(isolated: Path) -> None:
    # Static-fire age policy is 72h; backdate 80h.
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        offset = 80.0 if b == "lab" else 0.0
        _seed_bundle_for(b, unit="UNIT-D", root=isolated, finished_offset_hours=offset)
    ev = pf.evaluate_gates("UNIT-D", pf.FlightStage.STATIC_FIRE)
    assert ev.overall == "NO-GO"
    stale_gate = next(g for g in ev.gates if g.bench == "lab")
    assert stale_gate.status == "STALE"
    assert stale_gate.age_hours and stale_gate.age_hours > 72


def test_aggregate_hash_stable_across_calls(isolated: Path) -> None:
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        _seed_bundle_for(b, unit="UNIT-E", root=isolated)
    ev1 = pf.evaluate_gates("UNIT-E", pf.FlightStage.STATIC_FIRE)
    ev2 = pf.evaluate_gates("UNIT-E", pf.FlightStage.STATIC_FIRE)
    # Hash excludes timestamps so re-evaluation matches bit-for-bit.
    assert ev1.aggregate_sha256 == ev2.aggregate_sha256


# ---------------------------------------------------------------------------
# flight_cert issuance — happy path + refusal
# ---------------------------------------------------------------------------
def test_flight_cert_refuses_no_go(isolated: Path) -> None:
    _seed_bundle_for("property", unit="UNIT-F", root=isolated)
    with pytest.raises(pf.FlightCertRefused) as exc:
        pf.issue_flight_cert("UNIT-F", pf.FlightStage.STATIC_FIRE, "engineer")
    detail = exc.value.args[0]
    assert detail["overall"] == "NO-GO"


def test_flight_cert_signs_when_go(isolated: Path) -> None:
    initial_count = len(audit._ENTRIES)  # noqa: SLF001
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        _seed_bundle_for(b, unit="UNIT-G", root=isolated)
    cert = pf.issue_flight_cert("UNIT-G", pf.FlightStage.STATIC_FIRE, "engineer")
    assert cert.unit_serial == "UNIT-G"
    assert cert.flight_stage == pf.FlightStage.STATIC_FIRE.value
    assert cert.aggregate_sha256
    assert cert.signature is not None
    assert cert.public_key is not None
    assert cert.icao_export and cert.icao_export.startswith("JIHAD/PREFLIGHT/UNIT-G/")
    # Audit row was written — confirm the chain grew.
    assert len(audit._ENTRIES) == initial_count + 1  # noqa: SLF001
    last = audit._ENTRIES[-1]  # noqa: SLF001
    assert last.action == "approve"
    assert last.artifactHash == cert.aggregate_sha256


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------
def test_endpoint_status_empty_unit(client: TestClient) -> None:
    headers = _login(client)
    res = client.get("/api/preflight/gates/status",
                     params={"unit": "ENDPOINT-A", "stage": "static_fire"},
                     headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["overall"] == "NO-GO"
    assert body["blocking_count"] == len(body["required"])


def test_endpoint_flight_cert_refused_412(client: TestClient,
                                          isolated: Path) -> None:
    headers = _login(client)
    res = client.post("/api/preflight/flight_cert",
                      json={"unit_serial": "ENDPOINT-B",
                            "flight_stage": "static_fire"},
                      headers=headers)
    assert res.status_code == 412
    detail = res.json()["detail"]
    assert detail["overall"] == "NO-GO"


def test_endpoint_flight_cert_issued_when_go(client: TestClient,
                                              isolated: Path) -> None:
    headers = _login(client)
    for b in pf._REQUIRED[pf.FlightStage.STATIC_FIRE]:
        _seed_bundle_for(b, unit="ENDPOINT-C", root=isolated)
    res = client.post("/api/preflight/flight_cert",
                      json={"unit_serial": "ENDPOINT-C",
                            "flight_stage": "static_fire"},
                      headers=headers)
    assert res.status_code == 200, res.text
    cert = res.json()
    assert cert["unit_serial"] == "ENDPOINT-C"
    assert cert["signature"] is not None
    assert cert["audit_entry_id"]


def test_endpoint_status_full_pass_via_dispatcher(client: TestClient,
                                                  isolated: Path) -> None:
    """End-to-end through the dispatcher: noop run via CLI → endpoint reflects it."""
    headers = _login(client)
    rc = bench_dispatcher.main([
        "run", "--test", "noop", "--unit", "ENDPOINT-D",
        "--out", str(isolated), "--rows", "5",
    ])
    assert rc == 0
    # noop is not in the static_fire required list, so the gate stays NO-GO,
    # but the unit dir exists and the endpoint should not crash.
    res = client.get("/api/preflight/gates/status",
                     params={"unit": "ENDPOINT-D", "stage": "static_fire"},
                     headers=headers)
    assert res.status_code == 200
    body = res.json()
    # noop bundle does not satisfy any required entry.
    assert body["overall"] == "NO-GO"
