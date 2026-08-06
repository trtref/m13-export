"""FastAPI tests for `/api/bench/*` (J-R5.0.5/10).

Verifies:
  * `GET /api/bench/list` returns 12 entries (1 available + 11 planned).
  * `GET /api/bench/runs/{unit}` empty for unknown unit, populated after
     a dispatcher run.
  * `GET /api/bench/run/{unit}/{id}` returns metadata + verify_ok.
  * `GET /api/bench/twin/state` returns a non-empty TwinState.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

from m13_py.server import app  # noqa: E402
from m13_py.server.bench import bench_common as bc  # noqa: E402
from m13_py.server import audit  # noqa: E402
import bench_dispatcher  # noqa: E402

pytestmark = pytest.mark.bench_common


@pytest.fixture(autouse=True)
def isolated_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pin the artifact root + clear any stray Ed25519 key for stability."""
    monkeypatch.setenv(bc.ARTIFACT_ROOT_ENV, str(tmp_path))
    monkeypatch.delenv("JIHAD_AUDIT_SIGNING_KEY", raising=False)
    audit._SIGNING_KEY = None  # noqa: SLF001
    audit._PUBLIC_KEY_B64 = None  # noqa: SLF001
    return tmp_path


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(app)


def _login(client: TestClient) -> dict:
    res = client.post("/api/auth/login", json={"username": "engineer", "password": "engineer"})
    res.raise_for_status()
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_list_benches(client: TestClient) -> None:
    res = client.get("/api/bench/list")
    assert res.status_code == 200, res.text
    benches = res.json()
    ids = {b["id"] for b in benches}
    # Sanity: noop + 11 planned phases (R5.10 + R5.1..R5.9 + R5.11).
    expected = {"noop", "property", "direct", "sensor", "pil", "lab", "ground",
                "e2e_latency", "scheduler_jitter", "thermal_stress", "watchdog",
                "preflight_gate"}
    assert expected <= ids
    noop = next(b for b in benches if b["id"] == "noop")
    assert noop["status"] == "available"
    direct = next(b for b in benches if b["id"] == "direct")
    assert direct["status"] == "planned"


def test_runs_empty_for_unknown_unit(client: TestClient) -> None:
    res = client.get("/api/bench/runs/UNKNOWN-UNIT-9999")
    assert res.status_code == 200
    assert res.json() == []


def test_dispatcher_then_endpoints(
    client: TestClient,
    isolated_artifacts: Path,
) -> None:
    # 1. Run a noop bench through the CLI dispatcher in-process.
    rc = bench_dispatcher.main(
        ["run", "--test", "noop", "--unit", "TEST-API",
         "--out", str(isolated_artifacts), "--rows", "8"]
    )
    assert rc == 0

    # 2. /runs/{unit} now lists exactly one entry.
    res = client.get("/api/bench/runs/TEST-API")
    assert res.status_code == 200
    runs = res.json()
    assert len(runs) == 1
    run = runs[0]
    assert run["bench"] == "noop"
    assert run["verdict"] == "PASS"

    # 3. /run/{unit}/{run_id} returns the bundle metadata + verify_ok.
    detail = client.get(f"/api/bench/run/TEST-API/{run['run_id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["metadata"]["bench"] == "noop"
    assert body["metadata"]["verdict"] == "PASS"
    assert body["verify_ok"] is True

    # 4. /run/.../metrics returns the JSON.
    metrics = client.get(f"/api/bench/run/TEST-API/{run['run_id']}/metrics")
    assert metrics.status_code == 200
    payload = metrics.json()
    assert payload["bench"] == "noop"
    assert payload["row_count"] == 8


def test_run_404_for_missing_bundle(client: TestClient) -> None:
    res = client.get("/api/bench/run/MISSING/missing-run")
    assert res.status_code == 404


def test_twin_state_default(client: TestClient) -> None:
    res = client.get("/api/bench/twin/state")
    assert res.status_code == 200
    body = res.json()
    assert body["schema_version"] == 1
    assert body["board_id"] == "pixhawk-6x"
    assert isinstance(body["components"], list)
    # FC + sensors + 4 servos at minimum.
    kinds = {c["kind"] for c in body["components"]}
    assert "fc" in kinds
    assert "servo" in kinds
    # Buses are present.
    bus_ids = {b["id"] for b in body["buses"]}
    assert {"fdcan1", "spi1", "i2c4", "uart7"} <= bus_ids


def test_twin_state_for_active_bench(client: TestClient) -> None:
    res = client.get("/api/bench/twin/state", params={"bench": "direct"})
    assert res.status_code == 200
    body = res.json()
    assert body["active_bench"] == "direct"

    fdcan = next(b for b in body["buses"] if b["id"] == "fdcan1")
    assert fdcan["active"] is True
    spi = next(b for b in body["buses"] if b["id"] == "spi1")
    assert spi["active"] is False

    # Servos are PENDING (no run yet) for the active bench.
    servos = [c for c in body["components"] if c["kind"] == "servo"]
    assert len(servos) == 4
    for s in servos:
        # Without unit_serial we cannot bind a verdict — UNKNOWN/PENDING acceptable.
        assert s["status"] in ("pending", "unknown")
