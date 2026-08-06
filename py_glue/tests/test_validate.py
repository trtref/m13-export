"""Tests for ``validate.py`` — Phase 14 J-14.1 orchestrator + mock probes.

Covers the contract Stage 7 depends on:

  * Lifecycle (``POST /run`` → poll → fetch report).
  * Aggregation (any FAIL → fail; any ERROR → error; all SKIP → skip).
  * Audit row written on every finished job (approve | reject).
  * Mock probe outputs are deterministic + reflect the input vehicle/
    mission records (e.g. unsigned vehicle → SKIP, missing IMU → FAIL).
  * WebSocket replay for late subscribers.

@req SR-VAL-001 @req SR-VAL-002
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_VALIDATE = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_VALIDATE)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, validate, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.validate import (  # noqa: E402
    MeasurementComparator,
    ProbeId,
    ProbeIssue,
    ProbeMeasurement,
    ProbeReport,
    ProbeStatus,
    ValidateContext,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_VALIDATE
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    vehicles._reset_for_tests()
    missions._reset_for_tests()
    validate._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _wait_for_done(client: TestClient, job_id: str, timeout_s: float = 5.0) -> dict:
    import time as _t

    deadline = _t.time() + timeout_s
    while _t.time() < deadline:
        r = client.get(f"/api/validate/jobs/{job_id}")
        assert r.status_code == 200
        body = r.json()
        if body["status"] in ("done", "failed"):
            return body
        _t.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish in {timeout_s}s")


def _mass_properties_payload(*, dry_kg: float, wet_kg: float) -> dict:
    """Build a MassPropertiesSpec body matching the wire schema:
    ``{wet, dry}`` each with ``massKg/cgXM/inertiaKgm2``."""
    return {
        "wet": {
            "massKg": wet_kg,
            "cgXM": 0.7,
            "inertiaKgm2": [0.05, 0.5, 0.5],
        },
        "dry": {
            "massKg": dry_kg,
            "cgXM": 0.7,
            "inertiaKgm2": [0.04, 0.4, 0.4],
        },
    }


def _signed_vehicle(client: TestClient, tok: str, *, with_imu: bool = True) -> str:
    components = {"imu": "VN-100"} if with_imu else {}
    payload = {
        "name": "ProbeRig",
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 1.5, "diameterM": 0.13, "finenessRatio": 11.5,
            "wallThicknessMm": 2.0,
        },
        "stages": [{
            "index": 1, "name": "Booster",
            "finConfig": "X", "finCount": 4,
        }],
        "components": components,
        "massProperties": _mass_properties_payload(dry_kg=12.0, wet_kg=16.0),
    }
    veh_id = client.post("/api/vehicles", json=payload, headers=_h(tok)).json()["id"]
    client.post(f"/api/vehicles/{veh_id}/sign", json={"acknowledgePartial": True}, headers=_h(tok))
    return veh_id


def _signed_mission(
    client: TestClient,
    tok: str,
    *,
    site_lat: float = 32.0,
    site_lon: float = -106.0,
    target_lat: float = 32.1,
    target_lon: float = -106.1,
) -> str:
    payload = {
        "missionType": "ballistic",
        "launchSite": {
            "country": "US", "siteName": "Range", "latDeg": site_lat,
            "lonDeg": site_lon, "altM": 1200.0,
        },
        "targetType": "stationary",
        "target": {
            "type": "stationary", "latDeg": target_lat, "lonDeg": target_lon,
            "altM": 1000.0, "facility": "T", "radiusM": 50.0, "cepM": 5.0,
            "totS": None,
        },
    }
    msn_id = client.post("/api/design/simulation-scenarios", json=payload, headers=_h(tok)).json()["id"]
    client.post(f"/api/design/simulation-scenarios/{msn_id}/sign", json={}, headers=_h(tok))
    return msn_id


# Stub runners for orchestrator-only tests.

def _stub_pass(probe: ProbeId) -> validate.ProbeRunner:
    def _run(ctx: ValidateContext) -> ProbeReport:
        return ProbeReport(probe=probe, status=ProbeStatus.PASS, duration_s=0.001,
                           summary=f"{probe.value} stub pass")
    return _run


def _stub_fail(probe: ProbeId) -> validate.ProbeRunner:
    def _run(ctx: ValidateContext) -> ProbeReport:
        return ProbeReport(
            probe=probe, status=ProbeStatus.FAIL, duration_s=0.001,
            issues=[ProbeIssue(severity="error", code="STUB", message="stub fail")],
            summary=f"{probe.value} stub fail",
        )
    return _run


def _stub_raise(probe: ProbeId) -> validate.ProbeRunner:
    def _run(ctx: ValidateContext) -> ProbeReport:
        raise RuntimeError(f"{probe.value} runner crashed")
    return _run


# ---------------------------------------------------------------------------
# 1. Lifecycle
# ---------------------------------------------------------------------------


def test_post_run_returns_job_id(client: TestClient) -> None:
    for pid in ProbeId:
        validate.set_probe_runner(pid, _stub_pass(pid))
    r = client.post("/api/validate/run", json={
        "probes": [p.value for p in ProbeId],
    })
    assert r.status_code == 202
    body = r.json()
    assert body["job_id"]
    assert body["probes_total"] == 4


def test_full_pass_run_yields_report_and_audit(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    for pid in ProbeId:
        validate.set_probe_runner(pid, _stub_pass(pid))

    r = client.post("/api/validate/run", json={"probes": [p.value for p in ProbeId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    assert report["overall_status"] == "pass"
    assert len(report["probes"]) == 4
    assert report["audit_id"]

    rows = client.get("/api/audit?stageId=validate", headers=_h(tok)).json()
    assert any(r["id"] == report["audit_id"] and r["action"] == "approve" for r in rows)


def test_get_unknown_job_returns_404(client: TestClient) -> None:
    r = client.get("/api/validate/jobs/no-such-job")
    assert r.status_code == 404
    r2 = client.get("/api/validate/jobs/no-such-job/report")
    assert r2.status_code == 404


# ---------------------------------------------------------------------------
# 2. Aggregation
# ---------------------------------------------------------------------------


def test_any_fail_yields_overall_fail(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    validate.set_probe_runner(ProbeId.SENSOR_CALIBRATION, _stub_pass(ProbeId.SENSOR_CALIBRATION))
    validate.set_probe_runner(ProbeId.ACTUATOR_LATENCY, _stub_fail(ProbeId.ACTUATOR_LATENCY))
    validate.set_probe_runner(ProbeId.POWER_BUDGET, _stub_pass(ProbeId.POWER_BUDGET))
    validate.set_probe_runner(ProbeId.TELEMETRY_LINK, _stub_pass(ProbeId.TELEMETRY_LINK))

    r = client.post("/api/validate/run", json={"probes": [p.value for p in ProbeId]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    assert report["overall_status"] == "fail"

    rows = client.get("/api/audit?stageId=validate", headers=_h(tok)).json()
    assert any(r["id"] == report["audit_id"] and r["action"] == "reject" for r in rows)


def test_runner_crash_is_captured_as_error(client: TestClient) -> None:
    validate.set_probe_runner(ProbeId.SENSOR_CALIBRATION, _stub_raise(ProbeId.SENSOR_CALIBRATION))
    validate.set_probe_runner(ProbeId.POWER_BUDGET, _stub_pass(ProbeId.POWER_BUDGET))

    r = client.post("/api/validate/run", json={"probes": ["sensor_calibration", "power_budget"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    assert report["overall_status"] == "error"
    by = {p["probe"]: p for p in report["probes"]}
    assert by["sensor_calibration"]["status"] == "error"
    assert by["sensor_calibration"]["issues"][0]["code"] == "PROBE_CRASH"
    # The other probe still ran.
    assert by["power_budget"]["status"] == "pass"


def test_probes_de_duplicated_preserving_order(client: TestClient) -> None:
    for pid in ProbeId:
        validate.set_probe_runner(pid, _stub_pass(pid))
    r = client.post("/api/validate/run", json={
        "probes": ["power_budget", "sensor_calibration", "power_budget"],
    })
    assert r.json()["probes_total"] == 2


# ---------------------------------------------------------------------------
# 3. Real mock probes — derived from signed records
# ---------------------------------------------------------------------------


def test_sensor_calibration_passes_for_signed_vehicle_with_imu(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    veh_id = _signed_vehicle(client, tok, with_imu=True)
    r = client.post("/api/validate/run", json={
        "probes": ["sensor_calibration"], "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    assert probe["status"] == "pass"
    measurement_names = {m["name"] for m in probe["measurements"]}
    assert {"gyro_bias_max", "accel_bias_max", "noise_floor"} <= measurement_names
    assert {m["comparator"] for m in probe["measurements"]} == {"lt"}


def test_sensor_calibration_fails_when_imu_not_declared(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    veh_id = _signed_vehicle(client, tok, with_imu=False)
    r = client.post("/api/validate/run", json={
        "probes": ["sensor_calibration"], "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    assert probe["status"] == "fail"
    codes = {i["code"] for i in probe["issues"]}
    assert "IMU_NOT_DECLARED" in codes


def test_sensor_calibration_skips_for_unsigned_vehicle(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    # Create but DON'T sign.
    veh_id = client.post("/api/vehicles", json={"name": "Unsigned"}, headers=_h(tok)).json()["id"]
    r = client.post("/api/validate/run", json={
        "probes": ["sensor_calibration"], "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    assert report["probes"][0]["status"] == "skip"
    codes = {i["code"] for i in report["probes"][0]["issues"]}
    assert "VEHICLE_NOT_SIGNED" in codes


def test_actuator_latency_emits_one_measurement_per_fin(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    veh_id = _signed_vehicle(client, tok)
    r = client.post("/api/validate/run", json={
        "probes": ["actuator_latency"], "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    # The signed vehicle has 1 stage × 4 fins → 4 measurements.
    assert len(probe["measurements"]) == 4
    assert {m["comparator"] for m in probe["measurements"]} == {"lt"}
    assert probe["metrics"]["fin_count_total"] == 4


def test_power_budget_fails_when_propellant_overshoots_battery(client: TestClient) -> None:
    """A whopping propellant load yields a burn time that drains the
    stub 5 Ah pack — verify the probe reports it."""
    tok = _login(client, "alice", "passa")
    payload = {
        "name": "Heavy", "family": "single_stage_tactical", "source": "new",
        "missionClass": "single-stage",
        "frame": {
            "lengthM": 4.0, "diameterM": 0.20, "finenessRatio": 20.0,
            "wallThicknessMm": 3.0,
        },
        "stages": [{"index": 1, "name": "B",
                    "finConfig": "X", "finCount": 4}],
        "components": {"imu": "VN-100"},
        # 900 kg wet vs 100 kg dry → 800 kg propellant → ~5.5 hours burn
        # at 0.04 kg/s, blowing way past the 5 Ah pack.
        "massProperties": _mass_properties_payload(dry_kg=100.0, wet_kg=900.0),
    }
    veh_id = client.post("/api/vehicles", json=payload, headers=_h(tok)).json()["id"]
    client.post(f"/api/vehicles/{veh_id}/sign", json={"acknowledgePartial": True}, headers=_h(tok))
    r = client.post("/api/validate/run", json={
        "probes": ["power_budget"], "vehicle_id": veh_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    assert probe["status"] == "fail"
    assert any(i["code"] == "POWER_MARGIN_LOW" for i in probe["issues"])
    by_name = {m["name"]: m for m in probe["measurements"]}
    assert by_name["estimated_burn_time"]["comparator"] == "none"
    assert by_name["estimated_charge_required"]["comparator"] == "lt"
    assert by_name["margin"]["comparator"] == "gt"


def test_telemetry_link_passes_for_short_range(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    msn_id = _signed_mission(
        client, tok,
        site_lat=32.0, site_lon=-106.0,
        target_lat=32.05, target_lon=-106.05,  # ~7 km
    )
    r = client.post("/api/validate/run", json={
        "probes": ["telemetry_link"], "simulation_scenario_id": msn_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    assert probe["status"] == "pass"
    assert any(m["name"] == "great_circle_range" for m in probe["measurements"])
    by_name = {m["name"]: m for m in probe["measurements"]}
    assert by_name["great_circle_range"]["comparator"] == "lt"
    assert by_name["link_margin"]["comparator"] == "gt"


def test_measurement_comparator_is_strict_and_rejects_contradictory_pass() -> None:
    """At equality both strict comparators fail; a lying green flag is invalid."""
    for comparator in (MeasurementComparator.LT, MeasurementComparator.GT):
        accepted = ProbeMeasurement(
            name="boundary",
            value=1.0,
            unit="u",
            threshold=1.0,
            comparator=comparator,
            passed=False,
        )
        assert accepted.passed is False
        with pytest.raises(ValueError, match="contradicts strict comparator"):
            ProbeMeasurement(
                name="boundary",
                value=1.0,
                unit="u",
                threshold=1.0,
                comparator=comparator,
                passed=True,
            )


def test_measurement_rejects_non_finite_value_and_threshold() -> None:
    with pytest.raises(ValueError, match="value must be finite"):
        ProbeMeasurement(name="bad", value=float("nan"), unit="u")
    with pytest.raises(ValueError, match="threshold must be finite"):
        ProbeMeasurement(
            name="bad", value=1.0, unit="u", threshold=float("inf"),
        )


def test_telemetry_link_fails_when_target_beyond_horizon(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    msn_id = _signed_mission(
        client, tok,
        site_lat=32.0, site_lon=-106.0,
        target_lat=33.0, target_lon=-106.0,  # ~111 km
    )
    r = client.post("/api/validate/run", json={
        "probes": ["telemetry_link"], "simulation_scenario_id": msn_id,
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    probe = report["probes"][0]
    assert probe["status"] == "fail"
    assert any(i["code"] == "RANGE_EXCEEDS_RADIO_HORIZON" for i in probe["issues"])


def test_telemetry_link_skips_without_mission(client: TestClient) -> None:
    r = client.post("/api/validate/run", json={"probes": ["telemetry_link"]})
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)
    report = client.get(f"/api/validate/jobs/{job_id}/report").json()
    assert report["probes"][0]["status"] == "skip"


# ---------------------------------------------------------------------------
# 4. Listing + WebSocket
# ---------------------------------------------------------------------------


def test_list_jobs_returns_recent_set(client: TestClient) -> None:
    for pid in ProbeId:
        validate.set_probe_runner(pid, _stub_pass(pid))
    ids = []
    for _ in range(3):
        ids.append(client.post(
            "/api/validate/run", json={"probes": ["sensor_calibration"]},
        ).json()["job_id"])
    for jid in ids:
        _wait_for_done(client, jid)
    listing = client.get("/api/validate/jobs").json()
    assert {j["job_id"] for j in listing["jobs"]} >= set(ids)


def test_websocket_replays_buffered_events(client: TestClient) -> None:
    for pid in ProbeId:
        validate.set_probe_runner(pid, _stub_pass(pid))
    r = client.post("/api/validate/run", json={
        "probes": ["sensor_calibration", "actuator_latency"],
    })
    job_id = r.json()["job_id"]
    _wait_for_done(client, job_id)

    events = []
    with client.websocket_connect(f"/api/validate/jobs/{job_id}/stream") as ws:
        try:
            while True:
                events.append(ws.receive_json())
        except Exception:
            pass

    types = [e["type"] for e in events]
    assert "started" in types
    assert types.count("probe") == 2
    assert types[-1] == "done"


def test_websocket_unknown_job_closes(client: TestClient) -> None:
    with pytest.raises(Exception):
        with client.websocket_connect("/api/validate/jobs/ghost/stream") as ws:
            ws.receive_json()
